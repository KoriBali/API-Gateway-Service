"""Project Tools calculation pole: Hitung dan preview laporan tanpa request dan tanpa
menyimpan apa pun, lalu Simpan satu alur ke request yang sudah ada.

"pole" = perhitungan primary (tiang). Opening ikut dihitung di path yang sama bila isian
memuatnya, atas payload tiang yang sama.
"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import CurrentUser, require_roles
from app.database.models.calculation import CalculationRun, CalculationRunType, PoleKind
from app.database.models.workflow import WorkType
from app.modules.assignment import permissions as assignment_permissions
from app.modules.assignment.repository import AssignmentRepository
from app.modules.calculation import builder, report
from app.modules.calculation.repository import CalculationCaseRepository
from app.database.models.master import PoleStandardType
from app.modules.calculation.routers.runs import (
    calculate_on_engine,
    calculate_openings_on_engine,
    ensure_calculable,
    ensure_openings_calculable,
)
from app.modules.calculation.schemas import CalculateResult
from app.modules.case import permissions as case_permissions
from app.modules.intake.repository import RequestRepository
from app.modules.intake.schemas import CalculationConditionsCreate
from app.modules.project_tools import permissions
from app.modules.project_tools.repository import ProjectToolRepository, catalog_shape, comparable_shape
from app.modules.project_tools.schemas import PoleToolInput, PoleToolSave, PoleToolSaveResult, PoleToolSession
from app.utils.response import success_response

routerPoleTool = APIRouter(prefix="/api/project-tools/calculation/pole", tags=["Project Tools"])

# Hitung dan preview: semua peran. Simpan: hanya pengerja (reviewer dan superadmin tidak
# pernah di-assign, superadmin juga tanpa department).
_TOOL_ROLE = require_roles("superadmin", "admin_department", "drafter_checker", "drafter", "yoshimoto_reviewer")
_SAVE_ROLE = require_roles("admin_department", "drafter_checker", "drafter")



# Ground position tiang custom: semua pilihan yang ada di katalog, karena tidak ada baris
# katalog yang membatasinya. Yang pertama dipakai bila body tidak mengirim groundPosition.
_CUSTOM_GROUND_POSITIONS = tuple(dict.fromkeys(
    choice for choices in builder.GROUND_POSITION_CHOICES.values() for choice in choices
))



# ===== Helper =====
async def _validate_pole_input(db: AsyncSession, data: PoleToolInput):
    """Validasi isian tiang Project Tools. Geometri dari body, jadi pilihan tinggi (bila ada)
    hanya diperiksa sebagai penanda tiang standard dan sumber pilihan ground position.
    Mengembalikan (height atau None untuk custom, ground position, nama material)."""
    height = None
    if data.pole_standard_height_id is not None:
        height = await CalculationCaseRepository.get_height_for_calculation(db, data.pole_standard_height_id)
        if height is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="poleStandardHeightId does not reference an existing pole standard height",
            )
        if height.pole_standard.type != PoleStandardType.taper:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Only taper standard poles can be calculated yet",
            )
        ground_position = builder.resolve_ground_position(height, data.ground_position)
    else:
        requested = data.ground_position or _CUSTOM_GROUND_POSITIONS[0]
        ground_position = requested if requested in _CUSTOM_GROUND_POSITIONS else None
    if ground_position is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"groundPosition {data.ground_position.value} is not available for this pole",
        )

    material_ids = {s.material_id for s in data.step_poles} | {a.material_id for a in data.arms}
    material_names = await CalculationCaseRepository.material_names(db, list(material_ids))
    if material_ids - material_names.keys():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="stepPoles or arms materialId does not reference an existing material",
        )
    return height, ground_position, material_names


async def _prepare(db: AsyncSession, payload: PoleToolSession):
    """Validasi sesi tool dan payload engine. Sama untuk Hitung, preview, dan Simpan.
    Gateway hanya meneruskan geometri body ke Calculation Service; standard dan custom
    menghasilkan payload berbentuk sama. height None = tiang custom."""
    design_standard = await CalculationCaseRepository.get_design_standard(db, payload.conditions.design_standard_id)
    if design_standard is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="designStandardId does not reference an existing design standard"
        )

    height, ground_position, material_names = await _validate_pole_input(db, payload.input)
    # Tanpa height: kelengkapan geometri katalog tidak relevan, geometri dari body.
    ensure_calculable(payload.conditions, design_standard)
    ensure_openings_calculable(payload.input.opening_parts, design_standard, payload.input.step_poles)
    engine_request = builder.build_pole_request(
        design_standard_code=design_standard.code,
        conditions=payload.conditions,
        step_poles=payload.input.step_poles,
        material_names=material_names,
        direct_objects=payload.input.direct_objects,
        overhead_wires=payload.input.overhead_wires,
        arms=payload.input.arms,
        evaluated_positions_m=payload.input.evaluated_positions_m,
    )

    return height, ground_position, design_standard, engine_request


def _input_snapshot(payload: PoleToolSession, engine_request: dict, design_standard, height, ground_position) -> dict:
    """Bentuk input_snapshot run, sama dengan Simpan case."""
    return {
        "engine_request": engine_request,
        "context": builder.build_context(
            conditions=payload.conditions, design_standard=design_standard, height=height,
            ground_position=ground_position, embedment_length_mm=payload.input.embedment_length_mm,
        ),
    }


async def _load_target(db: AsyncSession, actor: CurrentUser, request_id: str, payload: PoleToolSave, *, for_update: bool):
    """Request tujuan yang sudah ada beserta conditions calculation-nya. Diperiksa dua kali:
    sebelum Hitung (tanpa kunci) dan sesudah baris request dikunci, karena status dan
    conditions bisa berubah selama Calculation Service menghitung."""
    req = await case_permissions.load_readable_request(db, request_id, actor, for_update=for_update)
    permissions.ensure_can_save_to(actor, req, WorkType.calculation)
    existing = await RequestRepository.get_conditions(db, WorkType.calculation, req.id)
    permissions.ensure_calculation_conditions_match(existing, payload.conditions)
    return req, existing



# ===== Hitung =====
@routerPoleTool.post("/calculate")
async def calculate_pole(
    payload: PoleToolSession,
    db: AsyncSession = Depends(get_db),
    actor: CurrentUser = Depends(_TOOL_ROLE),
):
    _, _, _, engine_request = await _prepare(db, payload)
    ref = f"pole tool by {actor.id}"
    run_status, _, _, result_display = await calculate_on_engine(engine_request, ref)
    opening_display = None
    if payload.input.opening_parts:
        _, _, _, opening_display = await calculate_openings_on_engine(
            builder.build_opening_request(engine_request, payload.input.opening_parts), ref,
        )
    return success_response(
        data=CalculateResult(status=run_status, display=result_display, opening=opening_display),
        message="Calculation completed",
    )



# ===== Preview laporan =====
@routerPoleTool.post("/report")
async def preview_pole_report(
    payload: PoleToolSession,
    db: AsyncSession = Depends(get_db),
    actor: CurrentUser = Depends(_TOOL_ROLE),
):
    height, ground_position, design_standard, engine_request = await _prepare(db, payload)
    ref = f"pole tool by {actor.id}"
    run_status, _, result_body, _ = await calculate_on_engine(engine_request, ref)
    # Run sementara, tidak pernah ditambahkan ke sesi: formatter laporan membaca bentuk run.
    preview_run = CalculationRun(
        status=run_status,
        input_snapshot=_input_snapshot(payload, engine_request, design_standard, height, ground_position),
        result_snapshot=result_body,
    )
    preview_opening_run = None
    if payload.input.opening_parts:
        opening_status, _, opening_body, _ = await calculate_openings_on_engine(
            builder.build_opening_request(engine_request, payload.input.opening_parts), ref,
        )
        preview_opening_run = CalculationRun(status=opening_status, result_snapshot=opening_body)
    try:
        data = report.format_report(preview_run, preview_opening_run)
    except report.ReportTemplateUnavailable:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "reason": "report_template_unavailable",
                "message": "The design standard has no report template yet",
            },
        )
    # runId dan header null: belum ada run, header diisi sesudah Simpan.
    return success_response(data=data, message="Calculation report preview")



# ===== Simpan satu alur =====
@routerPoleTool.post("/save")
async def save_pole(
    payload: PoleToolSave,
    db: AsyncSession = Depends(get_db),
    actor: CurrentUser = Depends(_SAVE_ROLE),
):
    # Case menyimpan salinan katalog pilihan tinggi (save_input), jadi Simpan baru menerima
    # tiang standard dengan geometri katalog yang tidak diubah. Tiang custom dan geometri yang
    # diubah belum bisa disimpan ke case.
    if payload.input.pole_standard_height_id is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "reason": "custom_pole_not_savable",
                "message": "A custom pole cannot be saved to a request yet; send poleStandardHeightId",
            },
        )

    # Periksa dulu, tanpa kunci.
    await _load_target(db, actor, payload.request_id, payload, for_update=False)
    height, ground_position, design_standard, engine_request = await _prepare(db, payload)
    expected_catalog = catalog_shape(height, height.step_poles)
    if comparable_shape(catalog_shape(payload.input, payload.input.step_poles)) != comparable_shape(expected_catalog):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "reason": "geometry_not_catalog",
                "message": "Only the unchanged catalog geometry of the pole height can be saved yet; "
                           "stepPoles or evaluatedPositionsM differ from the catalog",
            },
        )

    # Hitung, tanpa kunci. Gagal = tidak ada yang tersimpan (422 / 503), termasuk opening.
    ref = f"pole tool save by {actor.id}"
    run_status, utilization_ratio, result_body, _ = await calculate_on_engine(engine_request, ref)
    opening_request = None
    if payload.input.opening_parts:
        opening_request = builder.build_opening_request(engine_request, payload.input.opening_parts)
        opening_status, opening_ratio, opening_body, _ = await calculate_openings_on_engine(opening_request, ref)

    # Tulis dalam SATU transaksi. Repository dipanggil commit=False; create_run
    # di akhir yang commit. Penolakan di bagian ini membuang semua tulisan (sesi ditutup
    # tanpa commit).
    req, existing_conditions = await _load_target(db, actor, payload.request_id, payload, for_update=True)
    assignment_created = not await AssignmentRepository.has_active(db, req.id, actor.id, WorkType.calculation)
    if assignment_created:
        await assignment_permissions.ensure_assignable(
            db, department_id=req.responsible_department_id, design_type=req.design_type,
            assignee_user_id=actor.id, work_type=WorkType.calculation,
        )
        await AssignmentRepository.create(
            db, request_id=req.id, assignee_user_id=actor.id, work_type=WorkType.calculation,
            assigned_by_user_id=actor.id, commit=False,
        )

    conditions_created = existing_conditions is None
    if conditions_created:
        await RequestRepository.create_conditions(
            db, WorkType.calculation, req,
            CalculationConditionsCreate(**payload.conditions.model_dump()), commit=False,
        )

    title = payload.case.title or req.subject
    if not title:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="title is required because the request has no subject",
        )
    case = await CalculationCaseRepository.create(
        db, req, owner_user_id=actor.id,
        data={"title": title, "case_label": payload.case.case_label, "pole_kind": PoleKind.standard},
        commit=False,
    )
    await CalculationCaseRepository.save_input(db, case, height, payload.input, ground_position, commit=False)

    # Katalog harus sama dengan yang dipakai menghitung di atas (run = yang dilihat user).
    if await ProjectToolRepository.fresh_catalog_shape(db, height.id) != expected_catalog:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "reason": "catalog_changed",
                "message": "The pole catalog changed after the calculation; calculate and save again",
            },
        )

    request_id, case_id = req.id, case.id
    input_snapshot = _input_snapshot(payload, engine_request, design_standard, height, ground_position)
    # Run terakhir yang ditulis menutup seluruh transaksi Simpan (commit).
    run = await CalculationCaseRepository.create_run(
        db, case_id=case_id, run_by_user_id=actor.id, status=run_status,
        utilization_ratio=utilization_ratio, input_snapshot=input_snapshot,
        result_snapshot=result_body, error_snapshot=None, commit=opening_request is None,
    )
    opening_run = None
    if opening_request is not None:
        opening_run = await CalculationCaseRepository.create_run(
            db, case_id=case_id, run_by_user_id=actor.id, status=opening_status,
            utilization_ratio=opening_ratio,
            input_snapshot={"engine_request": opening_request, "context": input_snapshot["context"]},
            result_snapshot=opening_body, error_snapshot=None,
            run_type=CalculationRunType.opening, parent_run_id=run.id,
        )

    saved = await RequestRepository.get_by_id(db, request_id)
    return success_response(
        data=PoleToolSaveResult(
            request_id=request_id,
            request_status=saved.status,
            assignment_created=assignment_created,
            conditions_created=conditions_created,
            case_id=case_id,
            run_id=run.id,
            run_status=run.status,
            opening_run_id=opening_run.id if opening_run is not None else None,
            opening_run_status=opening_run.status if opening_run is not None else None,
        ),
        status_code=status.HTTP_201_CREATED,
        message="Project tool saved to request",
    )
