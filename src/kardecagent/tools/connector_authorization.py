from __future__ import annotations

from threading import RLock


class ConnectorAuthorizationError(PermissionError):
    """Raised when a connector operation has no explicit runtime grant."""


class ConnectorAuthorizationManager:
    """Least-privilege grants held only for the current Core runtime session."""

    _CAPABILITIES = {
        "web": frozenset({"search"}),
        "github": frozenset({"search"}),
        "obscura": frozenset({"read_page"}),
    }

    def __init__(self) -> None:
        self._grants: set[tuple[str, str]] = set()
        self._lock = RLock()

    @classmethod
    def _validate(cls, provider: object, capability: object) -> tuple[str, str]:
        if not isinstance(provider, str) or not isinstance(capability, str):
            raise ValueError("provider e capability devem ser textos.")
        if capability not in cls._CAPABILITIES.get(provider, frozenset()):
            raise ValueError("Aplicativo ou capacidade não reconhecida.")
        return provider, capability

    def grant(self, provider: object, capability: object) -> None:
        key = self._validate(provider, capability)
        with self._lock:
            self._grants.add(key)

    def revoke(self, provider: object, capability: object) -> None:
        key = self._validate(provider, capability)
        with self._lock:
            self._grants.discard(key)

    def is_granted(self, provider: object, capability: object) -> bool:
        key = self._validate(provider, capability)
        with self._lock:
            return key in self._grants

    def require(self, provider: object, capability: object) -> None:
        if not self.is_granted(provider, capability):
            raise ConnectorAuthorizationError(
                f"Permissão não concedida para {provider}:{capability}. "
                "Ative explicitamente esta capacidade na central de Aplicativos."
            )
