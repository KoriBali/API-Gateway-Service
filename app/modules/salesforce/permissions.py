"""Kunci bersama untuk panggilan mesin (Salesforce dan cron). Tanpa JWT user."""
import hmac

from fastapi import Header, HTTPException, status

from app.core.config import settings


def _not_configured(what: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                         detail=f"Salesforce integration is not configured ({what})")


def _check(expected: str, given: str | None) -> None:
    # Pembanding waktu-konstan: lama penolakan tidak membocorkan isi kunci.
    if given is None or not hmac.compare_digest(given.encode(), expected.encode()):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid key")


async def require_webhook_key(
    x_koribali_webhook_key: str | None = Header(default=None, include_in_schema=False),
) -> None:
    if not settings.SF_WEBHOOK_KEY:
        raise _not_configured("SF_WEBHOOK_KEY")
    _check(settings.SF_WEBHOOK_KEY, x_koribali_webhook_key)


async def require_sync_key(
    x_koribali_sync_key: str | None = Header(default=None, include_in_schema=False),
) -> None:
    if not settings.SF_SYNC_KEY:
        raise _not_configured("SF_SYNC_KEY")
    _check(settings.SF_SYNC_KEY, x_koribali_sync_key)
    if not settings.salesforce_enabled:
        raise _not_configured("SF_MY_DOMAIN_URL, SF_API_VERSION, SF_CLIENT_ID, SF_CLIENT_SECRET")
