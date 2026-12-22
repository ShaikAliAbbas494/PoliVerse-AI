"""
Browser origins allowed to call the API (CORS).

CORS_ALLOWED_ORIGINS (environment or backend/.env) is a comma-separated
list of exact origins, for example:

    CORS_ALLOWED_ORIGINS=http://localhost:3000,http://127.0.0.1:3000,http://192.168.1.50:3000

When it is unset or blank, only the local frontend is allowed:
http://localhost:3000 and http://127.0.0.1:3000. A value REPLACES that
default, so list the localhost origins too when adding a LAN address.

Every entry must be a plain origin: http or https, a host, an optional
port, nothing else. Wildcards ("*"), "null", user names, paths, queries,
fragments and trailing slashes are rejected, because the API allows
credentials and a browser's Origin header never carries those parts.
An invalid value stops the API at startup (CorsConfigError) instead of
silently allowing more or fewer origins than intended.
"""

from __future__ import annotations

import os
from typing import Mapping, Optional
from urllib.parse import urlsplit

ENV_NAME = "CORS_ALLOWED_ORIGINS"
DEFAULT_ORIGINS = ("http://localhost:3000", "http://127.0.0.1:3000")


class CorsConfigError(ValueError):
    """CORS_ALLOWED_ORIGINS contains an entry that is not a plain origin."""


def _invalid(entry: str, reason: str) -> CorsConfigError:
    return CorsConfigError(
        f"{ENV_NAME}: {entry!r} is not allowed ({reason}). "
        "Use exact origins such as http://localhost:3000, separated by commas."
    )


def normalize_origin(entry: str) -> str:
    """Return the origin as a browser sends it (lower-case scheme and
    host), or raise CorsConfigError."""
    if "*" in entry:
        raise _invalid(entry, "wildcards are not allowed")
    if entry.lower() == "null":
        raise _invalid(entry, '"null" origins are not allowed')
    if any(ch.isspace() for ch in entry):
        raise _invalid(entry, "contains whitespace")
    parts = urlsplit(entry)
    if parts.scheme.lower() not in ("http", "https"):
        raise _invalid(entry, "must start with http:// or https://")
    if not parts.netloc or not parts.hostname:
        raise _invalid(entry, "has no host")
    if "@" in parts.netloc:
        raise _invalid(entry, "must not contain a user name or password")
    if parts.path or parts.query or parts.fragment or entry.endswith(("?", "#")):
        raise _invalid(entry, "must not have a path, query, fragment or trailing slash")
    try:
        port = parts.port
    except ValueError:
        raise _invalid(entry, "has an invalid port") from None
    if parts.netloc.endswith(":") or port == 0:
        raise _invalid(entry, "has an invalid port")
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}"


def parse_allowed_origins(value: Optional[str]) -> list[str]:
    """Parse a CORS_ALLOWED_ORIGINS value. Blank or unset means the
    localhost default. Empty items (a trailing comma) are ignored;
    duplicates are dropped, keeping the first."""
    if value is None or not value.strip():
        return list(DEFAULT_ORIGINS)
    origins: list[str] = []
    for item in value.split(","):
        entry = item.strip()
        if not entry:
            continue
        origin = normalize_origin(entry)
        if origin not in origins:
            origins.append(origin)
    if not origins:
        raise CorsConfigError(f"{ENV_NAME} is set but lists no origin")
    return origins


def cors_allowed_origins(environ: Optional[Mapping[str, str]] = None) -> list[str]:
    """The allowed origins for the current environment."""
    environ = os.environ if environ is None else environ
    return parse_allowed_origins(environ.get(ENV_NAME))
