import uuid
import enum
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    Enum,
    ForeignKey,
    String,
    Numeric,
    Integer,
    UniqueConstraint
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.database.models.geometry import (
    ArmColumnsMixin,
    ArmObjectColumnsMixin,
    DirectObjectColumnsMixin,
    StepPoleColumnsMixin,
    arm_constraints,
    arm_object_constraints,
    direct_object_constraints,
    step_pole_constraints,
)

if TYPE_CHECKING:
    from app.database.models.calculation import CalculationCase



# === Step Pole ===
class StepPole(Base, StepPoleColumnsMixin):
    __tablename__ = "step_poles"
    __table_args__ = step_pole_constraints("step_poles", "calculation_case_id")

    id: Mapped[str] = mapped_column(
        String,
        primary_key=True, default=lambda: str(uuid.uuid4())
    )

    calculation_case_id: Mapped[str] = mapped_column(
        String,
        ForeignKey('calculation_cases.id', ondelete="CASCADE", onupdate="CASCADE")
    )

    material_id: Mapped[str] = mapped_column(
        String,
        ForeignKey('materials.id', ondelete="RESTRICT", onupdate="CASCADE")
    )

    # Tidak dikirim ke engine. Aplikasi menolak nilai selain 1.
    quantity: Mapped[int] = mapped_column(
        Integer,
        nullable=False
    )

    # Child
    calculation_case: Mapped["CalculationCase"] = relationship(
        back_populates="step_poles"
    )



# === Direct Object ===
class DirectObject(Base, DirectObjectColumnsMixin):
    __tablename__ = "direct_objects"
    __table_args__ = direct_object_constraints("direct_objects", "calculation_case_id")

    id: Mapped[str] = mapped_column(
        String,
        primary_key=True,
        default=lambda: str(uuid.uuid4())
    )

    calculation_case_id: Mapped[str] = mapped_column(
        String,
        ForeignKey('calculation_cases.id', ondelete="CASCADE", onupdate="CASCADE")
    )

    # Child
    calculation_case: Mapped["CalculationCase"] = relationship(
        back_populates="direct_objects"
    )


# === Overhead Wires ===
class OverheadWire(Base):
    """Isian user, tanpa katalog. Nama dan satuan kolom mengikuti kontrak Calculation Service."""
    __tablename__ = "overhead_wires"
    __table_args__ = (
        UniqueConstraint("calculation_case_id", "name", name="uq_overhead_wires_name"),
    )

    id: Mapped[str] = mapped_column(
        String,
        primary_key=True,
        default=lambda: str(uuid.uuid4())
    )

    calculation_case_id: Mapped[str] = mapped_column(
        String,
        ForeignKey('calculation_cases.id', ondelete="CASCADE", onupdate="CASCADE")
    )

    name: Mapped[str] = mapped_column(
        String,
        nullable=False
    )

    mass_per_length_kg_m: Mapped[Decimal] = mapped_column(
        Numeric(10, 5),
        nullable=False
    )

    diameter_mm: Mapped[Decimal] = mapped_column(
        Numeric(10, 5),
        nullable=False
    )

    elevation_m: Mapped[Decimal] = mapped_column(
        Numeric(10, 5),
        nullable=False
    )

    span_length_m: Mapped[Decimal] = mapped_column(
        Numeric(10, 5),
        nullable=False
    )

    # Persen, misalnya 3.
    sag_ratio_percent: Mapped[Decimal] = mapped_column(
        Numeric(10, 5),
        nullable=False
    )

    base_wind_coefficient: Mapped[Decimal] = mapped_column(
        Numeric(10, 5),
        nullable=False
    )

    fixed_angle_deg: Mapped[Decimal] = mapped_column(
        Numeric(10, 5),
        nullable=False
    )

    vertical_angle_deg: Mapped[Decimal] = mapped_column(
        Numeric(10, 5),
        nullable=False
    )

    # Child
    calculation_case: Mapped["CalculationCase"] = relationship(
        back_populates="overhead_wires"
    )


# === Opening Type ===
class OpeningType(str, enum.Enum):
    """Bentuk opening di gambar (drawing_openings)."""
    box = "box"
    rounded = "rounded"

# === Opening Direction (only drawing) ===
class OpeningDirection(str, enum.Enum):
    left = "left"
    right = "right"
    front = "front"
    back = "back"


# === Opening Part (perhitungan) ===
class OpeningPartType(str, enum.Enum):
    """Tipe opening yang bisa dihitung Calculation Service."""
    box = "box"
    r_type = "r_type"
    smart = "smart"


class OpeningMomentSource(str, enum.Enum):
    """Asal momen lentur opening: posisi cek terendah tiang, atau tinggi opening itu sendiri."""
    lowest_evaluated_height = "lowest_evaluated_height"
    actual_opening_height = "actual_opening_height"


class CalculationOpening(Base):
    """Opening pada tiang yang dihitung. Nama dan satuan kolom mengikuti kontrak
    POST /api/opening-part/calculate. Diameter, tebal, dan momen tiang tidak disimpan:
    Calculation Service mengambilnya dari perhitungan tiang di tinggi opening."""
    __tablename__ = "calculation_openings"
    __table_args__ = (
        # Box: ketiga ukuran box terisi. Smart: ketiga ukuran flat bar terisi. Ukuran milik
        # tipe lain selalu kosong; R-Type tanpa keenamnya.
        CheckConstraint(
            "(opening_type = 'box' AND box_width_mm IS NOT NULL AND box_dehaba_mm IS NOT NULL"
            " AND box_thickness_mm IS NOT NULL AND flat_bar_thickness_mm IS NULL"
            " AND flat_bar_length_mm IS NULL AND flat_bar_distance_mm IS NULL)"
            " OR (opening_type = 'r_type' AND box_width_mm IS NULL AND box_dehaba_mm IS NULL"
            " AND box_thickness_mm IS NULL AND flat_bar_thickness_mm IS NULL"
            " AND flat_bar_length_mm IS NULL AND flat_bar_distance_mm IS NULL)"
            " OR (opening_type = 'smart' AND box_width_mm IS NULL AND box_dehaba_mm IS NULL"
            " AND box_thickness_mm IS NULL AND flat_bar_thickness_mm IS NOT NULL"
            " AND flat_bar_length_mm IS NOT NULL AND flat_bar_distance_mm IS NOT NULL)",
            name="opening_type_dimensions",
        ),
        UniqueConstraint("calculation_case_id", "name", name="uq_calculation_openings_name"),
    )

    id: Mapped[str] = mapped_column(
        String,
        primary_key=True,
        default=lambda: str(uuid.uuid4())
    )

    calculation_case_id: Mapped[str] = mapped_column(
        String,
        ForeignKey('calculation_cases.id', ondelete="CASCADE", onupdate="CASCADE")
    )

    name: Mapped[str] = mapped_column(String, nullable=False)
    opening_type: Mapped[OpeningPartType] = mapped_column(Enum(OpeningPartType), nullable=False)
    # Elevasi dari dasar tiang.
    evaluation_height_m: Mapped[Decimal] = mapped_column(Numeric(10, 5), nullable=False)
    moment_source: Mapped[OpeningMomentSource] = mapped_column(Enum(OpeningMomentSource), nullable=False)
    opening_width_mm: Mapped[Decimal] = mapped_column(Numeric(10, 5), nullable=False)
    # Box saja.
    box_width_mm: Mapped[Decimal | None] = mapped_column(Numeric(10, 5), nullable=True)
    box_dehaba_mm: Mapped[Decimal | None] = mapped_column(Numeric(10, 5), nullable=True)
    box_thickness_mm: Mapped[Decimal | None] = mapped_column(Numeric(10, 5), nullable=True)
    # Smart saja.
    flat_bar_thickness_mm: Mapped[Decimal | None] = mapped_column(Numeric(10, 5), nullable=True)
    flat_bar_length_mm: Mapped[Decimal | None] = mapped_column(Numeric(10, 5), nullable=True)
    flat_bar_distance_mm: Mapped[Decimal | None] = mapped_column(Numeric(10, 5), nullable=True)

    # Child
    calculation_case: Mapped["CalculationCase"] = relationship(
        back_populates="calculation_openings"
    )



# === Base Plates Type (drawing) ===
class BasePlateType(str, enum.Enum):
    four_rib = "four_rib"
    eight_rib = "eight_rib"


# === Baseplate (perhitungan) ===
class CalculationBasePlateType(str, enum.Enum):
    """Tipe baseplate yang bisa dihitung Calculation Service."""
    square_4_rib_4_bolt = "square_4_rib_4_bolt"
    square_8_rib_4_bolt = "square_8_rib_4_bolt"
    square_8_rib_8_bolt = "square_8_rib_8_bolt"
    round_4_rib_4_bolt = "round_4_rib_4_bolt"


class CalculationBasePlate(Base):
    """Baseplate di dasar tiang yang dihitung. Nama dan satuan kolom mengikuti kontrak
    POST /api/baseplate/calculate. Momen dan diameter tiang tidak disimpan: Calculation
    Service mengambilnya dari perhitungan tiang di 0 m."""
    __tablename__ = "calculation_base_plates"
    __table_args__ = (
        # Square: lebar dan pitch baut terisi. Round: diameter dan PCD terisi. Ukuran milik
        # bentuk lain selalu kosong.
        CheckConstraint(
            "(baseplate_type IN ('square_4_rib_4_bolt', 'square_8_rib_4_bolt', 'square_8_rib_8_bolt')"
            " AND width_mm IS NOT NULL AND bolt_pitch_mm IS NOT NULL"
            " AND diameter_mm IS NULL AND pitch_circle_diameter_mm IS NULL)"
            " OR (baseplate_type = 'round_4_rib_4_bolt'"
            " AND width_mm IS NULL AND bolt_pitch_mm IS NULL"
            " AND diameter_mm IS NOT NULL AND pitch_circle_diameter_mm IS NOT NULL)",
            name="baseplate_type_dimensions",
        ),
        # Sudut rib tepat untuk tipe 8 rib.
        CheckConstraint(
            "(baseplate_type IN ('square_8_rib_4_bolt', 'square_8_rib_8_bolt'))"
            " = (rib_angle_deg IS NOT NULL)",
            name="baseplate_rib_angle",
        ),
        # Kuat tekan beton yang punya tegangan lekat di Calculation Service.
        CheckConstraint(
            "concrete_strength_n_mm2 IN (18, 21, 24)",
            name="baseplate_concrete_strength",
        ),
        UniqueConstraint("calculation_case_id", "name", name="uq_calculation_base_plates_name"),
    )

    id: Mapped[str] = mapped_column(
        String, primary_key=True, default=lambda: str(uuid.uuid4())
    )

    calculation_case_id: Mapped[str] = mapped_column(
        String, ForeignKey('calculation_cases.id', ondelete="CASCADE", onupdate="CASCADE")
    )

    name: Mapped[str] = mapped_column(String, nullable=False)
    baseplate_type: Mapped[CalculationBasePlateType] = mapped_column(
        Enum(CalculationBasePlateType), nullable=False
    )
    # Square saja.
    width_mm: Mapped[Decimal | None] = mapped_column(Numeric(10, 5), nullable=True)
    bolt_pitch_mm: Mapped[Decimal | None] = mapped_column(Numeric(10, 5), nullable=True)
    # Round saja.
    diameter_mm: Mapped[Decimal | None] = mapped_column(Numeric(10, 5), nullable=True)
    pitch_circle_diameter_mm: Mapped[Decimal | None] = mapped_column(Numeric(10, 5), nullable=True)
    plate_thickness_mm: Mapped[Decimal] = mapped_column(Numeric(10, 5), nullable=False)
    bolt_diameter_mm: Mapped[Decimal] = mapped_column(Numeric(10, 5), nullable=False)
    concrete_strength_n_mm2: Mapped[Decimal] = mapped_column(Numeric(10, 5), nullable=False)
    # 8 rib saja.
    rib_angle_deg: Mapped[Decimal | None] = mapped_column(Numeric(10, 5), nullable=True)

    # Child
    calculation_case: Mapped["CalculationCase"] = relationship(
        back_populates="calculation_base_plates"
    )



# === Foundation Type ===
class FoundationType(str, enum.Enum):
    square = "square"
    circle = "circle"

# === Mixin for drawing ===
class FoundationColumnsMixin:
    """Definisi kolom pondasi, dipakai oleh DrawingFoundation saja.
    Bukan tabel — hanya declarative mixin. Kolom di-copy ke subclass."""
    type: Mapped[FoundationType] = mapped_column(Enum(FoundationType), nullable=False)
    embedment_depth: Mapped[Decimal] = mapped_column(Numeric(10, 5), nullable=False)
    n_value: Mapped[Decimal] = mapped_column(Numeric(10, 5), nullable=False)
    gamma_c: Mapped[Decimal] = mapped_column(Numeric(10, 5), nullable=False)
    gamma: Mapped[Decimal] = mapped_column(Numeric(10, 5), nullable=False)
    alpha: Mapped[Decimal] = mapped_column(Numeric(10, 5), nullable=False)
    foundation_width: Mapped[Decimal | None] = mapped_column(Numeric(10, 5), nullable=True)    
    foundation_width_x: Mapped[Decimal | None] = mapped_column(Numeric(10, 5), nullable=True)  
    foundation_width_y: Mapped[Decimal | None] = mapped_column(Numeric(10, 5), nullable=True)  



# === Foundation Caisson (perhitungan) ===
class CalculationCaissonType(str, enum.Enum):
    """Tipe pondasi caisson yang bisa dihitung Calculation Service."""
    round = "round"
    square = "square"


class CalculationFoundation(Base):
    """Pondasi caisson yang dihitung. Nama dan satuan kolom mengikuti kontrak
    POST /api/foundation-caisson/calculate. Beban tidak disimpan karena
    Calculation Service mengambilnya dari perhitungan tiang."""
    __tablename__ = "calculation_foundations"
    __table_args__ = (
        UniqueConstraint("calculation_case_id", "name", name="uq_calculation_foundations_name"),
    )

    id: Mapped[str] = mapped_column(
        String, primary_key=True, default=lambda: str(uuid.uuid4())
    )
    calculation_case_id: Mapped[str] = mapped_column(
        String, ForeignKey('calculation_cases.id', ondelete="CASCADE", onupdate="CASCADE")
    )
    name: Mapped[str] = mapped_column(String, nullable=False)
    caisson_type: Mapped[CalculationCaissonType] = mapped_column(
        Enum(CalculationCaissonType), nullable=False
    )
    width_a_mm: Mapped[Decimal] = mapped_column(Numeric(10, 5), nullable=False)
    width_b_mm: Mapped[Decimal] = mapped_column(Numeric(10, 5), nullable=False)
    depth_mm: Mapped[Decimal] = mapped_column(Numeric(10, 5), nullable=False)
    soil_n_value: Mapped[Decimal] = mapped_column(Numeric(10, 5), nullable=False)
    soil_unit_weight_kn_m3: Mapped[Decimal] = mapped_column(Numeric(10, 5), nullable=False)
    foundation_unit_weight_kn_m3: Mapped[Decimal] = mapped_column(Numeric(10, 5), nullable=False)
    ground_reaction_coefficient_factor: Mapped[Decimal] = mapped_column(Numeric(10, 5), nullable=False)

    calculation_case: Mapped["CalculationCase"] = relationship(
        back_populates="calculation_foundations"
    )



# === Arm ===
class Arm(Base, ArmColumnsMixin):
    __tablename__ = "arms"
    __table_args__ = arm_constraints("arms", "calculation_case_id")

    id: Mapped[str] = mapped_column(
        String,
        primary_key=True,
        default=lambda: str(uuid.uuid4())
    )

    calculation_case_id: Mapped[str] = mapped_column(
        String,
        ForeignKey('calculation_cases.id', ondelete="CASCADE", onupdate="CASCADE")
    )

    material_id: Mapped[str] = mapped_column(
        String,
        ForeignKey('materials.id', ondelete="RESTRICT", onupdate="CASCADE")
    )

    # Child
    calculation_case: Mapped["CalculationCase"] = relationship(
        back_populates="arms"
    )

    # Parent
    arm_objects: Mapped[list["ArmObject"]] = relationship(
        back_populates="arm",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ArmObject.name",
    )



# === Arm Object ===
class ArmObject(Base, ArmObjectColumnsMixin):
    __tablename__ = "arm_objects"
    __table_args__ = arm_object_constraints("arm_objects", "arm_id")

    id: Mapped[str] = mapped_column(
        String,
        primary_key=True,
        default=lambda: str(uuid.uuid4())
    )

    arm_id: Mapped[str] = mapped_column(
        String,
        ForeignKey('arms.id', ondelete="CASCADE", onupdate="CASCADE")
    )

    # Child
    arm: Mapped["Arm"] = relationship(
        back_populates="arm_objects"
    )