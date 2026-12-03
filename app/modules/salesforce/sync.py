"""Satu putaran sync Design Request: tarik dari Salesforce, simpan di staging, proses jadi request.

Hanya satu sync berjalan dalam satu waktu (kunci berbatas waktu di salesforce_sync_state).
Sync yang dipicu bel dan menemukan kunci terpegang cukup meminta sync yang berjalan
mengulang sekali lagi. Bel yang tetap terlewat ditutupi sync berkala dari cron.
"""
import asyncio
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Literal

from loguru import logger

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.services import salesforce as sf_client
from app.modules.salesforce import records
from app.modules.salesforce import request_sync
from app.modules.salesforce.repository import InboxRepository, StagingRepository, SyncStateRepository

SyncMode = Literal["incremental", "reconcile"]
SyncTrigger = Literal["cron", "webhook", "manual"]

# Di atas pemakaian ini, sync yang dipicu bel ditunda; sync berkala tetap berjalan.
WEBHOOK_USAGE_LIMIT = 0.8
# Batas pengulangan karena bel yang datang selama sync berjalan.
MAX_RERUNS = 3


@dataclass
class SyncResult:
    mode: str
    status: Literal["ok", "busy", "deferred", "error"]
    fetched: int = 0
    changed: int = 0
    removed: int = 0
    outcomes: dict[str, int] = field(default_factory=dict)
    watermark: datetime | None = None
    api_usage: str | None = None
    error_code: str | None = None
    error_message: str | None = None

    def as_dict(self) -> dict:
        return asdict(self)


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def _process(db, result: SyncResult) -> None:
    """Record pending dan error diproses ulang setiap putaran; error data akan terulang sampai
    record diperbaiki di Salesforce, error sementara akan pulih sendiri."""
    ids = await StagingRepository.ids_to_process(db)
    if not ids:
        return
    ctx = await request_sync.load_context(db)
    for sf_record_id in ids:
        try:
            outcome = await request_sync.apply_record(db, sf_record_id, ctx)
        except Exception:
            await db.rollback()
            logger.exception("Salesforce record {} could not be applied", sf_record_id)
            outcome = "exception"
        result.outcomes[outcome] = result.outcomes.get(outcome, 0) + 1


async def _one_pass(db, mode: SyncMode, watermark: datetime | None, result: SyncResult) -> datetime | None:
    since = watermark if mode == "incremental" else None
    query = await sf_client.query_all(records.build_query(since))
    result.api_usage = query.api_usage or result.api_usage
    result.fetched += len(query.records)

    seen: set[str] = set()
    for raw in query.records:
        payload = records.clean_record(raw)
        modstamp = records.parse_datetime(payload["SystemModstamp"])
        seen.add(payload["Id"])
        if await StagingRepository.upsert(db, payload, modstamp):
            result.changed += 1
        await db.commit()
        if watermark is None or modstamp > watermark:
            watermark = modstamp

    if mode == "reconcile":
        # Record yang tidak lagi terlihat: centang Outsourced dilepas atau record dihapus.
        for sf_record_id in await StagingRepository.active_ids(db):
            if sf_record_id not in seen and await request_sync.revoke(db, sf_record_id, None):
                result.removed += 1

    await _process(db, result)
    return watermark


async def run_sync(mode: SyncMode = "incremental", trigger: SyncTrigger = "manual") -> SyncResult:
    result = SyncResult(mode=mode, status="ok")
    async with AsyncSessionLocal() as db:
        state = await SyncStateRepository.get(db)
        if trigger == "webhook" and state is not None:
            ratio = sf_client.usage_ratio(state.last_api_usage)
            if ratio is not None and ratio > WEBHOOK_USAGE_LIMIT:
                result.status = "deferred"
                return result

        token = await SyncStateRepository.acquire(db, settings.SF_SYNC_LEASE_SECONDS)
        if token is None:
            await SyncStateRepository.request_rerun(db)
            result.status = "busy"
            return result

        # Sejak kunci diambil, setiap jalan keluar melepas kunci (finally).
        values: dict = {"last_run_at": _now()}
        watermark = previous_watermark = previous_usage = None
        try:
            state = await SyncStateRepository.get(db)
            watermark = previous_watermark = state.watermark
            previous_usage = state.last_api_usage
            for _ in range(1 + MAX_RERUNS):
                started_at = _now()
                watermark = await _one_pass(db, mode, watermark, result)
                await InboxRepository.mark_processed_until(db, started_at)
                if mode != "incremental" or not await SyncStateRepository.take_rerun(db, token):
                    break
            values.update(watermark=watermark, last_status="ok", last_error=None, last_success_at=_now())
            if mode == "reconcile":
                values["last_reconciled_at"] = _now()
        except sf_client.SalesforceError as exc:
            await db.rollback()
            logger.warning("Salesforce sync failed: {}", exc)
            result.status = "error"
            result.error_code, result.error_message = exc.error_code, exc.message
            # Watermark tidak dimajukan: sync berikutnya mengulang dari titik yang sama.
            values.update(last_status="error", last_error=f"{exc.error_code}: {exc.message}")
        except Exception:
            await db.rollback()
            values.update(last_status="error", last_error="internal error, see application log")
            raise
        finally:
            values["last_api_usage"] = result.api_usage or previous_usage
            await SyncStateRepository.release(db, token, **values)
        result.watermark = watermark if result.status == "ok" else previous_watermark
    return result


# Satu sync tertunda per proses: bel beruntun dalam jeda yang sama tidak menambah tugas.
_bell_sync_scheduled = False


def claim_bell_sync() -> bool:
    """True bila pemanggil harus menjadwalkan sync_after_bell (belum ada yang menunggu)."""
    global _bell_sync_scheduled
    if _bell_sync_scheduled:
        return False
    _bell_sync_scheduled = True
    return True


async def sync_after_bell() -> None:
    """Dijalankan sesudah jawaban webhook terkirim. Jeda singkat menggabungkan bel beruntun."""
    global _bell_sync_scheduled
    await asyncio.sleep(settings.SF_WEBHOOK_DEBOUNCE_SECONDS)
    # Bel yang datang mulai sekarang menjadwalkan sync baru (atau meminta sync ini mengulang).
    _bell_sync_scheduled = False
    try:
        result = await run_sync("incremental", trigger="webhook")
        logger.info("Salesforce sync after webhook: {}", result.as_dict())
    except Exception:
        logger.exception("Salesforce sync after webhook failed")
