"""Formatter tampilan: status run, pengecekan penentu, dan setiap pengecekan kekuatan.

Fungsi murni atas jawaban Calculation Service, dipakai Hitung dan pembacaan run.
Nilai diambil apa adanya, karena sudah dibulatkan Calculation Service. Formatter
hanya memilih dan menyusun, tidak menghitung ulang dan tidak membulatkan.
"""
from app.modules.calculation import builder
from app.modules.calculation.schemas import (
    BaseplateDisplay,
    BaseplateDisplayCheck,
    BaseplateDisplayGoverning,
    BaseplateDisplayItem,
    CalculationDisplay,
    CheckStatus,
    DisplayCheck,
    DisplayGoverning,
    FoundationCaissonDisplay,
    FoundationCaissonDisplayGoverning,
    FoundationCaissonDisplayItem,
    OpeningDisplay,
    OpeningDisplayGoverning,
    OpeningDisplayItem,
    OverallDisplay,
    OverallGoverning,
)

# Teks status lolos dari Calculation Service. Nilai lain dibaca sebagai NG.
ENGINE_OK = "OK"


def check_status(engine_status: str | None) -> CheckStatus:
    return "ok" if engine_status == ENGINE_OK else "ng"


def _checks(result_body: dict) -> list[DisplayCheck]:
    """Tiang: per posisi cek lalu per wind case, urut sama dengan jawaban. Lengan sesudahnya."""
    data = result_body["data"]
    rows = []
    for position in data["evaluated_positions"]:
        for wind_case in position["wind_cases"]:
            for check in wind_case["checks"]:
                rows.append(DisplayCheck(
                    component="pole",
                    name=position["pole_name"],
                    evaluated_position_m=position["evaluated_position_m"],
                    wind_case=wind_case["code"],
                    check=check["check"],
                    utilization_ratio=check["utilization_ratio"],
                    status=check["status"],
                ))
    for arm in data["arms"]:
        for check in arm["checks"]:
            rows.append(DisplayCheck(
                component="arm",
                name=arm["name"],
                check=check["check"],
                utilization_ratio=check["utilization_ratio"],
                status=check["status"],
            ))
    return rows


def format_display(result_body: dict) -> CalculationDisplay:
    run_status, _ = builder.read_summary(result_body)
    return CalculationDisplay(
        status=run_status.value,
        governing=DisplayGoverning.model_validate(result_body["data"]["summary"]["governing"]),
        checks=_checks(result_body),
    )


# Kebalikan builder: tipe opening Calculation Service kembali ke enum gateway.
_OPENING_TYPES = {name: kind for kind, name in builder.ENGINE_OPENING_TYPES.items()}


def format_opening_display(result_body: dict) -> OpeningDisplay:
    """Hasil opening per opening, urut sama dengan jawaban."""
    run_status, _ = builder.read_opening_summary(result_body)
    data = result_body["data"]
    return OpeningDisplay(
        status=run_status.value,
        governing=OpeningDisplayGoverning.model_validate(data["summary"]["governing"]),
        items=[
            OpeningDisplayItem(
                name=row["name"],
                opening_type=_OPENING_TYPES[row["opening_type"]],
                evaluation_height_m=row["evaluation_height_m"],
                utilization_ratio=row["utilization_ratio"],
                status=row["status"],
            )
            for row in data["opening_parts"]
        ],
    )


# Kebalikan builder: tipe baseplate Calculation Service kembali ke enum gateway.
_BASEPLATE_TYPES = {name: kind for kind, name in builder.ENGINE_BASEPLATE_TYPES.items()}


def format_baseplate_display(result_body: dict) -> BaseplateDisplay:
    """Hasil baseplate per baseplate, urut sama dengan jawaban. Status disalin apa adanya."""
    run_status, _ = builder.read_baseplate_summary(result_body)
    data = result_body["data"]
    return BaseplateDisplay(
        status=run_status.value,
        governing=BaseplateDisplayGoverning.model_validate(data["summary"]["governing"]),
        items=[
            BaseplateDisplayItem(
                name=row["name"],
                baseplate_type=_BASEPLATE_TYPES[row["baseplate_type"]],
                status=row["status"],
                checks=[BaseplateDisplayCheck.model_validate(c) for c in row["checks"]],
            )
            for row in data["baseplates"]
        ],
    )


# Kebalikan builder: tipe foundation caisson Calculation Service kembali ke enum gateway.
_CAISSON_TYPES = {name: kind for kind, name in builder.ENGINE_CAISSON_TYPES.items()}


def format_foundation_caisson_display(result_body: dict) -> FoundationCaissonDisplay:
    """Hasil foundation caisson per caisson, urut sama dengan jawaban. Status disalin apa adanya."""
    run_status, _ = builder.read_foundation_caisson_summary(result_body)
    data = result_body["data"]
    return FoundationCaissonDisplay(
        status=run_status.value,
        governing=FoundationCaissonDisplayGoverning.model_validate(data["summary"]["governing"]),
        items=[
            FoundationCaissonDisplayItem(
                name=row["name"],
                caisson_type=_CAISSON_TYPES[row["caisson_type"]],
                calculation_method=row["calculation_method"].lower(),
                utilization_ratio=row["utilization_ratio"],
                status=row["status"],
                # Kuncinya tidak ada di run lama.
                recommendation=row.get("recommendation"),
            )
            for row in data["foundation_caissons"]
        ],
    )


def format_overall_display(structure_body: dict) -> OverallDisplay:
    """summary jawaban structure: status gabungan dan pengecekan penentu semua komponen."""
    summary = structure_body["data"]["summary"]
    return OverallDisplay(
        status=check_status(summary["status"]),
        governing=OverallGoverning.model_validate(summary["governing"]),
    )
