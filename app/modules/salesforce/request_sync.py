"""Record staging Salesforce menjadi request Gateway: buat, perbarui, cabut, pulihkan.

Field intake (mapping.REQUEST_FIELDS, mapping.SHARED_FIELDS) milik Salesforce dan ditimpa
setiap kali berubah. Data pengerjaan (kondisi, case, assignment, jam, checklist, berkas,
status workflow) tidak pernah disentuh.
"""
import secrets
from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import hash_password
from app.database.models.identity import Department, User, UserRole
from app.database.models.intake import (
    BrandLine,
    DatabankProject,
    Request,
    RequestSharedDetails,
    RequestStatus,
    RequestType,
)
from app.database.models.master import PoleCategory
from app.database.models.salesforce import (
    SalesforceChangeKind,
    SalesforceDesignRequest,
    SalesforceSyncStatus,
)
from app.modules.intake.repository import ProjectRepository, RequestRepository
from app.modules.salesforce import mapping
from app.modules.salesforce.repository import ChangeRepository, StagingRepository

# Request YS dari Salesforce belum membawa kategori tiang; diisi kategori design standard Old JIL.
DEFAULT_POLE_CATEGORY = "lighting"
# Pembuat request asal Salesforce: user sistem yang tidak bisa login.
SYSTEM_USERNAME = "salesforce-integration"
SYSTEM_EMAIL = "salesforce-integration@system.invalid"
SYSTEM_FULL_NAME = "Salesforce Integration"
# Request yang sudah selesai di Gateway tidak diperbarui lagi dari Salesforce.
CLOSED_STATUSES = (RequestStatus.cleared, RequestStatus.canceled)


@dataclass
class IntakeContext:
    """Nilai tetap untuk satu putaran sync. None = belum tersedia di environment ini."""
    department_id: str | None
    pole_category_id: str | None
    system_user_id: str


async def load_context(db: AsyncSession) -> IntakeContext:
    """Cari department penerima dan kategori tiang, dan pastikan user sistem ada. Commit."""
    department_id = None
    if settings.SF_YS_DEPARTMENT_CODE:
        department_id = await db.scalar(
            select(Department.id).where(Department.code == settings.SF_YS_DEPARTMENT_CODE)
        )
    pole_category_id = await db.scalar(select(PoleCategory.id).where(PoleCategory.name == DEFAULT_POLE_CATEGORY))

    user_id = await db.scalar(select(User.id).where(User.username == SYSTEM_USERNAME))
    if user_id is None:
        # Superadmin tanpa department: tidak muncul di daftar user department dan tidak
        # bisa diubah admin_department. Nonaktif dengan password acak: tidak bisa login.
        user = User(
            username=SYSTEM_USERNAME, email=SYSTEM_EMAIL, full_name=SYSTEM_FULL_NAME,
            password_hash=hash_password(secrets.token_urlsafe(32)),
            role=UserRole.superadmin, department_id=None, is_active=False, is_verified=False,
        )
        db.add(user)
        await db.flush()
        user_id = user.id
    await db.commit()
    return IntakeContext(department_id=department_id, pole_category_id=pole_category_id, system_user_id=user_id)


def _json_value(value):
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def _set_status(row: SalesforceDesignRequest, status: SalesforceSyncStatus,
                code: str | None = None, message: str | None = None) -> str:
    row.sync_status = status
    row.error_code = code
    row.error_message = message
    return code or status.value


async def _linked_request(db: AsyncSession, sf_record_id: str) -> Request | None:
    """Request tertaut, barisnya dikunci sampai commit (sama seperti aksi pengguna)."""
    return await db.scalar(
        select(Request).where(Request.salesforce_record_id == sf_record_id).with_for_update()
    )


async def _find_or_create_project(db: AsyncSession, pj_no: str) -> DatabankProject:
    project = await ProjectRepository.find_by_identity(db, request_form=BrandLine.ys, scope_code="", pj_no=pj_no)
    if project is None:
        project = DatabankProject(request_form=BrandLine.ys, scope_code="", pj_no=pj_no, is_placeholder=False)
        db.add(project)
        await db.flush()
    return project


async def _create(db: AsyncSession, row: SalesforceDesignRequest, values: mapping.IntakeValues,
                  ctx: IntakeContext) -> str:
    if ctx.department_id is None:
        return _set_status(row, SalesforceSyncStatus.error, "department_not_configured",
                           "SF_YS_DEPARTMENT_CODE is empty or does not match a department code")
    if ctx.pole_category_id is None:
        return _set_status(row, SalesforceSyncStatus.error, "pole_category_missing",
                           f"Pole category '{DEFAULT_POLE_CATEGORY}' does not exist")

    project = await _find_or_create_project(db, values.request["pj_no"])
    req = Request(
        brand_line=BrandLine.ys,
        project_id=project.id,
        responsible_department_id=ctx.department_id,
        created_by_user_id=ctx.system_user_id,
        pole_category_id=ctx.pole_category_id,
        status=RequestStatus.internal,
        request_type=RequestType.general,
        salesforce_record_id=row.sf_record_id,
        **values.request,
    )
    db.add(req)
    await db.flush()
    RequestRepository.add_detail_rows(db, req, shared=values.shared)
    ChangeRepository.add(db, request_id=req.id, sf_record_id=row.sf_record_id,
                         kind=SalesforceChangeKind.created, system_modstamp=row.system_modstamp)
    _set_status(row, SalesforceSyncStatus.linked)
    return "created"


async def _update(db: AsyncSession, row: SalesforceDesignRequest, req: Request,
                  values: mapping.IntakeValues) -> str:
    if (req.pj_no, req.history_no) != (values.request["pj_no"], values.request["history_no"]):
        return _set_status(row, SalesforceSyncStatus.error, "identity_changed",
                           "PJ_No__c or History_No__c differs from the linked request")

    if await ChangeRepository.last_kind(db, req.id) == SalesforceChangeKind.revoked:
        ChangeRepository.add(db, request_id=req.id, sf_record_id=row.sf_record_id,
                             kind=SalesforceChangeKind.restored, system_modstamp=row.system_modstamp)
    if req.status in CLOSED_STATUSES:
        _set_status(row, SalesforceSyncStatus.linked)
        return "closed"

    shared = await RequestRepository.get_shared_details(db, req.id)
    if shared is None:
        shared = RequestSharedDetails(request_id=req.id)
        db.add(shared)
    target = dict(values.request)
    project = await _find_or_create_project(db, target["pj_no"])
    target["project_id"] = project.id

    changes = {}
    for name in mapping.REQUEST_FIELDS:
        if getattr(req, name) != target[name]:
            changes[name] = {"from": _json_value(getattr(req, name)), "to": _json_value(target[name])}
    for name in mapping.SHARED_FIELDS:
        if getattr(shared, name) != values.shared[name]:
            changes[name] = {"from": _json_value(getattr(shared, name)), "to": _json_value(values.shared[name])}
    if not changes:
        _set_status(row, SalesforceSyncStatus.linked)
        return "unchanged"

    if "design_type" in changes:
        missing = await RequestRepository.checklist_work_types_without_master(db, req, target["design_type"])
        if missing:
            return _set_status(row, SalesforceSyncStatus.error, "checklist_master_missing",
                               "No active checklist master items for workType "
                               + ", ".join(wt.value for wt in missing))

    for name in mapping.REQUEST_FIELDS:
        setattr(req, name, target[name])
    for name in mapping.SHARED_FIELDS:
        setattr(shared, name, values.shared[name])
    if "design_type" in changes:
        await RequestRepository.after_design_type_change(db, req)
    ChangeRepository.add(db, request_id=req.id, sf_record_id=row.sf_record_id,
                         kind=SalesforceChangeKind.updated, system_modstamp=row.system_modstamp, changes=changes)
    _set_status(row, SalesforceSyncStatus.linked)
    return "updated"


async def apply_record(db: AsyncSession, sf_record_id: str, ctx: IntakeContext) -> str:
    """Proses satu record staging dalam satu transaksi. Jawaban: created, updated, unchanged,
    closed, skipped, removed, atau kode error yang tercatat di baris staging."""
    row = await StagingRepository.get_for_update(db, sf_record_id)
    if row is None or row.sync_status == SalesforceSyncStatus.removed:
        await db.rollback()
        return "removed"

    req = await _linked_request(db, sf_record_id)
    brand = mapping.brand_of(row.payload)
    if req is not None and brand != req.brand_line:
        outcome = _set_status(row, SalesforceSyncStatus.error, "brand_changed",
                              "Brand__c differs from the linked request")
    elif req is None and brand == BrandLine.yp:
        outcome = _set_status(row, SalesforceSyncStatus.skipped)
    else:
        try:
            values = mapping.map_intake(row.payload)
        except mapping.MappingError as exc:
            outcome = _set_status(row, SalesforceSyncStatus.error, exc.code, exc.message)
        else:
            outcome = await (_create(db, row, values, ctx) if req is None else _update(db, row, req, values))
    await db.commit()
    return outcome


async def revoke(db: AsyncSession, sf_record_id: str, system_modstamp: datetime | None) -> bool:
    """Outsourcing dicabut atau record hilang dari Salesforce. Request tertaut tidak dihapus
    atau dibatalkan; hanya dicatat. True bila status berubah. Commit."""
    row = await StagingRepository.get_for_update(db, sf_record_id)
    if row is None or row.sync_status == SalesforceSyncStatus.removed:
        await db.rollback()
        return False
    if system_modstamp is not None and system_modstamp < row.system_modstamp:
        # Bel lama yang datang terlambat: data yang tersimpan sudah lebih baru.
        await db.rollback()
        return False

    row.is_outsourced = False
    if system_modstamp is not None:
        row.system_modstamp = system_modstamp
    _set_status(row, SalesforceSyncStatus.removed)
    req = await _linked_request(db, sf_record_id)
    if req is not None:
        ChangeRepository.add(db, request_id=req.id, sf_record_id=sf_record_id,
                             kind=SalesforceChangeKind.revoked, system_modstamp=system_modstamp)
    await db.commit()
    return True
