from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import CurrentUser, require_roles
from app.utils.response import success_response
from app.modules.intake import permissions as intake_permissions
from app.modules.intake.repository import RequestRepository
from app.modules.salesforce import mapping
from app.modules.salesforce.repository import ChangeRepository, StagingRepository
from app.modules.salesforce.schemas import RequestChangeRead, RequestSalesforceRead

routerRequestLink = APIRouter(prefix="/api/requests", tags=["Salesforce"])

_READ_ROLE = require_roles("superadmin", "admin_department", "drafter_checker", "drafter")


# ===== Asal Salesforce satu request =====
@routerRequestLink.get("/{request_id}/salesforce")
async def get_request_salesforce(
    request_id: str,
    db: AsyncSession = Depends(get_db),
    actor: CurrentUser = Depends(_READ_ROLE),
):
    """Record Salesforce asal request, status sync, peringatan, dan riwayat perubahan dari sync.
    404 bila request tidak ada, tidak boleh dibaca, atau bukan dari Salesforce."""
    req = await RequestRepository.get_by_id(db, request_id)
    if req is None or not await intake_permissions.is_readable(db, actor, req):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Request not found")
    if req.salesforce_record_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Request is not linked to Salesforce")

    row = await StagingRepository.get(db, req.salesforce_record_id)
    changes = await ChangeRepository.list_for_request(db, req.id)
    data = RequestSalesforceRead(
        sf_record_id=row.sf_record_id,
        sync_status=row.sync_status,
        error_code=row.error_code,
        error_message=row.error_message,
        system_modstamp=row.system_modstamp,
        last_seen_at=row.last_seen_at,
        warnings=mapping.warnings_of(row.payload),
        changes=[RequestChangeRead.model_validate(change) for change in changes],
    )
    # payload = record Salesforce terakhir dengan nama field aslinya (API name).
    return success_response(data=data, message="Salesforce link", verbatim={"payload": row.payload})
