"""The client: signs in, sends requests, follows pages, explains refusals."""

from __future__ import annotations

import base64
import http.client
import json
import socket
import ssl
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from email.message import Message
from typing import IO, Any
from urllib.parse import quote, urlencode

from . import config
from .config import Profile
from .errors import KohaError, from_response

PAGE_SIZE = 100
# Koha is restarting, or a server in front of it is: a read may be sent again after these seconds.
AWAY = (502, 503, 504)
WAITS = (0.5, 2.0)
FORMATS = {
    "json": "application/json",
    "marcxml": "application/marcxml+xml",
    "marc-in-json": "application/marc-in-json",
    "marc": "application/marc",
    "text": "text/plain",
}


@dataclass(frozen=True)
class Response:
    status: int
    headers: Message
    content: bytes

    @property
    def is_json(self) -> bool:
        return self.headers.get_content_type() == "application/json"

    def json(self) -> Any:
        return json.loads(self.content) if self.content.strip() else None

    @property
    def total(self) -> int | None:
        """How many rows match in all, when Koha says so."""
        value = self.headers.get("X-Total-Count", "")
        return int(value) if value.isdigit() else None


@dataclass(frozen=True)
class contains:
    """Match a part of the value instead of the whole of it."""

    text: str

    def query(self) -> dict[str, str]:
        escaped = self.text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return {"-like": f"%{escaped}%"}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would send the key to an address nobody checked, and turn a POST into a GET."""

    def redirect_request(
        self, req: urllib.request.Request, fp: IO[bytes], code: int, msg: str, headers: Message, newurl: str
    ) -> None:
        return None


class Koha:
    """One Koha. `Koha.from_config()` uses what `koha-api login` saved."""

    def __init__(
        self,
        url: str,
        client_id: str = "",
        client_secret: str = "",
        *,
        auth: str | None = None,
        insecure: bool = False,
        timeout: float = 60,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.url = config.clean_url(url)
        self.auth = config.check_auth(auth or ("oauth" if client_id else "none"))
        self.timeout = timeout
        self._id, self._secret, self._clock, self._sleep = client_id, client_secret, clock, sleep
        self._token, self._token_until = "", 0.0
        context = ssl.create_default_context()
        if insecure:
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
        self._opener = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=context))
        self.patrons = Collection(self, "/patrons", "patron_id")
        self.items = Collection(self, "/items", "item_id")
        self.biblios = Collection(self, "/biblios", "biblio_id")
        self.holds = Collection(self, "/holds", "hold_id")
        self.checkouts = Collection(self, "/checkouts", "checkout_id")
        self.libraries = Collection(self, "/libraries", "library_id")

    @classmethod
    def from_profile(cls, profile: Profile, *, insecure: bool = False, timeout: float = 60) -> Koha:
        return cls(
            profile.url,
            profile.client_id,
            profile.secret,
            auth=profile.auth,
            insecure=insecure or profile.insecure,
            timeout=timeout,
        )

    @classmethod
    def from_config(cls, profile: str | None = None, *, timeout: float = 60) -> Koha:
        return cls.from_profile(config.load(profile), timeout=timeout)

    def __repr__(self) -> str:
        return f"Koha({self.url!r}, auth={self.auth!r})"

    # Any endpoint -----------------------------------------------------------------------------------------------

    def get(self, path: str, params: Mapping[str, Any] | None = None, *, embed: str = "") -> Any:
        """The answer of any GET endpoint, e.g. `koha.get("/libraries/CPL")`."""
        return self.request("GET", path, params, embed=embed).json()

    def post(self, path: str, body: Any = None) -> Any:
        return self.request("POST", path, body=body).json()

    def put(self, path: str, body: Any = None) -> Any:
        return self.request("PUT", path, body=body).json()

    def delete(self, path: str) -> Any:
        return self.request("DELETE", path).json()

    def request(
        self,
        method: str,
        path: str,
        params: Mapping[str, Any] | None = None,
        *,
        body: Any = None,
        embed: str = "",
        accept: str = "application/json",
    ) -> Response:
        """Sends one request. Raises `KohaError` when Koha refuses it.

        A GET is sent again, twice at most, when Koha is away for a moment. Nothing that writes is ever sent again.
        """
        path = self._path(path)
        headers = {"Accept": accept}
        if embed:
            headers["x-koha-embed"] = embed
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if params:
            path += ("&" if "?" in path else "?") + urlencode(_parameters(params))
        response = self._signed(method, path, data, headers)
        for wait in WAITS if method == "GET" else ():
            if response.status not in AWAY:
                break
            self._sleep(wait)
            response = self._signed(method, path, data, headers)
        if response.status == 401 and self.auth == "oauth":
            # The token was dropped on the server's side. Koha did nothing with the request, so it is safe to repeat.
            self._token = ""
            response = self._signed(method, path, data, headers)
        if response.status >= 300:
            raise from_response(response.status, _body(response), method, path.split("?")[0])
        return response

    def pages(
        self, path: str, params: Mapping[str, Any] | None = None, *, order_by: str = "", embed: str = ""
    ) -> Iterator[Any]:
        """Every row of a list, page by page.

        Koha gives rows in no fixed order, so without `order_by` a long list can repeat one row and miss another.
        The collections (`koha.patrons` and the others) set it for you.
        """
        query = {"_per_page": PAGE_SIZE, **(params or {})}
        if order_by:
            query.setdefault("_order_by", order_by)
        page, size, before = 1, int(query["_per_page"]), None
        while True:
            response = self.request("GET", path, {**query, "_page": page}, embed=embed)
            rows, total = response.json(), response.total
            if not isinstance(rows, list):
                raise KohaError(f"{path} does not give a list.", "Ask for it without --all.")
            # Koha does not tell the number of some lists, /biblios among them: those end with a page that is not full.
            # A list that has no pages gives the same rows again.
            if total is None and rows == before:
                return
            yield from rows
            if len(rows) != size if total is None else not rows or page * size >= total:
                return
            page, before = page + 1, rows

    # Signing in -------------------------------------------------------------------------------------------------

    def sign_in(self) -> None:
        """Checks the key now instead of at the first request."""
        if self.auth == "oauth":
            self._fetch_token()

    def _signed(self, method: str, path: str, data: bytes | None, headers: dict[str, str]) -> Response:
        if self.auth == "oauth":
            if not self._token or self._clock() >= self._token_until:
                self._fetch_token()
            headers = {**headers, "Authorization": f"Bearer {self._token}"}
        elif self.auth == "basic":
            headers = {**headers, "Authorization": self._basic()}
        return self._send(method, path, data, headers)

    def _basic(self) -> str:
        return "Basic " + base64.b64encode(f"{self._id}:{self._secret}".encode()).decode()

    def _fetch_token(self) -> None:
        path = "/oauth/token"
        form = urlencode(
            {"grant_type": "client_credentials", "client_id": self._id, "client_secret": self._secret}
        ).encode()
        headers = {"Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded"}
        asked = self._clock()
        response = self._send("POST", path, form, headers)
        body = _body(response)
        if response.status != 200:
            raise from_response(response.status, body, "POST", path)
        if not isinstance(body, dict) or not isinstance(body.get("access_token"), str):
            raise _not_koha(self.url)
        self._token = body["access_token"]
        # A minute early, so that a slow request does not arrive after the token has ended.
        self._token_until = asked + max(int(body.get("expires_in", 3600)) - 60, 0)

    # Sending ----------------------------------------------------------------------------------------------------

    def _path(self, path: str) -> str:
        """`patrons`, `/patrons` and `/api/v1/patrons` are the same; another server's address is refused."""
        if "://" in path or path.startswith("//"):
            raise KohaError(f"Give the path only, not a full address: {path}", "Example: /patrons/12")
        return "/" + path.removeprefix("/").removeprefix("api/v1/")

    def _send(self, method: str, path: str, data: bytes | None, headers: dict[str, str]) -> Response:
        address = f"{self.url}/api/v1{quote(path, safe='/?&=%:+,~@!$*;()')}"
        request = urllib.request.Request(
            address, data=data, headers={"User-Agent": "koha-api-client", **headers}, method=method
        )
        try:
            with self._opener.open(request, timeout=self.timeout) as reply:
                response = Response(reply.status, reply.headers, reply.read())
        except urllib.error.HTTPError as error:
            with error:
                response = Response(error.code, error.headers, error.read())
        except (OSError, http.client.HTTPException) as error:
            raise self._unreachable(error) from None
        if 300 <= response.status < 400:
            target = response.headers.get("Location", "another address")
            raise KohaError(
                f"{self.url} sends requests on to {target}",
                "Log in again with the address your browser shows once Koha has opened.",
                response.status,
            )
        if response.status < 300 and response.headers.get_content_type() == "text/html":
            raise _not_koha(self.url)
        return response

    def _unreachable(self, error: Exception) -> KohaError:
        reason = error.reason if isinstance(error, urllib.error.URLError) else error
        if isinstance(reason, ssl.SSLCertVerificationError):
            return KohaError(
                f"The HTTPS certificate of {self.url} cannot be trusted: {reason.verify_message}.",
                "Correct the certificate. For a test server only: add --insecure",
            )
        if isinstance(reason, ssl.SSLError):
            return KohaError(
                f"No HTTPS at {self.url}.", "If this Koha has no certificate, start the address with http://"
            )
        if isinstance(reason, socket.gaierror):
            return KohaError(
                f"There is no server named {self.url.split('://')[1]}.",
                "Check the address for a typing mistake.",
            )
        if isinstance(reason, TimeoutError):
            return KohaError(
                f"Koha did not answer in {self.timeout:g} seconds.",
                "Ask for fewer rows, or wait longer with --timeout",
            )
        return KohaError(
            f"Cannot reach {self.url}: {reason}", "Check the address and the port, and that Koha is running."
        )


class Collection:
    """A list of records in Koha, such as `koha.patrons`."""

    def __init__(self, koha: Koha, path: str, key: str) -> None:
        self.koha, self.path, self.key = koha, path, key

    def get(self, record_id: int | str, *, embed: str = "") -> dict[str, Any]:
        found: dict[str, Any] = self.koha.get(f"{self.path}/{quote(str(record_id), safe='')}", embed=embed)
        return found

    def find(self, q: Mapping[str, Any] | None = None, *, embed: str = "", **fields: Any) -> dict[str, Any] | None:
        """The first record that matches, or None: `find(cardnumber="23529000318858")`."""
        return next(self.list(q, limit=1, embed=embed, **fields), None)

    def list(
        self,
        q: Mapping[str, Any] | None = None,
        *,
        limit: int | None = None,
        order_by: str = "",
        embed: str = "",
        **fields: Any,
    ) -> Iterator[dict[str, Any]]:
        """Every record, or those that match every field given: `list(surname="Khan")`, `list(title=contains("war"))`.

        `q` takes any query Koha's API understands, for what fields cannot say.
        """
        if limit is not None and limit < 1:
            return
        # With an embedded record, Koha cannot tell whose library_id is meant and fails: "me." names the main record.
        own = "me." if embed else ""
        query = {
            name if "." in name else own + name: value.query() if isinstance(value, contains) else value
            for name, value in fields.items()
        }
        both = [part for part in (q, query) if part]
        params: dict[str, Any] = {"_per_page": min(limit or PAGE_SIZE, PAGE_SIZE)}
        if both:
            params["q"] = json.dumps(both[0] if len(both) == 1 else {"-and": both})
        rows = self.koha.pages(self.path, params, order_by=order_by or f"+{self.key}", embed=embed)
        for number, row in enumerate(rows, 1):
            yield row
            if number == limit:
                return


def _parameters(params: Mapping[str, Any]) -> list[tuple[str, str]]:
    def text(value: Any) -> str:
        if isinstance(value, bool):
            return "true" if value else "false"
        return json.dumps(value) if isinstance(value, dict | list) else str(value)

    return [(name, text(value)) for name, value in params.items() if value is not None]


def _body(response: Response) -> Any:
    try:
        return response.json() if response.is_json else None
    except ValueError:
        return None


def _not_koha(url: str) -> KohaError:
    return KohaError(f"{url} answered, but not as Koha's API.", "Use the address of the staff interface or the OPAC.")
