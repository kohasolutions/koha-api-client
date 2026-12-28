"""Koha's refusals, turned into one plain sentence and the fix.

Koha says very little: `{"error":"Authentication failure."}` covers four different causes. Every text matched here was
captured from a live Koha (tests/unit/test_errors.py holds the originals).
"""

from __future__ import annotations

import json
from typing import Any

PREFS = "Koha administration > System preferences"


class KohaError(Exception):
    """A request Koha refused or could not answer. `str()` gives the reason and the fix."""

    def __init__(self, message: str, fix: str = "", status: int | None = None, body: Any = None) -> None:
        super().__init__(message)
        self.message = message
        self.fix = fix
        self.status = status
        self.body = body

    def __str__(self) -> str:
        return f"{self.message}\n{self.fix}" if self.fix else self.message


def koha_text(body: Any) -> str:
    """The words Koha used, from any of the shapes it answers with."""
    if isinstance(body, dict):
        if isinstance(body.get("error"), str):
            return str(body["error"])
        body = body.get("errors")
    if isinstance(body, list):
        parts = []
        for entry in body:
            if isinstance(entry, dict):
                where = str(entry.get("path", "")).rsplit("/", 1)[-1]
                parts.append(f"{where}: {entry.get('message', '')}" if where else str(entry.get("message", "")))
            else:
                parts.append(str(entry))
        return "; ".join(parts)
    return ""


def permission_names(body: Any) -> str:
    """`[{"borrowers": "list_borrowers"}]` as `borrowers (list_borrowers)`. Koha sends a list, an object or null."""
    needed = body.get("required_permissions") if isinstance(body, dict) else None
    names = []
    for entry in needed if isinstance(needed, list) else [needed]:
        if isinstance(entry, dict):
            for module, sub in entry.items():
                if isinstance(sub, list):  # any one of them is enough
                    detail = " or ".join(map(str, sub))
                else:
                    detail = "" if sub in (1, "1") else sub if isinstance(sub, str) else json.dumps(sub)
                names.append(f"{module} ({detail})" if detail else str(module))
    return " or ".join(names)


def from_response(status: int, body: Any, method: str, path: str) -> KohaError:
    """The error for a refused request."""
    text = koha_text(body).rstrip(".")
    where = f"{method} {path}"
    message, fix = f"Koha refused {where} ({status}){': ' + text if text else ''}", ""

    if text == "Unimplemented grant type":
        message = "Koha does not accept API keys yet."
        fix = f"Switch on RESTOAuth2ClientCredentials in {PREFS}."
    elif text in ("unauthorized_client", "access_denied"):  # an unknown or revoked ID; a wrong secret
        message = "Koha does not know this client ID and secret."
        fix = (
            "Check both for a missing character. The secret is shown only once, so if it is lost, make a new key: "
            "patron record > More > Manage API keys. A revoked key gives the same answer."
        )
    elif text == "Basic authentication disabled":
        message = "Koha does not accept a user name and password here."
        fix = f"Switch on RESTBasicAuth in {PREFS}, or use an API key instead (safer)."
    elif text in ("Invalid password", "Password has expired", "Account has been locked"):
        message = f"Koha refused the user name and password: {text.lower()}."
    elif status == 401 and path.startswith("/public"):
        message = "Koha's public API wants a sign-in for this."
        fix = f"For requests without a sign-in, switch on RESTPublicAnonymousRequests in {PREFS}."
    elif status == 401:
        message = "Koha did not accept the sign-in."
        fix = "Run: koha-api login"
    elif status == 403 and permission_names(body):
        message = f"The key works, but its patron may not do this ({where})."
        fix = (
            f"The patron who owns the API key needs the permission: {permission_names(body)}. "
            "Set it on the patron record > More > Set permissions."
        )
    elif text == "Configuration prevents the usage of this endpoint by unprivileged users":
        message = "Koha's public API is switched off."
        fix = f"Switch on RESTPublicAPI in {PREFS}."
    elif status == 404 and not text:
        message = f"This Koha has no {where}."
        fix = "Check the path, and that your Koha version has it: https://api.koha-community.org"
    elif status == 404:
        message = f"{text} ({path})."
    elif status == 406:
        message = f"Koha cannot answer {where} in the format asked for."
        fix = f"It offers: {text.replace('; ', ', ')}." if text else ""
    elif status == 503:
        message = f"Koha is not available right now{': ' + text if text else ''}."
        fix = "It may be in maintenance or restarting. Try again in a few minutes."
    elif status >= 500:
        message = f"Koha failed while answering {where} ({status}){': ' + text if text else ''}."
        fix = "The reason is in the server's log: /var/log/koha/<instance>/plack-api-error.log"
    return KohaError(message, fix, status, body)
