"""Turn ``{{secret:name}}`` and ``{{totp:name}}`` into real values only on allowed origins."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from jiaoduan.core.errors import SECRET_REFUSED, LayerError
from jiaoduan.secrets.mask import Masker
from jiaoduan.secrets.store import TOTP, Secret, SecretStore
from jiaoduan.secrets.totp import totp

PLACEHOLDER = re.compile(r"\{\{(secret|totp):([A-Za-z0-9][A-Za-z0-9_.-]{0,63})\}\}")
_DEFAULT_PORTS = {"http": 80, "https": 443}


def origin_of(url: str) -> str:
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if not scheme or not host:
        return ""
    try:
        port = parts.port
    except ValueError:
        port = None
    if port in (None, _DEFAULT_PORTS.get(scheme)):
        return f"{scheme}://{host}"
    return f"{scheme}://{host}:{port}"


def has_placeholder(text: str) -> bool:
    return PLACEHOLDER.search(text) is not None


class Resolver:
    def __init__(self, store: SecretStore, masker: Masker) -> None:
        self._store = store
        self._masker = masker

    def _lookup(self, kind: str, name: str, page_url: str) -> Secret:
        secret = self._store.get(name)
        if secret is None:
            raise LayerError(
                SECRET_REFUSED,
                f"there is no secret named {name!r}",
                hint="a person adds one with: jiaoduan secret add NAME --origin ORIGIN",
            )
        origin = origin_of(page_url)
        allowed = {origin_of(o) or o.rstrip("/") for o in secret.origins}
        if not origin or origin not in allowed:
            raise LayerError(
                SECRET_REFUSED,
                f"secret {name!r} is not bound to {origin or page_url}",
                hint="it may only be typed into: " + ", ".join(secret.origins),
            )
        if (kind == "totp") != (secret.kind == TOTP):
            wanted = "{{totp:%s}}" if secret.kind == TOTP else "{{secret:%s}}"
            raise LayerError(
                SECRET_REFUSED,
                f"{name!r} is a {secret.kind} secret",
                hint="use " + wanted % name,
            )
        return secret

    def check(self, text: str, page_url: str) -> None:
        for kind, name in PLACEHOLDER.findall(text):
            self._lookup(kind, name, page_url)

    def resolve(self, text: str, page_url: str) -> str:
        def replace(match: re.Match[str]) -> str:
            kind, name = match.group(1), match.group(2)
            secret = self._lookup(kind, name, page_url)
            value = totp(secret.value) if kind == "totp" else secret.value
            self._masker.add(value, match.group(0))
            return value

        return PLACEHOLDER.sub(replace, text)
