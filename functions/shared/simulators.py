"""Simulated external providers (payment gateway, notification channel)."""
import hashlib

TEMPORARY_FAILURES_BEFORE_SUCCESS = 2  # attempts 1 and 2 get HTTP 503, attempt 3 succeeds


def payment_outcome(behaviour: str, attempt: int) -> str:
    """Return CAPTURED, TEMPORARY (HTTP 503, retry) or DECLINED (HTTP 402, do not retry)."""
    if behaviour == "PERMANENT_FAILURE":
        return "DECLINED"
    if behaviour == "ALWAYS_UNAVAILABLE":
        return "TEMPORARY"
    if behaviour == "TEMPORARY_FAILURE" and attempt <= TEMPORARY_FAILURES_BEFORE_SUCCESS:
        return "TEMPORARY"
    return "CAPTURED"


def transaction_id(idempotency_key: str) -> str:
    """Deterministic id: the same idempotency key can never produce a second charge."""
    return "TXN-" + hashlib.sha256(idempotency_key.encode()).hexdigest()[:16].upper()


def refund_id(idempotency_key: str) -> str:
    return "RFND-" + hashlib.sha256(("refund:" + idempotency_key).encode()).hexdigest()[:16].upper()


def notification_fails(behaviour: str) -> bool:
    return behaviour == "FAILURE"
