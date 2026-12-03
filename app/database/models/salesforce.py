"""Salinan Design Request outsourced dari Salesforce, bel webhook, status sync, dan
catatan perubahan request yang dibuat dari Salesforce.

Gateway hanya membaca Salesforce. Isi record disimpan mentah (payload) supaya field
yang belum dipetakan tetap tersedia tanpa menarik ulang.
"""
import uuid
import enum
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)



# ===== Enums =====
class SalesforceInboxStatus(str, enum.Enum):
    pending = "pending"
    processed = "processed"


class SalesforceSyncStatus(str, enum.Enum):
    # Tersimpan, belum diproses menjadi request.
    pending = "pending"
    # Tertaut ke request Gateway.
    linked = "linked"
    # Bukan YS: disimpan saja, tidak dibuat request.
    skipped = "skipped"
    # Outsourcing dicabut atau record hilang dari Salesforce.
    removed = "removed"
    # Tidak bisa diproses; dicoba lagi pada sync berikutnya.
    error = "error"


class SalesforceChangeKind(str, enum.Enum):
    created = "created"
    updated = "updated"
    revoked = "revoked"
    restored = "restored"



# ===== Inbox webhook =====
class SalesforceWebhookEvent(Base):
    """Satu bel dari Salesforce. Bel hanya berarti "ada perubahan"; datanya ditarik sync."""
    __tablename__ = "salesforce_webhook_events"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    sf_record_id: Mapped[str] = mapped_column(String(18), nullable=False)
    event: Mapped[str] = mapped_column(String, nullable=False)
    is_outsourced: Mapped[bool] = mapped_column(Boolean, nullable=False)
    system_modstamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[SalesforceInboxStatus] = mapped_column(
        Enum(SalesforceInboxStatus),
        default=SalesforceInboxStatus.pending,
        nullable=False,
    )

    __table_args__ = (
        # Bel yang sama bisa datang lebih dari sekali.
        UniqueConstraint("sf_record_id", "system_modstamp", name="uq_salesforce_webhook_events_record_modstamp"),
    )



# ===== Staging Design Request =====
class SalesforceDesignRequest(Base):
    """Record Design_Request__c terakhir yang terlihat. Satu baris per record Salesforce."""
    __tablename__ = "salesforce_design_requests"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    # ID record Salesforce 18 karakter.
    sf_record_id: Mapped[str] = mapped_column(String(18), nullable=False, unique=True)
    # Record mentah dari REST API, tanpa objek attributes.
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    system_modstamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    is_outsourced: Mapped[bool] = mapped_column(Boolean, nullable=False)
    sync_status: Mapped[SalesforceSyncStatus] = mapped_column(
        Enum(SalesforceSyncStatus),
        default=SalesforceSyncStatus.pending,
        nullable=False,
    )
    error_code: Mapped[str | None] = mapped_column(String, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now, nullable=False,
    )



# ===== Status sync =====
class SalesforceSyncState(Base):
    """Watermark dan kunci sync. Satu baris per jenis sync (key)."""
    __tablename__ = "salesforce_sync_state"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    # SystemModstamp terbesar yang sudah diterima.
    watermark: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_reconciled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_status: Mapped[str | None] = mapped_column(String, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Isi header Sforce-Limit-Info terakhir, mis. "api-usage=540/15000".
    last_api_usage: Mapped[str | None] = mapped_column(String, nullable=True)
    # Kunci berbatas waktu: hanya satu sync berjalan, di instance mana pun.
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lock_token: Mapped[str | None] = mapped_column(String, nullable=True)
    # Bel datang saat sync berjalan: sync itu mengulang sekali lagi sebelum selesai.
    rerun_requested: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)



# ===== Catatan perubahan request =====
class SalesforceRequestChange(Base):
    """Apa yang dilakukan sync terhadap satu request: dibuat, diperbarui, dicabut, dipulihkan."""
    __tablename__ = "salesforce_request_changes"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    request_id: Mapped[str] = mapped_column(
        ForeignKey("requests.id", ondelete="CASCADE", onupdate="CASCADE"),
        nullable=False,
        index=True,
    )
    sf_record_id: Mapped[str] = mapped_column(String(18), nullable=False)
    kind: Mapped[SalesforceChangeKind] = mapped_column(Enum(SalesforceChangeKind), nullable=False)
    # Field yang berubah: {"subject": {"from": ..., "to": ...}}. Kosong untuk dicabut/dipulihkan.
    changes: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # SystemModstamp record Salesforce yang menyebabkan perubahan ini.
    system_modstamp: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
