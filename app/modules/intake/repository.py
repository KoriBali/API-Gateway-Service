from datetime import date

from sqlalchemy import select, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database.models.intake import (
    BrandLine,
    DatabankProject,
    Request,
    RequestStatus,
    RequestType,
    DesignType,
    RequestClassification,
    RequestSharedDetails,
    RequestYpDetails,
    RequestYsDetails,
    RequestFinish,
    CoverUpload,
    CoverSourceKind,
)
from app.database.models.calculation import CalculationCondition
from app.database.models.drawing import DrawingCondition
from app.database.models.master import PoleCategory, Region, DesignStandard
from app.modules.workflow.repository import RequestEventRepository
from app.database.models.workflow import (
    AssignmentStatus,
    FileRole,
    RefKind,
    RequestAssignment,
    RequestFile,
    WorkType,
)
from app.modules.assignment.repository import AssignmentRepository
from app.modules.case.repository import CaseRepository
from app.modules.files.repository import FileRepository
from app.modules.assignment.permissions import WORK_TYPES_OF
from app.modules.checklist.repository import ChecklistRepository, MasterItemRepository
from app.modules.workflow.gate import PRE_SUBMIT_STATUSES, apply_prevention_status, current_checklist
from app.modules.intake.schemas import (
    ProjectCreate,
    RequestCreate,
    RequestUpdate,
    SharedDetailsWrite,
    YpDetailsWrite,
    YsDetailsWrite,
    FinishWrite,
    CalculationConditionsCreate,
    CalculationConditionsUpdate,
    DrawingConditionsCreate,
    DrawingConditionsUpdate,
)



_REQUEST_EDITABLE = (
    "project_id", "pole_category_id", "request_no", "pj_no",
    "request_type", "design_type", "request_classification",
    "subject", "request_date", "due_date", "requesting_department_name", "notes",
)

_SHARED_EDITABLE = tuple(SharedDetailsWrite.model_fields)
_YP_EDITABLE = tuple(YpDetailsWrite.model_fields)
_YS_EDITABLE = tuple(YsDetailsWrite.model_fields)
_FINISH_EDITABLE = tuple(FinishWrite.model_fields)
# Tabel conditions per work type
CONDITION_MODEL = {
    WorkType.calculation: CalculationCondition,
    WorkType.drawing: DrawingCondition,
}
_CONDITION_EDITABLE = {
    WorkType.calculation: ("design_standard_id", "wind_speed", "air_density", "horizontal_acceleration", "response_ratio"),
    WorkType.drawing: ("region_id", "drawing_type")
}


def _apply(row, data: dict, fields: tuple[str, ...]) -> None:
    for field in fields:
        if field in data:
            setattr(row, field, data[field])


def _dump(payload) -> dict:
    """Field yang dikirim client saja; payload kosong (tidak dikirim) = dict kosong."""
    return payload.model_dump(exclude_unset=True) if payload is not None else {}



# ===== Project =====
class ProjectRepository:

    @staticmethod
    async def get_by_id(db: AsyncSession, project_id: str) -> DatabankProject | None:
        result = await db.execute(select(DatabankProject).where(DatabankProject.id == project_id))
        return result.scalar_one_or_none()

    @staticmethod
    async def find_by_identity(
        db: AsyncSession, *, request_form: BrandLine, scope_code: str, pj_no: str,
    ) -> DatabankProject | None:
        result = await db.execute(
            select(DatabankProject).where(
                DatabankProject.request_form == request_form,
                DatabankProject.scope_code == scope_code,
                DatabankProject.pj_no == pj_no,
                DatabankProject.is_placeholder.is_(False),
            )
        )
        return result.scalar_one_or_none()

    @staticmethod
    async def list_filtered(
        db: AsyncSession,
        *,
        request_form: BrandLine | None = None,
        scope_code: str | None = None,
        pj_no: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[DatabankProject], int]:
        stmt = select(DatabankProject)
        if request_form is not None:
            stmt = stmt.where(DatabankProject.request_form == request_form)
        if scope_code is not None:
            stmt = stmt.where(DatabankProject.scope_code == scope_code)
        if pj_no is not None:
            stmt = stmt.where(DatabankProject.pj_no == pj_no)

        total = await db.scalar(select(func.count()).select_from(stmt.subquery()))

        stmt = stmt.order_by(
            DatabankProject.request_form, DatabankProject.scope_code, DatabankProject.pj_no,
        ).limit(limit).offset(offset)
        rows = list((await db.execute(stmt)).scalars().all())
        return rows, int(total or 0)

    @staticmethod
    async def create(db: AsyncSession, payload: ProjectCreate) -> DatabankProject:
        project = DatabankProject(
            request_form=payload.request_form,
            scope_code=payload.scope_code,
            pj_no=payload.pj_no,
            is_placeholder=False,
        )
        db.add(project)
        await db.commit()
        await db.refresh(project)
        return project



# ===== Request =====
class RequestRepository:

    @staticmethod
    async def get_by_id(db: AsyncSession, request_id: str) -> Request | None:
        result = await db.execute(select(Request).where(Request.id == request_id))
        return result.scalar_one_or_none()

    @staticmethod
    async def get_detail(db: AsyncSession, request_id: str) -> Request | None:
        """Request + tabel bersama + ekstensi form + finish + kondisi kedua work type"""
        result = await db.execute(
            select(Request)
            .where(Request.id == request_id)
            .options(
                selectinload(Request.shared_details),
                selectinload(Request.yp_details),
                selectinload(Request.ys_details),
                selectinload(Request.finish),
                selectinload(Request.calculation_conditions),
                selectinload(Request.drawing_conditions),
            )
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()

    @staticmethod
    async def pole_category_exists(db: AsyncSession, pole_category_id: str) -> bool:
        found = await db.scalar(
            select(PoleCategory.id).where(PoleCategory.id == pole_category_id)
        )
        return found is not None

    @staticmethod
    async def region_exists(db: AsyncSession, region_id: str) -> bool:
        found = await db.scalar(select(Region.id).where(Region.id == region_id))
        return found is not None

    @staticmethod
    async def design_standard_exists(db: AsyncSession, design_standard_id: str) -> bool:
        found = await db.scalar(
            select(DesignStandard.id).where(DesignStandard.id == design_standard_id)
        )
        return found is not None

    @staticmethod
    async def list_by_request_no(
        db: AsyncSession, request_no: str, *, exclude_request_id: str | None = None,
    ) -> list[Request]:
        """Semua request ber-request_no sama (kedua form), TANPA scope peran. Router yang menyaring."""
        stmt = select(Request).where(Request.request_no == request_no)

        if exclude_request_id is not None:
            stmt = stmt.where(Request.id != exclude_request_id)
        stmt = stmt.order_by(Request.created_at)
        return list((await db.execute(stmt)).scalars().all())

    @staticmethod
    async def list_scoped(
        db: AsyncSession,
        *,
        role: str,
        actor_id: str,
        actor_department_id: str | None,
        brand_line: BrandLine | None = None,
        project_id: str | None = None,
        request_type: RequestType | None = None,
        request_classification: RequestClassification | None = None,
        design_types: list[DesignType] | None = None,
        pole_category_id: str | None = None,
        due_from: date | None = None,
        due_to: date | None = None,
        statuses: list[RequestStatus] | None = None,
        search: str | None = None,
        has_active_worker: bool | None = None,
        has_case_without_active_owner: bool | None = None,
        has_cover: bool | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Request], int]:
        stmt = select(Request)

        # Scope per Role
        if role == "superadmin":
            pass
        elif role == "admin_department":
            # admin department tanpa department tak dapat melihat data apapun
            if actor_department_id is None:
                return [], 0
            stmt = stmt.where(Request.responsible_department_id == actor_department_id)
        elif role == "yoshimoto_reviewer":
            # Lintas department, hanya request yang pernah di-submit
            stmt = stmt.where(RequestEventRepository.ever_submitted_clause())
        else:
            # drafter / drafter_checker: seluruh request departemennya, ditambah buatannya
            # atau yang pernah di-assign (aktif maupun released). Sama dengan is_readable.
            scope = [
                Request.created_by_user_id == actor_id,
                AssignmentRepository.assigned_clause(actor_id),
            ]
            if actor_department_id is not None:
                scope.append(Request.responsible_department_id == actor_department_id)
            stmt = stmt.where(or_(*scope))


        # Filter opsional
        if brand_line is not None:
            stmt = stmt.where(Request.brand_line == brand_line)
        if project_id is not None:
            stmt = stmt.where(Request.project_id == project_id)
        if request_type is not None:
            stmt = stmt.where(Request.request_type == request_type)
        if request_classification is not None:
            stmt = stmt.where(Request.request_classification == request_classification)
        if design_types:
            stmt = stmt.where(Request.design_type.in_(design_types))
        if pole_category_id is not None:
            stmt = stmt.where(Request.pole_category_id == pole_category_id)
        if due_from is not None:
            stmt = stmt.where(Request.due_date >= due_from)
        if due_to is not None:
            stmt = stmt.where(Request.due_date <= due_to)
        if statuses:
            stmt = stmt.where(Request.status.in_(statuses))
        term = (search or "").strip()
        if term:
            # %, _, dan \ dicari sebagai huruf biasa, bukan wildcard LIKE.
            escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{escaped}%"
            stmt = stmt.where(or_(
                Request.request_no.ilike(pattern, escape="\\"),
                Request.subject.ilike(pattern, escape="\\"),
            ))
        if has_active_worker is not None:
            # Penyaring request tanpa pengerja aktif, selalu dihitung dari data.
            clause = AssignmentRepository.active_worker_clause()
            stmt = stmt.where(clause if has_active_worker else ~clause)
        if has_case_without_active_owner is not None:
            # Penyaring case tanpa owner aktif: case perlu dialihkan.
            clause = CaseRepository.without_active_owner_clause()
            stmt = stmt.where(clause if has_case_without_active_owner else ~clause)
        if has_cover is not None:
            # Penjaga invariant intake: request tanpa berkas cover (reference request_cover).
            clause = FileRepository.cover_clause()
            stmt = stmt.where(clause if has_cover else ~clause)


        # Total
        total = await db.scalar(
            select(func.count()).select_from(stmt.subquery())
        )

        # Halaman data
        stmt = stmt.order_by(Request.created_at.desc()).limit(limit).offset(offset)
        result = await db.execute(stmt)
        rows = list(result.scalars().all())
        return rows, int(total or 0)

    @staticmethod
    async def create(
        db: AsyncSession,
        payload: RequestCreate,
        *,
        created_by_user_id: str,
        responsible_department_id: str,
        assignments: list[tuple[str, WorkType]],
        commit: bool = True,
    ) -> Request:
        """Intake dalam SATU transaksi: request + tabel shared + ekstensi form
        + finish. Semua baris anak lahir walau isiannya kosong.
        commit=False: hanya flush, pemanggil yang commit (Simpan Project Tools)."""
        req = Request(
            brand_line=payload.brand_line,
            responsible_department_id=responsible_department_id,
            created_by_user_id=created_by_user_id,
            status=RequestStatus.internal,
            **payload.model_dump(
                include=set(_REQUEST_EDITABLE),
            ),
        )
        db.add(req)
        await db.flush()  # butuh req.id untuk baris anak

        RequestRepository.add_detail_rows(
            db, req,
            shared=_dump(payload.shared_details),
            yp=_dump(payload.yp_details),
            ys=_dump(payload.ys_details),
            finish=_dump(payload.finish),
        )
        for assignee_user_id, work_type in assignments:
            db.add(RequestAssignment(
                request_id=req.id,
                assignee_user_id=assignee_user_id,
                assigned_by_user_id=created_by_user_id,
                work_type=work_type,
                assignment_status=AssignmentStatus.active,
            ))

        if commit:
            await db.commit()
        else:
            await db.flush()
        return req

    @staticmethod
    def add_detail_rows(
        db: AsyncSession, req: Request, *,
        shared: dict | None = None, yp: dict | None = None, ys: dict | None = None, finish: dict | None = None,
    ) -> None:
        """Baris shared, ekstensi form (sesuai brand_line), dan finish lahir bersama request,
        walau isiannya kosong. req.id harus sudah ada (flush)."""
        db.add(RequestSharedDetails(request_id=req.id, **(shared or {})))
        if req.brand_line == BrandLine.yp:
            db.add(RequestYpDetails(request_id=req.id, brand_line=BrandLine.yp, **(yp or {})))
        else:
            db.add(RequestYsDetails(request_id=req.id, brand_line=BrandLine.ys, **(ys or {})))
        db.add(RequestFinish(request_id=req.id, **(finish or {})))

    @staticmethod
    async def checklist_work_types_without_master(
        db: AsyncSession, req: Request, design_type: DesignType,
    ) -> list[WorkType]:
        """Work type yang akan masuk checklist siklus berjalan bila designType diubah, tetapi
        belum punya item master aktif. Checklist tanpa item untuk sebuah work type akan lolos
        gerbang tanpa memeriksanya, jadi perubahan seperti itu harus ditolak."""
        if req.status not in PRE_SUBMIT_STATUSES:
            return []
        revision_round_id, _ = await RequestEventRepository.current_cycle(db, req.id)
        checklist = await current_checklist(db, req.id, revision_round_id)
        if checklist is None:
            return []
        added = await ChecklistRepository.missing_work_types(db, checklist, WORK_TYPES_OF[design_type])
        return await MasterItemRepository.work_types_without_active(db, added)

    @staticmethod
    async def after_design_type_change(db: AsyncSession, req: Request) -> None:
        """designType mengubah syarat 2 prevention_check, dan checklist siklus berjalan
        ikut melebar. Pemanggil wajib sudah mengunci req. Tidak commit."""
        if req.status not in PRE_SUBMIT_STATUSES:
            return
        revision_round_id, _ = await RequestEventRepository.current_cycle(db, req.id)
        checklist = await current_checklist(db, req.id, revision_round_id)
        if checklist is not None:
            await ChecklistRepository.add_missing_work_types(db, checklist, WORK_TYPES_OF[req.design_type])
        await db.flush()
        await apply_prevention_status(db, req)

    @staticmethod
    async def update(db: AsyncSession, req: Request, payload: RequestUpdate) -> Request:
        data = payload.model_dump(exclude_unset=True)
        _apply(req, data, _REQUEST_EDITABLE)
        if "design_type" in data:
            await RequestRepository.after_design_type_change(db, req)
        await db.commit()

        await db.refresh(req)
        return req
    
    @staticmethod
    async def get_shared_details(db: AsyncSession, request_id: str) -> RequestSharedDetails | None:
        return await db.scalar(
            select(RequestSharedDetails).where(RequestSharedDetails.request_id == request_id)
        )

    @staticmethod
    async def update_shared_details(db: AsyncSession, req: Request, payload: SharedDetailsWrite) -> None:
        row = await RequestRepository.get_shared_details(db, req.id)
        if row is None:
            row = RequestSharedDetails(request_id=req.id)
            db.add(row)
        _apply(row, payload.model_dump(exclude_unset=True), _SHARED_EDITABLE)
        await db.commit()

    @staticmethod
    async def update_yp_details(db: AsyncSession, req: Request, payload: YpDetailsWrite) -> None:
        row = await db.scalar(select(RequestYpDetails).where(RequestYpDetails.request_id == req.id))
        if row is None:
            row = RequestYpDetails(request_id=req.id, brand_line=BrandLine.yp)
            db.add(row)
        _apply(row, payload.model_dump(exclude_unset=True), _YP_EDITABLE)
        await db.commit()

    @staticmethod
    async def update_ys_details(db: AsyncSession, req: Request, payload: YsDetailsWrite) -> None:
        row = await db.scalar(select(RequestYsDetails).where(RequestYsDetails.request_id == req.id))
        if row is None:
            row = RequestYsDetails(request_id=req.id, brand_line=BrandLine.ys)
            db.add(row)
        _apply(row, payload.model_dump(exclude_unset=True), _YS_EDITABLE)
        await db.commit()

    @staticmethod
    async def update_finish(db: AsyncSession, req: Request, payload: FinishWrite) -> None:
        row = await db.scalar(select(RequestFinish).where(RequestFinish.request_id == req.id))
        if row is None:
            row = RequestFinish(request_id=req.id)
            db.add(row)
        _apply(row, payload.model_dump(exclude_unset=True), _FINISH_EDITABLE)
        await db.commit()

    @staticmethod
    async def get_conditions(
        db: AsyncSession, work_type: WorkType, request_id: str,
    ) -> CalculationCondition | DrawingCondition | None:
        model = CONDITION_MODEL[work_type]
        return await db.scalar(select(model).where(model.request_id == request_id))

    @staticmethod
    async def create_conditions(
        db: AsyncSession, work_type: WorkType, req: Request,
        payload: CalculationConditionsCreate | DrawingConditionsCreate,
        *,
        commit: bool = True,
    ) -> None:
        db.add(CONDITION_MODEL[work_type](request_id=req.id, **payload.model_dump()))
        if commit:
            await db.commit()
        else:
            await db.flush()

    @staticmethod
    async def update_conditions(
        db: AsyncSession, work_type: WorkType, row: CalculationCondition | DrawingCondition,
        payload: CalculationConditionsUpdate | DrawingConditionsUpdate,
    ) -> None:
        _apply(row, payload.model_dump(exclude_unset=True), _CONDITION_EDITABLE[work_type])
        await db.commit()

    @staticmethod
    async def delete(db: AsyncSession, req: Request) -> None:
        await db.delete(req)
        await db.commit()


# ===== Cover Upload =====
class StagedCoverConflict(Exception):
    """Dua cover-extract dari user yang sama berjalan bersamaan; yang kedua kalah."""


class CoverUploadRepository:

    @staticmethod
    async def replace_staged(
        db: AsyncSession,
        *,
        user_id: str,
        source_kind: CoverSourceKind,
        file_name: str,
        storage_ref: str,
        extracted: dict,
    ) -> tuple[CoverUpload, str | None]:
        """Ganti cover upload staged milik user dengan yang baru, dalam satu transaksi.
        Kembalikan baris baru dan storage_ref lama, yang dibuang pemanggil sesudah commit."""
        old = await db.scalar(
            select(CoverUpload)
            .where(CoverUpload.uploaded_by_user_id == user_id, CoverUpload.request_id.is_(None))
            .with_for_update()
        )
        old_ref = None
        if old is not None:
            old_ref = old.storage_ref
            await db.delete(old)
            # Hapus dulu, supaya baris baru tidak bentrok dengan index staged per user.
            await db.flush()
        row = CoverUpload(
            uploaded_by_user_id=user_id,
            source_kind=source_kind,
            file_name=file_name,
            storage_ref=storage_ref,
            extracted=extracted,
        )
        db.add(row)
        try:
            await db.commit()
        except IntegrityError as exc:
            await db.rollback()
            if "uq_cover_uploads_staged_per_user" in str(exc.orig):
                raise StagedCoverConflict() from exc
            raise
        return row, old_ref

    @staticmethod
    async def get_for_save(db: AsyncSession, cover_upload_id: str) -> CoverUpload | None:
        """Kunci baris sampai transaksi create request selesai. Simpan kedua dengan id yang
        sama menunggu, lalu melihat request_id yang sudah terisi."""
        return await db.scalar(
            select(CoverUpload).where(CoverUpload.id == cover_upload_id).with_for_update()
        )

    @staticmethod
    async def attach(db: AsyncSession, cover: CoverUpload, req: Request, *, uploader_id: str) -> None:
        """Cover menjadi berkas reference request_cover milik request baru, tanpa unggah ulang:
        storage_ref menunjuk file yang sama. Menutup transaksi create request."""
        db.add(RequestFile(
            request_id=req.id,
            uploaded_by_user_id=uploader_id,
            file_role=FileRole.reference,
            ref_kind=RefKind.request_cover,
            file_name=cover.file_name,
            storage_ref=cover.storage_ref,
        ))
        cover.request_id = req.id
        await db.commit()
