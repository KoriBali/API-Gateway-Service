"""Body dan jawaban Project Tools calculation pole.

Sesi tool tidak pernah tersimpan: conditions dan isian dikirim utuh di setiap panggilan
(Hitung, preview laporan, Simpan). Simpan menulis semuanya ke request yang sudah ada
dalam satu transaksi.
"""
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator

from app.database.models.calculation import GroundPosition, StatusCalculationRun
from app.database.models.intake import RequestStatus
from app.modules.calculation.builder import BASE_ELEVATION_M
from app.modules.calculation.schemas import (
    BaseplateInput,
    CalculationCaseFields,
    CalculationInput,
    ColumnBoundInput,
    FoundationCaissonInput,
    StepPoleInput,
)
from app.utils.base_schema import CamelBaseModel

# Skala kolom angka calculation_conditions: Numeric(10, 5).
_CONDITION_SCALE = Decimal("0.00001")


class PoleToolConditions(ColumnBoundInput):
    """Conditions sesi tool. windSpeed wajib: tool tanpa angin tidak bisa menghitung.
    Nilai dibulatkan ke skala kolom, supaya conditions yang disimpan sama persis dengan
    yang dipakai Hitung dan run (tidak langsung basi)."""
    design_standard_id: str = Field(min_length=1)
    wind_speed: float = Field(gt=0)
    air_density: float = Field(gt=0)
    # Wajib untuk design standard yang memakai kondisi seismik (New JIL), selain itu boleh kosong.
    horizontal_acceleration: float | None = Field(default=None, gt=0)
    response_ratio: float | None = Field(default=None, gt=0)

    @field_validator("wind_speed", "air_density", "horizontal_acceleration", "response_ratio")
    @classmethod
    def _column_scale(cls, value: float | None) -> float | None:
        if value is None:
            return None
        rounded = Decimal(str(value)).quantize(_CONDITION_SCALE, rounding=ROUND_HALF_UP)
        if rounded <= 0:
            raise ValueError("must be greater than 0 after rounding to 5 decimals")
        return float(rounded)


class PoleToolInput(CalculationInput):
    """Isian tiang Project Tools. Seluruh geometri yang dibutuhkan Calculation Service dikirim
    di body (stepPoles, evaluatedPositionsM), jadi gateway cukup meneruskannya.

    poleStandardHeightId hanya penanda asal geometri:
    - terisi  = tiang standard. Geometri katalog pilihan tinggi itu (GET
      /api/master/pole-standard-heights/{id}/geometry) dipakai frontend sebagai nilai awal
      dan boleh diubah user.
    - kosong  = tiang custom, tanpa katalog.

    recopyCatalog tidak berlaku: case baru selalu menyalin katalog.
    Opening Smart, baseplates, dan foundationCaissons hanya diterima di sini."""
    accepts_project_tool_components = True

    pole_standard_height_id: str | None = Field(default=None, min_length=1)
    step_poles: Annotated[list[StepPoleInput], Field(min_length=1)]
    # Elevasi (m) penampang yang dicek, dari dasar tiang.
    evaluated_positions_m: Annotated[list[float], Field(min_length=1)]
    recopy_catalog: Literal[False] = False
    # Hanya design standard yang punya perhitungan baseplate (builder.BASEPLATE_DESIGN_STANDARDS).
    baseplates: list[BaseplateInput] = []
    # Hanya design standard yang punya perhitungan caisson (builder.FOUNDATION_CAISSON_DESIGN_STANDARDS).
    foundation_caissons: list[FoundationCaissonInput] = []

    @model_validator(mode="after")
    def _baseplates(self):
        names = [b.name for b in self.baseplates]
        if len(names) != len(set(names)):
            raise ValueError("baseplates names must be unique")
        # embedment = tiang ditanam tanpa baseplate.
        if self.baseplates and self.ground_position == GroundPosition.embedment:
            raise ValueError("baseplates are not allowed when groundPosition is embedment")
        return self

    @model_validator(mode="after")
    def _foundation_caissons(self):
        names = [c.name for c in self.foundation_caissons]
        if len(names) != len(set(names)):
            raise ValueError("foundationCaissons names must be unique")
        return self

    @model_validator(mode="after")
    def _step_poles_unique(self):
        # Calculation Service menolak nama dan top elevation kembar (sama dengan unique constraint DB).
        names = [s.name for s in self.step_poles]
        if len(names) != len(set(names)):
            raise ValueError("stepPoles names must be unique")
        tops = [s.top_elevation_m for s in self.step_poles]
        if len(tops) != len(set(tops)):
            raise ValueError("stepPoles topElevationM must be unique")
        return self

    @model_validator(mode="after")
    def _evaluated_positions(self):
        # Aturan kontrak Calculation Service, ditolak di sini supaya pesannya jelas untuk user.
        positions = self.evaluated_positions_m
        if len(positions) != len(set(positions)):
            raise ValueError("evaluatedPositionsM must be unique")
        if any(p < BASE_ELEVATION_M for p in positions):
            raise ValueError(f"evaluatedPositionsM cannot be below the pole base ({BASE_ELEVATION_M} m)")
        top = max(s.top_elevation_m for s in self.step_poles)
        if any(p >= top for p in positions):
            raise ValueError(f"evaluatedPositionsM must be below the highest stepPoles topElevationM ({top} m)")
        return self


class PoleToolSession(CamelBaseModel):
    """Body Hitung dan preview laporan."""
    conditions: PoleToolConditions
    input: PoleToolInput


class PoleToolSave(PoleToolSession):
    """Body Simpan: hasil sesi tool disimpan ke request yang sudah ada."""
    request_id: str = Field(min_length=1)
    # Judul kosong = requests.subject, sama dengan create case.
    case: CalculationCaseFields = Field(default_factory=CalculationCaseFields)

    @model_validator(mode="before")
    @classmethod
    def _reject_new_request(cls, data):
        # Field tak dikenal biasanya diabaikan; yang ini ditolak supaya pengirim tahu
        # request tidak lagi dibuat dari sini.
        if isinstance(data, dict) and ({"newRequest", "new_request"} & data.keys()):
            raise ValueError("newRequest is not accepted; create the request first, then send its requestId")
        return data


class PoleToolSaveResult(CamelBaseModel):
    request_id: str
    # Status request sesudah Simpan (internal atau prevention_check dihitung ulang).
    request_status: RequestStatus
    assignment_created: bool
    conditions_created: bool
    case_id: str
    run_id: str
    run_status: StatusCalculationRun
    # Terisi bila isian memuat opening.
    opening_run_id: str | None = None
    opening_run_status: StatusCalculationRun | None = None
    # Terisi bila isian memuat baseplate.
    baseplate_run_id: str | None = None
    baseplate_run_status: StatusCalculationRun | None = None
    # Terisi bila isian memuat foundation caisson.
    foundation_caisson_run_id: str | None = None
    foundation_caisson_run_status: StatusCalculationRun | None = None
