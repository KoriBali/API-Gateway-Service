"""Formatter laporan: data laporan sebuah run menurut template design standard-nya.

Template dipilih dari design standard yang tercatat di input_snapshot run, bukan
dari kondisi request saat ini dan bukan dari tipe tiang, supaya laporan run lama
tidak berganti template. Preview di frontend dan file final memakai keluaran yang
sama. Nilai diambil apa adanya dari result_snapshot (sudah dibulatkan Calculation
Service); formatter hanya memilih dan menyusun.
"""
from collections.abc import Callable

from app.database.models.calculation import CalculationRun, PoleKind
from app.database.models.calculation_object import CalculationBasePlateType, OpeningPartType
from app.modules.calculation import builder
from app.modules.calculation.display import check_status
from app.modules.calculation.schemas import (
    CalculationReport,
    ReportDirectObject,
    ReportFoundationLoads,
    ReportGeometry,
    ReportLoadRow,
    ReportOverallCheck,
    ReportSection,
    ReportSpecification,
    ReportStepPole,
    ReportArm,
    ReportArmLoad,
    ReportArmObject,
    ReportArmResult,
    ReportOverheadWire,
    ReportOverheadWireResult,
    OpeningDisplayGoverning,
    BaseplateDisplayGoverning,
    FoundationCaissonDisplayGoverning,
    ReportBaseplateSummary,
    ReportBoxOpeningPart,
    ReportFoundationCaisson,
    ReportFoundationCaissonSummary,
    ReportOpeningSummary,
    ReportRoundBaseplate,
    ReportRTypeOpeningPart,
    ReportSmartOpeningPart,
    ReportSquare4RibBaseplate,
    ReportSquare8RibBaseplate,
    NewJilArm,
    NewJilCheck,
    NewJilConditions,
    NewJilDirectionGroup,
    NewJilLoadRow,
    NewJilOverheadWire,
    NewJilPoleSpecification,
    NewJilReport,
    NewJilSection,
    NewJilWindCase,
)



class ReportTemplateUnavailable(Exception):
    """Design standard run belum punya template laporan."""


# ===== Geometri yang dihitung (semua template) =====
# Kebalikan builder: nama jenis Calculation Service kembali ke enum gateway.
_POLE_TYPES = {name: kind for kind, name in builder.ENGINE_POLE_TYPES.items()}
_OBJECT_KINDS = {name: kind for kind, name in builder.ENGINE_OBJECT_TYPES.items()}


def _step_pole(pole: dict) -> ReportStepPole:
    # kolom lower/upper selalu ada, upper null untuk straight.
    return ReportStepPole(
        name=pole["name"],
        pole_type=_POLE_TYPES[pole["pole_type"]],
        material_name=pole["material"],
        top_elevation_m=pole["top_elevation_m"],
        diameter_lower_mm=pole["diameter_lower_mm"],
        diameter_upper_mm=pole["diameter_upper_mm"],
        thickness_lower_mm=pole["thickness_lower_mm"],
        thickness_upper_mm=pole["thickness_upper_mm"],
    )


def _direct_object(obj: dict) -> ReportDirectObject:
    return ReportDirectObject(
        name=obj["name"],
        object_kind=_OBJECT_KINDS[obj["object_type"]],
        front_area_m2=obj["front_area_m2"],
        side_area_m2=obj.get("side_area_m2"),
        fixed_angle_deg=obj.get("fixed_angle_deg"),
        mass_per_unit_kg=obj["mass_per_unit_kg"],
        elevation_m=obj["elevation_m"],
        base_wind_coefficient=obj["base_wind_coefficient"],
        quantity=obj["quantity"],
    )
    

def _arm_object(obj: dict) -> ReportArmObject:
    return ReportArmObject.model_validate({**obj, "object_kind": _OBJECT_KINDS[obj["object_type"]]})


def _arm(arm: dict) -> ReportArm:
    return ReportArm.model_validate({
        **arm,
        "material_name": arm["material"],
        "objects": [_arm_object(o) for o in arm["objects"]],
    })


def _geometry(run: CalculationRun) -> ReportGeometry:
    """Dari payload yang benar-benar dikirim ke Calculation Service, supaya laporan
    menggambarkan run ini walau case sudah disimpan ulang dengan tinggi lain."""
    engine_request = run.input_snapshot["engine_request"]
    context = run.input_snapshot["context"]
    return ReportGeometry(
        # Run sebelum kunci pole_kind ada selalu standard.
        pole_kind=context.get("pole_kind", PoleKind.standard.value),
        pole_standard_name=context["pole_standard_name"],
        pole_standard_height=context["pole_standard_height"],
        ground_position=context["ground_position"],
        gl_elevation_m=context["gl_elevation_m"],
        # Run sebelum kolom ini ada tidak membawa kuncinya.
        embedment_length_mm=context.get("embedment_length_mm"),
        step_poles=[_step_pole(p) for p in engine_request["poles"]],
        direct_objects=[_direct_object(o) for o in engine_request["direct_objects"]],
        overhead_wires=[ReportOverheadWire.model_validate(w) for w in engine_request["overhead_wires"]],
        arms=[_arm(a) for a in engine_request["arms"]],
    )

# ===== Design standard 3 (Old Lighting Pole) =====
OLD_LIGHTING_POLE_TEMPLATE = "old_lighting_pole"
# Laporan Old Lighting Pole memakai arah angin lurus. Gateway tidak meminta arah miring.
OLD_LIGHTING_POLE_WIND_CASE = "STRAIGHT"
OLD_LIGHTING_POLE_CHECK = "pole_bending"
OLD_LIGHTING_POLE_ARM_CHECK = "arm_bending"


def _by_key(rows: list[dict], key: str, value: str) -> dict:
    for row in rows:
        if row[key] == value:
            return row
    raise ValueError(f"Calculation Service response has no {key} {value}")


def _report_wind_case(rows: list[dict] | None) -> dict:
    """Nilai pada wind case laporan, atau {} bila run lama belum membawanya."""
    for row in rows or []:
        if row["code"] == OLD_LIGHTING_POLE_WIND_CASE:
            return row
    return {}


def _load_row(row: dict) -> ReportLoadRow:
    # kind dari Calculation Service (ARM, DIRECT_OBJECT, ...) ditulis huruf kecil.
    return ReportLoadRow.model_validate({**row, "kind": row["kind"].lower()})


def _pole_specification(pole: dict) -> ReportSpecification:
    return ReportSpecification.model_validate({
        **pole,
        "component": "pole",
        "pole_type": _POLE_TYPES[pole["pole_type"]],
        "material_name": pole["material"],
    })


def _arm_specification(arm: dict, sent: dict) -> ReportSpecification:
    # Ukuran dan material dari payload; nilai penampang dari jawaban Calculation Service.
    specification = arm["specification"]
    return ReportSpecification(
        component="arm",
        name=arm["name"],
        material_name=sent["material"],
        diameter_mm=sent["diameter_mm"],
        thickness_mm=sent["thickness_mm"],
        cross_section_area_cm2=specification["section_area_cm2"],
        moment_of_inertia_cm4=specification["moment_of_inertia_cm4"],
        radius_of_gyration_cm=specification["radius_of_gyration_cm"],
        unit_weight_kg_m=specification["unit_weight_kg_m"],
    )


def _specifications(run: CalculationRun) -> list[ReportSpecification]:
    """Lengan lalu step pole; di dalam kelompok urutan apa adanya dari Calculation Service."""
    data = run.result_snapshot["data"]
    sent_arms = {a["name"]: a for a in run.input_snapshot["engine_request"]["arms"]}
    return [_arm_specification(a, sent_arms[a["name"]]) for a in data["arms"]] + [
        _pole_specification(p) for p in data["pole_sections"]
    ]


def _old_lighting_pole_section(position: dict) -> ReportSection:
    section = position["section"]
    wind_case = _by_key(position["wind_cases"], "code", OLD_LIGHTING_POLE_WIND_CASE)
    totals = wind_case["totals"]
    check = _by_key(wind_case["checks"], "check", OLD_LIGHTING_POLE_CHECK)
    return ReportSection(
        evaluated_position_m=position["evaluated_position_m"],
        pole_name=position["pole_name"],
        material_name=section["material"],
        diameter_mm=section["diameter_mm"],
        thickness_mm=section["thickness_mm"],
        section_modulus_cm3=section["section_modulus_cm3"],
        # Urutan baris apa adanya dari Calculation Service.
        rows=[_load_row(r) for r in wind_case["load_rows"]],
        vertical_load_n=position["vertical_fix_load_n"],
        wind_load_n=totals["wind_load_n"],
        arm_wind_load_n=totals.get("arm_wind_load_n"),
        wind_tension_n=totals["wind_tension_n"],
        horizontal_load_n=totals["resultant_horizontal_load_n"],
        arm_fix_load_moment_nm=totals["arm_fix_load_moment_nm"],
        arm_fix_load_moment_x_nm=totals.get("arm_fix_load_moment_x_nm"),
        arm_fix_load_moment_y_nm=totals.get("arm_fix_load_moment_y_nm"),
        wind_tension_moment_x_nm=totals.get("wind_tension_moment_x_nm"),
        wind_tension_moment_y_nm=totals.get("wind_tension_moment_y_nm"),
        ordinary_wind_moment_nm=totals.get("ordinary_wind_moment_nm"),
        wire_tension_moment_nm=totals.get("wire_tension_moment_nm"),
        combined_moment_x_nm=totals["combined_moment_x_nm"],
        combined_moment_y_nm=totals["combined_moment_y_nm"],
        bending_moment_nm=check["moment_nm"],
        calculated_stress_n_mm2=check["stress_n_mm2"],
        allowable_stress_n_mm2=check["allowable_stress_n_mm2"],
        utilization_ratio=check["utilization_ratio"],
        limit_ratio=check.get("limit_ratio"),
        status=check_status(check["status"]),
        equations=position.get("equations"),
    )
    

def _arm_load(obj: dict) -> ReportArmLoad:
    wind_case = _report_wind_case(obj.get("wind_cases"))
    return ReportArmLoad.model_validate({
        **obj,
        "projected_area_m2": wind_case.get("projected_area_m2"),
        "wind_load_n": wind_case.get("wind_load_n"),
    })


def _old_lighting_pole_arm(arm: dict) -> ReportArmResult:
    totals = arm["totals"]
    check = _by_key(arm["checks"], "check", OLD_LIGHTING_POLE_ARM_CHECK)
    return ReportArmResult(
        name=arm["name"],
        quantity=arm.get("quantity"),
        specification=arm["specification"],
        # Urutan apa adanya: badan lengan lalu objek dari yang terjauh.
        loads=[_arm_load(o) for o in arm["objects"]],
        total_fix_load_n=totals["fix_load_n"],
        total_fix_load_moment_nm=totals["fix_load_moment_nm"],
        total_wind_moment_nm=totals["wind_moment_nm"],
        wind_load_n=_report_wind_case(arm.get("wind_cases")).get("wind_load_n"),
        bending_moment_nm=check["moment_nm"],
        calculated_stress_n_mm2=check["stress_n_mm2"],
        allowable_stress_n_mm2=check["allowable_stress_n_mm2"],
        utilization_ratio=check["utilization_ratio"],
        limit_ratio=check.get("limit_ratio"),
        status=check_status(check["status"]),
        equations=arm.get("equations"),
    )


def _old_lighting_pole_wire(wire: dict) -> ReportOverheadWireResult:
    wind_case = _by_key(wire["wind_cases"], "code", OLD_LIGHTING_POLE_WIND_CASE)
    return ReportOverheadWireResult(
        name=wire["name"],
        wind_coefficient=wire["wind_coefficient"],
        fix_load_per_length_n_m=wire["fix_load_per_length_n_m"],
        fixed_tension_n=wire["fixed_tension_n"],
        combined_wind_line_load_n_m=wind_case["combined_wind_line_load_n_m"],
        wind_tension_n=wind_case["wind_tension_n"],
    )


# Kebalikan builder: tipe dan asal momen opening kembali ke enum gateway.
_OPENING_TYPES = {name: kind for kind, name in builder.ENGINE_OPENING_TYPES.items()}
_MOMENT_SOURCES = {name: source for source, name in builder.ENGINE_MOMENT_SOURCES.items()}


# Model laporan per tipe opening. Tipe baru tanpa model di sini gagal terang (KeyError),
# tidak dibaca dengan model tipe lain.
_OPENING_REPORT_MODELS = {
    OpeningPartType.box: ReportBoxOpeningPart,
    OpeningPartType.r_type: ReportRTypeOpeningPart,
    OpeningPartType.smart: ReportSmartOpeningPart,
}


def _opening_part(row: dict) -> ReportBoxOpeningPart | ReportRTypeOpeningPart | ReportSmartOpeningPart:
    opening_type = _OPENING_TYPES[row["opening_type"]]
    model = _OPENING_REPORT_MODELS[opening_type]
    return model.model_validate({
        **row,
        "opening_type": opening_type.value,
        "moment_source": _MOMENT_SOURCES[row["moment_source"]],
        "material_name": row["material"],
        "calculated_stress_n_mm2": row["bending_stress_n_mm2"],
        "status": check_status(row["status"]),
    })


def _opening_parts(opening_run: CalculationRun | None):
    """Opening dari run opening milik run laporan. Tanpa run opening: kosong dan None."""
    if opening_run is None:
        return [], None
    data = opening_run.result_snapshot["data"]
    summary = ReportOpeningSummary(
        status=check_status(data["summary"]["status"]),
        governing=OpeningDisplayGoverning.model_validate(data["summary"]["governing"]),
    )
    return [_opening_part(row) for row in data["opening_parts"]], summary


# Kebalikan builder: tipe baseplate kembali ke enum gateway, lalu model laporan per bentuk.
_BASEPLATE_TYPES = {name: kind for kind, name in builder.ENGINE_BASEPLATE_TYPES.items()}
_BASEPLATE_REPORT_MODELS = {
    CalculationBasePlateType.square_4_rib_4_bolt: ReportSquare4RibBaseplate,
    CalculationBasePlateType.square_8_rib_4_bolt: ReportSquare8RibBaseplate,
    CalculationBasePlateType.square_8_rib_8_bolt: ReportSquare8RibBaseplate,
    CalculationBasePlateType.round_4_rib_4_bolt: ReportRoundBaseplate,
}


def _baseplate(row: dict):
    baseplate_type = _BASEPLATE_TYPES[row["baseplate_type"]]
    return _BASEPLATE_REPORT_MODELS[baseplate_type].model_validate({
        **row,
        "baseplate_type": baseplate_type.value,
        "checks": [
            {**check, "calculated_stress_n_mm2": check["stress_n_mm2"], "status": check_status(check["status"])}
            for check in row["checks"]
        ],
        "status": check_status(row["status"]),
    })


def _baseplates(baseplate_run: CalculationRun | None):
    """Baseplate dari run baseplate milik run laporan. Tanpa run baseplate: kosong dan None."""
    if baseplate_run is None:
        return [], None
    data = baseplate_run.result_snapshot["data"]
    summary = ReportBaseplateSummary(
        status=check_status(data["summary"]["status"]),
        governing=BaseplateDisplayGoverning.model_validate(data["summary"]["governing"]),
    )
    return [_baseplate(row) for row in data["baseplates"]], summary


# Kebalikan builder: tipe foundation caisson kembali ke enum gateway.
_CAISSON_TYPES = {name: kind for kind, name in builder.ENGINE_CAISSON_TYPES.items()}


def _foundation_caisson(row: dict) -> ReportFoundationCaisson:
    return ReportFoundationCaisson.model_validate({
        **row,
        "caisson_type": _CAISSON_TYPES[row["caisson_type"]].value,
        "calculation_method": row["calculation_method"].lower(),
        "status": check_status(row["status"]),
    })


def _foundation_caissons(foundation_caisson_run: CalculationRun | None):
    """Foundation caisson dari run foundation caisson milik run laporan. Tanpa run: kosong dan None."""
    if foundation_caisson_run is None:
        return [], None
    data = foundation_caisson_run.result_snapshot["data"]
    summary = ReportFoundationCaissonSummary(
        status=check_status(data["summary"]["status"]),
        governing=FoundationCaissonDisplayGoverning.model_validate(data["summary"]["governing"]),
    )
    return [_foundation_caisson(row) for row in data["foundation_caissons"]], summary


def _old_lighting_pole_report(
    run: CalculationRun,
    opening_run: CalculationRun | None = None,
    baseplate_run: CalculationRun | None = None,
    foundation_caisson_run: CalculationRun | None = None,
) -> CalculationReport:
    data = run.result_snapshot["data"]
    context = run.input_snapshot["context"]
    conditions = data["conditions"]
    # Satu bagian per posisi cek yang ada di run, dari yang tertinggi. Tiang dengan
    # satu posisi cek (IS: dasar tiang) hanya punya satu bagian.
    positions = sorted(data["evaluated_positions"], key=lambda p: p["evaluated_position_m"], reverse=True)
    sections = [_old_lighting_pole_section(p) for p in positions]
    base = sections[-1]
    opening_parts, opening_summary = _opening_parts(opening_run)
    baseplates, baseplate_summary = _baseplates(baseplate_run)
    foundation_caissons, foundation_caisson_summary = _foundation_caissons(foundation_caisson_run)
    return CalculationReport(
        run_id=run.id,
        template=OLD_LIGHTING_POLE_TEMPLATE,
        design_standard_code=context["design_standard_code"],
        design_standard_name=context["design_standard_name"],
        wind_case=OLD_LIGHTING_POLE_WIND_CASE,
        design_wind_speed_m_s=conditions["wind_speed_m_s"],
        wind_pressure_n_m2=conditions["wind_pressure_n_m2"],
        allowable_stress_n_mm2=base.allowable_stress_n_mm2,
        pole_shape_factor=conditions.get("pole_shape_factor"),
        arm_object_shape_factor=conditions.get("arm_object_shape_factor"),
        overhead_wire_shape_factor=conditions.get("overhead_wire_shape_factor"),
        short_term_allowable_bending_stress_n_mm2=conditions.get("short_term_allowable_bending_stress_n_mm2"),
        geometry=_geometry(run),
        specifications=_specifications(run),
        sections=sections,
        arms=[_old_lighting_pole_arm(a) for a in data["arms"]],
        overhead_wires=[_old_lighting_pole_wire(w) for w in data["overhead_wires"]],
        foundation=ReportFoundationLoads(
            vertical_load_n=base.vertical_load_n,
            horizontal_load_n=base.horizontal_load_n,
            bending_moment_nm=base.bending_moment_nm,
        ),
        overall=ReportOverallCheck.model_validate({**data["summary"]["governing"], "status": run.status}),
        opening_parts=opening_parts,
        opening_summary=opening_summary,
        baseplates=baseplates,
        baseplate_summary=baseplate_summary,
        foundation_caissons=foundation_caissons,
        foundation_caisson_summary=foundation_caisson_summary,
    )


# ===== Design standard 7 (New JIL) =====
NEW_JIL_TEMPLATE = "new_jil"
# Kelompok arah formulir. Urutan arah di dalam kelompok menentukan pemenang saat nilai sama.
NEW_JIL_GROUPS = (
    ("straight_a", ("N", "S")),
    ("straight_b", ("E", "W")),
    ("oblique", ("NE", "SW", "NW", "SE")),
)


def _new_jil_check(check: dict) -> NewJilCheck:
    return NewJilCheck.model_validate({**check, "status": check_status(check["status"])})


def _fix_load_moment(wind_case: dict) -> float:
    return abs(_by_key(wind_case["checks"], "check", "pole_fix_load_bending")["moment_nm"])


def _combined_wind_moment(wind_case: dict) -> float:
    return wind_case["totals"]["combined_moment_nm"]


def _combined_seismic_moment(wind_case: dict) -> float:
    return wind_case["totals"]["combined_seismic_moment_nm"]


def _select(wind_cases: list[dict], codes: tuple[str, ...], key: Callable[[dict], float], last_wins: bool) -> dict:
    """Arah dengan nilai key terbesar. Nilai sama: arah terakhir bila last_wins, selain itu
    arah pertama. Hanya membandingkan, tidak mengubah nilai."""
    best = None
    for code in codes:
        wind_case = _by_key(wind_cases, "code", code)
        if best is None or (key(wind_case) >= key(best) if last_wins else key(wind_case) > key(best)):
            best = wind_case
    return best


def _new_jil_wind_case(wind_case: dict) -> NewJilWindCase:
    return NewJilWindCase.model_validate({
        **wind_case,
        "load_rows": [NewJilLoadRow.model_validate({**r, "kind": r["kind"].lower()}) for r in wind_case["load_rows"]],
        "checks": [_new_jil_check(c) for c in wind_case["checks"]],
    })


def _new_jil_section(position: dict) -> NewJilSection:
    wind_cases = position["wind_cases"]
    groups = [
        NewJilDirectionGroup(
            group=group,
            fix_load=_new_jil_wind_case(_select(wind_cases, codes, _fix_load_moment, last_wins=True)),
            wind=_new_jil_wind_case(_select(wind_cases, codes, _combined_wind_moment, last_wins=False)),
            seismic=_new_jil_wind_case(_select(wind_cases, codes, _combined_seismic_moment, last_wins=True)),
        )
        for group, codes in NEW_JIL_GROUPS
    ]
    section = position["section"]
    return NewJilSection.model_validate({
        **position,
        "section": {**section, "material_name": section["material"]},
        "groups": groups,
    })


def _new_jil_arm(arm: dict) -> NewJilArm:
    return NewJilArm.model_validate({
        **arm,
        # Urutan apa adanya: badan lengan lalu objek dari yang terjauh.
        "loads": arm["objects"],
        "checks": [_new_jil_check(c) for c in arm["checks"]],
    })


def _new_jil_report(
    run: CalculationRun,
    opening_run: CalculationRun | None = None,
    baseplate_run: CalculationRun | None = None,
    foundation_caisson_run: CalculationRun | None = None,
) -> NewJilReport:
    # Design standard 7 belum punya perhitungan opening, jadi opening_run selalu None.
    data = run.result_snapshot["data"]
    context = run.input_snapshot["context"]
    conditions = data["conditions"]
    positions = sorted(data["evaluated_positions"], key=lambda p: p["evaluated_position_m"], reverse=True)
    return NewJilReport(
        run_id=run.id,
        template=NEW_JIL_TEMPLATE,
        design_standard_code=context["design_standard_code"],
        design_standard_name=context["design_standard_name"],
        run_at=run.run_at,
        # Label jenis tiang belum didefinisikan; sementara nama pole standard.
        pole_type_label=context["pole_standard_name"],
        conditions=NewJilConditions(
            wind_speed_m_s=conditions["wind_speed_m_s"],
            wind_pressure_n_m2=conditions["wind_pressure_n_m2"],
            horizontal_acceleration_m_s2=conditions["seismic"]["horizontal_acceleration_m_s2"],
            response_ratio=conditions["seismic"]["response_ratio"],
        ),
        geometry=_geometry(run),
        pole_specifications=[
            NewJilPoleSpecification.model_validate({
                **p, "pole_type": _POLE_TYPES[p["pole_type"]], "material_name": p["material"],
            })
            for p in data["pole_sections"]
        ],
        direct_objects=data["direct_objects"],
        arms=[_new_jil_arm(a) for a in data["arms"]],
        overhead_wires=[NewJilOverheadWire.model_validate(w) for w in data["overhead_wires"]],
        sections=[_new_jil_section(p) for p in positions],
        overall=ReportOverallCheck.model_validate({**data["summary"]["governing"], "status": run.status}),
    )


Report = CalculationReport | NewJilReport

# Kunci = design_standards.code yang tercatat di input_snapshot run.
REPORT_TEMPLATES: dict[
    int,
    Callable[
        [CalculationRun, CalculationRun | None, CalculationRun | None, CalculationRun | None],
        Report,
    ],
] = {
    3: _old_lighting_pole_report,
    7: _new_jil_report,
}


def format_report(
    run: CalculationRun,
    opening_run: CalculationRun | None = None,
    baseplate_run: CalculationRun | None = None,
    foundation_caisson_run: CalculationRun | None = None,
) -> Report:
    """Hanya untuk run ok atau ng. Run failed tidak punya result_snapshot.
    opening_run, baseplate_run, foundation_caisson_run: run sekunder milik run ini, bila ada dan
    tidak failed."""
    code = run.input_snapshot["context"]["design_standard_code"]
    template = REPORT_TEMPLATES.get(code)
    if template is None:
        raise ReportTemplateUnavailable(code)
    return template(run, opening_run, baseplate_run, foundation_caisson_run)