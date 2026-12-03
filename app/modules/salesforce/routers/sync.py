from typing import Literal

from fastapi import APIRouter, Depends, Query

from app.utils.response import success_response
from app.modules.salesforce.permissions import require_sync_key
from app.modules.salesforce.schemas import SyncResultRead
from app.modules.salesforce.sync import run_sync

routerSync = APIRouter(prefix="/api/integrations/salesforce", tags=["Salesforce"])


# ===== Sync berkala (cron) atau manual =====
@routerSync.post("/sync", dependencies=[Depends(require_sync_key)])
async def sync_design_requests(
    mode: Literal["incremental", "reconcile"] = Query(default="incremental"),
):
    """incremental: record yang berubah sejak watermark. reconcile: semua record outsourced,
    termasuk perubahan nilai formula, dan record yang hilang ditandai dicabut.
    status busy = sync lain sedang berjalan; ia akan mengulang sekali lagi."""
    result = await run_sync(mode, trigger="cron")
    return success_response(data=SyncResultRead(**result.as_dict()), message=f"sync {result.status}")
