from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from pytest import MonkeyPatch
from pytest_mock.plugin import MockerFixture

from s2auth.client.dao import Dao
from s2auth.client.pairing import PairingClient, PairingClientHooks, build_pairing_settings, detect_deployment
from s2auth.client.settings import ClientSettings
from s2auth.common.model.s2_connect_common import Deployment, Role


class InMemoryStore:
    def __init__(self) -> None:
        self.data: dict[str, dict[str, Any]] = {}

    def store_connection_details(self, s2_node_id: str, details: dict[str, Any]) -> None:
        self.data[s2_node_id] = details

    def load_connection_details(self, s2_node_id: str) -> dict[str, Any] | None:
        return self.data.get(s2_node_id)

    def remove_connection_details(self, s2_node_id: str) -> bool:
        return self.data.pop(s2_node_id, None) is not None


def _make_settings(**kwargs: Any) -> ClientSettings:
    return cast(ClientSettings, cast(Any, ClientSettings)(_env_file=None, **kwargs))


def test_client_settings_from_env(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setenv("SERVER_URL", "https://env.example.com/v1")
    monkeypatch.setenv("CLIENT_ROLE", "CEM")
    monkeypatch.setenv("CLIENT_DEPLOYMENT", "WAN")
    monkeypatch.setenv("SSL_CERTFILE", "./tests/localhost.local.chain.pem")

    settings = _make_settings()

    assert settings.server_url == "https://env.example.com/v1"
    assert settings.client_role == Role.CEM
    assert settings.client_deployment == Deployment.WAN
    assert settings.ssl_certfile == "./tests/localhost.local.chain.pem"


@pytest.mark.parametrize(
    ("deployment_code", "deployment", "code", "node_id", "token", "expected_domain"),
    [
        ("L", Deployment.LAN, "token123", None, "token123", None),
        ("W", Deployment.WAN, "node1-token123", "node1", "token123", "example.com"),
        (
            "W",
            Deployment.WAN,
            "123e4567-e89b-12d3-a456-426614174000-token123",
            "123e4567-e89b-12d3-a456-426614174000",
            "token123",
            "example.com",
        ),
    ],
)
async def test_pairing_client_from_qr_payload(
    mocker: MockerFixture,
    deployment_code: str,
    deployment: Deployment,
    code: str,
    node_id: str | None,
    token: str,
    expected_domain: str | None,
) -> None:
    settings = _make_settings(
        server_url="https://old.example/v1",
        pairing_token="old-token",
        pairing_s2_node_id="oldnode",
        client_deployment=Deployment.WAN,
        client_s2_node_id="123e4567-e89b-12d3-a456-426614174001",
        verify_tls=False,
    )
    store = InMemoryStore()
    hooks = PairingClientHooks()

    async def perform_pairing(**kwargs: Any) -> bool:
        key = kwargs["pairingS2NodeId"] or str(kwargs["s2_client_description"].id.root)
        store.store_connection_details(key, {"access_token": "stored"})
        return True

    low_level_pair = mocker.patch(
        "s2auth.client.pairing.pairing_core.perform_pairing",
        new=AsyncMock(side_effect=perform_pairing),
    )
    client = PairingClient.from_qr_payload(
        f"S2C:1:{deployment_code}:D:{code}:https://example.com:8443/v1/requestPairing",
        settings,
        storage=store,
        hooks=hooks,
    )
    result = await client.pair()

    assert settings.server_url == "https://old.example/v1"
    assert settings.pairing_s2_node_id == "oldnode"
    assert client.settings.client_deployment == deployment
    assert client.settings.verify_tls is False
    assert client.hooks is hooks
    assert client.storage is store
    assert result.pairing_s2_node_id == (node_id or settings.client_s2_node_id)
    assert result.connection_details == {"access_token": "stored"}
    call = low_level_pair.await_args
    assert call is not None
    assert call.kwargs["pairing_uri"] == "https://example.com:8443/v1"
    assert call.kwargs["pairing_code"] == token
    assert call.kwargs["pairingS2NodeId"] == node_id
    assert call.kwargs["deployment"] == deployment.value
    assert call.kwargs["domain_name"] == expected_domain


async def test_pairing_client_from_qr_payload_preserves_explicit_wan_domain(mocker: MockerFixture) -> None:
    settings = _make_settings(domain_name="actual-domain.example")
    client = PairingClient.from_qr_payload(
        "S2C:1:W:D:token123:https://example.com/v1", settings, storage=InMemoryStore()
    )
    low_level_pair = mocker.patch(
        "s2auth.client.pairing.pairing_core.perform_pairing", new=AsyncMock(return_value=True)
    )
    await client.pair()
    assert client.settings.domain_name == "actual-domain.example"
    call = low_level_pair.await_args
    assert call is not None
    assert call.kwargs["domain_name"] == "actual-domain.example"


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ("S2C:1:W:L:token:123e4567-e89b-12d3-a456-426614174000", "long-polling"),
        ("S2C:2:L:D:token:https://example.com", "version"),
        ("S2C:1:L:D:token:https://example.com?x=1", "query or fragment"),
        ("S2C:1:L:D:token:https://example.com#fragment", "query or fragment"),
        ("S2C:1:L:D:token:https://user:pass@example.com", "user information"),
        ("S2C:1:L:D:token:https://example.com:bad", "invalid port"),
        ("S2C:1:L:D:token:https://example.com/a b", "whitespace"),
        ("S2C:1:L:D:-token:https://example.com", "non-empty node ID"),
        ("S2C:1:L:D:node-:https://example.com", "contain a token"),
        ("S2C:1:L:D:bad.alias-token:https://example.com", "UUID or alphanumeric alias"),
    ],
)
def test_pairing_client_from_qr_payload_rejects_unsupported_inputs(payload: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        PairingClient.from_qr_payload(payload, _make_settings(), storage=InMemoryStore())


def test_pairing_client_from_qr_payload_rejects_blank_wan_domain() -> None:
    with pytest.raises(ValueError, match="non-empty domain_name"):
        PairingClient.from_qr_payload(
            "S2C:1:W:D:token:https://example.com",
            _make_settings(domain_name=" "),
            storage=InMemoryStore(),
        )


async def test_pairing_client_pair_delegates_to_low_level(mocker: MockerFixture) -> None:
    settings = _make_settings(
        server_url="https://s2.example.com/v1",
        pairing_token="pairing-token",
        pairing_s2_node_id="pairingnode",
        client_deployment=Deployment.WAN,
        domain_name="s2.example.com",
        client_role=Role.RM,
    )
    dao = Dao("sqlite://")

    low_level_pair = mocker.patch(
        "s2auth.client.pairing.pairing_core.perform_pairing",
        new=AsyncMock(return_value=True),
    )

    client = PairingClient.from_settings(settings, storage=dao)
    result = await client.pair()

    assert result.success is True
    assert result.pairing_s2_node_id == "pairingnode"
    low_level_pair.assert_awaited_once()
    call = low_level_pair.await_args
    assert call is not None
    assert call.kwargs["storage"] is dao
    assert call.kwargs["deployment"] == "WAN"
    assert call.kwargs["domain_name"] == "s2.example.com"


async def test_pairing_client_connect_uses_default_pairing_id(mocker: MockerFixture) -> None:
    settings = _make_settings(
        server_url="https://s2.example.com/v1",
        pairing_s2_node_id="node-123",
    )
    dao = Dao("sqlite://")

    low_level_connect = mocker.patch(
        "s2auth.client.pairing.pairing_core.connect",
        new=AsyncMock(return_value=True),
    )

    client = PairingClient.from_settings(settings, storage=dao)

    result = await client.connect()
    assert result.success is True
    assert result.pairing_s2_node_id == "node-123"
    low_level_connect.assert_awaited_once_with(storage=dao, pairing_s2_node_id="node-123")


async def test_pairing_client_connect_does_not_require_uuid_client_id(mocker: MockerFixture) -> None:
    settings = _make_settings(
        client_s2_node_id="not-a-uuid",
        pairing_s2_node_id="node-123",
    )
    dao = Dao("sqlite://")

    low_level_connect = mocker.patch(
        "s2auth.client.pairing.pairing_core.connect",
        new=AsyncMock(return_value=True),
    )

    client = PairingClient.from_settings(settings, storage=dao)

    result = await client.connect()
    assert result.success is True
    assert result.pairing_s2_node_id == "node-123"
    low_level_connect.assert_awaited_once_with(storage=dao, pairing_s2_node_id="node-123")


async def test_pairing_client_pair_with_custom_store(mocker: MockerFixture) -> None:
    settings = _make_settings(
        server_url="https://s2.example.com/v1",
        pairing_token="pairing-token",
        pairing_s2_node_id="custom-node",
        client_deployment=Deployment.WAN,
        domain_name="s2.example.com",
        client_role=Role.RM,
    )
    store = InMemoryStore()
    store.store_connection_details("custom-node", {"access_token": "token-123"})

    low_level_pair = mocker.patch(
        "s2auth.client.pairing.pairing_core.perform_pairing",
        new=AsyncMock(return_value=True),
    )

    client = PairingClient.from_settings(settings, storage=store)
    result = await client.pair()

    assert result.success is True
    assert result.pairing_s2_node_id == "custom-node"
    assert result.connection_details == {"access_token": "token-123"}
    low_level_pair.assert_awaited_once()
    call = low_level_pair.await_args
    assert call is not None
    assert call.kwargs["storage"] is store


async def test_pairing_client_connect_with_custom_store(mocker: MockerFixture) -> None:
    settings = _make_settings(
        pairing_s2_node_id="custom-node",
    )
    store = InMemoryStore()

    low_level_connect = mocker.patch(
        "s2auth.client.pairing.pairing_core.connect",
        new=AsyncMock(return_value=True),
    )

    client = PairingClient.from_settings(settings, storage=store)

    result = await client.connect()
    assert result.success is True
    assert result.pairing_s2_node_id == "custom-node"
    low_level_connect.assert_awaited_once_with(storage=store, pairing_s2_node_id="custom-node")


async def test_pairing_client_operation_hooks_are_called(mocker: MockerFixture) -> None:
    settings = _make_settings(
        pairing_s2_node_id="custom-node",
    )
    store = InMemoryStore()
    low_level_connect = mocker.patch(
        "s2auth.client.pairing.pairing_core.connect",
        new=AsyncMock(return_value=True),
    )

    starts: list[tuple[str, str | None]] = []
    successes: list[tuple[str, str]] = []
    errors: list[str] = []
    hooks = PairingClientHooks(
        on_operation_start=lambda operation, pairing_s2_node_id: starts.append((operation, pairing_s2_node_id)),
        on_operation_success=lambda operation, _result: successes.append((operation, "ok")),
        on_operation_error=lambda operation, _error: errors.append(operation),
    )

    client = PairingClient.from_settings(settings, storage=store, hooks=hooks)

    result = await client.connect()

    assert result.success is True
    low_level_connect.assert_awaited_once_with(storage=store, pairing_s2_node_id="custom-node")
    assert starts == [("connect", "custom-node")]
    assert successes == [("connect", "ok")]
    assert errors == []


async def test_pairing_client_http_hooks_override_default_debug_hooks(mocker: MockerFixture) -> None:
    settings = _make_settings(
        pairing_s2_node_id="custom-node",
    )
    store = InMemoryStore()
    low_level_connect = mocker.patch(
        "s2auth.client.pairing.pairing_core.connect",
        new=AsyncMock(return_value=True),
    )

    async def on_request(_request: Any) -> None:
        return None

    async def on_response(_response: Any) -> None:
        return None

    hooks = PairingClientHooks(
        http_request=on_request,
        http_response=on_response,
    )

    client = PairingClient.from_settings(settings, storage=store, hooks=hooks)

    await client.connect()

    call = low_level_connect.await_args
    assert call is not None
    event_hooks = call.kwargs.get("http_event_hooks")
    assert isinstance(event_hooks, dict)
    assert event_hooks["request"] == [on_request]
    assert event_hooks["response"] == [on_response]


def test_detect_deployment_prefers_domain() -> None:
    deployment, reason = detect_deployment(
        pairing_url="https://localhost.local:8000/v1",
        domain_name="s2connect.example.com",
        certificate_file="./tests/localhost.local.chain.pem",
    )

    assert deployment == Deployment.WAN
    assert reason == "domain provided"


def test_build_pairing_settings_auto_detects_wan_domain() -> None:
    settings = _make_settings(
        supported_s2_versions=["v1"],
    )

    runtime_settings, warnings = build_pairing_settings(
        settings,
        server_url="https://example.com/v1",
        pairing_token="token-123",
        pairing_s2_node_id="pair-node",
        client_s2_node_id="550e8400-e29b-41d4-a716-446655440000",
        role="RM",
        deployment=None,
        domain_name=None,
        verify_tls=True,
        ssl_certfile=None,
        supported_s2_message_versions=None,
        communication_protocols=None,
        supported_hmac_hashing_algorithms=None,
        brand="ExampleHeatCo",
        client_device_type="Heatpump",
        client_model_name="SmartHeatPump X200",
    )

    assert runtime_settings.client_deployment == Deployment.WAN
    assert runtime_settings.domain_name == "example.com"
    assert any("Auto-detected deployment=WAN" in warning for warning in warnings)
    assert any("Auto-detected domain='example.com'" in warning for warning in warnings)
