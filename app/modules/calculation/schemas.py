from math import inf
from typing import Annotated, Any, ClassVar, Literal

from pydantic import Field, StringConstraints, model_validator, field_validator

from app.utils.base_schema import CamelBaseModel, snake_to_camel

from datetime import datetime

from app.database.models.calculation import (
    GroundPosition,
    PoleFamily,
    PoleKind,
    StatusCalculationRun,
)
from app.database.models.calculation_object import (
    CalculationBasePlateType,
    CalculationCaissonType,
    OpeningMomentSource,
    OpeningPartType,
)
from app.database.models.geometry import ObjectKind, PoleType
from app.modules.calculation.builder import (
    CONCRETE_STRENGTHS_N_MM2,
    RIB_ANGLE_BASEPLATE_TYPES,
    SQUARE_BASEPLATE_TYPES,
)



# ===== Calculation Case =====
# Judul case. Kosong saat create = diisi dari requests.subject
CaseTitle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]


class CalculationCaseFields(CamelBaseModel):
    """Header case yang diisi owner: cangkang saja. Isian perhitungan (tinggi, objek
    langsung) hanya ditulis Simpan. Field lain di body diabaikan."""
    title: CaseTitle | None = None
    case_label: str | None = None


class CalculationCaseCreate(CalculationCaseFields):
    # Dipilih drafter saat case dibuat, tanpa nilai bawaan
    pole_kind: PoleKind


class CalculationCaseUpdate(CalculationCaseFields):
    pole_kind: PoleKind | None = None

    @model_validator(mode="after")
    def _not_null(self):
        # Kolom NOT NULL: tidak dikirim boleh, dikirim null ditolak.
        for field in ("title", "pole_kind"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{snake_to_camel(field)} cannot be null")
        return self



class CalculationCaseRead(CamelBaseModel):
    id: str
    request_id: str
    created_by_user_id: str
    owner_user_id: str
    title: str
    case_label: str | None = None
    pole_kind: PoleKind
    pole_standard_id: str | None = None
    pole_standard_height_id: str | None = None
    pole_combination_id: str | None = None
    pole_family: PoleFamily | None = None
    ground_position: GroundPosition | None = None
    lowest_height: float | None = None
    embedment_length_mm: float | None = None
    overdesign_factor: float | None = None
    # Terakhir kali Simpan menyimpan isian. Run yang lebih tua sudah basi.
    input_saved_at: datetime | None = None
    created_at: datetime
    updated_at: datetime



# ===== Input perhitungan (Hitung dan Simpan) =====
# Kolom angka isian: Numeric(10, 5), jadi paling banyak 5 angka di depan koma. PostgreSQL
# membulatkan ke 5 desimal dulu: mulai 99999.999995 nilainya menjadi 100000 dan ditolak kolom.
_COLUMN_LIMIT = 99999.999995
# Batas kolom Integer (quantity).
_INTEGER_LIMIT = 2_147_483_647


class ColumnBoundInput(CamelBaseModel):
    """Parent model isian yang angkanya disimpan ke kolom Numeric(10, 5) atau Integer. Angka yang
    tidak muat ditolak 422 di fieldnya, juga saat Hitung, supaya yang bisa dihitung selalu bisa
    disimpan. Berlaku otomatis untuk field baru di turunannya."""

    @field_validator("*")
    @classmethod
    def _fits_column(cls, value):
        for number in value if isinstance(value, list) else (value,):
            # Tak hingga dan NaN dilewatkan: jawaban 422 memuat nilainya dan tidak bisa ditulis ke JSON.
            if isinstance(number, float) and _COLUMN_LIMIT <= abs(number) < inf:
                raise ValueError("must be between -100000 and 100000 (exclusive)")
            if isinstance(number, int) and abs(number) > _INTEGER_LIMIT:
                raise ValueError(f"must be between -{_INTEGER_LIMIT} and {_INTEGER_LIMIT}")
        return value


ObjectName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]


class DirectObjectInput(ColumnBoundInput):
    """Satu objek langsung. Nama di-trim. Nilai numerik divalidasi Calculation Service."""
    name: ObjectName
    object_kind: ObjectKind
    front_area_m2: float
    side_area_m2: float | None = None
    fixed_angle_deg: float | None = None
    mass_per_unit_kg: float
    elevation_m: float
    base_wind_coefficient: float
    quantity: int

    @model_validator(mode="after")
    def _kind_dimensions(self):
        # Sama dengan CHECK object_kind_dimensions, supaya ditolak 422 sebelum ke DB.
        has_side = self.side_area_m2 is not None
        has_angle = self.fixed_angle_deg is not None
        if self.object_kind == ObjectKind.omni and (has_side or has_angle):
            raise ValueError("omni objects cannot have sideAreaM2 or fixedAngleDeg")
        if self.object_kind == ObjectKind.directional and not (has_side and has_angle):
            raise ValueError("directional objects require sideAreaM2 and fixedAngleDeg")
        return self


class OverheadWireInput(ColumnBoundInput):
    """Satu kawat udara. Nilai numerik divalidasi Calculation Service."""
    name: ObjectName
    mass_per_length_kg_m: float
    diameter_mm: float
    elevation_m: float
    span_length_m: float
    # Persen, misalnya 3.
    sag_ratio_percent: float
    base_wind_coefficient: float
    fixed_angle_deg: float = 0
    vertical_angle_deg: float = 0


class ArmObjectInput(ColumnBoundInput):
    """Satu objek di lengan. Arah hadapnya mengikuti lengan. Directional wajib punya luas samping;
    Omni boleh kosong, dan bila diisi dipakai Calculation Service untuk torsi lengan."""
    name: ObjectName
    object_kind: ObjectKind
    front_area_m2: float
    side_area_m2: float | None = None
    mass_per_unit_kg: float
    horizontal_load_distance_m: float
    base_wind_coefficient: float
    quantity: int

    @model_validator(mode="after")
    def _kind_dimensions(self):
        # Sama dengan CHECK object_kind_dimensions, supaya ditolak 422 sebelum ke DB.
        if self.object_kind == ObjectKind.directional and self.side_area_m2 is None:
            raise ValueError("directional arm objects require sideAreaM2")
        return self


class ArmInput(ColumnBoundInput):
    """Satu lengan. Badan lengan dihitung Calculation Service, tidak dikirim sebagai objek."""
    name: ObjectName
    material_id: str
    diameter_mm: float
    thickness_mm: float
    total_length_m: float
    exposed_length_m: float
    installation_height_m: float
    fixed_angle_deg: float = 0
    objects: list[ArmObjectInput] = []

    @model_validator(mode="after")
    def _unique_object_names(self):
        names = [o.name for o in self.objects]
        if len(names) != len(set(names)):
            raise ValueError("arm objects names must be unique within an arm")
        return self


class StepPoleInput(ColumnBoundInput):
    """Satu step pole yang dikirim di body (bukan disalin dari katalog). Kolom sama dengan
    StepPoleColumnsMixin + material_id. Nilai numerik divalidasi Calculation Service."""
    name: ObjectName
    pole_type: PoleType
    material_id: str = Field(min_length=1)
    top_elevation_m: float
    diameter_lower_mm: float
    diameter_upper_mm: float | None = None
    thickness_lower_mm: float
    thickness_upper_mm: float | None = None

    @model_validator(mode="after")
    def _type_dimensions(self):
        # Sama dengan CHECK pole_type_dimensions, supaya ditolak 422 sebelum ke engine/DB.
        has_upper = (self.diameter_upper_mm is not None, self.thickness_upper_mm is not None)
        if self.pole_type == PoleType.straight and any(has_upper):
            raise ValueError("straight step poles cannot have diameterUpperMm or thicknessUpperMm")
        if self.pole_type == PoleType.taper and not all(has_upper):
            raise ValueError("taper step poles require diameterUpperMm and thicknessUpperMm")
        return self


class OpeningPartInput(ColumnBoundInput):
    """Satu opening pada tiang. Hanya geometri opening: diameter, tebal, material, dan momen
    diambil Calculation Service dari perhitungan tiang di tinggi opening."""
    name: ObjectName
    opening_type: OpeningPartType
    # Elevasi dari dasar tiang, di bawah puncak step pole tertinggi.
    evaluation_height_m: float = Field(ge=0)
    moment_source: OpeningMomentSource
    opening_width_mm: float = Field(gt=0)
    # Box saja.
    box_width_mm: float | None = Field(default=None, gt=0)
    box_dehaba_mm: float | None = Field(default=None, gt=0)
    box_thickness_mm: float | None = Field(default=None, gt=0)
    # Smart saja.
    flat_bar_thickness_mm: float | None = Field(default=None, gt=0)
    flat_bar_length_mm: float | None = Field(default=None, gt=0)
    flat_bar_distance_mm: float | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _type_dimensions(self):
        # Sama dengan CHECK opening_type_dimensions, supaya ditolak 422 sebelum ke engine/DB.
        box = (self.box_width_mm, self.box_dehaba_mm, self.box_thickness_mm)
        flat_bar = (self.flat_bar_thickness_mm, self.flat_bar_length_mm, self.flat_bar_distance_mm)
        kind = self.opening_type.value
        if self.opening_type == OpeningPartType.box:
            if any(v is None for v in box):
                raise ValueError("box openings require boxWidthMm, boxDehabaMm and boxThicknessMm")
            if self.box_thickness_mm * 2 >= self.box_width_mm:
                raise ValueError("boxThicknessMm x 2 must be smaller than boxWidthMm")
        elif any(v is not None for v in box):
            raise ValueError(f"{kind} openings cannot have boxWidthMm, boxDehabaMm or boxThicknessMm")
        if self.opening_type == OpeningPartType.smart:
            if any(v is None for v in flat_bar):
                raise ValueError("smart openings require flatBarThicknessMm, flatBarLengthMm and flatBarDistanceMm")
            if self.flat_bar_thickness_mm * 2 >= self.flat_bar_distance_mm:
                raise ValueError("flatBarThicknessMm x 2 must be smaller than flatBarDistanceMm")
        elif any(v is not None for v in flat_bar):
            raise ValueError(f"{kind} openings cannot have flatBarThicknessMm, flatBarLengthMm or flatBarDistanceMm")
        return self




class BaseplateInput(ColumnBoundInput):
    """Satu baseplate di dasar tiang. Momen dan diameter tiang diambil Calculation Service
    dari perhitungan tiang di 0 m."""
    name: ObjectName
    baseplate_type: CalculationBasePlateType
    # Square saja.
    width_mm: float | None = Field(default=None, gt=0)
    bolt_pitch_mm: float | None = Field(default=None, gt=0)
    # Round saja.
    diameter_mm: float | None = Field(default=None, gt=0)
    pitch_circle_diameter_mm: float | None = Field(default=None, gt=0)
    plate_thickness_mm: float = Field(gt=0)
    bolt_diameter_mm: float = Field(gt=0)
    # Wajib dan selalu dikirim, supaya nilai bawaan Calculation Service tidak pernah dipakai.
    concrete_strength_n_mm2: float
    # 8 rib saja, wajib dengan alasan yang sama.
    rib_angle_deg: float | None = Field(default=None, gt=0, lt=180)

    @field_validator("concrete_strength_n_mm2")
    @classmethod
    def _concrete_strength(cls, value: float) -> float:
        if value not in CONCRETE_STRENGTHS_N_MM2:
            raise ValueError(f"must be one of {', '.join(map(str, CONCRETE_STRENGTHS_N_MM2))}")
        return value

    @model_validator(mode="after")
    def _type_dimensions(self):
        # Sama dengan CHECK baseplate_type_dimensions dan baseplate_rib_angle, ditambah aturan
        # ukuran kontrak, supaya ditolak 422 sebelum ke engine/DB.
        kind = self.baseplate_type.value
        square = (self.width_mm, self.bolt_pitch_mm)
        round_ = (self.diameter_mm, self.pitch_circle_diameter_mm)
        if self.baseplate_type in SQUARE_BASEPLATE_TYPES:
            if any(v is None for v in square):
                raise ValueError(f"{kind} baseplates require widthMm and boltPitchMm")
            if any(v is not None for v in round_):
                raise ValueError(f"{kind} baseplates cannot have diameterMm or pitchCircleDiameterMm")
            if self.bolt_pitch_mm >= self.width_mm:
                raise ValueError("boltPitchMm must be smaller than widthMm")
        else:
            if any(v is None for v in round_):
                raise ValueError(f"{kind} baseplates require diameterMm and pitchCircleDiameterMm")
            if any(v is not None for v in square):
                raise ValueError(f"{kind} baseplates cannot have widthMm or boltPitchMm")
            if self.pitch_circle_diameter_mm >= self.diameter_mm:
                raise ValueError("pitchCircleDiameterMm must be smaller than diameterMm")
        if self.baseplate_type in RIB_ANGLE_BASEPLATE_TYPES:
            if self.rib_angle_deg is None:
                raise ValueError(f"{kind} baseplates require ribAngleDeg")
        elif self.rib_angle_deg is not None:
            raise ValueError(f"{kind} baseplates cannot have ribAngleDeg")
        return self


class FoundationCaissonInput(ColumnBoundInput):
    """Satu pondasi caisson. Beban diambil Calculation Service dari perhitungan tiang."""
    name: ObjectName
    caisson_type: CalculationCaissonType
    width_a_mm: float = Field(gt=0)
    width_b_mm: float = Field(gt=0)
    depth_mm: float = Field(gt=0)
    # Nilai tanah wajib dan selalu dikirim, supaya nilai bawaan Calculation Service tidak pernah dipakai.
    soil_n_value: float = Field(gt=0)
    soil_unit_weight_kn_m3: float = Field(gt=0)
    foundation_unit_weight_kn_m3: float = Field(gt=0)
    ground_reaction_coefficient_factor: float = Field(gt=0)


class CalculationInput(ColumnBoundInput):
    """Isian satu halaman perhitungan tiang standard: pilihan tinggi dan beban tiang.
    Selain tiang, semuanya boleh kosong. Step pole tidak diterima: dari katalog pilihan tinggi.
    Opening Smart, baseplate, dan foundation caisson hanya bisa dihitung di Project Tools (PoleToolInput)."""
    # True di Project Tools: opening Smart, baseplates, dan foundationCaissons diterima.
    accepts_project_tool_components: ClassVar[bool] = False
    pole_standard_height_id: str
    direct_objects: list[DirectObjectInput]
    overhead_wires: list[OverheadWireInput] = []
    arms: list[ArmInput] = []
    # Hanya design standard yang punya perhitungan opening (builder.OPENING_DESIGN_STANDARDS).
    opening_parts: list[OpeningPartInput] = []
    # Kosong = bawaan baris katalog. embedment = tanpa baseplate, hanya untuk baris on_gl
    # (builder.GROUND_POSITION_CHOICES). Keduanya tidak dikirim ke Calculation Service.
    ground_position: GroundPosition | None = None
    embedment_length_mm: float | None = Field(default=None, gt=0)
    # Simpan saja: salin ulang step pole dan posisi cek dari katalog walau tinggi tidak berubah.
    recopy_catalog: bool = False

    @model_validator(mode="before")
    @classmethod
    def _reject_project_tool_components(cls, data):
        # Field tak dikenal biasanya diabaikan; yang ini ditolak supaya pengirim tahu
        # baseplate dan foundation caisson tidak ikut dihitung dan tidak tersimpan.
        if not cls.accepts_project_tool_components and isinstance(data, dict):
            if data.get("baseplates"):
                raise ValueError("baseplates can only be calculated in Project Tools yet")
            if data.get("foundationCaissons") or data.get("foundation_caissons"):
                raise ValueError("foundationCaissons can only be calculated in Project Tools yet")
        return data

    @model_validator(mode="after")
    def _reject_smart_openings(self):
        if not self.accepts_project_tool_components and any(
            o.opening_type == OpeningPartType.smart for o in self.opening_parts
        ):
            raise ValueError("smart openings can only be calculated in Project Tools yet")
        return self

    @model_validator(mode="after")
    def _embedment_length(self):
        # Sama dengan CHECK embedment_length_mm, supaya ditolak 422 sebelum ke DB.
        if self.embedment_length_mm is not None and self.ground_position != GroundPosition.embedment:
            raise ValueError("embedmentLengthMm is only allowed when groundPosition is embedment")
        return self

    @model_validator(mode="after")
    def _unique_names(self):
        for field, rows in (
            ("directObjects", self.direct_objects),
            ("overheadWires", self.overhead_wires),
            ("arms", self.arms),
            ("openingParts", self.opening_parts),
        ):
            names = [row.name for row in rows]
            if len(names) != len(set(names)):
                raise ValueError(f"{field} names must be unique")
        return self



# ===== Geometri case =====
class StepPoleRead(CamelBaseModel):
    id: str
    name: str
    material_id: str
    pole_type: PoleType
    top_elevation_m: float
    diameter_lower_mm: float
    diameter_upper_mm: float | None = None
    thickness_lower_mm: float
    thickness_upper_mm: float | None = None
    quantity: int


class DirectObjectRead(CamelBaseModel):
    id: str
    name: str
    object_kind: ObjectKind
    front_area_m2: float
    side_area_m2: float | None = None
    fixed_angle_deg: float | None = None
    mass_per_unit_kg: float
    elevation_m: float
    base_wind_coefficient: float
    quantity: int


class OverheadWireRead(CamelBaseModel):
    id: str
    name: str
    mass_per_length_kg_m: float
    diameter_mm: float
    elevation_m: float
    span_length_m: float
    sag_ratio_percent: float
    base_wind_coefficient: float
    fixed_angle_deg: float
    vertical_angle_deg: float


class ArmObjectRead(CamelBaseModel):
    id: str
    name: str
    object_kind: ObjectKind
    front_area_m2: float
    side_area_m2: float | None = None
    mass_per_unit_kg: float
    horizontal_load_distance_m: float
    base_wind_coefficient: float
    quantity: int


class ArmRead(CamelBaseModel):
    id: str
    name: str
    material_id: str
    diameter_mm: float
    thickness_mm: float
    total_length_m: float
    exposed_length_m: float
    installation_height_m: float
    fixed_angle_deg: float
    # Dinamai sama dengan body Hitung/Simpan. Dibaca dari relasi arm_objects.
    objects: list[ArmObjectRead] = Field(default=[], validation_alias="arm_objects")


class OpeningPartRead(CamelBaseModel):
    id: str
    name: str
    opening_type: OpeningPartType
    evaluation_height_m: float
    moment_source: OpeningMomentSource
    opening_width_mm: float
    box_width_mm: float | None = None
    box_dehaba_mm: float | None = None
    box_thickness_mm: float | None = None
    flat_bar_thickness_mm: float | None = None
    flat_bar_length_mm: float | None = None
    flat_bar_distance_mm: float | None = None


class BaseplateRead(CamelBaseModel):
    id: str
    name: str
    baseplate_type: CalculationBasePlateType
    width_mm: float | None = None
    bolt_pitch_mm: float | None = None
    diameter_mm: float | None = None
    pitch_circle_diameter_mm: float | None = None
    plate_thickness_mm: float
    bolt_diameter_mm: float
    concrete_strength_n_mm2: float
    rib_angle_deg: float | None = None


class FoundationCaissonRead(CamelBaseModel):
    id: str
    name: str
    caisson_type: CalculationCaissonType
    width_a_mm: float
    width_b_mm: float
    depth_mm: float
    soil_n_value: float
    soil_unit_weight_kn_m3: float
    foundation_unit_weight_kn_m3: float
    ground_reaction_coefficient_factor: float


class CalculationCaseDetail(CalculationCaseRead):
    """GET satu case dan hasil Simpan: case beserta isi perhitungannya."""
    evaluated_positions_m: list[float] | None = None
    step_poles: list[StepPoleRead] = []
    direct_objects: list[DirectObjectRead] = []
    overhead_wires: list[OverheadWireRead] = []
    arms: list[ArmRead] = []
    # Dinamai sama dengan body Hitung/Simpan. Dibaca dari relasi calculation_openings.
    opening_parts: list[OpeningPartRead] = Field(default=[], validation_alias="calculation_openings")
    # Diisi Simpan Project Tools. Dibaca dari relasi calculation_base_plates, urut nama.
    baseplates: list[BaseplateRead] = Field(default=[], validation_alias="calculation_base_plates")
    # Diisi Simpan Project Tools. Dibaca dari relasi calculation_foundations, urut nama.
    foundation_caissons: list[FoundationCaissonRead] = Field(
        default=[], validation_alias="calculation_foundations"
    )
    # Keterangan, bukan palang. None = bukan tiang standard atau belum pilih tinggi.
    geometry_differs_from_catalog: bool | None = None



# ===== Tampilan hasil =====
# Nilai mesin. Frontend menampilkan ok/ng sebagai OK/NG.
CheckStatus = Literal["ok", "ng"]


class DisplayCheck(CamelBaseModel):
    """Satu pengecekan kekuatan, apa adanya dari Calculation Service. Tiang: per posisi
    cek dan wind case. Lengan: per lengan, tanpa posisi cek dan wind case."""
    component: str
    # Step pole di posisi cek, atau nama lengan.
    name: str
    evaluated_position_m: float | None = None
    wind_case: str | None = None
    check: str
    utilization_ratio: float
    # Teks Calculation Service: "OK" / "NG".
    status: str


class DisplayGoverning(CamelBaseModel):
    """Pengecekan dengan utilization_ratio terbesar (summary.governing)."""
    component: str
    name: str
    evaluated_position_m: float | None = None
    wind_case: str | None = None
    check: str
    utilization_ratio: float


class CalculationDisplay(CamelBaseModel):
    # Sama dengan status run: ng bila ada satu pengecekan NG.
    status: CheckStatus
    governing: DisplayGoverning
    checks: list[DisplayCheck]


class OpeningDisplayItem(CamelBaseModel):
    """Hasil satu opening, apa adanya dari Calculation Service."""
    name: str
    opening_type: OpeningPartType
    evaluation_height_m: float
    utilization_ratio: float
    # Teks Calculation Service: "OK" / "NG".
    status: str


class OpeningDisplayGoverning(CamelBaseModel):
    name: str
    utilization_ratio: float


class OpeningDisplay(CamelBaseModel):
    """Hasil perhitungan opening. Terpisah dari status tiang: opening NG tidak membuat run tiang NG."""
    status: CheckStatus
    governing: OpeningDisplayGoverning
    items: list[OpeningDisplayItem]


class BaseplateDisplayCheck(CamelBaseModel):
    """anchor_tension atau plate_bending, apa adanya dari Calculation Service."""
    check: str
    utilization_ratio: float
    # Teks Calculation Service: "OK" / "NG". Baseplate OK hanya bila ratio di bawah 1.0.
    status: str


class BaseplateDisplayItem(CamelBaseModel):
    name: str
    baseplate_type: CalculationBasePlateType
    # Teks Calculation Service: "OK" / "NG".
    status: str
    checks: list[BaseplateDisplayCheck]


class BaseplateDisplayGoverning(CamelBaseModel):
    name: str
    check: str
    utilization_ratio: float


class BaseplateDisplay(CamelBaseModel):
    """Hasil perhitungan baseplate. Terpisah dari status tiang, sama seperti opening."""
    status: CheckStatus
    governing: BaseplateDisplayGoverning
    items: list[BaseplateDisplayItem]


class FoundationCaissonRecommendation(CamelBaseModel):
    """Ukuran yang disarankan Calculation Service untuk beban dan tanah yang sama, dengan
    utilization ratio di bawah target_ratio. Hanya informasi: hasil, Simpan, dan laporan
    selalu memakai ukuran di isian."""
    width_a_mm: float
    width_b_mm: float
    depth_mm: float
    utilization_ratio: float
    target_ratio: float
    # Teks Calculation Service: "OK" / "NG".
    status: str


class FoundationCaissonDisplayItem(CamelBaseModel):
    """Hasil satu foundation caisson, apa adanya dari Calculation Service."""
    name: str
    caisson_type: CalculationCaissonType
    calculation_method: Literal["triangular", "trapezoidal"]
    utilization_ratio: float
    # Teks Calculation Service: "OK" / "NG".
    status: str
    # None: ukuran tidak ditemukan, atau run lama yang dihitung sebelum ada recommendation.
    recommendation: FoundationCaissonRecommendation | None = None


class FoundationCaissonDisplayGoverning(CamelBaseModel):
    name: str
    utilization_ratio: float


class FoundationCaissonDisplay(CamelBaseModel):
    """Hasil perhitungan foundation caisson. Terpisah dari status tiang."""
    status: CheckStatus
    governing: FoundationCaissonDisplayGoverning
    items: list[FoundationCaissonDisplayItem]


class OverallGoverning(CamelBaseModel):
    """Pengecekan penentu dari semua komponen. Field yang tidak dimiliki komponennya None:
    opening dan foundation caisson tanpa check; opening, baseplate, dan foundation caisson
    tanpa posisi cek dan wind case."""
    component: str
    name: str
    evaluated_position_m: float | None = None
    wind_case: str | None = None
    check: str | None = None
    utilization_ratio: float


class OverallDisplay(CamelBaseModel):
    """Status gabungan tiang, opening, baseplate, dan foundation caisson: NG bila salah satu NG."""
    status: CheckStatus
    governing: OverallGoverning



# ===== Data laporan =====
class ReportEquationDimension(CamelBaseModel):
    """Arti satu simbol H atau L. Hanya berlaku di persamaan yang membawanya."""
    symbol: str
    value_m: float


class ReportEquationTerm(CamelBaseModel):
    """Satu suku. unit_load_n per unit; moment_nm sudah termasuk quantity."""
    symbol: str
    name: str
    quantity: int
    unit_load_n: float
    lever: str
    lever_m: float
    moment_nm: float
    text: str


class ReportMomentEquation(CamelBaseModel):
    """Persamaan siap cetak. Total dari Calculation Service, bukan hasil menghitung teksnya."""
    text: str
    terms: list[ReportEquationTerm]
    moment_nm: float


class ReportWindEquations(CamelBaseModel):
    """Momen angin saja di satu posisi cek, tanpa tension overhead wire dan fix load arm."""
    dimensions: list[ReportEquationDimension]
    wind: ReportMomentEquation


class ReportArmEquations(ReportWindEquations):
    """Momen fix load dan momen angin di tumpuan arm."""
    fix_load: ReportMomentEquation


class ReportLoadRow(CamelBaseModel):
    """Satu baris tabel beban, apa adanya dari load_rows. Urutan Calculation Service:
    direct object, overhead wire, arm, lalu step pole dari atas. Satu baris arm = satu
    arm utuh, termasuk semua objeknya. arm_object hanya ada di run lama yang memecah
    arm; di run itu baris arm = badan arm saja."""
    kind: Literal["arm", "arm_object", "direct_object", "overhead_wire", "pole"]
    name: str
    quantity: int
    fix_load_n: float
    projected_area_m2: float | None = None
    wind_coefficient: float | None = None
    wind_load_n: float
    load_center_height_m: float
    # Null di baris arm (juga projected_area_m2 dan wind_coefficient, kecuali di run lama).
    wind_moment_nm: float | None = None
    # Kawat udara saja.
    wind_tension_n: float | None = None


class ReportSection(CamelBaseModel):
    """Pemeriksaan tiang di satu posisi cek pada wind case laporan. Field bertipe opsional
    bernilai None untuk run yang dihitung sebelum Calculation Service mengirimnya."""
    evaluated_position_m: float
    pole_name: str
    material_name: str
    diameter_mm: float
    thickness_mm: float
    section_modulus_cm3: float
    rows: list[ReportLoadRow]
    vertical_load_n: float
    wind_load_n: float
    # Beban angin seluruh lengan.
    arm_wind_load_n: float | None = None
    wind_tension_n: float
    horizontal_load_n: float
    arm_fix_load_moment_nm: float
    arm_fix_load_moment_x_nm: float | None = None
    arm_fix_load_moment_y_nm: float | None = None
    wind_tension_moment_x_nm: float | None = None
    wind_tension_moment_y_nm: float | None = None
    # Momen angin saja di sumbu X dan momen tension overhead wire di sumbu Y. Di run tanpa
    # equations keduanya bisa tercampur komponen lain bila overhead wire atau arm bersudut.
    ordinary_wind_moment_nm: float | None = None
    wire_tension_moment_nm: float | None = None
    combined_moment_x_nm: float
    combined_moment_y_nm: float
    bending_moment_nm: float
    calculated_stress_n_mm2: float
    allowable_stress_n_mm2: float
    utilization_ratio: float
    limit_ratio: float | None = None
    status: CheckStatus
    # Urutan suku = urutan rows, jadi P1 adalah baris pertama.
    equations: ReportWindEquations | None = None


class ReportSpecification(CamelBaseModel):
    """Sifat penampang satu step pole atau satu lengan, apa adanya dari Calculation Service.
    Step pole diukur di diameter dan tebal bawahnya; ada untuk setiap step pole, termasuk
    yang tanpa posisi cek."""
    # pole atau arm, sama dengan DisplayCheck.component.
    component: str
    name: str
    # Lengan: null.
    pole_type: PoleType | None = None
    material_name: str
    diameter_mm: float
    thickness_mm: float
    cross_section_area_cm2: float
    moment_of_inertia_cm4: float
    radius_of_gyration_cm: float
    unit_weight_kg_m: float


class ReportFoundationLoads(CamelBaseModel):
    """Gaya di dasar tiang: posisi cek terendah, arah laporan."""
    vertical_load_n: float
    horizontal_load_n: float
    bending_moment_nm: float
    

class ReportStepPole(CamelBaseModel):
    """Satu step pole yang dihitung run. Bentuk sama dengan step_poles, tanpa id.
    Straight: ukuran di kolom lower, upper kosong."""
    name: str
    pole_type: PoleType
    material_name: str
    top_elevation_m: float
    diameter_lower_mm: float
    diameter_upper_mm: float | None = None
    thickness_lower_mm: float
    thickness_upper_mm: float | None = None


class ReportDirectObject(CamelBaseModel):
    """Satu objek langsung yang dihitung run. Bentuk sama dengan direct_objects, tanpa id."""
    name: str
    object_kind: ObjectKind
    front_area_m2: float
    side_area_m2: float | None = None
    fixed_angle_deg: float | None = None
    mass_per_unit_kg: float
    elevation_m: float
    base_wind_coefficient: float
    quantity: int
    
    
class ReportOverheadWire(CamelBaseModel):
    """Satu kawat udara yang dihitung run. Bentuk sama dengan overhead_wires, tanpa id."""
    name: str
    mass_per_length_kg_m: float
    diameter_mm: float
    elevation_m: float
    span_length_m: float
    sag_ratio_percent: float
    base_wind_coefficient: float
    fixed_angle_deg: float
    vertical_angle_deg: float


class ReportArmObject(CamelBaseModel):
    """Satu objek lengan yang dihitung run. Bentuk sama dengan arm_objects, tanpa id."""
    name: str
    object_kind: ObjectKind
    front_area_m2: float
    side_area_m2: float | None = None
    mass_per_unit_kg: float
    horizontal_load_distance_m: float
    base_wind_coefficient: float
    quantity: int


class ReportArm(CamelBaseModel):
    """Satu lengan yang dihitung run. Bentuk sama dengan arms, tanpa id."""
    name: str
    material_name: str
    diameter_mm: float
    thickness_mm: float
    total_length_m: float
    exposed_length_m: float
    installation_height_m: float
    fixed_angle_deg: float
    objects: list[ReportArmObject]


class ReportGeometry(CamelBaseModel):
    """Tiang dan beban yang dihitung run, dari input_snapshot, bukan dari case saat ini."""
    # custom = geometri dari body tanpa pilihan tinggi (Project Tools); kolom pole standard None.
    pole_kind: PoleKind = PoleKind.standard
    pole_standard_name: str | None = None
    pole_standard_height: float | None = None
    ground_position: GroundPosition
    gl_elevation_m: float | None = None
    # Isian laporan, bukan bagian payload. None bila bukan embedment atau tidak diisi.
    embedment_length_mm: float | None = None
    # Urut dari puncak tertinggi, sama dengan payload Calculation Service.
    step_poles: list[ReportStepPole]
    # Urut nama, sama dengan payload Calculation Service.
    direct_objects: list[ReportDirectObject]
    overhead_wires: list[ReportOverheadWire]
    arms: list[ReportArm]


class ReportOverallCheck(DisplayGoverning):
    """Status run dan pengecekan penentu di semua posisi cek, wind case, dan lengan."""
    status: StatusCalculationRun


class ReportArmSpecification(CamelBaseModel):
    section_area_cm2: float
    section_modulus_cm3: float
    moment_of_inertia_cm4: float
    radius_of_gyration_cm: float
    unit_weight_kg_m: float
    mass_kg: float
    fix_load_n: float
    front_projected_area_m2: float
    center_length_m: float


class ReportArmLoad(CamelBaseModel):
    """Satu baris beban lengan, apa adanya. Baris pertama badan lengan (ArmBody),
    lalu objek dari yang terjauh."""
    name: str
    object_type: str
    quantity: int
    fix_load_n: float
    front_projected_area_m2: float
    wind_coefficient: float
    front_wind_load_n: float
    # Lever fix_load_moment_nm.
    horizontal_load_distance_m: float
    # Lever wind_moment_nm. Badan arm: setengah exposed length. None untuk run lama, yang
    # memakai horizontal_load_distance_m.
    wind_load_distance_m: float | None = None
    fix_load_moment_nm: float
    wind_moment_nm: float
    # Pada wind case laporan; berbeda dari nilai depan bila lengan tidak terpasang 0 derajat.
    # None untuk run yang dihitung sebelum Calculation Service mengirimnya.
    projected_area_m2: float | None = None
    wind_load_n: float | None = None


class ReportArmResult(CamelBaseModel):
    """Hasil satu lengan. Pemeriksaan tidak bergantung posisi cek maupun wind case. Field
    bertipe opsional bernilai None untuk run yang dihitung sebelum Calculation Service
    mengirimnya."""
    name: str
    quantity: int | None = None
    specification: ReportArmSpecification
    loads: list[ReportArmLoad]
    total_fix_load_n: float
    total_fix_load_moment_nm: float
    total_wind_moment_nm: float
    # Jumlah beban angin objek lengan pada wind case laporan.
    wind_load_n: float | None = None
    bending_moment_nm: float
    calculated_stress_n_mm2: float
    allowable_stress_n_mm2: float
    utilization_ratio: float
    limit_ratio: float | None = None
    status: CheckStatus
    # Urutan suku = urutan loads, jadi W1 dan P1 adalah badan arm.
    equations: ReportArmEquations | None = None


class ReportOverheadWireResult(CamelBaseModel):
    """Hasil satu kawat udara pada wind case laporan."""
    name: str
    wind_coefficient: float
    fix_load_per_length_n_m: float
    fixed_tension_n: float
    combined_wind_line_load_n_m: float
    wind_tension_n: float


class ReportOpeningBoxGeometry(CamelBaseModel):
    outer_radius_mm: float
    inner_radius_mm: float
    opening_half_angle_rad: float
    box_edge_half_angle_rad: float
    opening_angle_sin: float
    opening_angle_cos: float
    box_edge_angle_sin: float
    box_edge_angle_cos: float
    c_mm: float
    d_mm: float
    e_mm: float
    f_mm: float
    g_mm: float
    h_mm: float


class ReportOpeningBoxSection(CamelBaseModel):
    box_groove_ix_cm4: float
    box_after_opening_ix_cm4: float
    pole_after_opening_ix_cm4: float
    combined_ix_cm4: float
    box_groove_iy_cm4: float
    box_after_opening_iy_cm4: float
    pole_after_opening_iy_cm4: float
    combined_iy_cm4: float
    section_modulus_zx_cm3: float
    section_modulus_zy1_cm3: float
    section_modulus_zy2_cm3: float


class ReportOpeningRTypeGeometry(CamelBaseModel):
    outer_radius_mm: float
    inner_radius_mm: float
    opening_half_angle_rad: float
    centroid_offset_h_mm: float
    g_mm: float


class ReportOpeningRTypeSection(CamelBaseModel):
    moment_of_inertia_x_cm4: float
    moment_of_inertia_y_cm4: float
    section_modulus_x_cm3: float
    section_modulus_y1_cm3: float
    section_modulus_y2_cm3: float


class ReportOpeningSmartGeometry(CamelBaseModel):
    outer_radius_mm: float
    inner_radius_mm: float
    flat_bar_crossing_x_mm: float
    upper_flat_bar_crossing_y_mm: float
    lower_flat_bar_crossing_y_mm: float
    opening_half_angle_rad: float
    pole_after_cut_centroid_x_mm: float
    flat_bar_centroid_x_mm: float
    upper_flat_bar_centroid_y_mm: float
    lower_flat_bar_centroid_y_mm: float
    pole_after_cut_area_mm2: float
    flat_bar_area_mm2: float
    combined_centroid_x_mm: float
    distance_to_flat_bar_edge_mm: float
    distance_to_pole_edge_mm: float


class ReportOpeningSmartSection(CamelBaseModel):
    outer_distance_x_mm: float
    outer_distance_y1_mm: float
    outer_distance_y2_mm: float
    moment_of_inertia_x_cm4: float
    moment_of_inertia_y_cm4: float
    section_modulus_zx_cm3: float
    section_modulus_zy1_cm3: float
    section_modulus_zy2_cm3: float


class ReportOpeningPartBase(CamelBaseModel):
    """Hasil satu opening, apa adanya dari Calculation Service (sudah dibulatkan)."""
    name: str
    evaluation_height_m: float
    moment_source: OpeningMomentSource
    opening_width_mm: float
    # Tinggi asal momen dan momen gabungan angin lurus di sana.
    moment_evaluation_height_m: float
    max_bending_moment_nm: float
    # Step pole di tinggi opening: diameter di tinggi itu, tebal bawah.
    pole_name: str
    material_name: str
    pole_diameter_mm: float
    pole_thickness_mm: float
    # Zx, Zy1, atau Zy2: section modulus terkecil.
    governing_section_modulus_name: str
    governing_section_modulus_cm3: float
    calculated_stress_n_mm2: float
    allowable_stress_n_mm2: float
    utilization_ratio: float
    limit_ratio: float
    status: CheckStatus
    # Teks laporan bahasa Jepang dari Calculation Service.
    engineering_note: str
    # Momen angin di moment_evaluation_height_m. Stress memakai max_bending_moment_nm
    # (momen gabungan). None untuk run sebelum Calculation Service mengirimnya.
    equations: ReportWindEquations | None = None


class ReportBoxOpeningPart(ReportOpeningPartBase):
    opening_type: Literal["box"]
    box_width_mm: float
    box_dehaba_mm: float
    box_thickness_mm: float
    geometry: ReportOpeningBoxGeometry
    section_properties: ReportOpeningBoxSection


class ReportRTypeOpeningPart(ReportOpeningPartBase):
    opening_type: Literal["r_type"]
    geometry: ReportOpeningRTypeGeometry
    section_properties: ReportOpeningRTypeSection


class ReportSmartOpeningPart(ReportOpeningPartBase):
    opening_type: Literal["smart"]
    flat_bar_thickness_mm: float
    flat_bar_length_mm: float
    flat_bar_distance_mm: float
    geometry: ReportOpeningSmartGeometry
    section_properties: ReportOpeningSmartSection


ReportOpeningPart = Annotated[
    ReportBoxOpeningPart | ReportRTypeOpeningPart | ReportSmartOpeningPart,
    Field(discriminator="opening_type"),
]


class ReportOpeningSummary(CamelBaseModel):
    """Status gabungan opening (NG bila ada satu opening NG). Tidak ikut status run tiang."""
    status: CheckStatus
    governing: OpeningDisplayGoverning


class ReportBaseplateWindCase(CamelBaseModel):
    """Arah angin asal momen baseplate."""
    code: str
    angle_deg: float


class ReportBaseplateSquare4RibGeometry(CamelBaseModel):
    distance_bolt_to_plate_side_mm: float
    tension_bolt_to_compression_edge_mm: float
    plate_lever_arm_l1_mm: float
    effective_width_b1_mm: float
    diagonal_width_b2_mm: float


class ReportBaseplateSquare8RibGeometry(CamelBaseModel):
    distance_bolt_to_plate_side_mm: float
    tension_bolt_to_compression_edge_mm: float
    rib_distribution_h_mm: float
    rib_distribution_g_mm: float
    rib_angle_deg: float


class ReportBaseplateRoundGeometry(CamelBaseModel):
    pole_diameter_at_base_mm: float
    bolt_to_center_l2_mm: float
    bolt_to_center_dt_mm: float
    bolt_to_rib_edge_l1_mm: float
    rib_edge_width_b1_mm: float
    rib_to_plate_edge_b2_mm: float
    plate_outer_radius_a_mm: float


class ReportAnchorBolt(CamelBaseModel):
    total_bolt_count: int
    tension_side_bolt_count: int
    cross_section_area_per_bolt_cm2: float
    tension_force_per_bolt_n: float
    allowable_adhesion_stress_n_mm2: float
    calculated_adhesion_length_mm: float
    minimum_20d_length_mm: float
    required_minimum_anchor_length_mm: float


class ReportBaseplatePlate(CamelBaseModel):
    bending_effect_value: float
    # N.mm untuk Square 4 rib, N.m/m untuk tipe lain.
    bending_effect_unit: str


class ReportBaseplateCheck(CamelBaseModel):
    check: str
    calculated_stress_n_mm2: float
    allowable_stress_n_mm2: float
    utilization_ratio: float
    limit_ratio: float
    status: CheckStatus


class ReportBaseplateBase(CamelBaseModel):
    """Hasil satu baseplate, apa adanya dari Calculation Service (sudah dibulatkan).
    Selalu di dasar tiang (0 m), dengan momen gabungan terbesar dari semua arah yang dihitung."""
    name: str
    plate_thickness_mm: float
    bolt_diameter_mm: float
    concrete_strength_n_mm2: float
    evaluation_height_m: float
    wind_case: ReportBaseplateWindCase
    pole_name: str
    pole_diameter_mm: float
    max_combined_moment_nm: float
    anchor_bolt: ReportAnchorBolt
    plate: ReportBaseplatePlate
    checks: list[ReportBaseplateCheck]
    status: CheckStatus


class ReportSquare4RibBaseplate(ReportBaseplateBase):
    baseplate_type: Literal["square_4_rib_4_bolt"]
    width_mm: float
    bolt_pitch_mm: float
    geometry: ReportBaseplateSquare4RibGeometry


class ReportSquare8RibBaseplate(ReportBaseplateBase):
    baseplate_type: Literal["square_8_rib_4_bolt", "square_8_rib_8_bolt"]
    width_mm: float
    bolt_pitch_mm: float
    rib_angle_deg: float
    geometry: ReportBaseplateSquare8RibGeometry


class ReportRoundBaseplate(ReportBaseplateBase):
    baseplate_type: Literal["round_4_rib_4_bolt"]
    diameter_mm: float
    pitch_circle_diameter_mm: float
    geometry: ReportBaseplateRoundGeometry


ReportBaseplate = Annotated[
    ReportSquare4RibBaseplate | ReportSquare8RibBaseplate | ReportRoundBaseplate,
    Field(discriminator="baseplate_type"),
]


class ReportBaseplateSummary(CamelBaseModel):
    """Status gabungan baseplate (NG bila ada satu baseplate NG). Tidak ikut status run tiang."""
    status: CheckStatus
    governing: BaseplateDisplayGoverning


class ReportFoundationCaissonWindCase(CamelBaseModel):
    """Arah angin asal beban foundation caisson."""
    code: str
    angle_deg: float


class ReportFoundationCaissonSoilCoefficients(CamelBaseModel):
    internal_friction_angle_deg: float
    internal_friction_angle_rad: float
    wall_friction_angle_rad: float
    passive_pressure_angle_rad: float
    passive_earth_pressure_coefficient: float
    deformation_modulus_n_cm2: float
    horizontal_reference_width_cm: float
    vertical_reference_width_cm: float
    horizontal_base_coefficient_n_cm3: float
    vertical_base_coefficient_n_cm3: float
    horizontal_ground_reaction_coefficient_n_cm3: float
    vertical_ground_reaction_coefficient_n_cm3: float


class ReportFoundationCaissonBetaSolver(CamelBaseModel):
    beta_rad: float | None = None
    beta_deg: float | None = None
    residual: float | None = None
    relative_error: float | None = None
    iteration_count: int
    converged: bool


class ReportFoundationCaissonCalculationValues(CamelBaseModel):
    half_width_ratio_n: float
    foundation_weight_left_value_kn: float | None = None
    beta_v1: float | None = None
    beta_v2: float | None = None
    beta_equation_right_value_kn: float | None = None
    trapezoidal_shape_factor: float | None = None
    k1: float
    k2: float
    k3: float
    rotation_angle_rad: float


class ReportFoundationCaisson(CamelBaseModel):
    """Hasil satu foundation caisson, apa adanya dari Calculation Service."""
    name: str
    caisson_type: CalculationCaissonType
    width_a_mm: float
    width_b_mm: float
    depth_mm: float
    soil_n_value: float
    soil_unit_weight_kn_m3: float
    foundation_unit_weight_kn_m3: float
    ground_reaction_coefficient_factor: float
    evaluation_height_m: float
    wind_case: ReportFoundationCaissonWindCase
    horizontal_load_n: float
    combined_moment_nm: float
    calculation_method: Literal["triangular", "trapezoidal"]
    soil_coefficients: ReportFoundationCaissonSoilCoefficients
    beta_solver: ReportFoundationCaissonBetaSolver
    calculation_values: ReportFoundationCaissonCalculationValues
    stability_demand: float
    stability_capacity: float
    utilization_ratio: float
    limit_ratio: float
    status: CheckStatus


class ReportFoundationCaissonSummary(CamelBaseModel):
    """Status gabungan foundation caisson (NG bila ada satu caisson NG). Tidak ikut status run tiang."""
    status: CheckStatus
    governing: FoundationCaissonDisplayGoverning


# ===== Header laporan =====
ReportText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
OptionalReportText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)]


class ReportHeaderWrite(CamelBaseModel):
    """Body PUT: mengganti seluruh header. Field opsional yang tidak dikirim menjadi kosong."""
    region_code_id: str
    department_code_id: str | None = None
    author_code_id: str | None = None
    report_number: ReportText
    design_request_management_no: ReportText
    report_title_1: ReportText
    report_title_2: OptionalReportText | None = None
    report_title_3: OptionalReportText | None = None

    @field_validator("report_title_2", "report_title_3")
    @classmethod
    def _blank_title_is_empty(cls, value: str | None) -> str | None:
        # Form mengirim "" untuk baris judul yang tidak dipakai.
        return value or None


class ReportHeaderCode(CamelBaseModel):
    id: str
    code: str
    label: str


class ReportHeaderRead(CamelBaseModel):
    calculation_case_id: str
    region_code: ReportHeaderCode
    department_code: ReportHeaderCode | None = None
    author_code: ReportHeaderCode | None = None
    report_number: str
    design_request_management_no: str
    report_title_1: str
    report_title_2: str | None = None
    report_title_3: str | None = None
    updated_at: datetime


class CalculationReport(CamelBaseModel):
    # None untuk preview Project Tools: dihitung tanpa run tersimpan.
    run_id: str | None = None
    # Header milik case saat dibaca (tabel reports), bukan bagian run. None bila belum diisi.
    header: ReportHeaderRead | None = None
    template: str
    design_standard_code: int
    design_standard_name: str
    # Wind case yang ditampilkan di bagian pemeriksaan.
    wind_case: str
    design_wind_speed_m_s: float
    wind_pressure_n_m2: float
    allowable_stress_n_mm2: float
    # Dari conditions Calculation Service. None untuk run yang dihitung sebelum dikirim.
    pole_shape_factor: float | None = None
    arm_object_shape_factor: float | None = None
    overhead_wire_shape_factor: float | None = None
    # Allowable posisi cek pertama pada wind case pertama, seperti spreadsheet asal.
    short_term_allowable_bending_stress_n_mm2: float | None = None
    geometry: ReportGeometry
    # Step pole dari puncak tertinggi seperti geometry.step_poles, lalu lengan urut nama
    # seperti geometry.arms.
    specifications: list[ReportSpecification]
    # Urut dari posisi cek tertinggi.
    sections: list[ReportSection]
    foundation: ReportFoundationLoads
    overall: ReportOverallCheck
    arms: list[ReportArmResult]
    overhead_wires: list[ReportOverheadWireResult]
    # Kosong bila case tanpa opening, dan untuk run sebelum opening bisa dihitung.
    opening_parts: list[ReportOpeningPart] = []
    opening_summary: ReportOpeningSummary | None = None
    # Kosong bila case tanpa baseplate, dan untuk run sebelum baseplate bisa dihitung.
    baseplates: list[ReportBaseplate] = []
    baseplate_summary: ReportBaseplateSummary | None = None
    # Kosong bila case tanpa foundation caisson, dan untuk run sebelum caisson bisa dihitung.
    foundation_caissons: list[ReportFoundationCaisson] = []
    foundation_caisson_summary: ReportFoundationCaissonSummary | None = None


# ===== Laporan New JIL =====
# Nilai apa adanya dari jawaban Calculation Service (sudah dibulatkan), satuan Calculation
# Service. Formatter hanya memilih arah dan menyusun.
NewJilGroup = Literal["straight_a", "straight_b", "oblique"]


class NewJilConditions(CamelBaseModel):
    wind_speed_m_s: float
    wind_pressure_n_m2: float
    horizontal_acceleration_m_s2: float
    response_ratio: float


class NewJilPoleSpecification(CamelBaseModel):
    """Satu step pole. Nilai seluruh step pole, tidak bergantung posisi cek."""
    name: str
    pole_type: PoleType
    material_name: str
    diameter_mm: float
    thickness_mm: float
    cross_section_area_cm2: float
    moment_of_inertia_cm4: float
    radius_of_gyration_cm: float
    section_modulus_cm3: float
    unit_weight_kg_m: float
    length_m: float
    mass_kg: float
    fix_load_n: float
    fix_load_per_meter_n_m: float
    projected_area_m2: float


class NewJilDirectObject(CamelBaseModel):
    """Beban satu objek langsung, tidak bergantung arah. Omni: samping = depan."""
    name: str
    quantity: int
    mass_kg: float
    front_wind_load_n: float
    side_wind_load_n: float


class NewJilWireWind(CamelBaseModel):
    """Beban garis dan tegangan kawat pada sudut serang tetap."""
    combined_wind_line_load_n_m: float
    wind_tension_n: float


class NewJilOverheadWire(CamelBaseModel):
    name: str
    wind_coefficient: float
    fix_load_per_length_n_m: float
    fixed_tension_n: float
    mass_kg: float
    front_wind_load_n: float
    # Angin tegak lurus kawat (90 derajat) dan miring (45 derajat).
    straight_wind: NewJilWireWind
    oblique_wind: NewJilWireWind
    seismic_load_n: float
    seismic_tension_n: float


class NewJilCheck(CamelBaseModel):
    check: str
    moment_nm: float
    stress_n_mm2: float
    allowable_stress_n_mm2: float
    utilization_ratio: float
    status: CheckStatus
    # Cek gabungan tiang saja.
    maximum_shear_stress_n_mm2: float | None = None


class NewJilArmSpecification(ReportArmSpecification):
    fix_load_per_meter_n_m: float


class NewJilArmLoad(ReportArmLoad):
    """Satu baris beban lengan. Baris pertama badan lengan, lalu objek dari yang terjauh."""
    mass_kg: float
    side_wind_load_n: float
    seismic_load_n: float
    seismic_moment_nm: float


class NewJilArmTotals(CamelBaseModel):
    fix_load_n: float
    fix_load_moment_nm: float
    wind_moment_nm: float
    front_wind_load_n: float
    seismic_load_n: float
    seismic_moment_nm: float


class NewJilArm(CamelBaseModel):
    """Hasil satu lengan. Tidak bergantung posisi cek maupun arah."""
    name: str
    specification: NewJilArmSpecification
    loads: list[NewJilArmLoad]
    totals: NewJilArmTotals
    # Urutan Calculation Service: fix load, angin, seismik.
    checks: list[NewJilCheck]


class NewJilLoadRow(ReportLoadRow):
    seismic_load_n: float | None = None
    seismic_moment_nm: float | None = None
    wind_torque_nm: float | None = None
    seismic_torque_nm: float | None = None


class NewJilPositionComponent(CamelBaseModel):
    fix_load_n: float
    seismic_load_n: float
    seismic_moment_nm: float


class NewJilPositionComponents(CamelBaseModel):
    """Subtotal per jenis komponen di satu posisi cek, tidak bergantung arah."""
    pole: NewJilPositionComponent
    direct_object: NewJilPositionComponent
    arm: NewJilPositionComponent
    overhead_wire: NewJilPositionComponent


class NewJilWindComponent(CamelBaseModel):
    wind_load_n: float
    wind_moment_nm: float


class NewJilWindComponents(CamelBaseModel):
    pole: NewJilWindComponent
    direct_object: NewJilWindComponent
    arm: NewJilWindComponent
    overhead_wire: NewJilWindComponent


class NewJilWindCaseTotals(CamelBaseModel):
    wind_load_n: float
    wind_load_x_n: float
    wind_load_y_n: float
    wind_tension_n: float
    wind_tension_x_n: float
    wind_tension_y_n: float
    resultant_horizontal_load_n: float
    resultant_horizontal_load_x_n: float
    resultant_horizontal_load_y_n: float
    fix_load_moment_x_nm: float
    fix_load_moment_y_nm: float
    fix_load_moment_nm: float
    # Momen angin saja, tanpa fix load dan tegangan kawat.
    wind_moment_nm: float
    wind_moment_x_nm: float
    wind_moment_y_nm: float
    wind_tension_moment_x_nm: float
    wind_tension_moment_y_nm: float
    combined_moment_x_nm: float
    combined_moment_y_nm: float
    combined_moment_nm: float
    wind_torsional_moment_nm: float
    seismic_tension_moment_nm: float
    combined_seismic_moment_nm: float
    seismic_torsional_moment_nm: float


class NewJilWindCase(CamelBaseModel):
    """Satu arah angin di satu posisi cek, apa adanya."""
    code: str
    angle_deg: float
    totals: NewJilWindCaseTotals
    component_totals: NewJilWindComponents
    load_rows: list[NewJilLoadRow]
    # Urutan Calculation Service: fix load, angin (lentur, torsi, gabungan), seismik
    # (lentur, torsi, gabungan).
    checks: list[NewJilCheck]


class NewJilDirectionGroup(CamelBaseModel):
    """Satu kelompok arah formulir: straight_a = N dan S, straight_b = E dan W,
    oblique = empat arah diagonal. Tiap tabel memakai arah terpilih keluarganya."""
    group: NewJilGroup
    # |Momen fix load| terbesar; sama besar: arah terakhir.
    fix_load: NewJilWindCase
    # Momen gabungan angin terbesar; sama besar: arah pertama. Dipakai juga tabel torsi
    # dan geser gabungan angin.
    wind: NewJilWindCase
    # Momen gabungan seismik terbesar; sama besar: arah terakhir. Dipakai juga tabel
    # torsi dan geser gabungan seismik.
    seismic: NewJilWindCase


class NewJilSectionProperties(CamelBaseModel):
    material_name: str
    diameter_mm: float
    thickness_mm: float
    section_modulus_cm3: float
    moment_of_inertia_cm4: float
    polar_moment_of_inertia_cm4: float


class NewJilSection(CamelBaseModel):
    """Satu posisi cek."""
    evaluated_position_m: float
    pole_name: str
    section: NewJilSectionProperties
    vertical_fix_load_n: float
    seismic_load_n: float
    seismic_moment_nm: float
    seismic_tension_n: float
    resultant_seismic_load_n: float
    component_totals: NewJilPositionComponents
    # Urutan straight_a, straight_b, oblique.
    groups: list[NewJilDirectionGroup]


class NewJilReport(CamelBaseModel):
    # None untuk preview Project Tools: dihitung tanpa run tersimpan.
    run_id: str | None = None
    # Header milik case saat dibaca (tabel reports), bukan bagian run. None bila belum diisi.
    header: ReportHeaderRead | None = None
    template: str
    design_standard_code: int
    design_standard_name: str
    # Tanggal sampul = waktu run dihitung. None untuk preview Project Tools.
    run_at: datetime | None = None
    # Sementara berisi nama pole standard; label jenis tiang belum didefinisikan.
    # None untuk tiang custom (tanpa pole standard).
    pole_type_label: str | None = None
    conditions: NewJilConditions
    geometry: ReportGeometry
    # Urutan Calculation Service, sama dengan geometry.step_poles.
    pole_specifications: list[NewJilPoleSpecification]
    direct_objects: list[NewJilDirectObject]
    arms: list[NewJilArm]
    overhead_wires: list[NewJilOverheadWire]
    # Urut dari posisi cek tertinggi. Yang terakhir = dasar tiang (gaya di fondasi).
    sections: list[NewJilSection]
    overall: ReportOverallCheck


# ===== Run =====
class CalculationRunContext(CamelBaseModel):
    """input_snapshot.context: nilai yang dipakai saat run dibuat, bukan nilai sekarang.
    Pasangan staleCauses: menunjukkan apa yang berbeda dari isian dan kondisi sekarang."""
    design_standard_id: str
    design_standard_name: str
    design_standard_code: int
    wind_speed: float | None = None
    air_density: float
    # Hanya untuk design standard yang memakai kondisi seismik; selain itu None.
    horizontal_acceleration: float | None = None
    response_ratio: float | None = None
    # Run lama tidak membawa kunci ini; semuanya standard.
    pole_kind: PoleKind = PoleKind.standard
    # None untuk tiang custom (tanpa pilihan tinggi).
    pole_standard_id: str | None = None
    pole_standard_name: str | None = None
    pole_standard_height_id: str | None = None
    pole_standard_height: float | None = None
    ground_position: GroundPosition
    gl_elevation_m: float | None = None
    embedment_length_mm: float | None = None
    # Versi engine Calculation Service saat Simpan (GET /). None bila tidak terbaca, dan
    # untuk run lama.
    engine_version: str | None = None


# Alasan run terbaru tidak lagi menggambarkan isian atau kondisi request (builder.run_stale_causes).
StaleCause = Literal["input", "conditions"]


class OpeningRunRead(CamelBaseModel):
    """Run opening: perhitungan opening atas run tiang induknya."""
    id: str
    status: StatusCalculationRun
    utilization_ratio: float | None = None
    # None untuk run failed.
    display: OpeningDisplay | None = None
    # Jawaban penolakan Calculation Service. Hanya terisi untuk run failed.
    error_snapshot: dict[str, Any] | None = None


class BaseplateRunRead(CamelBaseModel):
    """Run baseplate: perhitungan baseplate atas run tiang induknya."""
    id: str
    status: StatusCalculationRun
    utilization_ratio: float | None = None
    # None untuk run failed.
    display: BaseplateDisplay | None = None
    # Jawaban penolakan Calculation Service. Hanya terisi untuk run failed.
    error_snapshot: dict[str, Any] | None = None


class FoundationCaissonRunRead(CamelBaseModel):
    """Run foundation caisson: perhitungan caisson atas run tiang induknya."""
    id: str
    status: StatusCalculationRun
    utilization_ratio: float | None = None
    # None untuk run failed.
    display: FoundationCaissonDisplay | None = None
    # Jawaban penolakan Calculation Service. Hanya terisi untuk run failed.
    error_snapshot: dict[str, Any] | None = None


class CalculationRunRead(CamelBaseModel):
    """GET .../runs: run terbaru case. Snapshot mentah tetap di database dan dibaca laporan."""
    id: str
    status: StatusCalculationRun
    utilization_ratio: float | None = None
    run_at: datetime
    run_by_user_id: str
    context: CalculationRunContext
    # Disusun saat dibaca, tidak disimpan. None untuk run failed.
    display: CalculationDisplay | None = None
    # Jawaban penolakan Calculation Service. Hanya terisi untuk run failed.
    error_snapshot: dict[str, Any] | None = None
    # Kosong = run masih menggambarkan isian dan kondisi sekarang.
    stale_causes: list[StaleCause]
    # Run opening yang dihitung atas run ini. None bila case tanpa opening.
    opening_run: OpeningRunRead | None = None
    # Run baseplate yang dihitung atas run ini. None bila case tanpa baseplate.
    baseplate_run: BaseplateRunRead | None = None
    # Run foundation caisson yang dihitung atas run ini. None bila case tanpa caisson.
    foundation_caisson_run: FoundationCaissonRunRead | None = None



class RunNotCreated(CamelBaseModel):
    reason: str
    message: str


class CalculationSaveResult(CamelBaseModel):
    """Jawaban Simpan. Run dibuat: run_id dan status terisi. Tidak dibuat: run_not_created."""
    run_id: str | None = None
    status: StatusCalculationRun | None = None
    run_not_created: RunNotCreated | None = None
    # Terisi bila case punya opening dan run tiang tidak failed.
    opening_run_id: str | None = None
    opening_status: StatusCalculationRun | None = None


# ===== Draft isian perhitungan =====
# Kunci yang boleh ada di draft: field CalculationInput dalam camelCase, tanpa recopyCatalog
# (aksi Simpan, bukan isian). Nilainya tidak divalidasi: draft boleh setengah jadi.
CALCULATION_DRAFT_KEYS = frozenset({
    "poleStandardHeightId",
    "directObjects",
    "overheadWires",
    "arms",
    "openingParts",
    "groundPosition",
    "embedmentLengthMm",
})
# Batas ukuran draft dalam byte JSON.
CALCULATION_DRAFT_MAX_BYTES = 256 * 1024


class CalculationDraftRead(CamelBaseModel):
    input: dict[str, Any]
    saved_at: datetime


class CalculateResult(CamelBaseModel):
    """Hasil Hitung: status dan tampilan hasil. Payload dan jawaban mentah ada di run (Simpan)."""
    status: StatusCalculationRun
    display: CalculationDisplay
    # Hasil opening. None bila isian tanpa opening.
    opening: OpeningDisplay | None = None
    # Hasil baseplate. None bila isian tanpa baseplate.
    baseplate: BaseplateDisplay | None = None
    # Hasil foundation caisson. None bila isian tanpa foundation caisson.
    foundation_caisson: FoundationCaissonDisplay | None = None
    # Status gabungan semua komponen. Hanya Project Tools design standard 3; selain itu None.
    # status dan display tetap milik tiang.
    overall: OverallDisplay | None = None
