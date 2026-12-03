"""Klien REST Salesforce, hanya baca.

Token OAuth 2.0 Client Credentials disimpan di memori proses. Salesforce tidak memberi
refresh token: token baru diminta saat token lama ditolak (401), lalu request diulang sekali.
"""
from dataclasses import dataclass

import httpx
from loguru import logger

from app.core.config import settings

TIMEOUT_SECONDS = 30.0

_token: dict | None = None


class SalesforceError(Exception):
    """Salesforce menolak atau tidak terjangkau. error_code mengikuti errorCode Salesforce
    (INVALID_FIELD, REQUEST_LIMIT_EXCEEDED, ...) atau 'unreachable' bila tidak ada jawaban."""

    def __init__(self, status_code: int | None, error_code: str, message: str):
        super().__init__(f"{error_code}: {message}")
        self.status_code = status_code
        self.error_code = error_code
        self.message = message


@dataclass
class QueryResult:
    records: list[dict]
    # Isi header Sforce-Limit-Info terakhir, mis. "api-usage=540/15000".
    api_usage: str | None


def _error_from(response: httpx.Response) -> SalesforceError:
    try:
        body = response.json()
    except ValueError:
        return SalesforceError(response.status_code, "http_error", response.text[:500])
    # Error REST berbentuk list [{"errorCode", "message"}]; error OAuth berbentuk dict.
    if isinstance(body, list) and body and isinstance(body[0], dict):
        return SalesforceError(response.status_code, body[0].get("errorCode", "http_error"), body[0].get("message", ""))
    if isinstance(body, dict):
        return SalesforceError(response.status_code, body.get("error", "http_error"), body.get("error_description", ""))
    return SalesforceError(response.status_code, "http_error", str(body)[:500])


async def _fetch_token(client: httpx.AsyncClient) -> dict:
    response = await client.post(
        f"{settings.SF_MY_DOMAIN_URL.rstrip('/')}/services/oauth2/token",
        data={
            "grant_type": "client_credentials",
            "client_id": settings.SF_CLIENT_ID,
            "client_secret": settings.SF_CLIENT_SECRET,
        },
    )
    if response.status_code != 200:
        raise _error_from(response)
    body = response.json()
    return {"access_token": body["access_token"], "instance_url": body["instance_url"].rstrip("/")}


async def _get(client: httpx.AsyncClient, path: str, params: dict | None) -> httpx.Response:
    global _token
    for attempt in (1, 2):
        if _token is None:
            _token = await _fetch_token(client)
        response = await client.get(
            _token["instance_url"] + path,
            params=params,
            headers={"Authorization": f"Bearer {_token['access_token']}"},
        )
        if response.status_code == 401 and attempt == 1:
            logger.info("Salesforce token rejected, requesting a new one")
            _token = None
            continue
        if response.status_code != 200:
            raise _error_from(response)
        return response
    raise SalesforceError(401, "INVALID_SESSION_ID", "token rejected twice")


async def query_all(soql: str) -> QueryResult:
    """Jalankan SOQL dan ikuti nextRecordsUrl sampai habis."""
    records: list[dict] = []
    api_usage: str | None = None
    path = f"/services/data/{settings.SF_API_VERSION}/query"
    params: dict | None = {"q": soql}
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
            while True:
                response = await _get(client, path, params)
                api_usage = response.headers.get("Sforce-Limit-Info", api_usage)
                body = response.json()
                records.extend(body.get("records", []))
                if body.get("done", True):
                    break
                path, params = body["nextRecordsUrl"], None
    except httpx.HTTPError as exc:
        raise SalesforceError(None, "unreachable", str(exc) or type(exc).__name__) from exc
    return QueryResult(records=records, api_usage=api_usage)


def usage_ratio(api_usage: str | None) -> float | None:
    """'api-usage=540/15000' -> 0.036. None bila header tidak ada atau tidak terbaca."""
    if not api_usage:
        return None
    for part in api_usage.split(","):
        name, _, value = part.strip().partition("=")
        if name == "api-usage":
            used, _, limit = value.partition("/")
            try:
                return int(used) / int(limit)
            except (ValueError, ZeroDivisionError):
                return None
    return None
