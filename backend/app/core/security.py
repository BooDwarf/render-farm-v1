import hashlib
import hmac
import ipaddress
import secrets
import time
from uuid import UUID


def generate_access_token() -> str:
    """Generate a high-entropy secret access token for a job."""
    return secrets.token_urlsafe(32)


def hash_token(raw_token: str) -> str:
    """Hash a secret token with SHA-256 before storing in the database."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def verify_token_hash(raw_token: str, expected_hash: str) -> bool:
    """Constant-time verification of a raw token against its stored SHA-256 hash."""
    computed = hash_token(raw_token)
    return hmac.compare_digest(computed, expected_hash)


def hash_client_ip(ip_address: str, secret_key: str) -> str:
    """Privacy-preserving HMAC-SHA256 hash of a client IP for PostgreSQL rate limiting."""
    return hmac.new(
        secret_key.encode("utf-8"),
        ip_address.strip().encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def generate_otp_code() -> str:
    """Generate a CSPRNG 6-digit numeric OTP code (000000-999999)."""
    return f"{secrets.randbelow(1_000_000):06d}"


def hash_otp_code(email: str, code: str, secret_key: str) -> str:
    """Compute HMAC-SHA256 of normalized `email:code` keyed by SECRET_KEY."""
    payload = f"{email.strip().lower()}:{code.strip()}"
    return hmac.new(
        secret_key.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def verify_otp_hash(email: str, code: str, expected_hash: str, secret_key: str) -> bool:
    """Constant-time verification of a 6-digit OTP code against its HMAC-SHA256 hash."""
    computed = hash_otp_code(email, code, secret_key)
    return hmac.compare_digest(computed, expected_hash)


def extract_ip_prefix(ip_address: str | None) -> str | None:
    """Truncate an IP to a privacy-preserving network prefix (/24 IPv4, /48 IPv6)."""
    if not ip_address or not ip_address.strip():
        return None
    try:
        addr = ipaddress.ip_address(ip_address.strip())
    except ValueError:
        return None
    if isinstance(addr, ipaddress.IPv4Address):
        return str(ipaddress.ip_network(f"{addr}/24", strict=False))
    return str(ipaddress.ip_network(f"{addr}/48", strict=False))


def create_worker_callback_token(
    job_id: UUID | str,
    secret_key: str,
    ttl_seconds: int = 7200,
) -> str:
    """Create a short-lived HMAC-signed callback token scoped to a single job."""
    job_str = str(job_id)
    expires_at = int(time.time()) + ttl_seconds
    payload = f"{job_str}.{expires_at}"
    signature = hmac.new(
        secret_key.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{payload}.{signature}"


def verify_worker_callback_token(
    token: str,
    expected_job_id: UUID | str,
    secret_key: str,
    now_ts: int | None = None,
) -> bool:
    """Verify an ephemeral worker callback token's signature, scope, and expiration."""
    parts = token.split(".")
    if len(parts) != 3:
        return False
    job_str, exp_str, signature = parts
    if job_str != str(expected_job_id):
        return False
    try:
        expires_at = int(exp_str)
    except ValueError:
        return False
    current_ts = int(time.time()) if now_ts is None else now_ts
    if current_ts > expires_at:
        return False

    payload = f"{job_str}.{exp_str}"
    expected_sig = hmac.new(
        secret_key.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(signature, expected_sig)


def sign_local_storage_request(
    method: str,
    object_key: str,
    expires_at: int,
    secret_key: str,
    *,
    content_length: int | None = None,
) -> str:
    """Create an HMAC-SHA256 signature for local dev presigned URLs."""
    canonical = f"{method.upper()}:{object_key}:{expires_at}"
    if content_length is not None:
        canonical = f"{canonical}:cl={int(content_length)}"
    return hmac.new(
        secret_key.encode("utf-8"),
        canonical.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def verify_local_storage_request(
    method: str,
    object_key: str,
    expires_at: int,
    signature: str,
    secret_key: str,
    now_ts: int | None = None,
    *,
    content_length: int | None = None,
) -> bool:
    """Verify an HMAC-signed local dev presigned URL."""
    current_ts = int(time.time()) if now_ts is None else now_ts
    if current_ts > expires_at:
        return False
    expected_sig = sign_local_storage_request(
        method,
        object_key,
        expires_at,
        secret_key,
        content_length=content_length,
    )
    return hmac.compare_digest(signature, expected_sig)
