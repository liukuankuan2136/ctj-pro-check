"""Independent EVCSP external-API request signing and transport helpers.

Protocol mirrors the product's WebFilter/ExternalAuthService without importing
product classes: body map + appId/usicCode/random/timestamp are canonically
serialized, SM3 digest is hex-encoded and Base64 wrapped, then signed (SM2 in
production). The cryptographic signer is injected so private keys never live in
the repository; a real signer implementation is pending an approved test key.
"""
from __future__ import annotations

import base64
import hashlib
import http.client
import json
import secrets
import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping
from urllib.parse import urlsplit


class SigningError(ValueError):
    pass


def _java_string(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float, str)):
        return str(value)
    if isinstance(value, Mapping):
        return "{" + ", ".join(f"{key}={_java_value(child)}" for key, child in sorted(value.items(), key=lambda kv: str(kv[0]))) + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_java_value(item) for item in value) + "]"
    return str(value)


def _java_value(value: Any) -> str:
    """Value rendering used by TreeMap.toString after sortAndSerializeMap."""
    if isinstance(value, Mapping):
        return "{" + ", ".join(f"{key}={_java_value(child)}" for key, child in sorted(value.items(), key=lambda kv: str(kv[0]))) + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_java_value(item) for item in value) + "]"
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def canonical_string(params: Mapping[str, Any]) -> str:
    """Build the exact string hashed before SM2 signing.

    Mirrors VerifyRequest.computeMapDigest: keys sorted at every level; leaf
    values rendered like Java toString; top-level joined with '=' and '&'.
    """
    if not isinstance(params, Mapping):
        raise SigningError("INVALID_SIGNATURE_PARAMS")
    parts = []
    for key in sorted(params.keys(), key=str):
        value = params[key]
        if isinstance(value, Mapping):
            rendered = _java_value(value)
        elif isinstance(value, (list, tuple)):
            rendered = _java_value(value)
        else:
            rendered = _java_value(value)
        parts.append(f"{key}={rendered}")
    return "&".join(parts)


def sm3_hex(data: bytes) -> str:
    try:
        return hashlib.new("sm3", data).hexdigest()
    except (ValueError, TypeError) as exc:
        raise SigningError("SM3_UNAVAILABLE") from exc


def authorization_digest(params: Mapping[str, Any]) -> str:
    """Base64( lowercase hex of SM3(canonical string) ), matching buildAuthorizationSignatureStr."""
    digest_hex = sm3_hex(canonical_string(params).encode("utf-8"))
    return base64.b64encode(digest_hex.encode("ascii")).decode("ascii")


@dataclass(frozen=True)
class SignedRequest:
    headers: dict[str, str]
    payload: bytes


class CallableSigner:
    """Wrap a callable(data:str)->base64_signature for tests or external adapters."""

    def __init__(self, function: Callable[[str], str]):
        self._function = function

    def sign(self, data: str) -> str:
        signature = self._function(data)
        if not isinstance(signature, str) or not signature:
            raise SigningError("EMPTY_SIGNATURE")
        return signature


def sign_data(signer: Any, data: str) -> str:
    method = getattr(signer, "sign", None)
    if not callable(method):
        raise SigningError("MISSING_SIGNER")
    signature = method(data)
    if not isinstance(signature, str) or not signature:
        raise SigningError("EMPTY_SIGNATURE")
    return signature


def build_signed_request(body: Mapping[str, Any] | None, app_id: str, usic_code: str,
                         signer: Any, *, now_ms: int | None = None, nonce: str | None = None,
                         extra_headers: Mapping[str, str] | None = None) -> SignedRequest:
    if not isinstance(body, Mapping):
        raise SigningError("BODY_MUST_BE_OBJECT")
    if not app_id or not usic_code:
        raise SigningError("MISSING_APP_OR_USIC_CODE")
    timestamp = str(int(time.time() * 1000) if now_ms is None else int(now_ms))
    random_value = str(nonce if nonce is not None else secrets.token_hex(16))
    params = dict(body)
    params.update({"appId": app_id, "usicCode": usic_code, "random": random_value, "timestamp": timestamp})
    signature = sign_data(signer, authorization_digest(params))
    headers = {
        "Content-Type": "application/json; charset=UTF-8",
        "appId": app_id,
        "usicCode": usic_code,
        "random": random_value,
        "timestamp": timestamp,
        "signature": signature,
    }
    if extra_headers:
        headers.update({str(k): str(v) for k, v in extra_headers.items()})
    payload = json.dumps(dict(body), ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return SignedRequest(headers=headers, payload=payload)


def send_json(origin: str, path: str, method: str = "POST", body: bytes | None = None,
              headers: Mapping[str, str] | None = None, timeout: float = 30.0) -> tuple[int, bytes]:
    parsed = urlsplit(origin)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise SigningError("INVALID_ORIGIN")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    connection_cls = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    connection = connection_cls(parsed.hostname, port, timeout=timeout)
    base_path = parsed.path.rstrip("/")
    target = (base_path + path) if path.startswith("/") else (base_path + "/" + path)
    try:
        connection.request(method, target, body=body, headers=dict(headers or {}))
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()
