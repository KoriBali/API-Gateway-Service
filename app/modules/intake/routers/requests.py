from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import CurrentUser, require_roles
from app.utils.response import success_response
from app.modules.intake import permissions
from app.modules.assignment import permissions as assignment_permissions
from app.modules.workflow.repository import RequestEventRepository
from app.modules.workflow.gate import PRE_SUBMIT_STATUSES
from app.modules.intake.request_no import RequestNoWarning, parse_request_no, tail_matches_brand
from app.modules.intake.repository import CoverUploadRepository, ProjectRepository, RequestRepository
from app.modules.files.repository import FileRepository
from app.modules.salesforce import mapping as salesforce_mapping
from app.modules.salesforce.repository import StagingRepository
from app.database.models.salesforce import SalesforceSyncStatus
from app.utils.base_schema import snake_to_camel
from app.modules.files import storage
from app.database.models.workflow import WorkType
from app.database.models.intake import (
    BrandLine,
    RequestStatus,
    RequestType,
    DesignType,
    RequestClassification,
)
from app.modules.intake.schemas import (
    RequestCreate,
    RequestUpdate,
    RequestRead,
    RequestDetailRead,
    SharedDetailsWrite,
    YpDetailsWrite,
    YsDetailsWrite,
    FinishWrite,
    CalculationConditionsCreate,
    CalculationConditionsUpdate,
    DrawingConditionsCreate,
    DrawingConditionsUpdate,
    RequestNoCheckRead,
    RequestNoDuplicate,
    DUE_BEFORE_REQUEST_DATE,
)

routerRequest = APIRouter(prefix="/api/requests", tags=["Requests"])

# Semua role terautentikasi boleh menyentuh modul ini, scope sudah di setting
_ANY_ROLE = require_roles("superadmin", "admin_department", "drafter_checker", "drafter")

_READ_ROLE = require_roles("superadmin", "admin_department", "drafter_checker", "drafter", "yoshimoto_reviewer")


# ===== Helper =====
def _unprocessable(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=detail)


async def _ensure_project_matches(
    db: AsyncSession, project_id: str, brand_line: BrandLine, pj_no: str
) -> None:
    """Project wajib ada, berform sama (juga dijaga FK komposit di DB), dan ber-pjNo sama dengan request."""
    project = await ProjectRepository.get_by_id(db, project_id)
    if project is None:
        raise _unprocessable("projectId does not reference an existing project")
    if project.request_form != brand_line:
        raise _unprocessable("projectId references a project with a different request form")
    if project.pj_no != pj_no:
        raise _unprocessable("pjNo must match the pjNo of the referenced project")


async def _ensure_region_exists(db: AsyncSession, region_id: str | None) -> None:
    if region_id is not None and not await RequestRepository.region_exists(db, region_id):
        raise _unprocessable("regionId does not reference an existing region")


async def _ensure_checklist_can_widen(db: AsyncSession, req, design_type: DesignType) -> None:
    """designType yang melebar menyalin item work type baru ke checklist siklus berjalan.
    Tanpa item master aktif untuk work type itu, checklist akan lolos gerbang tanpa memeriksanya."""
    missing = await RequestRepository.checklist_work_types_without_master(db, req, design_type)
    if missing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="No active checklist master items for workType "
                   + ", ".join(f"'{wt.value}'" for wt in missing),
        )


def _ensure_not_salesforce_owned(req, data: dict, owned: tuple[str, ...]) -> None:
    """Field intake request asal Salesforce ditimpa setiap sync; mengubahnya di sini akan hilang."""
    if req.salesforce_record_id is None:
        return
    blocked = [snake_to_camel(name) for name in owned if name in data]
    if blocked:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"reason": "salesforce_owned_fields", "fields": blocked,
                    "message": "These fields come from Salesforce; change them in Salesforce"},
        )


async def _load_managed(db: AsyncSession, request_id: str, actor: CurrentUser, *, for_update: bool = False):
    """Ambil request untuk diubah: 404 bila tidak ada, 403 bila tidak berhak.
    for_update mengunci baris request sampai commit (perubahan yang menghitung ulang status)."""
    if for_update:
        req = await RequestEventRepository.get_for_update(db, request_id)
    else:
        req = await RequestRepository.get_by_id(db, request_id)

    if req is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Request not found")
    permissions.ensure_can_manage_request(actor, req)
    return req


async def _load_for_conditions(
    db: AsyncSession, request_id: str, actor: CurrentUser, work_type: WorkType, *, for_update: bool = False,
):
    """Ambil request untuk define atau ubah kondisi satu work type: 404 bila tidak ada,
    403 bila tidak berhak, 409 bila work type itu bukan bagian designType sekarang."""
    if for_update:
        req = await RequestEventRepository.get_for_update(db, request_id)
    else:
        req = await RequestRepository.get_by_id(db, request_id)
    if req is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Request not found")
    await permissions.ensure_can_edit_conditions(db, actor, req, work_type)
    if work_type not in assignment_permissions.WORK_TYPES_OF[req.design_type]:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"workType '{work_type.value}' is not part of the request designType '{req.design_type.value}'",
        )
    return req


async def _ensure_conditions_absent(db: AsyncSession, work_type: WorkType, req) -> None:
    if await RequestRepository.get_conditions(db, work_type, req.id) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"{work_type.value.capitalize()} conditions are already defined for this request; "
                   "use PATCH to change them",
        )


async def _load_conditions(db: AsyncSession, work_type: WorkType, req):
    row = await RequestRepository.get_conditions(db, work_type, req.id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"{work_type.value.capitalize()} conditions have not been defined for this request; "
                   "use POST to define them",
        )
    return row



async def _detail_response(db: AsyncSession, request_id: str, message: str, status_code: int = 200):
    req = await RequestRepository.get_detail(db, request_id)
    return success_response(
        data=RequestDetailRead.model_validate(req),
        status_code=status_code,
        message=message,
    )



# ===== Read (semua role, discope) =====
@routerRequest.get("")
async def list_requests(
    db: AsyncSession = Depends(get_db),
    actor: CurrentUser = Depends(_READ_ROLE),
    brand_line: BrandLine | None = Query(default=None, alias="brandLine"),
    project_id: str | None = Query(default=None, alias="projectId"),
    request_type: RequestType | None = Query(default=None, alias="requestType"),
    request_classification: RequestClassification | None = Query(default=None, alias="requestClassification"),
    # status dan designType boleh diulang (?status=internal&status=prevention_check): cocok salah satu.
    design_types: list[DesignType] | None = Query(default=None, alias="designType"),
    pole_category_id: str | None = Query(default=None, alias="poleCategoryId"),
    due_from: date | None = Query(default=None, alias="dueFrom"),
    due_to: date | None = Query(default=None, alias="dueTo"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    statuses: list[RequestStatus] | None = Query(default=None, alias="status"),
    # Potongan teks requestNo atau subject, tanpa membedakan huruf besar dan kecil.
    search: str | None = Query(default=None, min_length=1, max_length=100),
    has_active_worker: bool | None = Query(default=None, alias="hasActiveWorker"),
    has_case_without_active_owner: bool | None = Query(default=None, alias="hasCaseWithoutActiveOwner"),
    has_cover: bool | None = Query(default=None, alias="hasCover"),
):
    rows, total = await RequestRepository.list_scoped(
        db,
        role=actor.role,
        actor_id=actor.id,
        actor_department_id=actor.department_id,
        brand_line=brand_line,
        project_id=project_id,
        request_type=request_type,
        request_classification=request_classification,
        design_types=design_types,
        pole_category_id=pole_category_id,
        due_from=due_from,
        due_to=due_to,
        limit=limit,
        offset=offset,
        statuses=statuses,
        search=search,
        has_active_worker=has_active_worker,
        has_case_without_active_owner=has_case_without_active_owner,
        has_cover=has_cover,
    )
    items = [RequestRead.model_validate(r) for r in rows]
    return success_response(
        data={"items": items, "total": total, "limit": limit, "offset": offset},
        message="Requests retrieved",
    )


# Path statis WAJIB didaftarkan sebelum "/{request_id}", kalau tidak tertelan sebagai request_id.
@routerRequest.get("/request-no-check")
async def check_request_no(
    request_no: str = Query(alias="requestNo", min_length=1, max_length=100),
    brand_mark: BrandLine | None = Query(default=None, alias="brandMark"),
    exclude_request_id: str | None = Query(default=None, alias="excludeRequestId"),
    db: AsyncSession = Depends(get_db),
    actor: CurrentUser = Depends(_ANY_ROLE),
):
    """Usulan segmen 図番 + peringatan intake YP. Tidak pernah menolak dan tidak menulis apa pun.

    Dipanggil form intake YP saja. Pencarian kembar tetap
    memeriksa seluruh requests.request_no, karena kolom itu milik kedua form.
    """
    warnings: list[str] = []
    project_id = None

    segments = parse_request_no(request_no)
    if segments is None:
        warnings.append(RequestNoWarning.PATTERN_MISMATCH)
    else:
        if not tail_matches_brand(segments.tail_code, brand_mark):
            warnings.append(RequestNoWarning.TAIL_BRAND_MISMATCH)
        # Identitas project = head + base (tanpa tail). Bantu frontend memilih project yang sudah ada.
        project = await ProjectRepository.find_by_identity(
            db, request_form=BrandLine.yp, scope_code=segments.scope_code, pj_no=segments.pj_no,
        )
        project_id = project.id if project is not None else None

    others = await RequestRepository.list_by_request_no(
        db, request_no, exclude_request_id=exclude_request_id,
    )
    if others:
        warnings.append(RequestNoWarning.DUPLICATE)
    # Jumlah dihitung dari semua request; rinciannya hanya yang boleh dibaca actor.
    visible = [r for r in others if permissions.can_read_request(actor, r)]

    return success_response(
        data=RequestNoCheckRead(
            request_no=request_no,
            matches_pattern=segments is not None,
            segments=segments,
            project_id=project_id,
            warnings=warnings,
            duplicate_count=len(others),
            duplicates=[RequestNoDuplicate.model_validate(r) for r in visible],
        ),
        message="Request number checked",
    )


@routerRequest.get("/{request_id}")
async def get_request(
    request_id: str,
    db: AsyncSession = Depends(get_db),
    actor: CurrentUser = Depends(_READ_ROLE),
):
    req = await RequestRepository.get_detail(db, request_id)
    if req is None or not await permissions.is_readable(db, actor, req):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Request not found")
    return success_response(
        data=RequestDetailRead.model_validate(req),
        message="Request retrieved",
    )



# ===== Create / intake (semua role kecuali reviewer, beserta assignment awal) =====
async def validate_create_payload(db: AsyncSession, actor: CurrentUser, payload: RequestCreate) -> None:
    """Pemeriksaan create request selain assignment."""
    # responsible_department_id dikunci ke departemen pembuat
    if actor.department_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User has no department; cannot create a request",
        )

    if payload.project_id is not None:
        await _ensure_project_matches(db, payload.project_id, payload.brand_line, payload.pj_no)
    if not await RequestRepository.pole_category_exists(db, payload.pole_category_id):
        raise _unprocessable("poleCategoryId does not reference an existing pole category")


@routerRequest.post("")
async def create_request(
    payload: RequestCreate,
    db: AsyncSession = Depends(get_db),
    actor: CurrentUser = Depends(_ANY_ROLE),
):
    await validate_create_payload(db, actor, payload)

    assignments = assignment_permissions.resolve_create_assignments(
        actor,
        payload.design_type,
        [(a.assignee_user_id, a.work_type) for a in payload.assignments],
    )
    for assignee_user_id, work_type in assignments:
        await assignment_permissions.ensure_assignable(
            db,
            department_id=actor.department_id,
            design_type=payload.design_type,
            assignee_user_id=assignee_user_id,
            work_type=work_type,
        )

    cover = None
    if payload.cover_upload_id is not None:
        cover = await _load_cover_for_save(db, actor, payload.cover_upload_id)

    req = await RequestRepository.create(
        db,
        payload,
        created_by_user_id=actor.id,
        responsible_department_id=actor.department_id,
        assignments=assignments,
        commit=cover is None,
    )
    if cover is not None:
        await CoverUploadRepository.attach(db, cover, req, uploader_id=actor.id)

    return await _detail_response(db, req.id, "Request created", status.HTTP_201_CREATED)


async def _load_cover_for_save(db: AsyncSession, actor: CurrentUser, cover_upload_id: str):
    """Cover upload milik actor yang masih staged, dikunci sampai request tersimpan.
    Satu cover hanya untuk satu request: yang sudah dipakai dijawab 409 beserta requestId-nya."""
    cover = await CoverUploadRepository.get_for_save(db, cover_upload_id)
    # Tidak ada, sudah digantikan, atau milik user lain: jawaban sama, supaya id orang lain
    # tidak bisa ditebak.
    if cover is None or cover.uploaded_by_user_id != actor.id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"reason": "cover_upload_unavailable",
                    "message": "coverUploadId does not reference your latest extracted cover; extract the cover again"},
        )
    if cover.request_id is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"reason": "cover_upload_used",
                    "message": "This cover was already saved as a request",
                    "requestId": cover.request_id},
        )
    return cover



# ===== Update kolom request (pembuat / admin-dept / superadmin) =====
@routerRequest.patch("/{request_id}")
async def update_request(
    request_id: str,
    payload: RequestUpdate,
    db: AsyncSession = Depends(get_db),
    actor: CurrentUser = Depends(_ANY_ROLE),
):
    data = payload.model_dump(exclude_unset=True)
    req = await _load_managed(db, request_id, actor, for_update="design_type" in data)
    _ensure_not_salesforce_owned(req, data, salesforce_mapping.REQUEST_FIELDS)

    # Pasangan project dan pjNo dicek dalam bentuk akhirnya: gabungan payload dan nilai tersimpan.
    project_id = data.get("project_id", req.project_id)
    if project_id is not None and {"project_id", "pj_no"} & data.keys():
        await _ensure_project_matches(db, project_id, req.brand_line, data.get("pj_no", req.pj_no))
    due_date = data.get("due_date", req.due_date)
    if due_date is not None and due_date < data.get("request_date", req.request_date):
        raise _unprocessable(DUE_BEFORE_REQUEST_DATE)
    if "pole_category_id" in data and data["pole_category_id"] != req.pole_category_id:
        if not await RequestRepository.pole_category_exists(db, data["pole_category_id"]):
            raise _unprocessable("poleCategoryId does not reference an existing pole category")
    if "design_type" in data:
        # Kondisi work type yang baru masuk didefinisikan sesudahnya; case-nya menunggu (409).
        await _ensure_checklist_can_widen(db, req, data["design_type"])


    await RequestRepository.update(db, req, payload)
    return await _detail_response(db, request_id, "Request updated")



# ===== Update tabel shared, ekstensi form, finish =====
@routerRequest.patch("/{request_id}/shared-details")
async def update_shared_details(
    request_id: str,
    payload: SharedDetailsWrite,
    db: AsyncSession = Depends(get_db),
    actor: CurrentUser = Depends(_ANY_ROLE),
):
    req = await _load_managed(db, request_id, actor)
    _ensure_not_salesforce_owned(req, payload.model_dump(exclude_unset=True), salesforce_mapping.SHARED_FIELDS)
    await RequestRepository.update_shared_details(db, req, payload)

    return await _detail_response(db, request_id, "Shared details updated")


@routerRequest.patch("/{request_id}/yp-details")
async def update_yp_details(
    request_id: str,
    payload: YpDetailsWrite,
    db: AsyncSession = Depends(get_db),
    actor: CurrentUser = Depends(_ANY_ROLE),
):
    req = await _load_managed(db, request_id, actor)
    if req.brand_line != BrandLine.yp:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="ypDetails only apply to a YP request")
    await RequestRepository.update_yp_details(db, req, payload)
    return await _detail_response(db, request_id, "YP details updated")


@routerRequest.patch("/{request_id}/ys-details")
async def update_ys_details(
    request_id: str,
    payload: YsDetailsWrite,
    db: AsyncSession = Depends(get_db),
    actor: CurrentUser = Depends(_ANY_ROLE),
):
    req = await _load_managed(db, request_id, actor)
    if req.brand_line != BrandLine.ys:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="ysDetails only apply to a YS request")
    await RequestRepository.update_ys_details(db, req, payload)
    return await _detail_response(db, request_id, "YS details updated")


@routerRequest.patch("/{request_id}/finish")
async def update_finish(
    request_id: str,
    payload: FinishWrite,
    db: AsyncSession = Depends(get_db),
    actor: CurrentUser = Depends(_ANY_ROLE),
):
    req = await _load_managed(db, request_id, actor)
    await RequestRepository.update_finish(db, req, payload)
    return await _detail_response(db, request_id, "Finish updated")


# ===== Conditions per work type: didefinisikan sesudah request dibuat, sebelum case =====
# Define mengunci request: dua define bersamaan menjadi satu 201 dan satu 409, bukan 500 dari unique.
@routerRequest.post("/{request_id}/calculation-conditions")
async def define_calculation_conditions(
    request_id: str,
    payload: CalculationConditionsCreate,
    db: AsyncSession = Depends(get_db),
    actor: CurrentUser = Depends(_ANY_ROLE),
):
    req = await _load_for_conditions(db, request_id, actor, WorkType.calculation, for_update=True)
    await _ensure_conditions_absent(db, WorkType.calculation, req)
    if not await RequestRepository.design_standard_exists(db, payload.design_standard_id):
        raise _unprocessable("designStandardId does not reference an existing design standard")
    await RequestRepository.create_conditions(db, WorkType.calculation, req, payload)
    return await _detail_response(db, request_id, "Calculation conditions defined", status.HTTP_201_CREATED)


@routerRequest.patch("/{request_id}/calculation-conditions")
async def update_calculation_conditions(
    request_id: str,
    payload: CalculationConditionsUpdate,
    db: AsyncSession = Depends(get_db),
    actor: CurrentUser = Depends(_ANY_ROLE),
):
    req = await _load_for_conditions(db, request_id, actor, WorkType.calculation)
    row = await _load_conditions(db, WorkType.calculation, req)
    data = payload.model_dump(exclude_unset=True)
    if "design_standard_id" in data and data["design_standard_id"] != row.design_standard_id:
        if not await RequestRepository.design_standard_exists(db, data["design_standard_id"]):
            raise _unprocessable("designStandardId does not reference an existing design standard")
    await RequestRepository.update_conditions(db, WorkType.calculation, row, payload)
    return await _detail_response(db, request_id, "Calculation conditions updated")


@routerRequest.post("/{request_id}/drawing-conditions")
async def define_drawing_conditions(
    request_id: str,
    payload: DrawingConditionsCreate,
    db: AsyncSession = Depends(get_db),
    actor: CurrentUser = Depends(_ANY_ROLE),
):
    req = await _load_for_conditions(db, request_id, actor, WorkType.drawing, for_update=True)
    await _ensure_conditions_absent(db, WorkType.drawing, req)
    await _ensure_region_exists(db, payload.region_id)
    await RequestRepository.create_conditions(db, WorkType.drawing, req, payload)
    return await _detail_response(db, request_id, "Drawing conditions defined", status.HTTP_201_CREATED)


@routerRequest.patch("/{request_id}/drawing-conditions")
async def update_drawing_conditions(
    request_id: str,
    payload: DrawingConditionsUpdate,
    db: AsyncSession = Depends(get_db),
    actor: CurrentUser = Depends(_ANY_ROLE),
):
    req = await _load_for_conditions(db, request_id, actor, WorkType.drawing)
    row = await _load_conditions(db, WorkType.drawing, req)
    data = payload.model_dump(exclude_unset=True)
    if "region_id" in data and data["region_id"] != row.region_id:
        await _ensure_region_exists(db, data["region_id"])
    await RequestRepository.update_conditions(db, WorkType.drawing, row, payload)
    return await _detail_response(db, request_id, "Drawing conditions updated")



# ===== Delete (pembuat / admin-dept / superadmin) =====
@routerRequest.delete("/{request_id}")
async def delete_request(
    request_id: str,
    db: AsyncSession = Depends(get_db),
    actor: CurrentUser = Depends(_ANY_ROLE),
):
    req = await _load_managed(db, request_id, actor)

    # Request yang sudah menyeberang ke sisi Jepang tidak boleh hilang.
    if req.status not in PRE_SUBMIT_STATUSES or await RequestEventRepository.has_submit(db, req.id):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="Only requests that were never submitted can be deleted")
    # Request asal Salesforce yang masih di-outsource akan dibuat lagi oleh sync berikutnya.
    if req.salesforce_record_id is not None:
        staged = await StagingRepository.get(db, req.salesforce_record_id)
        if staged is not None and staged.sync_status != SalesforceSyncStatus.removed:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"reason": "salesforce_linked",
                        "message": "This request is still outsourced in Salesforce; "
                                   "it can be deleted after outsourcing is revoked there"},
            )

    # Baris berkas ikut terhapus (CASCADE), objek storage-nya dibersihkan sesudah commit.
    storage_refs = await FileRepository.storage_refs_for_request(db, req.id)
    await RequestRepository.delete(db, req)
    await storage.discard(storage_refs)
    return success_response(data={"deleted": True}, message="Request deleted")