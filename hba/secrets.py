"""Secret providers.

The design rule: the model never sees a secret. It asks for a secret to be typed
into a field by name, and only a redacted acknowledgement comes back.
"""

from __future__ import annotations

import json
import os
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from hba.errors import HBAError
from hba.logging_setup import system_logger


class SecretError(HBAError):
    """A secret could not be retrieved."""


class SecretProvider(Protocol):
    def get(self, name: str) -> str | None: ...


class EnvSecrets:
    """Read from the process environment, optionally with a prefix."""

    def __init__(self, prefix: str = "") -> None:
        self.prefix = prefix

    def get(self, name: str) -> str | None:
        return os.getenv(name) or (os.getenv(f"{self.prefix}{name}") if self.prefix else None)


class FileSecrets:
    """A JSON file of {"name": "value"}. Should be chmod 600."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        if not self.path.exists():
            raise SecretError(f"Secrets file not found: {self.path}")
        mode = self.path.stat().st_mode & 0o777
        if mode & 0o077:
            system_logger.warning("Secrets file %s is readable by group/others (mode %o)", self.path, mode)

    def get(self, name: str) -> str | None:
        data = json.loads(self.path.read_text(encoding="utf-8"))
        return data.get(name)


class OnePasswordSecrets:
    """`op read op://vault/item/field` via the 1Password CLI."""

    def __init__(self, vault: str | None = None) -> None:
        self.vault = vault

    def get(self, name: str) -> str | None:
        ref = name if name.startswith("op://") else (
            f"op://{self.vault}/{name}/password" if self.vault else f"op://{name}"
        )
        try:
            result = subprocess.run(["op", "read", ref], capture_output=True, text=True, timeout=30, check=False)
        except FileNotFoundError as exc:
            raise SecretError("1Password CLI (op) is not installed") from exc
        if result.returncode != 0:
            raise SecretError(f"op read failed for {name}: {result.stderr.strip()[:200]}")
        return result.stdout.strip()


class VaultSecrets:
    """HashiCorp Vault KV v2."""

    def __init__(self, addr: str, token: str, mount: str = "secret") -> None:
        self.addr = addr.rstrip("/")
        self.token = token
        self.mount = mount

    def get(self, name: str) -> str | None:
        url = f"{self.addr}/v1/{self.mount}/data/{name}"
        request = urllib.request.Request(url, headers={"X-Vault-Token": self.token})
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                payload = json.loads(response.read())
        except (urllib.error.URLError, json.JSONDecodeError) as exc:
            raise SecretError(f"Vault read failed for {name}: {exc}") from exc
        data = payload.get("data", {}).get("data", {})
        return data.get("value") or data.get("password")


class AwsSecrets:
    """AWS Secrets Manager (requires the boto3 extra)."""

    def __init__(self, region: str | None = None) -> None:
        try:
            import boto3  # type: ignore
        except ImportError as exc:
            raise SecretError("boto3 is required for the aws provider (pip install boto3)") from exc
        self.client = boto3.client("secretsmanager", region_name=region)

    def get(self, name: str) -> str | None:
        try:
            return self.client.get_secret_value(SecretId=name)["SecretString"]
        except Exception as exc:  # noqa: BLE001 - boto3 raises many types
            raise SecretError(f"AWS Secrets Manager read failed for {name}: {exc}") from exc


@dataclass
class SecretStore:
    """Caches lookups for the lifetime of one run."""

    provider: SecretProvider
    _cache: dict[str, str] | None = None

    def __post_init__(self) -> None:
        self._cache = {}

    def get(self, name: str) -> str:
        if self._cache is None:
            self._cache = {}
        if name in self._cache:
            return self._cache[name]
        value = self.provider.get(name)
        if value is None:
            raise SecretError(f"Secret {name!r} not found in the configured provider")
        self._cache[name] = value
        return value

    def has(self, name: str) -> bool:
        try:
            self.get(name)
            return True
        except SecretError:
            return False


def build_store(provider: str = "env", **kwargs) -> SecretStore:
    """Instantiate a provider by name: env, file, 1password, vault, aws."""
    provider = (provider or "env").lower()
    if provider == "env":
        return SecretStore(EnvSecrets(prefix=kwargs.get("prefix", "")))
    if provider == "file":
        path = kwargs.get("file")
        if not path:
            raise SecretError("file provider requires a path")
        return SecretStore(FileSecrets(path))
    if provider in {"1password", "onepassword", "op"}:
        return SecretStore(OnePasswordSecrets(kwargs.get("vault")))
    if provider == "vault":
        addr, token = kwargs.get("addr"), kwargs.get("token")
        if not addr or not token:
            raise SecretError("vault provider requires addr and token")
        return SecretStore(VaultSecrets(addr, token, kwargs.get("mount", "secret")))
    if provider == "aws":
        return SecretStore(AwsSecrets(kwargs.get("region")))
    raise SecretError(f"Unknown secret provider {provider!r}")
