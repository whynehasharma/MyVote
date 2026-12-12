"""Backend authentication, PBKDF2 password verification, and RBAC dependencies."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from typing import Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import Settings, get_settings

PBKDF2_ITERATIONS = 100_000
PBKDF2_HASH = "sha256"
PBKDF2_KEY_LEN = 32  # 256 bits (matches Web Crypto src/utils/crypto.js)

_bearer_scheme = HTTPBearer(auto_error=False)
_revoked_jtis: set[str] = set()


@dataclass(frozen=True)
class AuthenticatedUser:
    id: str
    email: str
    name: str
    role: str
    status: str
    jti: str


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def hash_password_pbkdf2(password: str, salt_hex: Optional[str] = None) -> str:
    """Hash a password using PBKDF2-HMAC-SHA256 matching frontend crypto.js."""
    if not password or not isinstance(password, str):
        raise ValueError("Valid password string required for hashing.")

    if salt_hex:
        salt_bytes = bytes.fromhex(salt_hex)
    else:
        salt_bytes = secrets.token_bytes(16)

    derived = hashlib.pbkdf2_hmac(
        PBKDF2_HASH,
        password.encode("utf-8"),
        salt_bytes,
        PBKDF2_ITERATIONS,
        dklen=PBKDF2_KEY_LEN,
    )
    return f"pbkdf2${PBKDF2_ITERATIONS}${salt_bytes.hex()}${derived.hex()}"


def verify_password_pbkdf2(input_password: str, stored_password: str) -> tuple[bool, bool]:
    """Verify input password against PBKDF2 or legacy plaintext representation."""
    if not input_password or not stored_password:
        return False, False

    if stored_password.startswith("pbkdf2$"):
        parts = stored_password.split("$")
        if len(parts) != 4:
            return False, False
        try:
            iterations = int(parts[1])
            salt_bytes = bytes.fromhex(parts[2])
            target_hash_hex = parts[3]
            derived = hashlib.pbkdf2_hmac(
                PBKDF2_HASH,
                input_password.encode("utf-8"),
                salt_bytes,
                iterations,
                dklen=len(bytes.fromhex(target_hash_hex)),
            )
            valid = hmac.compare_digest(derived.hex(), target_hash_hex)
            return valid, False
        except (ValueError, TypeError):
            return False, False

    is_match = hmac.compare_digest(input_password, stored_password)
    return is_match, is_match


def create_session_token(
    user_id: str,
    email: str,
    role: str,
    settings: Optional[Settings] = None,
) -> str:
    """Mint an HMAC-SHA256 signed session token containing non-secret identity claims."""
    cfg = settings or get_settings()
    now = int(time.time())
    exp = now + max(1, cfg.session_ttl_minutes) * 60
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": user_id,
        "email": email,
        "role": role,
        "iat": now,
        "exp": exp,
        "jti": secrets.token_hex(16),
    }

    header_b64 = _b64url_encode(
        json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    payload_b64 = _b64url_encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    signature = hmac.new(
        cfg.effective_session_secret.encode("utf-8"),
        signing_input,
        hashlib.sha256,
    ).digest()
    return f"{header_b64}.{payload_b64}.{_b64url_encode(signature)}"


def decode_and_verify_token(
    token: str, settings: Optional[Settings] = None
) -> dict:
    """Validate HMAC signature, expiration, and revocation status."""
    cfg = settings or get_settings()
    if not token or token.count(".") != 2:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid session token format.",
        )

    header_b64, payload_b64, sig_b64 = token.split(".")
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected_sig = hmac.new(
        cfg.effective_session_secret.encode("utf-8"),
        signing_input,
        hashlib.sha256,
    ).digest()

    try:
        actual_sig = _b64url_decode(sig_b64)
        if not hmac.compare_digest(actual_sig, expected_sig):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Session token signature is invalid.",
            )
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not decode session token.",
        ) from exc

    now = int(time.time())
    if int(payload.get("exp", 0)) < now:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired. Please sign in again.",
        )

    jti = str(payload.get("jti", ""))
    if not jti or jti in _revoked_jtis:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session has been revoked. Please sign in again.",
        )

    return payload


def revoke_token_jti(jti: str) -> None:
    if jti:
        _revoked_jtis.add(jti)


def reset_revoked_tokens() -> None:
    _revoked_jtis.clear()


def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer_scheme),
) -> AuthenticatedUser:
    """Resolve authenticated user strictly from verified backend token and server store."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Missing Bearer session token.",
        )

    payload = decode_and_verify_token(credentials.credentials)
    user_id = str(payload.get("sub", ""))
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid session subject.",
        )

    from app.services.state_store import state_store

    user_record = state_store.get_user_by_id(user_id)
    if user_record is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authenticated user no longer exists in the system.",
        )

    if user_record.get("status", "active") != "active":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is inactive.",
        )

    # Authoritative role comes from backend user record, never from request body.
    return AuthenticatedUser(
        id=user_record["id"],
        email=user_record["email"],
        name=user_record["name"],
        role=user_record["role"],
        status=user_record.get("status", "active"),
        jti=str(payload["jti"]),
    )


def require_admin(
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> AuthenticatedUser:
    """Enforce administrator role on backend endpoints."""
    if current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: Administrator privileges are required.",
        )
    return current_user
