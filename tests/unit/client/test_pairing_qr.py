import pytest

from s2auth.client.pairing_qr import (
    PairingQRData,
    PairingQRMethod,
    encode_pairing_qr_payload,
    parse_pairing_qr_payload,
)
from s2auth.common.model.s2_connect_common import Deployment


@pytest.mark.parametrize(
    ("info", "payload"),
    [
        (
            PairingQRData(1, Deployment.LAN, PairingQRMethod.DIRECT, "abc-123", "https://example.com:8443/pair"),
            "S2C:1:L:D:abc-123:https://example.com:8443/pair",
        ),
        (
            PairingQRData(
                1,
                Deployment.WAN,
                PairingQRMethod.LONG_POLLING,
                "abc123",
                "123e4567-e89b-12d3-a456-426614174000",
            ),
            "S2C:1:W:L:abc123:123e4567-e89b-12d3-a456-426614174000",
        ),
    ],
)
def test_encode_pairing_qr_payload_round_trip(info: PairingQRData, payload: str) -> None:
    assert encode_pairing_qr_payload(info) == payload
    assert parse_pairing_qr_payload(payload) == info


@pytest.mark.parametrize(
    "info",
    [
        PairingQRData(1, Deployment.LAN, PairingQRMethod.DIRECT, "", "https://example.com"),
        PairingQRData(1, Deployment.LAN, PairingQRMethod.DIRECT, "abc:def", "https://example.com"),
        PairingQRData(1, Deployment.WAN, PairingQRMethod.LONG_POLLING, "abc123", "not-a-uuid"),
    ],
)
def test_encode_pairing_qr_payload_rejects_invalid_data(info: PairingQRData) -> None:
    with pytest.raises(ValueError):
        encode_pairing_qr_payload(info)


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ("S2C:1:L:D:code", "six colon-separated fields"),
        ("OTHER:1:L:D:code:https://example.com", "identifier"),
        ("S2C:2:L:D:code:https://example.com", "version"),
        ("S2C:1:X:D:code:https://example.com", "deployment"),
        ("S2C:1:L:X:code:https://example.com", "method"),
        ("S2C:1:L:D::https://example.com", "pairing code"),
        ("S2C:1:L:D:code:", "target"),
        ("S2C:1:L:D:code:http://example.com", "colons"),
        ("S2C:1:L:D:code:not-a-url", "absolute HTTPS URL"),
        ("S2C:1:L:D:code:https://[invalid", "absolute HTTPS URL"),
        ("S2C:1:W:L:code:not-a-node-id", "node ID"),
        ("S2C:1:W:L:code:123e4567:e89b", "must not contain colons"),
    ],
)
def test_parse_pairing_qr_payload_rejects_invalid_payloads(payload: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_pairing_qr_payload(payload)


def test_parse_pairing_qr_payload_preserves_url_components() -> None:
    target = "https://[::1]:8443/pair?callback=https://example.com"
    info = parse_pairing_qr_payload(f"S2C:1:W:D:code:{target}")

    assert info.target == target
    assert info.deployment == Deployment.WAN
    assert info.method == PairingQRMethod.DIRECT
