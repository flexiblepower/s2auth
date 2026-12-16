"""Client-side helpers for pairing QR payloads."""

from dataclasses import dataclass
from enum import Enum
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from s2auth.common.model.s2_connect_common import Deployment

_DEPLOYMENTS = {"L": Deployment.LAN, "W": Deployment.WAN}
_DEPLOYMENT_CODES = {deployment: code for code, deployment in _DEPLOYMENTS.items()}


class PairingQRMethod(str, Enum):
    DIRECT = "D"
    LONG_POLLING = "L"


@dataclass(frozen=True)
class PairingQRData:
    """Pairing details represented by a QR payload."""

    version: Literal[1]
    deployment: Deployment
    method: PairingQRMethod
    pairing_code: str
    target: str


def parse_pairing_qr_payload(payload: str) -> PairingQRData:
    """Parse and validate text obtained from scanning a pairing QR code."""
    parts = payload.split(":", maxsplit=5)
    if len(parts) != 6:
        raise ValueError("Pairing QR payload must have six colon-separated fields.")

    identifier, version, deployment_code, method_code, pairing_code, target = parts
    if identifier != "S2C":
        raise ValueError(f"Unsupported pairing QR identifier: {identifier!r}")
    if version != "1":
        raise ValueError(f"Unsupported pairing QR version: {version!r}")
    if not pairing_code:
        raise ValueError("Pairing QR payload must include a pairing code.")
    if not target:
        raise ValueError("Pairing QR payload must include a target.")
    if not target.startswith("https://") and target.count(":") > 0:
        raise ValueError("Pairing QR target Node ID must not contain colons.")

    try:
        deployment = _DEPLOYMENTS[deployment_code]
    except KeyError as exc:
        raise ValueError(f"Unsupported pairing QR deployment: {deployment_code!r}") from exc

    try:
        method = PairingQRMethod(method_code)
    except ValueError as exc:
        raise ValueError(f"Unsupported pairing QR method: {method_code!r}") from exc

    if method is PairingQRMethod.DIRECT:
        try:
            target_url = urlsplit(target)
            valid_url = target_url.scheme == "https" and target_url.hostname is not None
        except ValueError:
            valid_url = False
        if not valid_url:
            raise ValueError("Direct pairing target must be an absolute HTTPS URL.")
    else:
        try:
            UUID(target)
        except ValueError as exc:
            raise ValueError("Long-polling target must be a valid S2 node ID (UUID).") from exc

    return PairingQRData(
        version=1,
        deployment=deployment,
        method=method,
        pairing_code=pairing_code,
        target=target,
    )


def encode_pairing_qr_payload(pairing_info: PairingQRData) -> str:
    """Serialize pairing details into a validated QR code payload."""
    try:
        deployment_code = _DEPLOYMENT_CODES[pairing_info.deployment]
    except KeyError as exc:
        raise ValueError(f"Unsupported pairing QR deployment: {pairing_info.deployment!r}") from exc

    payload = (
        f"S2C:{pairing_info.version}:{deployment_code}:{pairing_info.method.value}:"
        f"{pairing_info.pairing_code}:{pairing_info.target}"
    )
    if parse_pairing_qr_payload(payload) != pairing_info:
        raise ValueError("Pairing details cannot be represented in a QR payload.")
    return payload
