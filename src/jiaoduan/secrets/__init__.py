"""Origin-bound secrets, TOTP generation, and output masking."""

from jiaoduan.secrets.mask import Masker
from jiaoduan.secrets.resolve import PLACEHOLDER, Resolver, has_placeholder, origin_of
from jiaoduan.secrets.store import (
    TEXT,
    TOTP,
    FileSecretStore,
    KeychainStore,
    MemorySecretStore,
    Secret,
    SecretStore,
    default_store,
)

__all__ = [
    "FileSecretStore",
    "KeychainStore",
    "Masker",
    "MemorySecretStore",
    "PLACEHOLDER",
    "Resolver",
    "Secret",
    "SecretStore",
    "TEXT",
    "TOTP",
    "default_store",
    "has_placeholder",
    "origin_of",
]
