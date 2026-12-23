from dataclasses import dataclass

from fastapi import APIRouter, Depends, HTTPException, status
from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import CurrentUser, require_roles
from app.utils.response import success_response
from app.modules.intake.repository import RequestRepository
from app.modules.case import permissions as case_permissions
from app.modules.calculation import builder, display, report
from app.modules.calculation.repository import CalculationCaseRepository, ReportHeaderRepository
from app.modules.calculation.routers.cases import case_detail
from app.modules.calculation.schemas import (
    BaseplateRunRead,
    CalculateResult,
    CalculationInput,
    CalculationRunContext,
    CalculationRunRead,
    CalculationSaveResult,
    FoundationCaissonRunRead,
    OpeningRunRead,
    ReportHeaderRead,
    RunNotCreated,
)
from app.services.calculation import (
    OPENING_PART_CALCULATE_PATH,
    POLE_CALCULATE_PATH,
    STRUCTURE_CALCULATE_PATH,
    EngineUnavailable,
    get_engine_version,
    post_engine,
)
from app.database.models.calculation import CalculationRunType, PoleKind, StatusCalculationRun
from app.database.models.master import PoleStandardType
from app.database.models.workflow import WorkType

routerCalculationRun = APIRouter(prefix="/api/requests", tags=["Calculation"])

_READ_ROLE = require_roles("superadmin", "admin_department", "drafter_checker", "drafter")
# Hitung: semua peran pengerja yang boleh membaca case, tidak harus owner.
_WORKER_ROLE = require_roles("admin_department", "drafter_checker", "drafter")



# ===== Helper =====
async def _load_case(db: AsyncSession, request_id: str, case_id: str, actor: CurrentUser, *, for_update: bool = False):
    await case_permissions.load_readable_request(db, request_id, actor)
    case = await CalculationCaseRepository.get_in_request(db, request_id, case_id, for_update=for_update)
    if case is None:
        raise case_permissions.case_not_found()
    return case


async def validate_pole_input(db: AsyncSession, payload: CalculationInput):
    """Validasi isian tiang standard yang tidak bergantung pada case: pilihan tinggi taper,
    material lengan, ground position. Dipakai Hitung/Simpan case dan Project Tools.
    Mengambilkan juga nama material step pole katalog dan arm (satu query), untuk menyusun payload engine tanpa membaca material lagi"""
    height = await CalculationCaseRepository.get_height_for_calculation(db, payload.pole_standard_height_id)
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
    
    arm_material_ids = {arm.material_id for arm in payload.arms}
    material_names = await CalculationCaseRepository.material_names(
        db, [s.material_id for s in height.step_poles] + list(arm_material_ids),
    )
    if arm_material_ids - material_names.keys():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="arms materialId does not reference an existing material",
        )

    ground_position = builder.resolve_ground_position(height, payload.ground_position)
    if ground_position is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"groundPosition {payload.ground_position.value} is not available for this pole standard height",
        )
    return height, ground_position, material_names


async def _load_calculation_inputs(db: AsyncSession, case, payload: CalculationInput):
    """Validasi bersama Hitung dan Simpan. Gagal di sini = tidak ada yang disimpan."""
    if case.pole_kind != PoleKind.standard:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only standard poles can be calculated yet",
        )
    height, ground_position, material_names = await validate_pole_input(db, payload)
    conditions = await RequestRepository.get_conditions(db, WorkType.calculation, case.request_id)
    design_standard = await CalculationCaseRepository.get_design_standard(db, conditions.design_standard_id)
    ensure_openings_calculable(payload.opening_parts, design_standard, height.step_poles)
    return height, ground_position, material_names, conditions, design_standard


def ensure_calculable(conditions, design_standard, height=None) -> None:
    """Prasyarat menghitung sebagai penolakan 409. Simpan case memakai run_skip_reason langsung,
    karena di sana input tetap disimpan walau run tidak dibuat.
    height None = geometri dari body (Project Tools): hanya prasyarat kondisi yang diperiksa."""
    reason = (
        builder.conditions_skip_reason(conditions, design_standard)
        if height is None
        else builder.run_skip_reason(conditions, design_standard, height)
    )
    if reason is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"reason": reason.value, "message": builder.RUN_SKIP_MESSAGES[reason]},
        )


def ensure_openings_calculable(opening_parts, design_standard, step_poles) -> None:
    """Opening hanya untuk design standard yang punya perhitungan opening, dan harus berada
    di dalam tiang. design_standard None (kondisi belum ada) tidak diperiksa: tidak ada run.
    Aturan yang bergantung diameter tiang di tinggi opening diperiksa Calculation Service."""
    if not opening_parts:
        return
    if design_standard is not None and design_standard.code not in builder.OPENING_DESIGN_STANDARDS:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "reason": "opening_not_calculable",
                "message": "Opening parts cannot be calculated for this design standard yet",
            },
        )
    problem = builder.opening_height_problem(opening_parts, step_poles)
    if problem is not None:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=problem)


def ensure_baseplates_calculable(baseplates, design_standard) -> None:
    """Baseplate hanya untuk design standard yang punya perhitungan baseplate."""
    if baseplates and design_standard.code not in builder.BASEPLATE_DESIGN_STANDARDS:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "reason": "baseplate_not_calculable",
                "message": "Baseplates cannot be calculated for this design standard yet",
            },
        )


def ensure_foundation_caissons_calculable(foundation_caissons, design_standard) -> None:
    """Foundation caisson hanya untuk design standard yang punya perhitungannya."""
    if foundation_caissons and design_standard.code not in builder.FOUNDATION_CAISSON_DESIGN_STANDARDS:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "reason": "foundation_caisson_not_calculable",
                "message": "Foundation caissons cannot be calculated for this design standard yet",
            },
        )


async def ensure_case_flow_editable(db: AsyncSession, case) -> None:
    """Hitung dan Simpan case belum menerima opening Smart, baseplate, dan foundation caisson.
    Case yang memuatnya (hasil Simpan Project Tools) hanya bisa dibaca, supaya isian itu tidak
    hilang tertimpa."""
    if await CalculationCaseRepository.has_project_tool_components(db, case.id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "reason": "case_has_project_tool_components",
                "message": "This case has smart openings, baseplates, or foundation caissons saved from "
                           "Project Tools; it can only be read here",
            },
        )


def catalog_pole_request(*, conditions, design_standard, height, payload: CalculationInput, material_names) -> dict:
    """Payload engine untuk Hitung tanpa salinan case: geometri dibaca dari katalog saat itu juga.
    material_names = hasil validate_pole_input untuk height dan payload yang sama"""
    return builder.build_pole_request(
        design_standard_code=design_standard.code,
        conditions=conditions,
        step_poles=height.step_poles,
        material_names=material_names,
        direct_objects=payload.direct_objects,
        overhead_wires=payload.overhead_wires,
        arms=payload.arms,
        evaluated_positions_m=height.evaluated_positions_m,
    )


async def calculate_on_engine(engine_request: dict, ref: str):
    """Hitung di Calculation Service tanpa menyimpan apa pun.
    Mengembalikan (status run, utilization_ratio, jawaban mentah, tampilan hasil).
    Engine menolak: 422 engine_rejected. Engine tidak tersedia atau jawaban tidak dikenali: 503."""
    try:
        response = await post_engine(POLE_CALCULATE_PATH, engine_request)
        if response.status_code == 422:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"reason": "engine_rejected", "engineResponse": response.body},
            )
        run_status, utilization_ratio = builder.read_summary(response.body)
        result_display = display.format_display(response.body)
    except (EngineUnavailable, KeyError, TypeError, ValueError) as e:
        logger.error(f"Calculate failed for {ref}: {e!r}")
        reason = builder.RunSkipReason.engine_unavailable
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"reason": reason.value, "message": builder.RUN_SKIP_MESSAGES[reason]},
        )
    return run_status, utilization_ratio, response.body, result_display


async def calculate_openings_on_engine(opening_request: dict, ref: str):
    """Hitung opening di Calculation Service tanpa menyimpan apa pun.
    Mengembalikan (status run opening, utilization_ratio, jawaban mentah, tampilan hasil).
    Engine menolak: 422 opening_engine_rejected. Engine tidak tersedia atau jawaban tidak dikenali: 503."""
    try:
        response = await post_engine(OPENING_PART_CALCULATE_PATH, opening_request)
        if response.status_code == 422:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"reason": "opening_engine_rejected", "engineResponse": response.body},
            )
        opening_status, utilization_ratio = builder.read_opening_summary(response.body)
        opening_display = display.format_opening_display(response.body)
    except (EngineUnavailable, KeyError, TypeError, ValueError) as e:
        logger.error(f"Opening calculate failed for {ref}: {e!r}")
        reason = builder.RunSkipReason.engine_unavailable
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"reason": reason.value, "message": builder.RUN_SKIP_MESSAGES[reason]},
        )
    return opening_status, utilization_ratio, response.body, opening_display


@dataclass
class EngineRun:
    """Satu bagian hasil Calculation Service yang siap ditulis sebagai run."""
    status: StatusCalculationRun
    utilization_ratio: float
    # Berbentuk sama dengan jawaban endpoint bagian itu ({"success", "data"}).
    result_body: dict


@dataclass
class StructureCalculation:
    """Hasil satu panggilan structure: tampilan Hitung dan bahan run per bagian."""
    result: CalculateResult
    pole: EngineRun
    opening: EngineRun | None
    baseplate: EngineRun | None
    foundation_caisson: EngineRun | None


async def calculate_structure_on_engine(structure_request: dict, ref: str) -> StructureCalculation:
    """Hitung tiang, opening, baseplate, dan foundation caisson dalam satu panggilan tanpa
    menyimpan apa pun. All or nothing: satu bagian ditolak = 422 engine_rejected, dengan path
    error tiang tanpa awalan pole_request. (sama dengan POST /api/pole/calculate). Engine tidak
    tersedia atau jawaban tidak dikenali: 503."""
    try:
        response = await post_engine(STRUCTURE_CALCULATE_PATH, structure_request)
        if response.status_code == 422:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={
                    "reason": "engine_rejected",
                    "engineResponse": builder.strip_pole_error_prefix(response.body),
                },
            )
        pole_body, opening_body, baseplate_body, caisson_body = builder.split_structure_response(
            response.body
        )
        pole = EngineRun(*builder.read_summary(pole_body), pole_body)
        opening = (
            EngineRun(*builder.read_opening_summary(opening_body), opening_body)
            if opening_body is not None else None
        )
        baseplate = (
            EngineRun(*builder.read_baseplate_summary(baseplate_body), baseplate_body)
            if baseplate_body is not None else None
        )
        foundation_caisson = (
            EngineRun(*builder.read_foundation_caisson_summary(caisson_body), caisson_body)
            if caisson_body is not None else None
        )
        result = CalculateResult(
            status=pole.status,
            display=display.format_display(pole_body),
            opening=display.format_opening_display(opening_body) if opening is not None else None,
            baseplate=display.format_baseplate_display(baseplate_body) if baseplate is not None else None,
            foundation_caisson=(
                display.format_foundation_caisson_display(caisson_body)
                if foundation_caisson is not None else None
            ),
            overall=display.format_overall_display(response.body),
        )
    except (EngineUnavailable, KeyError, TypeError, ValueError) as e:
        logger.error(f"Structure calculate failed for {ref}: {e!r}")
        reason = builder.RunSkipReason.engine_unavailable
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"reason": reason.value, "message": builder.RUN_SKIP_MESSAGES[reason]},
        )
    return StructureCalculation(
        result=result,
        pole=pole,
        opening=opening,
        baseplate=baseplate,
        foundation_caisson=foundation_caisson,
    )


def _opening_run_read(run) -> OpeningRunRead:
    return OpeningRunRead(
        id=run.id,
        status=run.status,
        utilization_ratio=run.utilization_ratio,
        display=display.format_opening_display(run.result_snapshot) if run.result_snapshot is not None else None,
        error_snapshot=run.error_snapshot,
    )


def _baseplate_run_read(run) -> BaseplateRunRead:
    return BaseplateRunRead(
        id=run.id,
        status=run.status,
        utilization_ratio=run.utilization_ratio,
        display=display.format_baseplate_display(run.result_snapshot) if run.result_snapshot is not None else None,
        error_snapshot=run.error_snapshot,
    )


def _foundation_caisson_run_read(run) -> FoundationCaissonRunRead:
    return FoundationCaissonRunRead(
        id=run.id,
        status=run.status,
        utilization_ratio=run.utilization_ratio,
        display=(
            display.format_foundation_caisson_display(run.result_snapshot)
            if run.result_snapshot is not None else None
        ),
        error_snapshot=run.error_snapshot,
    )


def _run_read(
    run, stale_causes: list[str], opening_run=None, baseplate_run=None, foundation_caisson_run=None,
) -> CalculationRunRead:
    """Run beserta tampilan hasilnya, disusun saat dibaca. Snapshot mentah tidak dikirim."""
    return CalculationRunRead(
        id=run.id,
        status=run.status,
        utilization_ratio=run.utilization_ratio,
        run_at=run.run_at,
        run_by_user_id=run.run_by_user_id,
        context=CalculationRunContext.model_validate(run.input_snapshot["context"]),
        display=display.format_display(run.result_snapshot) if run.result_snapshot is not None else None,
        error_snapshot=run.error_snapshot,
        stale_causes=stale_causes,
        opening_run=_opening_run_read(opening_run) if opening_run is not None else None,
        baseplate_run=_baseplate_run_read(baseplate_run) if baseplate_run is not None else None,
        foundation_caisson_run=(
            _foundation_caisson_run_read(foundation_caisson_run)
            if foundation_caisson_run is not None else None
        ),
    )



# ===== Hitung: tanpa menulis apa pun =====
@routerCalculationRun.post("/{request_id}/calculation-cases/{case_id}/calculate")
async def calculate_case(
    request_id: str,
    case_id: str,
    payload: CalculationInput,
    db: AsyncSession = Depends(get_db),
    actor: CurrentUser = Depends(_WORKER_ROLE),
):
    case = await _load_case(db, request_id, case_id, actor)
    await ensure_case_flow_editable(db, case)
    # Ground position dan panjang tanam divalidasi tetapi tidak dipakai: tidak dikirim ke engine.
    height, _, material_names,conditions, design_standard = await _load_calculation_inputs(db, case, payload)
    ensure_calculable(conditions, design_standard, height)

    # Belum ada salinan untuk Hitung: geometri dibaca dari katalog saat itu juga.
    engine_request = catalog_pole_request(
        conditions=conditions, design_standard=design_standard, height=height, payload=payload, material_names=material_names
    )
    run_status, _, _, result_display = await calculate_on_engine(engine_request, f"case {case.id}")
    opening_display = None
    if payload.opening_parts:
        _, _, _, opening_display = await calculate_openings_on_engine(
            builder.build_opening_request(engine_request, payload.opening_parts), f"case {case.id}",
        )

    return success_response(
        data=CalculateResult(status=run_status, display=result_display, opening=opening_display),
        message="Calculation completed",
    )



# ===== Simpan: input tersimpan, lalu run baru =====
@routerCalculationRun.post("/{request_id}/calculation-cases/{case_id}/runs")
async def save_and_run(
    request_id: str,
    case_id: str,
    payload: CalculationInput,
    db: AsyncSession = Depends(get_db),
    actor: CurrentUser = Depends(_WORKER_ROLE),
):
    case = await _load_case(db, request_id, case_id, actor, for_update=True)
    case_permissions.ensure_owner(actor, case)
    await ensure_case_flow_editable(db, case)
    height, ground_position, _, conditions, design_standard = await _load_calculation_inputs(db, case, payload)

    # Transaksi 1: input. Tetap tersimpan apa pun hasil perhitungannya.
    await CalculationCaseRepository.save_input(db, case, height, payload, ground_position)
    # Dibaca ulang untuk menyusun payload engine, tidak dikirim ke frontend.
    detail = await case_detail(db, case.id)

    def not_created(reason: builder.RunSkipReason):
        return success_response(
            data=CalculationSaveResult(
                run_not_created=RunNotCreated(reason=reason.value, message=builder.RUN_SKIP_MESSAGES[reason]),
            ),
            message="Calculation input saved; no run was created",
        )

    reason = builder.run_skip_reason(conditions, design_standard, height)
    if reason is not None:
        return not_created(reason)

    # Payload disusun ulang dari data yang baru disimpan, bukan dari body.
    engine_request = builder.build_pole_request(
        design_standard_code=design_standard.code,
        conditions=conditions,
        step_poles=detail.step_poles,
        material_names=await CalculationCaseRepository.material_names(
            db, [s.material_id for s in detail.step_poles] + [a.material_id for a in detail.arms],
        ),
        direct_objects=detail.direct_objects,
        overhead_wires=detail.overhead_wires,
        arms=detail.arms,
        evaluated_positions_m=detail.evaluated_positions_m,
    )

    input_snapshot = {
        "engine_request": engine_request,
        "context": builder.build_context(
            conditions=conditions, design_standard=design_standard, height=height,
            ground_position=ground_position, embedment_length_mm=payload.embedment_length_mm,
            engine_version=await get_engine_version(),
        ),
    }

    # Opening dihitung atas payload tiang yang sama, kecuali run tiang ditolak.
    opening_request = None
    try:
        response = await post_engine(POLE_CALCULATE_PATH, engine_request)
        if response.status_code == 422:
            run_status, utilization_ratio, result_snapshot = StatusCalculationRun.failed, None, None
            error_snapshot = {"status_code": 422, "body": response.body}
        else:
            run_status, utilization_ratio = builder.read_summary(response.body)
            result_snapshot, error_snapshot = response.body, None

        if detail.opening_parts and run_status != StatusCalculationRun.failed:
            opening_request = builder.build_opening_request(engine_request, detail.opening_parts)
            response = await post_engine(OPENING_PART_CALCULATE_PATH, opening_request)
            if response.status_code == 422:
                opening_status, opening_ratio, opening_result = StatusCalculationRun.failed, None, None
                opening_error = {"status_code": 422, "body": response.body}
            else:
                opening_status, opening_ratio = builder.read_opening_summary(response.body)
                opening_result, opening_error = response.body, None
    except (EngineUnavailable, KeyError, TypeError, ValueError) as e:
        logger.error(f"Run not created for case {case.id}: {e!r}")
        return not_created(builder.RunSkipReason.engine_unavailable)

    # Transaksi 2: run immutable. Run tiang dan run opening-nya ditulis bersama.
    run = await CalculationCaseRepository.create_run(
        db, case_id=case.id, run_by_user_id=actor.id, status=run_status,
        utilization_ratio=utilization_ratio, input_snapshot=input_snapshot,
        result_snapshot=result_snapshot, error_snapshot=error_snapshot,
        commit=opening_request is None,
    )
    opening_run = None
    if opening_request is not None:
        opening_run = await CalculationCaseRepository.create_run(
            db, case_id=case.id, run_by_user_id=actor.id, status=opening_status,
            utilization_ratio=opening_ratio,
            input_snapshot={"engine_request": opening_request, "context": input_snapshot["context"]},
            result_snapshot=opening_result, error_snapshot=opening_error,
            run_type=CalculationRunType.opening, parent_run_id=run.id,
        )

    return success_response(
        data=CalculationSaveResult(
            run_id=run.id,
            status=run.status,
            opening_run_id=opening_run.id if opening_run is not None else None,
            opening_status=opening_run.status if opening_run is not None else None,
        ),
        status_code=status.HTTP_201_CREATED,
        message="Calculation input saved and run created",
    )



# ===== Run terbaru =====
# Isian bentuk form dibaca dari GET .../calculation-cases/{caseId}. Endpoint ini hanya hasil.
@routerCalculationRun.get("/{request_id}/calculation-cases/{case_id}/runs")
async def get_latest_run(
    request_id: str,
    case_id: str,
    db: AsyncSession = Depends(get_db),
    actor: CurrentUser = Depends(_READ_ROLE),
):
    case = await _load_case(db, request_id, case_id, actor)
    run = await CalculationCaseRepository.latest_run(db, case.id)
    if run is None:
        return success_response(data=None, message="The case has no calculation run yet")
    conditions = await RequestRepository.get_conditions(db, WorkType.calculation, case.request_id)
    opening_run = await CalculationCaseRepository.opening_run_of(db, run.id)
    baseplate_run = await CalculationCaseRepository.baseplate_run_of(db, run.id)
    foundation_caisson_run = await CalculationCaseRepository.foundation_caisson_run_of(db, run.id)
    return success_response(
        data=_run_read(
            run,
            builder.run_stale_causes(case, run, conditions),
            opening_run,
            baseplate_run,
            foundation_caisson_run,
        ),
        message="Latest calculation run retrieved",
    )



# ===== Data laporan =====
# Selalu dari run terbaru, dan hanya bila run itu masih menggambarkan isian dan kondisi
# yang tersimpan. Tidak mundur ke run lama.
@routerCalculationRun.get("/{request_id}/calculation-cases/{case_id}/report")
async def get_case_report(
    request_id: str,
    case_id: str,
    db: AsyncSession = Depends(get_db),
    actor: CurrentUser = Depends(_READ_ROLE),
):
    case = await _load_case(db, request_id, case_id, actor)
    run = await CalculationCaseRepository.latest_run(db, case.id)
    if run is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"reason": "no_run", "message": "The case has no calculation run yet"},
        )
    conditions = await RequestRepository.get_conditions(db, WorkType.calculation, case.request_id)
    causes = builder.run_stale_causes(case, run, conditions)
    if causes:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "reason": "run_stale",
                "message": "The latest run no longer matches the saved input; save the calculation again",
                "causes": causes,
                "runId": run.id,
            },
        )
    if run.status == StatusCalculationRun.failed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"reason": "run_failed", "message": "A failed run has no report"},
        )
    opening_run = await CalculationCaseRepository.opening_run_of(db, run.id)
    if opening_run is not None and opening_run.status == StatusCalculationRun.failed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "reason": "opening_run_failed",
                "message": "The opening calculation of the latest run failed; fix the opening parts and save again",
            },
        )
    baseplate_run = await CalculationCaseRepository.baseplate_run_of(db, run.id)
    if baseplate_run is not None and baseplate_run.status == StatusCalculationRun.failed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "reason": "baseplate_run_failed",
                "message": "The baseplate calculation of the latest run failed; fix the baseplates and save again",
            },
        )
    foundation_caisson_run = await CalculationCaseRepository.foundation_caisson_run_of(db, run.id)
    if foundation_caisson_run is not None and foundation_caisson_run.status == StatusCalculationRun.failed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "reason": "foundation_caisson_run_failed",
                "message": "The foundation caisson calculation of the latest run failed; "
                           "fix the foundation caissons and save again",
            },
        )
    try:
        data = report.format_report(run, opening_run, baseplate_run, foundation_caisson_run)
    except report.ReportTemplateUnavailable:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "reason": "report_template_unavailable",
                "message": "The design standard of this run has no report template yet",
            },
        )
    header = await ReportHeaderRepository.get(db, case.id)
    data.header = ReportHeaderRead.model_validate(header) if header is not None else None
    return success_response(data=data, message="Calculation report retrieved")
