from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.security import CurrentUser, require_roles
from app.utils.response import success_response
from app.database.models.salesforce import SalesforceSyncStatus
from app.modules.salesforce.repository import InboxRepository, StagingRepository, SyncStateRepository
from app.modules.salesforce.schemas import SalesforceStatusRead, StagingRead, SyncStateRead

routerMonitor = APIRouter(prefix="/api/integrations/salesforce", tags=["Salesforce"])

_SUPERADMIN = require_roles("superadmin")


# ===== Pemantauan sync (superadmin) =====
@routerMonitor.get("/status")
async def sync_status(
    db: AsyncSession = Depends(get_db),
    actor: CurrentUser = Depends(_SUPERADMIN),
):
    state = await SyncStateRepository.get(db)
    data = SalesforceStatusRead(
        configured=settings.salesforce_enabled,
        state=SyncStateRead.model_validate(state) if state is not None else None,
        staging_counts=await StagingRepository.count_by_status(db),
        pending_webhook_events=await InboxRepository.count_pending(db),
    )
    return success_response(data=data, message="Salesforce sync status")


@routerMonitor.get("/design-requests")
async def list_design_requests(
    sync_status: SalesforceSyncStatus | None = Query(default=None, alias="syncStatus"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    actor: CurrentUser = Depends(_SUPERADMIN),
):
    rows, total = await StagingRepository.list_filtered(db, sync_status=sync_status, limit=limit, offset=offset)
    links = await StagingRepository.linked_request_ids(db, [row.sf_record_id for row in rows])
    items = [
        StagingRead(
            sf_record_id=row.sf_record_id,
            request_key=row.payload.get("Request_Key__c"),
            brand=row.payload.get("Brand__c"),
            sync_status=row.sync_status,
            error_code=row.error_code,
            error_message=row.error_message,
            request_id=links.get(row.sf_record_id),
            system_modstamp=row.system_modstamp,
            last_seen_at=row.last_seen_at,
        )
        for row in rows
    ]
    return success_response(
        data={"items": items, "total": total, "limit": limit, "offset": offset},
        message="Salesforce design requests",
    )
