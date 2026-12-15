"""Where secret values live: macOS Keychain, or a 0600 file store on Linux/tests."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from jiaoduan.core.errors import BACKEND_UNAVAILABLE, INVALID_ARGS, LayerError
from jiaoduan.core.paths import secrets_file_path, secrets_index_path

SERVICE = "jiaoduan"
TEXT = "text"
TOTP = "totp"
MAX_VALUE_BYTES = 1024
MIN_VALUE_CHARS = 4
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_NOT_FOUND = 44


@dataclass(frozen=True)
class Secret:
    name: str
    value: str
    origins: tuple[str, ...]
    kind: str = TEXT


def atomic_write(path: Path, content: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    tmp_path = Path(tmp_name)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        tmp_path.replace(path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def validate(secret: Secret) -> None:
    if not _NAME.match(secret.name):
        raise LayerError(
            INVALID_ARGS, "a secret name is letters, digits, dot, dash or underscore"
        )
    if secret.kind not in (TEXT, TOTP):
        raise LayerError(INVALID_ARGS, f"unknown secret kind {secret.kind!r}")
    if len(secret.value) < MIN_VALUE_CHARS:
        raise LayerError(
            INVALID_ARGS,
            f"a secret needs at least {MIN_VALUE_CHARS} characters",
            hint="shorter values cannot be masked without mangling ordinary output",
        )
    if len(secret.value.encode("utf-8")) > MAX_VALUE_BYTES:
        raise LayerError(INVALID_ARGS, f"a secret is at most {MAX_VALUE_BYTES} bytes")
    if not secret.origins:
        raise LayerError(
            INVALID_ARGS,
            "a secret must be bound to at least one origin",
            hint="for example --origin https://example.com",
        )


class SecretStore(Protocol):
    def get(self, name: str) -> Secret | None: ...
    def put(self, secret: Secret) -> None: ...
    def delete(self, name: str) -> bool: ...
    def listing(self) -> list[tuple[str, str, tuple[str, ...]]]: ...


def encode(secret: Secret) -> str:
    payload = {"v": 1, "value": secret.value, "origins": list(secret.origins), "kind": secret.kind}
    return json.dumps(payload, ensure_ascii=False).encode("utf-8").hex()


def decode(name: str, armoured: str) -> Secret:
    try:
        payload = json.loads(bytes.fromhex(armoured.strip()).decode("utf-8"))
        return Secret(
            name,
            str(payload["value"]),
            tuple(str(origin) for origin in payload["origins"]),
            str(payload.get("kind", TEXT)),
        )
    except (ValueError, KeyError, TypeError) as exc:
        raise LayerError(
            BACKEND_UNAVAILABLE, f"the Keychain item for {name!r} is not in jiaoduan's format"
        ) from exc


class MemorySecretStore:
    def __init__(self) -> None:
        self._items: dict[str, Secret] = {}

    def get(self, name: str) -> Secret | None:
        return self._items.get(name)

    def put(self, secret: Secret) -> None:
        validate(secret)
        self._items[secret.name] = secret

    def delete(self, name: str) -> bool:
        return self._items.pop(name, None) is not None

    def listing(self) -> list[tuple[str, str, tuple[str, ...]]]:
        return [
            (s.name, s.kind, s.origins)
            for s in sorted(self._items.values(), key=lambda i: i.name)
        ]


class FileSecretStore:
    """Fallback 0600 file-backed store for platforms without macOS Keychain."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def _read(self) -> dict[str, str]:
        if not self._path.exists():
            return {}
        try:
            loaded = json.loads(self._path.read_text("utf-8"))
        except json.JSONDecodeError as exc:
            raise LayerError(BACKEND_UNAVAILABLE, f"{self._path} is damaged: {exc}") from exc
        return {str(k): str(v) for k, v in loaded.items()} if isinstance(loaded, dict) else {}

    def get(self, name: str) -> Secret | None:
        if not _NAME.match(name):
            return None
        armoured = self._read().get(name)
        return decode(name, armoured) if armoured is not None else None

    def put(self, secret: Secret) -> None:
        validate(secret)
        data = self._read()
        data[secret.name] = encode(secret)
        atomic_write(self._path, json.dumps(data, indent=1, sort_keys=True) + "\n")

    def delete(self, name: str) -> bool:
        if not _NAME.match(name):
            return False
        data = self._read()
        if data.pop(name, None) is None:
            return False
        atomic_write(self._path, json.dumps(data, indent=1, sort_keys=True) + "\n")
        return True

    def listing(self) -> list[tuple[str, str, tuple[str, ...]]]:
        rows: list[tuple[str, str, tuple[str, ...]]] = []
        for name, armoured in sorted(self._read().items()):
            secret = decode(name, armoured)
            rows.append((secret.name, secret.kind, secret.origins))
        return rows


class KeychainStore:
    """Items in the login Keychain under one service name."""

    def __init__(self, index: Path, service: str = SERVICE) -> None:
        self._index = index
        self._service = service

    def _run(self, *arguments: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                ["/usr/bin/security", *arguments],
                input=stdin, capture_output=True, text=True, timeout=30, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise LayerError(BACKEND_UNAVAILABLE, f"the Keychain did not answer: {exc}") from exc

    def get(self, name: str) -> Secret | None:
        if not _NAME.match(name):
            return None
        result = self._run("find-generic-password", "-a", name, "-s", self._service, "-w")
        if result.returncode == _NOT_FOUND:
            return None
        if result.returncode != 0:
            err = result.stderr.strip()
            raise LayerError(
                BACKEND_UNAVAILABLE, f"the Keychain refused to give {name!r}: {err}"
            )
        return decode(name, result.stdout)

    def put(self, secret: Secret) -> None:
        validate(secret)
        command = (
            f"add-generic-password -U -a {secret.name} -s {self._service} "
            f"-l jiaoduan-{secret.name} -w {encode(secret)}\n"
        )
        result = self._run("-i", stdin=command)
        if result.returncode != 0 or result.stderr.strip():
            raise LayerError(BACKEND_UNAVAILABLE, "the Keychain did not accept the secret")
        entries = self._read_index()
        entries[secret.name] = {"kind": secret.kind, "origins": list(secret.origins)}
        self._write_index(entries)

    def delete(self, name: str) -> bool:
        if not _NAME.match(name):
            return False
        result = self._run("delete-generic-password", "-a", name, "-s", self._service)
        entries = self._read_index()
        if entries.pop(name, None) is not None:
            self._write_index(entries)
        return result.returncode == 0

    def listing(self) -> list[tuple[str, str, tuple[str, ...]]]:
        rows: list[tuple[str, str, tuple[str, ...]]] = []
        for name, entry in sorted(self._read_index().items()):
            origins = entry.get("origins", ())
            shown = tuple(str(origin) for origin in origins) if isinstance(origins, list) else ()
            rows.append((name, str(entry.get("kind", TEXT)), shown))
        return rows

    def _read_index(self) -> dict[str, dict[str, object]]:
        if not self._index.exists():
            return {}
        try:
            loaded = json.loads(self._index.read_text("utf-8"))
        except json.JSONDecodeError as exc:
            raise LayerError(BACKEND_UNAVAILABLE, f"{self._index} is damaged: {exc}") from exc
        return loaded if isinstance(loaded, dict) else {}

    def _write_index(self, entries: dict[str, dict[str, object]]) -> None:
        atomic_write(self._index, json.dumps(entries, indent=1, sort_keys=True) + "\n")


def default_store() -> SecretStore:
    if sys.platform == "darwin" and Path("/usr/bin/security").exists():
        return KeychainStore(secrets_index_path())
    return FileSecretStore(secrets_file_path())
