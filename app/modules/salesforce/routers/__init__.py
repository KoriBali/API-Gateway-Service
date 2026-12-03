from fastapi import APIRouter

from app.modules.salesforce.routers.monitor import routerMonitor
from app.modules.salesforce.routers.request_link import routerRequestLink
from app.modules.salesforce.routers.sync import routerSync
from app.modules.salesforce.routers.webhook import routerWebhook

router = APIRouter()
router.include_router(routerWebhook)
router.include_router(routerSync)
router.include_router(routerMonitor)
router.include_router(routerRequestLink)
