from datetime import datetime, timezone
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager

from app.core.config import settings
from app.core.logging import setup_logging

# from app.modules.internal.router import routerInternal
# from app.modules.load_object.router import routerLoadObject
from app.modules.opening_part.router import routerOpeningPart

# Database Needs
from app.core.database import engine, Base
# from app.database.models import StagingProject

# Intake
from app.modules.intake.routers import router as intakeRouter

# Workflow request
from app.modules.workflow.routers import router as workflowRouter

# Assignment dan jam kerja
from app.modules.assignment.routers import router as assignmentRouter

# Master Data
from app.modules.master.router import routerMaster

# Identity Data
from app.modules.identity.routers import router as identityRouter

# Calculation
from app.modules.calculation.routers import router as calculationRouter

# Drawing
from app.modules.drawing.routers import router as drawingRouter

# Case: ringkasan, peristiwa tingkat case, antrean pemeriksaan
from app.modules.case.routers import router as caseRouter

# NC Prevention Checklist: daftar induk dan checklist per siklus submit
from app.modules.checklist.routers import router as checklistRouter

# Berkas request: unggah, versi, lampiran peristiwa, unduh
from app.modules.files.routers import router as filesRouter

# Project Tools: calculation pole tanpa request, Simpan satu alur ke request
from app.modules.project_tools.routers import router as projectToolsRouter

# Salesforce: intake Design Request outsourced (webhook, sync, pemantauan)
from app.modules.salesforce.routers import router as salesforceRouter

# setup logging saat app start
setup_logging()

# Staging Database
@asynccontextmanager
async def lifespan(app: FastAPI):
    # Dijalankan saat startup (BEFORE ALEMBIC)
    # async with engine.begin() as conn:
    #     await conn.run_sync(Base.metadata.create_all)
    
    yield 
    
    await engine.dispose()

app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description="API Gateway",
    lifespan= lifespan
)


# CORS 
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins_list,  # daftar origin dari .env (per-environment)
    allow_credentials=True,  # boleh True karena origin eksplisit (bukan "*")
    allow_methods=["*"],
    allow_headers=["*"],
)

# Master Data
app.include_router(routerMaster)

# Identity Data
app.include_router(identityRouter)

# Intake
app.include_router(intakeRouter)

# Workflow
app.include_router(workflowRouter)

# Assignment dan jam kerja
app.include_router(assignmentRouter)

# register router
# app.include_router(routerInternal)

# app.include_router(routerLoadObject)
app.include_router(routerOpeningPart)

# Calculation
app.include_router(calculationRouter)

# Drawing
app.include_router(drawingRouter)

# Case
app.include_router(caseRouter)

# NC Prevention Checklist
app.include_router(checklistRouter)

# Berkas request
app.include_router(filesRouter)

# Project Tools
app.include_router(projectToolsRouter)

# Salesforce
app.include_router(salesforceRouter)



""" Entry Point Start """
@app.get("/")
async def api_info():
    return {
        "name": "Kori Bali API Gateway",
        "server_time": datetime.now(timezone.utc).isoformat(),
        "status": "online",
        "docs_url": "/docs",
        "redoc_url": "/redoc",
        "version": app.version,
    }

@app.get("/health")
async def health():
    return {
        "status": "healthy",
        "uptime": "running"
    }

@app.exception_handler(404)
async def not_found_handler(request: Request, exc):
    return JSONResponse(
        status_code=404,
        content={
            "error": "Route not found",
            "path": request.url.path
        }
    )
""" Entry Point End """
