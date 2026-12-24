"""Where the address and the API key are kept: ~/.config/koha-api/config.toml, readable by its owner only."""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from .errors import KohaError

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

AUTH_KINDS = ("oauth", "basic", "none")


@dataclass(frozen=True)
class Profile:
    """One Koha and how to sign in. `client_id` and `secret` are the user name and password for `auth="basic"`."""

    url: str
    client_id: str = ""
    secret: str = ""
    auth: str = "oauth"
    insecure: bool = False

    def __repr__(self) -> str:  # so that a log or a traceback never shows the secret
        return f"Profile(url={self.url!r}, client_id={self.client_id!r}, auth={self.auth!r})"


def clean_url(text: str) -> str:
    """The Koha address from whatever was pasted: a bare host, or the full address of any Koha page."""
    text = text.strip()
    if "://" not in text:
        text = "https://" + text
    try:
        parts = urlsplit(text)
        host, _ = parts.hostname, parts.port
    except ValueError:
        host, parts = None, urlsplit("")
    if parts.scheme not in ("http", "https") or not host:
        raise KohaError(f"This is not a web address: {text}", "Example: https://staff.library.example.org")
    if parts.username or parts.password:
        raise KohaError("Leave the user name and password out of the address.", "Run: koha-api login --auth basic")
    path = re.split(r"/(?:cgi-bin|api/v1|intranet-tmpl|opac-tmpl)(?:/|$)", parts.path)[0].rstrip("/")
    return f"{parts.scheme}://{parts.netloc}{path}"


def config_path() -> Path:
    if chosen := os.environ.get("KOHA_API_CONFIG"):
        return Path(chosen)
    if sys.platform == "win32" and (appdata := os.environ.get("APPDATA")):
        return Path(appdata) / "koha-api" / "config.toml"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "koha-api" / "config.toml"


def read_profiles() -> dict[str, Profile]:
    path = config_path()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        raise KohaError(f"Cannot read {path}: {error}", "Correct it, or delete it and run: koha-api login") from None
    profiles = {}
    for name, entry in data.items():
        if not isinstance(entry, dict) or not isinstance(entry.get("url"), str):
            raise KohaError(f"The profile {name} in {path} has no url.", f"Run: koha-api login --profile {name}")
        profiles[name] = Profile(
            url=clean_url(entry["url"]),
            client_id=str(entry.get("client_id", "")),
            secret=str(entry.get("secret", "")),
            auth=check_auth(str(entry.get("auth", "oauth"))),
            insecure=entry.get("insecure") is True,
        )
    return profiles


def check_auth(kind: str) -> str:
    if kind not in AUTH_KINDS:
        raise KohaError(f"Unknown sign-in kind: {kind}", f"Use one of: {', '.join(AUTH_KINDS)}")
    return kind


def write_profiles(profiles: dict[str, Profile]) -> Path:
    """Replaces the file in one step. It is never readable by anyone else, not even for a moment."""
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    lines = ["# Written by koha-api login. It holds a secret: do not share it."]
    for name, profile in profiles.items():
        lines += ["", f"[{name}]"]
        for key in ("url", "client_id", "secret", "auth"):
            # A JSON string without escaped characters is also a TOML string.
            lines.append(f"{key} = {json.dumps(getattr(profile, key), ensure_ascii=False)}")
        if profile.insecure:
            lines.append("insecure = true")
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".config-")  # created with mode 0600
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write("\n".join(lines) + "\n")
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return path


def check_name(name: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise KohaError(f"Not a profile name: {name}", "Use letters, digits, - and _ only.")
    return name


def load(name: str | None = None) -> Profile:
    """The sign-in to use: the environment first (for scripts and CI), then the saved profile."""
    env = os.environ
    if name is None and env.get("KOHA_URL"):
        client_id, secret = env.get("KOHA_CLIENT_ID", ""), env.get("KOHA_CLIENT_SECRET", "")
        kind = env.get("KOHA_AUTH") or ("oauth" if client_id else "none")
        return Profile(clean_url(env["KOHA_URL"]), client_id, secret, check_auth(kind))
    name = name or env.get("KOHA_PROFILE") or "default"
    profiles = read_profiles()
    if name in profiles:
        return profiles[name]
    if not profiles:
        raise KohaError("No Koha is set up yet.", "Run: koha-api login")
    raise KohaError(f"There is no profile named {name}.", f"Saved profiles: {', '.join(profiles)}")
