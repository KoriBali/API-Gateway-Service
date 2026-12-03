from datetime import datetime

from pydantic import AwareDatetime, Field

from app.utils.base_schema import CamelBaseModel
from app.database.models.salesforce import SalesforceChangeKind, SalesforceSyncStatus


# ===== Webhook =====
class WebhookIn(CamelBaseModel):
    event: str = Field(min_length=1, max_length=100)
    org_id: str | None = Field(default=None, max_length=18)
    # ID record Salesforce 18 karakter.
    record_id: str = Field(pattern=r"^[A-Za-z0-9]{18}$")
    request_key: str | None = Field(default=None, max_length=64)
    is_outsourced: bool
    # Diterima dengan pemisah spasi (format Flow) maupun 'T', wajib berzona waktu.
    system_modstamp: AwareDatetime
    sent_at: AwareDatetime | None = None


class WebhookAccepted(CamelBaseModel):
    event_id: str


# ===== Pemantauan =====
class SyncResultRead(CamelBaseModel):
    mode: str
    status: str
    fetched: int
    changed: int
    removed: int
    outcomes: dict[str, int]
    watermark: datetime | None = None
    api_usage: str | None = None
    error_code: str | None = None
    error_message: str | None = None


class SyncStateRead(CamelBaseModel):
    watermark: datetime | None = None
    last_run_at: datetime | None = None
    last_success_at: datetime | None = None
    last_reconciled_at: datetime | None = None
    last_status: str | None = None
    last_error: str | None = None
    last_api_usage: str | None = None
    locked_until: datetime | None = None


class SalesforceStatusRead(CamelBaseModel):
    configured: bool
    state: SyncStateRead | None = None
    staging_counts: dict[str, int]
    pending_webhook_events: int


class StagingRead(CamelBaseModel):
    sf_record_id: str
    request_key: str | None = None
    brand: str | None = None
    sync_status: SalesforceSyncStatus
    error_code: str | None = None
    error_message: str | None = None
    request_id: str | None = None
    system_modstamp: datetime
    last_seen_at: datetime


# ===== Tautan di request =====
class RequestChangeRead(CamelBaseModel):
    kind: SalesforceChangeKind
    changes: dict | None = None
    system_modstamp: datetime | None = None
    occurred_at: datetime


class RequestSalesforceRead(CamelBaseModel):
    sf_record_id: str
    sync_status: SalesforceSyncStatus
    error_code: str | None = None
    error_message: str | None = None
    system_modstamp: datetime
    last_seen_at: datetime
    # Hal yang perlu diketahui pengerja, mis. foundation_requested.
    warnings: list[str]
    changes: list[RequestChangeRead]
