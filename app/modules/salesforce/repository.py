import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models.intake import Request
from app.database.models.salesforce import (
    SalesforceChangeKind,
    SalesforceDesignRequest,
    SalesforceInboxStatus,
    SalesforceRequestChange,
    SalesforceSyncState,
    SalesforceSyncStatus,
    SalesforceWebhookEvent,
)

SYNC_KEY = "design_requests"


def _now() -> datetime:
    return datetime.now(timezone.utc)



# ===== Status dan kunci sync =====
class SyncStateRepository:

    @staticmethod
    async def get(db: AsyncSession) -> SalesforceSyncState | None:
        return await db.get(SalesforceSyncState, SYNC_KEY, populate_existing=True)

    @staticmethod
    async def acquire(db: AsyncSession, lease_seconds: int) -> str | None:
        """Ambil kunci sync. None bila sync lain masih memegang kunci yang belum kedaluwarsa.
        Satu UPDATE bersyarat: aman dari dua instance yang mencoba bersamaan."""
        await db.execute(
            insert(SalesforceSyncState).values(key=SYNC_KEY, rerun_requested=False)
            .on_conflict_do_nothing(index_elements=["key"])
        )
        now = _now()
        token = str(uuid.uuid4())
        acquired = await db.scalar(
            update(SalesforceSyncState)
            .where(
                SalesforceSyncState.key == SYNC_KEY,
                or_(SalesforceSyncState.locked_until.is_(None), SalesforceSyncState.locked_until < now),
            )
            .values(locked_until=now + timedelta(seconds=lease_seconds), lock_token=token, rerun_requested=False)
            .returning(SalesforceSyncState.key)
        )
        await db.commit()
        return token if acquired is not None else None

    @staticmethod
    async def request_rerun(db: AsyncSession) -> None:
        await db.execute(
            update(SalesforceSyncState).where(SalesforceSyncState.key == SYNC_KEY).values(rerun_requested=True)
        )
        await db.commit()

    @staticmethod
    async def take_rerun(db: AsyncSession, token: str) -> bool:
        """True (dan bendera dihapus) bila ada bel yang datang selama sync ini berjalan."""
        taken = await db.scalar(
            update(SalesforceSyncState)
            .where(
                SalesforceSyncState.key == SYNC_KEY,
                SalesforceSyncState.lock_token == token,
                SalesforceSyncState.rerun_requested.is_(True),
            )
            .values(rerun_requested=False)
            .returning(SalesforceSyncState.key)
        )
        await db.commit()
        return taken is not None

    @staticmethod
    async def release(db: AsyncSession, token: str, **values) -> None:
        """Lepas kunci sambil mencatat hasil sync (last_status, watermark, ...)."""
        await db.execute(
            update(SalesforceSyncState)
            .where(SalesforceSyncState.key == SYNC_KEY, SalesforceSyncState.lock_token == token)
            .values(locked_until=None, lock_token=None, **values)
        )
        await db.commit()



# ===== Inbox webhook =====
class InboxRepository:

    @staticmethod
    async def add(
        db: AsyncSession, *, sf_record_id: str, event: str, is_outsourced: bool,
        system_modstamp: datetime, sent_at: datetime | None,
    ) -> tuple[SalesforceWebhookEvent, bool]:
        """Simpan bel. Bel kembar (record dan SystemModstamp sama) tidak disimpan dua kali:
        jawabannya baris yang sudah ada dan False."""
        new_id = await db.scalar(
            insert(SalesforceWebhookEvent)
            .values(
                id=str(uuid.uuid4()), sf_record_id=sf_record_id, event=event,
                is_outsourced=is_outsourced, system_modstamp=system_modstamp, sent_at=sent_at,
                received_at=_now(), status=SalesforceInboxStatus.pending,
            )
            .on_conflict_do_nothing(constraint="uq_salesforce_webhook_events_record_modstamp")
            .returning(SalesforceWebhookEvent.id)
        )
        row = await db.scalar(
            select(SalesforceWebhookEvent).where(
                SalesforceWebhookEvent.sf_record_id == sf_record_id,
                SalesforceWebhookEvent.system_modstamp == system_modstamp,
            )
        )
        # Commit terakhir: sesi tidak memegang koneksi selama tugas latar sesudah jawaban.
        await db.commit()
        return row, new_id is not None

    @staticmethod
    async def mark_processed(db: AsyncSession, event_id: str) -> None:
        await db.execute(
            update(SalesforceWebhookEvent).where(SalesforceWebhookEvent.id == event_id)
            .values(status=SalesforceInboxStatus.processed, processed_at=_now())
        )
        await db.commit()

    @staticmethod
    async def mark_processed_until(db: AsyncSession, received_until: datetime) -> int:
        """Bel yang diterima sebelum sync mulai sudah tercakup query sync itu."""
        result = await db.execute(
            update(SalesforceWebhookEvent)
            .where(
                SalesforceWebhookEvent.status == SalesforceInboxStatus.pending,
                SalesforceWebhookEvent.received_at <= received_until,
            )
            .values(status=SalesforceInboxStatus.processed, processed_at=_now())
        )
        await db.commit()
        return result.rowcount

    @staticmethod
    async def count_pending(db: AsyncSession) -> int:
        return int(await db.scalar(
            select(func.count()).select_from(SalesforceWebhookEvent)
            .where(SalesforceWebhookEvent.status == SalesforceInboxStatus.pending)
        ) or 0)



# ===== Staging =====
class StagingRepository:

    @staticmethod
    async def get_for_update(db: AsyncSession, sf_record_id: str) -> SalesforceDesignRequest | None:
        return await db.scalar(
            select(SalesforceDesignRequest)
            .where(SalesforceDesignRequest.sf_record_id == sf_record_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )

    @staticmethod
    async def get(db: AsyncSession, sf_record_id: str) -> SalesforceDesignRequest | None:
        return await db.scalar(
            select(SalesforceDesignRequest).where(SalesforceDesignRequest.sf_record_id == sf_record_id)
        )

    @staticmethod
    async def upsert(db: AsyncSession, payload: dict, system_modstamp: datetime) -> bool:
        """Simpan record outsourced yang diterima query. True bila isinya baru atau berubah;
        record yang berubah kembali pending supaya diproses ulang menjadi request.

        Versi yang lebih lama dari yang tersimpan diabaikan (bel dan query bisa tidak berurutan).
        Isi yang sama dengan SystemModstamp sama juga bukan perubahan, kecuali record itu
        sebelumnya tercatat dicabut. Isi bisa berubah tanpa SystemModstamp berubah (field formula
        dari PJ induk), jadi payload ikut dibandingkan. Tidak commit."""
        sf_record_id = payload["Id"]
        now = _now()
        row = await StagingRepository.get_for_update(db, sf_record_id)
        if row is None:
            db.add(SalesforceDesignRequest(
                sf_record_id=sf_record_id, payload=payload, system_modstamp=system_modstamp,
                is_outsourced=True, sync_status=SalesforceSyncStatus.pending,
                first_seen_at=now, last_seen_at=now,
            ))
            return True

        row.last_seen_at = now
        if system_modstamp < row.system_modstamp:
            return False
        if system_modstamp == row.system_modstamp and row.payload == payload and row.is_outsourced:
            return False
        row.payload = payload
        row.system_modstamp = system_modstamp
        row.is_outsourced = True
        # Diproses ulang menjadi request pada putaran ini.
        row.sync_status = SalesforceSyncStatus.pending
        return True

    @staticmethod
    async def ids_to_process(db: AsyncSession) -> list[str]:
        """Record yang belum diproses atau gagal diproses sebelumnya."""
        return list((await db.execute(
            select(SalesforceDesignRequest.sf_record_id)
            .where(SalesforceDesignRequest.sync_status.in_(
                (SalesforceSyncStatus.pending, SalesforceSyncStatus.error)
            ))
            .order_by(SalesforceDesignRequest.system_modstamp)
        )).scalars().all())

    @staticmethod
    async def active_ids(db: AsyncSession) -> list[str]:
        """Record yang belum tercatat dicabut."""
        return list((await db.execute(
            select(SalesforceDesignRequest.sf_record_id)
            .where(SalesforceDesignRequest.sync_status != SalesforceSyncStatus.removed)
        )).scalars().all())

    @staticmethod
    async def list_filtered(
        db: AsyncSession, *, sync_status: SalesforceSyncStatus | None, limit: int, offset: int,
    ) -> tuple[list[SalesforceDesignRequest], int]:
        stmt = select(SalesforceDesignRequest)
        if sync_status is not None:
            stmt = stmt.where(SalesforceDesignRequest.sync_status == sync_status)
        total = await db.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = list((await db.execute(
            stmt.order_by(SalesforceDesignRequest.system_modstamp.desc()).limit(limit).offset(offset)
        )).scalars().all())
        return rows, int(total or 0)

    @staticmethod
    async def linked_request_ids(db: AsyncSession, sf_record_ids: list[str]) -> dict[str, str]:
        """ID record Salesforce -> ID request tertaut."""
        if not sf_record_ids:
            return {}
        rows = (await db.execute(
            select(Request.salesforce_record_id, Request.id)
            .where(Request.salesforce_record_id.in_(sf_record_ids))
        )).all()
        return {sf_record_id: request_id for sf_record_id, request_id in rows}

    @staticmethod
    async def count_by_status(db: AsyncSession) -> dict[str, int]:
        rows = (await db.execute(
            select(SalesforceDesignRequest.sync_status, func.count())
            .group_by(SalesforceDesignRequest.sync_status)
        )).all()
        counts = {s.value: 0 for s in SalesforceSyncStatus}
        counts.update({status.value: n for status, n in rows})
        return counts



# ===== Catatan perubahan request =====
class ChangeRepository:

    @staticmethod
    def add(
        db: AsyncSession, *, request_id: str, sf_record_id: str, kind: SalesforceChangeKind,
        system_modstamp: datetime | None, changes: dict | None = None,
    ) -> None:
        db.add(SalesforceRequestChange(
            request_id=request_id, sf_record_id=sf_record_id, kind=kind,
            changes=changes, system_modstamp=system_modstamp, occurred_at=_now(),
        ))

    @staticmethod
    async def last_kind(db: AsyncSession, request_id: str) -> SalesforceChangeKind | None:
        return await db.scalar(
            select(SalesforceRequestChange.kind)
            .where(SalesforceRequestChange.request_id == request_id)
            .order_by(SalesforceRequestChange.occurred_at.desc())
            .limit(1)
        )

    @staticmethod
    async def list_for_request(db: AsyncSession, request_id: str, limit: int = 50) -> list[SalesforceRequestChange]:
        return list((await db.execute(
            select(SalesforceRequestChange)
            .where(SalesforceRequestChange.request_id == request_id)
            .order_by(SalesforceRequestChange.occurred_at.desc())
            .limit(limit)
        )).scalars().all())
