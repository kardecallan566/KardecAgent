import pytest

from kardecagent.tools.connector_authorization import (
    ConnectorAuthorizationError,
    ConnectorAuthorizationManager,
)


def test_connector_capability_requires_explicit_grant():
    manager = ConnectorAuthorizationManager()
    with pytest.raises(ConnectorAuthorizationError):
        manager.require("web", "search")

    manager.grant("web", "search")
    manager.require("web", "search")


def test_connector_permissions_are_independent_and_revocable():
    manager = ConnectorAuthorizationManager()
    manager.grant("github", "search")
    manager.grant("obscura", "read_page")

    manager.require("github", "search")
    manager.require("obscura", "read_page")
    with pytest.raises(ConnectorAuthorizationError):
        manager.require("web", "search")

    manager.revoke("github", "search")
    with pytest.raises(ConnectorAuthorizationError):
        manager.require("github", "search")
    manager.require("obscura", "read_page")


@pytest.mark.parametrize("provider,capability", [
    ("github", "write"), ("web", "read_page"), ("unknown", "search"),
    (None, "search"), ("web", None),
])
def test_connector_authorization_rejects_unknown_scopes(provider, capability):
    manager = ConnectorAuthorizationManager()
    with pytest.raises(ValueError):
        manager.grant(provider, capability)
