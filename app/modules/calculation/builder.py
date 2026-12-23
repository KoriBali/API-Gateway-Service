"""Penyusun payload Calculation Service (pole, opening part, structure) dan pembaca status run.

Fungsi murni: tidak membaca DB dan tidak memanggil Calculation Service, supaya
Hitung dan Simpan memakai kode yang sama persis. Kolom geometri
bernama sama dengan kontrak Calculation Service, sehingga nilai cukup disalin.
"""
import enum
from decimal import Decimal

from app.database.models.calculation import GroundPosition, PoleKind, StatusCalculationRun
from app.database.models.calculation_object import (
    CalculationBasePlateType,
    CalculationCaissonType,
    OpeningMomentSource,
    OpeningPartType,
)
from app.database.models.geometry import ObjectKind, PoleType
from app.database.models.master import PoleHeightGroundPosition

# Versi kontrak POST /api/pole/calculate yang disusun dan dibaca gateway. Jawaban
# dengan versi lain tidak dikenali.
ENGINE_SCHEMA_VERSION = "2.2"

# design_standards.code yang diterima Calculation Service kontrak 2.2. Code lain ditolak
# 422 oleh Calculation Service, jadi Simpan tidak membuat run untuknya.
CALCULABLE_DESIGN_STANDARDS = frozenset({3, 7})

# Kondisi seismik per design standard: kolom calculation_conditions -> field payload.
# Design standard yang tidak tercantum dihitung tanpa input seismik dari gateway.
SEISMIC_CONDITIONS = {
    7: {"horizontal_acceleration": "horizontal_acceleration_m_s2", "response_ratio": "response_ratio"},
}

# Elevasi diukur dari dasar tiang.
BASE_ELEVATION_M = 0.0

# Ground position case yang boleh dipilih per baris katalog tinggi; yang pertama dipakai
# bila body tidak mengirim groundPosition. Dengan baseplate: on_gl atau under_gl. Tanpa
# baseplate: embedment, hanya dari baris on_gl, dan dihitung sama persis dengan on_gl karena
# ground position tidak dikirim ke Calculation Service. upper_gl tidak punya baris katalog.
GROUND_POSITION_CHOICES = {
    PoleHeightGroundPosition.on_gl: (GroundPosition.on_gl, GroundPosition.embedment),
    PoleHeightGroundPosition.under_gl: (GroundPosition.under_gl,),
}


def resolve_ground_position(height, requested: GroundPosition | None) -> GroundPosition | None:
    """Ground position case untuk pilihan tinggi ini. None = pilihan tidak tersedia."""
    choices = GROUND_POSITION_CHOICES[height.ground_position]
    if requested is None:
        return choices[0]
    return requested if requested in choices else None

# Nama jenis di kontrak Calculation Service. Dipakai juga laporan untuk membaca balik snapshot.
ENGINE_POLE_TYPES = {PoleType.taper: "Taper", PoleType.straight: "Straight"}
ENGINE_OBJECT_TYPES = {ObjectKind.omni: "Omni", ObjectKind.directional: "Directional"}
ENGINE_OPENING_TYPES = {
    OpeningPartType.box: "BOX",
    OpeningPartType.r_type: "R_TYPE",
    OpeningPartType.smart: "SMART",
}
ENGINE_MOMENT_SOURCES = {
    OpeningMomentSource.lowest_evaluated_height: "LOWEST_EVALUATED_HEIGHT",
    OpeningMomentSource.actual_opening_height: "ACTUAL_OPENING_HEIGHT",
}

# Versi kontrak POST /api/opening-part/calculate, terpisah dari versi kontrak tiang.
OPENING_SCHEMA_VERSION = "1.0"
# design_standards.code yang punya perhitungan opening di Calculation Service.
OPENING_DESIGN_STANDARDS = frozenset({3})

ENGINE_BASEPLATE_TYPES = {
    CalculationBasePlateType.square_4_rib_4_bolt: "SQUARE_4_RIB_4_BOLT",
    CalculationBasePlateType.square_8_rib_4_bolt: "SQUARE_8_RIB_4_BOLT",
    CalculationBasePlateType.square_8_rib_8_bolt: "SQUARE_8_RIB_8_BOLT",
    CalculationBasePlateType.round_4_rib_4_bolt: "ROUND_4_RIB_4_BOLT",
}
# Tipe baseplate per bentuk. Square: lebar dan pitch baut. Round: diameter dan PCD.
SQUARE_BASEPLATE_TYPES = frozenset({
    CalculationBasePlateType.square_4_rib_4_bolt,
    CalculationBasePlateType.square_8_rib_4_bolt,
    CalculationBasePlateType.square_8_rib_8_bolt,
})
# Tipe yang punya sudut rib.
RIB_ANGLE_BASEPLATE_TYPES = frozenset({
    CalculationBasePlateType.square_8_rib_4_bolt,
    CalculationBasePlateType.square_8_rib_8_bolt,
})
# Kuat tekan beton (N/mm2) yang diterima Calculation Service.
CONCRETE_STRENGTHS_N_MM2 = (18, 21, 24)
# Versi kontrak POST /api/baseplate/calculate (juga blok baseplate structure).
BASEPLATE_SCHEMA_VERSION = "1.0"
# design_standards.code yang punya perhitungan baseplate di Calculation Service.
BASEPLATE_DESIGN_STANDARDS = frozenset({3})

ENGINE_CAISSON_TYPES = {
    CalculationCaissonType.round: "ROUND",
    CalculationCaissonType.square: "SQUARE",
}
# Versi kontrak POST /api/foundation-caisson/calculate (juga blok foundation_caisson structure).
FOUNDATION_CAISSON_SCHEMA_VERSION = "1.0"
# design_standards.code yang punya perhitungan foundation caisson di Calculation Service.
FOUNDATION_CAISSON_DESIGN_STANDARDS = frozenset({3})

# Versi kontrak POST /api/structure/calculate (pembungkus luar; tiap blok punya versinya sendiri).
STRUCTURE_SCHEMA_VERSION = "1.0"
# design_standards.code yang dihitung lewat structure (tiang, opening, baseplate, foundation caisson satu panggilan).
STRUCTURE_DESIGN_STANDARDS = frozenset({3})
# Awalan path error bagian tiang di jawaban 422 structure.
STRUCTURE_POLE_ERROR_PREFIX = "pole_request."

class RunSkipReason(str, enum.Enum):
    """Alasan Simpan tidak membuat run. Input tetap tersimpan."""
    wind_speed_missing = "wind_speed_missing"
    design_standard_not_calculable = "design_standard_not_calculable"
    seismic_conditions_missing = "seismic_conditions_missing"
    pole_height_not_calculable = "pole_height_not_calculable"
    engine_unavailable = "engine_unavailable"


RUN_SKIP_MESSAGES = {
    RunSkipReason.wind_speed_missing: "Calculation conditions have no wind speed",
    RunSkipReason.design_standard_not_calculable: "The design standard cannot be calculated yet",
    RunSkipReason.seismic_conditions_missing: "Calculation conditions have no seismic values for this design standard",
    RunSkipReason.pole_height_not_calculable: "The selected pole height has no catalog geometry yet",
    RunSkipReason.engine_unavailable: "Calculation Service is unavailable; try again later",
}


def seismic_conditions(design_standard_code: int, conditions) -> dict:
    """Kondisi seismik yang dipakai design standard ini, per kolom calculation_conditions.
    Kosong bila design standard tidak memakainya. Nilai kosong tetap None."""
    return {
        column: _num_or_none(getattr(conditions, column))
        for column in SEISMIC_CONDITIONS.get(design_standard_code, {})
    }


def conditions_skip_reason(conditions, design_standard) -> RunSkipReason | None:
    """Prasyarat dari kondisi dan design standard saja, tanpa geometri. Dipakai sendiri oleh
    Project Tools, yang geometrinya dari body, bukan dari katalog pilihan tinggi."""
    if conditions.wind_speed is None:
        return RunSkipReason.wind_speed_missing
    if design_standard.code not in CALCULABLE_DESIGN_STANDARDS:
        return RunSkipReason.design_standard_not_calculable
    # Tidak memakai nilai bawaan Calculation Service: nilai yang dipakai harus terlihat di kondisi.
    if None in seismic_conditions(design_standard.code, conditions).values():
        return RunSkipReason.seismic_conditions_missing
    return None


def run_skip_reason(conditions, design_standard, height) -> RunSkipReason | None:
    """Alasan run tidak bisa dibuat, None bila bisa. Simpan case memeriksanya sesudah input tersimpan."""
    reason = conditions_skip_reason(conditions, design_standard)
    if reason is not None:
        return reason
    if not height.is_calculable:
        return RunSkipReason.pole_height_not_calculable
    return None


def _num(value: Decimal | float | int) -> float:
    return float(value)


def _num_or_none(value: Decimal | float | int | None) -> float | None:
    return None if value is None else float(value)


def build_pole_request(
    *,
    design_standard_code: int,
    conditions,
    step_poles,
    material_names: dict[str, str],
    direct_objects,
    overhead_wires,
    arms,
    evaluated_positions_m,
) -> dict:
    """conditions: calculation_conditions request (atau conditions sesi Project Tools). Wind speed
    dan kondisi seismik yang dipakai design standard wajib terisi (run_skip_reason).
    step_poles: baris berbentuk StepPoleColumnsMixin + material_id.
    direct_objects: baris atau input berbentuk DirectObjectColumnsMixin.
    overhead_wires: baris atau input berkolom sama dengan overhead_wires.
    arms: baris atau input berbentuk ArmColumnsMixin + material_id + objects.
    material_names: nama material step pole dan lengan.

    """
    poles = []
    # Urut dari puncak tertinggi, sama dengan payload contoh. Calculation Service
    # mengurutkan ulang menurut top_elevation_m, jadi urutan tidak mengubah hasil.
    for step_pole in sorted(step_poles, key=lambda s: s.top_elevation_m, reverse=True):
        poles.append({
            "name": step_pole.name,
            "pole_type": ENGINE_POLE_TYPES[step_pole.pole_type],
            "material": material_names[step_pole.material_id],
            "top_elevation_m": _num(step_pole.top_elevation_m),
            "diameter_lower_mm": _num(step_pole.diameter_lower_mm),
            "diameter_upper_mm": _num_or_none(step_pole.diameter_upper_mm),
            "thickness_lower_mm": _num(step_pole.thickness_lower_mm),
            "thickness_upper_mm": _num_or_none(step_pole.thickness_upper_mm),
        })
        # quantity step pole sengaja tidak dikirim.

    objects = [
        {
            "name": obj.name,
            "object_type": ENGINE_OBJECT_TYPES[obj.object_kind],
            "front_area_m2": _num(obj.front_area_m2),
            "side_area_m2": _num_or_none(obj.side_area_m2),
            "fixed_angle_deg": _num_or_none(obj.fixed_angle_deg),
            "mass_per_unit_kg": _num(obj.mass_per_unit_kg),
            "elevation_m": _num(obj.elevation_m),
            "base_wind_coefficient": _num(obj.base_wind_coefficient),
            "quantity": obj.quantity,
        }
        for obj in sorted(direct_objects, key=lambda o: o.name)
    ]
    
    wires = [
        {
            "name": wire.name,
            "mass_per_length_kg_m": _num(wire.mass_per_length_kg_m),
            "diameter_mm": _num(wire.diameter_mm),
            "elevation_m": _num(wire.elevation_m),
            "span_length_m": _num(wire.span_length_m),
            "sag_ratio_percent": _num(wire.sag_ratio_percent),
            "base_wind_coefficient": _num(wire.base_wind_coefficient),
            "fixed_angle_deg": _num(wire.fixed_angle_deg),
            "vertical_angle_deg": _num(wire.vertical_angle_deg),
        }
        for wire in sorted(overhead_wires, key=lambda w: w.name)
    ]

    arm_rows = [
        {
            "name": arm.name,
            "material": material_names[arm.material_id],
            "diameter_mm": _num(arm.diameter_mm),
            "thickness_mm": _num(arm.thickness_mm),
            "total_length_m": _num(arm.total_length_m),
            "exposed_length_m": _num(arm.exposed_length_m),
            "installation_height_m": _num(arm.installation_height_m),
            "fixed_angle_deg": _num(arm.fixed_angle_deg),
            "objects": [
                {
                    "name": obj.name,
                    "object_type": ENGINE_OBJECT_TYPES[obj.object_kind],
                    "front_area_m2": _num(obj.front_area_m2),
                    "side_area_m2": _num_or_none(obj.side_area_m2),
                    "mass_per_unit_kg": _num(obj.mass_per_unit_kg),
                    "horizontal_load_distance_m": _num(obj.horizontal_load_distance_m),
                    "base_wind_coefficient": _num(obj.base_wind_coefficient),
                    "quantity": obj.quantity,
                }
                for obj in sorted(arm.objects, key=lambda o: o.name)
            ],
        }
        for arm in sorted(arms, key=lambda a: a.name)
    ]

    # Tinggi struktur dihitung Calculation Service dari puncak step pole tertinggi.
    # overdesign_factor tidak dikirim: Calculation Service memakai 1.0. include_oblique_wind
    # (hanya design standard 3) tidak dikirim: arah lurus saja. Wind speed, air density, dan
    # kondisi seismik selalu dikirim, supaya nilai bawaan Calculation Service tidak pernah dipakai.
    seismic = {
        field: _num(getattr(conditions, column))
        for column, field in SEISMIC_CONDITIONS.get(design_standard_code, {}).items()
    }
    return {
        "design_standard": design_standard_code,
        "wind_speed_m_s": _num(conditions.wind_speed),
        "air_density_kg_m3": _num(conditions.air_density),
        **seismic,
        "base_elevation_m": BASE_ELEVATION_M,
        "poles": poles,
        "direct_objects": objects,
        "overhead_wires": wires,
        "arms": arm_rows,
        "evaluated_positions_m": [_num(p) for p in evaluated_positions_m],
    }


def build_context(
    *, conditions, design_standard, height, ground_position: GroundPosition,
    embedment_length_mm: float | None, engine_version: str | None = None,
) -> dict:
    """Bagian context input_snapshot: data gateway yang dipakai menyusun payload, ditambah
    isian laporan yang tidak dikirim (ground position, panjang tanam).
    height None = tiang custom (Project Tools tanpa pilihan tinggi): kolom pole standard None.
    engine_version: versi engine saat Simpan; None bila tidak terbaca atau tanpa Simpan."""
    seismic = seismic_conditions(design_standard.code, conditions)
    return {
        "design_standard_id": design_standard.id,
        "design_standard_name": design_standard.name,
        "design_standard_code": design_standard.code,
        "wind_speed": _num(conditions.wind_speed) if conditions.wind_speed is not None else None,
        "air_density": _num(conditions.air_density),
        # Nilai yang dikirim; None untuk design standard yang tidak memakainya.
        "horizontal_acceleration": seismic.get("horizontal_acceleration"),
        "response_ratio": seismic.get("response_ratio"),
        "pole_kind": (PoleKind.standard if height is not None else PoleKind.custom).value,
        "pole_standard_id": height.pole_standard_id if height is not None else None,
        "pole_standard_name": height.pole_standard.name if height is not None else None,
        "pole_standard_height_id": height.id if height is not None else None,
        "pole_standard_height": _num(height.height) if height is not None else None,
        "ground_position": ground_position.value,
        "gl_elevation_m": (
            _num(height.gl_elevation_m)
            if height is not None and height.gl_elevation_m is not None else None
        ),
        "embedment_length_mm": embedment_length_mm,
        "engine_version": engine_version,
    }


def run_stale_causes(case, run, conditions) -> list[str]:
    """Alasan run tidak lagi menggambarkan isian yang tersimpan. Kosong = run masih berlaku.
    input: isian disimpan lagi sesudah run dibuat (misalnya Simpan yang tidak membuat run).
    conditions: kondisi perhitungan request sekarang berbeda dari yang dipakai run. Kondisi
    seismik hanya dibandingkan bila design standard run memakainya."""
    causes = []
    if case.input_saved_at is not None and run.run_at < case.input_saved_at:
        causes.append("input")
    context = run.input_snapshot["context"]
    if conditions is None or (
        conditions.design_standard_id != context["design_standard_id"]
        or _num_or_none(conditions.wind_speed) != context["wind_speed"]
        or _num(conditions.air_density) != context["air_density"]
        or any(
            value != context.get(column)
            for column, value in seismic_conditions(context["design_standard_code"], conditions).items()
        )
    ):
        causes.append("conditions")
    return causes


# Status keseluruhan dari Calculation Service ke status run.
ENGINE_RUN_STATUSES = {"OK": StatusCalculationRun.ok, "NG": StatusCalculationRun.ng}


def read_summary(result_body: dict) -> tuple[StatusCalculationRun, float]:
    """Status run dan utilization_ratio pengecekan penentu, apa adanya dari summary.

    Jawaban dengan versi kontrak lain atau tanpa summary yang dikenali menimbulkan
    KeyError atau ValueError: run tidak boleh menyatakan lolos tanpa pengecekan.
    """
    data = result_body["data"]
    if data["schema_version"] != ENGINE_SCHEMA_VERSION:
        raise ValueError(f"Calculation Service answered schema {data['schema_version']!r}")
    summary = data["summary"]
    return ENGINE_RUN_STATUSES[summary["status"]], summary["governing"]["utilization_ratio"]


# ===== Opening =====
def opening_height_problem(opening_parts, step_poles) -> str | None:
    """Pesan bila ada opening di atas puncak step pole tertinggi; None bila semua di dalam tiang.
    Batas bawah (dasar tiang) sudah dijaga schema."""
    top = max(_num(s.top_elevation_m) for s in step_poles)
    for opening in opening_parts:
        if _num(opening.evaluation_height_m) >= top:
            return (
                f"openingParts {opening.name}: evaluationHeightM must be below the highest "
                f"step pole top ({top} m)"
            )
    return None


def build_opening_request(pole_request: dict, opening_parts) -> dict:
    """Body POST /api/opening-part/calculate. pole_request = payload tiang yang sama persis
    dengan run tiangnya, supaya momen opening berasal dari tiang yang sama."""
    return {"pole_request": pole_request, "opening_parts": build_opening_rows(opening_parts)}


def build_opening_rows(opening_parts) -> list[dict]:
    """Item opening_parts, urut nama. Ukuran box hanya untuk Box dan ukuran flat bar hanya
    untuk Smart: Calculation Service menolak field milik tipe lain."""
    rows = []
    for opening in sorted(opening_parts, key=lambda o: o.name):
        row = {
            "name": opening.name,
            "opening_type": ENGINE_OPENING_TYPES[opening.opening_type],
            "evaluation_height_m": _num(opening.evaluation_height_m),
            "moment_source": ENGINE_MOMENT_SOURCES[opening.moment_source],
            "opening_width_mm": _num(opening.opening_width_mm),
        }
        if opening.opening_type == OpeningPartType.box:
            row.update({
                "box_width_mm": _num(opening.box_width_mm),
                "box_dehaba_mm": _num(opening.box_dehaba_mm),
                "box_thickness_mm": _num(opening.box_thickness_mm),
            })
        elif opening.opening_type == OpeningPartType.smart:
            row.update({
                "flat_bar_thickness_mm": _num(opening.flat_bar_thickness_mm),
                "flat_bar_length_mm": _num(opening.flat_bar_length_mm),
                "flat_bar_distance_mm": _num(opening.flat_bar_distance_mm),
            })
        rows.append(row)
    return rows


def read_opening_summary(result_body: dict) -> tuple[StatusCalculationRun, float]:
    """Status run opening dan utilization_ratio opening penentu, apa adanya dari summary.
    Versi kontrak lain atau summary yang tidak dikenali: KeyError atau ValueError."""
    data = result_body["data"]
    if data["schema_version"] != OPENING_SCHEMA_VERSION:
        raise ValueError(f"Calculation Service answered opening schema {data['schema_version']!r}")
    summary = data["summary"]
    return ENGINE_RUN_STATUSES[summary["status"]], summary["governing"]["utilization_ratio"]


# ===== Baseplate =====
def build_baseplate_rows(baseplates) -> list[dict]:
    """Item baseplates, urut nama. Ukuran hanya untuk bentuknya (Square: lebar dan pitch,
    Round: diameter dan PCD), sudut rib hanya untuk 8 rib: Calculation Service menolak field
    milik tipe lain. Kuat beton dan sudut rib selalu dikirim, supaya nilai bawaan Calculation
    Service tidak pernah dipakai."""
    rows = []
    for plate in sorted(baseplates, key=lambda b: b.name):
        row = {"name": plate.name, "baseplate_type": ENGINE_BASEPLATE_TYPES[plate.baseplate_type]}
        if plate.baseplate_type in SQUARE_BASEPLATE_TYPES:
            row.update({"width_mm": _num(plate.width_mm), "bolt_pitch_mm": _num(plate.bolt_pitch_mm)})
        else:
            row.update({
                "diameter_mm": _num(plate.diameter_mm),
                "pitch_circle_diameter_mm": _num(plate.pitch_circle_diameter_mm),
            })
        row.update({
            "plate_thickness_mm": _num(plate.plate_thickness_mm),
            "bolt_diameter_mm": _num(plate.bolt_diameter_mm),
            "concrete_strength_n_mm2": _num(plate.concrete_strength_n_mm2),
        })
        if plate.baseplate_type in RIB_ANGLE_BASEPLATE_TYPES:
            row["rib_angle_deg"] = _num(plate.rib_angle_deg)
        rows.append(row)
    return rows


def build_baseplate_request(pole_request: dict, baseplates) -> dict:
    """Body POST /api/baseplate/calculate, dengan pole_request yang sama persis dengan run tiangnya."""
    return {"pole_request": pole_request, "baseplates": build_baseplate_rows(baseplates)}


def read_baseplate_summary(result_body: dict) -> tuple[StatusCalculationRun, float]:
    """Status run baseplate dan utilization_ratio pengecekan penentu, apa adanya dari summary.
    Status disalin, tidak dihitung dari ratio: batas baseplate berbeda dari tiang.
    Versi kontrak lain atau summary yang tidak dikenali: KeyError atau ValueError."""
    data = result_body["data"]
    if data["schema_version"] != BASEPLATE_SCHEMA_VERSION:
        raise ValueError(f"Calculation Service answered baseplate schema {data['schema_version']!r}")
    summary = data["summary"]
    return ENGINE_RUN_STATUSES[summary["status"]], summary["governing"]["utilization_ratio"]


# ===== Foundation Caisson =====
def build_foundation_caisson_rows(foundation_caissons) -> list[dict]:
    """Item foundation_caissons, urut nama. Semua nilai tanah selalu dikirim supaya nilai
    bawaan Calculation Service tidak pernah dipakai."""
    rows = []
    for caisson in sorted(foundation_caissons, key=lambda c: c.name):
        rows.append({
            "name": caisson.name,
            "caisson_type": ENGINE_CAISSON_TYPES[caisson.caisson_type],
            "width_a_mm": _num(caisson.width_a_mm),
            "width_b_mm": _num(caisson.width_b_mm),
            "depth_mm": _num(caisson.depth_mm),
            "soil_n_value": _num(caisson.soil_n_value),
            "soil_unit_weight_kn_m3": _num(caisson.soil_unit_weight_kn_m3),
            "foundation_unit_weight_kn_m3": _num(caisson.foundation_unit_weight_kn_m3),
            "ground_reaction_coefficient_factor": _num(caisson.ground_reaction_coefficient_factor),
        })
    return rows


def build_foundation_caisson_request(pole_request: dict, foundation_caissons) -> dict:
    """Body POST /api/foundation-caisson/calculate, dengan pole_request yang sama persis dengan run tiangnya."""
    return {
        "pole_request": pole_request,
        "foundation_caissons": build_foundation_caisson_rows(foundation_caissons),
    }


def read_foundation_caisson_summary(result_body: dict) -> tuple[StatusCalculationRun, float]:
    """Status run foundation caisson dan utilization_ratio penentu, apa adanya dari summary.
    Versi kontrak lain atau summary yang tidak dikenali: KeyError atau ValueError."""
    data = result_body["data"]
    if data["schema_version"] != FOUNDATION_CAISSON_SCHEMA_VERSION:
        raise ValueError(
            f"Calculation Service answered foundation caisson schema {data['schema_version']!r}"
        )
    summary = data["summary"]
    return ENGINE_RUN_STATUSES[summary["status"]], summary["governing"]["utilization_ratio"]


# ===== Structure =====
def build_structure_request(
    pole_request: dict, opening_parts, baseplates, foundation_caissons=(),
) -> dict:
    """Body POST /api/structure/calculate. List kosong = bagian itu tidak dihitung.
    Kunci foundation_caissons hanya dikirim bila tidak kosong."""
    body = {
        "pole_request": pole_request,
        "opening_parts": build_opening_rows(opening_parts),
        "baseplates": build_baseplate_rows(baseplates),
    }
    caisson_rows = build_foundation_caisson_rows(foundation_caissons)
    if caisson_rows:
        body["foundation_caissons"] = caisson_rows
    return body


def split_structure_response(result_body: dict) -> tuple[dict, dict | None, dict | None, dict | None]:
    """Jawaban structure dipecah menjadi jawaban tiang, opening, baseplate, dan foundation caisson,
    masing-masing berbentuk sama dengan jawaban endpoint terpisahnya ({"success", "data"}), supaya
    pembaca dan formatter yang sama dipakai. Blok kosong (bagian tidak dihitung) = None.
    Versi kontrak lain: ValueError."""
    data = result_body["data"]
    if data["schema_version"] != STRUCTURE_SCHEMA_VERSION:
        raise ValueError(f"Calculation Service answered structure schema {data['schema_version']!r}")

    def wrap(block):
        return None if block is None else {"success": result_body["success"], "data": block}

    return (
        wrap(data["pole"]),
        wrap(data["opening_part"]),
        wrap(data["baseplate"]),
        wrap(data.get("foundation_caisson")),
    )


def strip_pole_error_prefix(error_body: dict) -> dict:
    """Jawaban 422 structure dengan path error tiang tanpa awalan pole_request., sama dengan
    jawaban POST /api/pole/calculate. Path opening, baseplate, dan foundation caisson tidak berubah."""
    errors = error_body.get("errors") if isinstance(error_body, dict) else None
    if not isinstance(errors, list):
        return error_body
    return {
        **error_body,
        "errors": [
            {**e, "field": e["field"].removeprefix(STRUCTURE_POLE_ERROR_PREFIX)}
            if isinstance(e, dict) and isinstance(e.get("field"), str) else e
            for e in errors
        ],
    }
