from fastapi import APIRouter, BackgroundTasks, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.utils.response import success_response
from app.modules.salesforce import request_sync
from app.modules.salesforce.permissions import require_webhook_key
from app.modules.salesforce.repository import InboxRepository
from app.modules.salesforce.schemas import WebhookAccepted, WebhookIn
from app.modules.salesforce.sync import claim_bell_sync, sync_after_bell

routerWebhook = APIRouter(prefix="/api/integrations/salesforce", tags=["Salesforce"])


# ===== Bel dari Salesforce =====
@routerWebhook.post("/webhook", dependencies=[Depends(require_webhook_key)])
async def receive_webhook(
    payload: WebhookIn,
    background: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """Catat bel lalu langsung jawab 202. Data record tidak ikut bel; sync yang menariknya.
    Salesforce tidak mengulang bel yang gagal, jadi jawaban harus cepat."""
    event, is_new = await InboxRepository.add(
        db,
        sf_record_id=payload.record_id,
        event=payload.event,
        is_outsourced=payload.is_outsourced,
        system_modstamp=payload.system_modstamp,
        sent_at=payload.sent_at,
    )
    if is_new and not payload.is_outsourced:
        # Record sudah tidak terlihat oleh integration user: cukup dicatat, tanpa query.
        await request_sync.revoke(db, payload.record_id, payload.system_modstamp)
        await InboxRepository.mark_processed(db, event.id)
    elif is_new and claim_bell_sync():
        background.add_task(sync_after_bell)

    return success_response(
        data=WebhookAccepted(event_id=event.id),
        message="accepted",
        status_code=status.HTTP_202_ACCEPTED,
    )
