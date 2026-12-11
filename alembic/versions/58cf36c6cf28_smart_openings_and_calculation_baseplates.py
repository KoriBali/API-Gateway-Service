"""smart openings and calculation baseplates

Revision ID: 58cf36c6cf28
Revises: 7956f6075e54
Create Date: 2026-12-11 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '58cf36c6cf28'
down_revision: Union[str, Sequence[str], None] = '7956f6075e54'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_OPENING_DIMENSIONS_OLD = (
    "(opening_type = 'box' AND box_width_mm IS NOT NULL AND box_dehaba_mm IS NOT NULL"
    " AND box_thickness_mm IS NOT NULL)"
    " OR (opening_type = 'r_type' AND box_width_mm IS NULL AND box_dehaba_mm IS NULL"
    " AND box_thickness_mm IS NULL)"
)
_OPENING_DIMENSIONS = (
    "(opening_type = 'box' AND box_width_mm IS NOT NULL AND box_dehaba_mm IS NOT NULL"
    " AND box_thickness_mm IS NOT NULL AND flat_bar_thickness_mm IS NULL"
    " AND flat_bar_length_mm IS NULL AND flat_bar_distance_mm IS NULL)"
    " OR (opening_type = 'r_type' AND box_width_mm IS NULL AND box_dehaba_mm IS NULL"
    " AND box_thickness_mm IS NULL AND flat_bar_thickness_mm IS NULL"
    " AND flat_bar_length_mm IS NULL AND flat_bar_distance_mm IS NULL)"
    " OR (opening_type = 'smart' AND box_width_mm IS NULL AND box_dehaba_mm IS NULL"
    " AND box_thickness_mm IS NULL AND flat_bar_thickness_mm IS NOT NULL"
    " AND flat_bar_length_mm IS NOT NULL AND flat_bar_distance_mm IS NOT NULL)"
)


def upgrade() -> None:
    """Opening Smart (tiga ukuran flat bar), calculation_base_plates dibuat ulang mengikuti
    kontrak baseplate (tabel lama kosong, tanpa penulis), dan run bertipe baseplate."""
    # Nilai enum baru harus di-commit sebelum dipakai CHECK di bawah.
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE openingparttype ADD VALUE IF NOT EXISTS 'smart'")
        op.execute("ALTER TYPE calculationruntype ADD VALUE IF NOT EXISTS 'baseplate'")

    op.add_column('calculation_openings', sa.Column('flat_bar_thickness_mm', sa.Numeric(precision=10, scale=5), nullable=True))
    op.add_column('calculation_openings', sa.Column('flat_bar_length_mm', sa.Numeric(precision=10, scale=5), nullable=True))
    op.add_column('calculation_openings', sa.Column('flat_bar_distance_mm', sa.Numeric(precision=10, scale=5), nullable=True))
    op.drop_constraint(op.f('ck_calculation_openings_opening_type_dimensions'), 'calculation_openings', type_='check')
    op.create_check_constraint(
        op.f('ck_calculation_openings_opening_type_dimensions'), 'calculation_openings', _OPENING_DIMENSIONS,
    )

    op.drop_table('calculation_base_plates')
    op.create_table('calculation_base_plates',
    sa.Column('id', sa.String(), nullable=False),
    sa.Column('calculation_case_id', sa.String(), nullable=False),
    sa.Column('name', sa.String(), nullable=False),
    sa.Column('baseplate_type', sa.Enum('square_4_rib_4_bolt', 'square_8_rib_4_bolt', 'square_8_rib_8_bolt', 'round_4_rib_4_bolt', name='calculationbaseplatetype'), nullable=False),
    sa.Column('width_mm', sa.Numeric(precision=10, scale=5), nullable=True),
    sa.Column('bolt_pitch_mm', sa.Numeric(precision=10, scale=5), nullable=True),
    sa.Column('diameter_mm', sa.Numeric(precision=10, scale=5), nullable=True),
    sa.Column('pitch_circle_diameter_mm', sa.Numeric(precision=10, scale=5), nullable=True),
    sa.Column('plate_thickness_mm', sa.Numeric(precision=10, scale=5), nullable=False),
    sa.Column('bolt_diameter_mm', sa.Numeric(precision=10, scale=5), nullable=False),
    sa.Column('concrete_strength_n_mm2', sa.Numeric(precision=10, scale=5), nullable=False),
    sa.Column('rib_angle_deg', sa.Numeric(precision=10, scale=5), nullable=True),
    sa.CheckConstraint("(baseplate_type IN ('square_4_rib_4_bolt', 'square_8_rib_4_bolt', 'square_8_rib_8_bolt') AND width_mm IS NOT NULL AND bolt_pitch_mm IS NOT NULL AND diameter_mm IS NULL AND pitch_circle_diameter_mm IS NULL) OR (baseplate_type = 'round_4_rib_4_bolt' AND width_mm IS NULL AND bolt_pitch_mm IS NULL AND diameter_mm IS NOT NULL AND pitch_circle_diameter_mm IS NOT NULL)", name=op.f('ck_calculation_base_plates_baseplate_type_dimensions')),
    sa.CheckConstraint("(baseplate_type IN ('square_8_rib_4_bolt', 'square_8_rib_8_bolt')) = (rib_angle_deg IS NOT NULL)", name=op.f('ck_calculation_base_plates_baseplate_rib_angle')),
    sa.CheckConstraint('concrete_strength_n_mm2 IN (18, 21, 24)', name=op.f('ck_calculation_base_plates_baseplate_concrete_strength')),
    sa.ForeignKeyConstraint(['calculation_case_id'], ['calculation_cases.id'], name=op.f('fk_calculation_base_plates_calculation_case_id_calculation_cases'), onupdate='CASCADE', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_calculation_base_plates')),
    sa.UniqueConstraint('calculation_case_id', 'name', name='uq_calculation_base_plates_name')
    )


def downgrade() -> None:
    """Isian Smart, isian baseplate, dan run baseplate ikut terhapus. Postgres tidak bisa
    menghapus satu nilai enum, jadi kedua enum dibuat ulang tanpa nilai baru."""
    op.drop_table('calculation_base_plates')
    op.execute("DROP TYPE calculationbaseplatetype")
    op.create_table('calculation_base_plates',
    sa.Column('id', sa.String(), nullable=False),
    sa.Column('calculation_case_id', sa.String(), nullable=False),
    sa.Column('type', postgresql.ENUM('four_rib', 'eight_rib', name='baseplatetype', create_type=False), nullable=False),
    sa.Column('base_plate_width', sa.Numeric(precision=10, scale=5), nullable=False),
    sa.Column('anchor_pitch', sa.Numeric(precision=10, scale=5), nullable=False),
    sa.Column('anchor_bolt_diameter', sa.Numeric(precision=10, scale=5), nullable=False),
    sa.Column('base_plate_thickness', sa.Numeric(precision=10, scale=5), nullable=False),
    sa.Column('rib_plate_height', sa.Numeric(precision=10, scale=5), nullable=False),
    sa.Column('rib_plate_length', sa.Numeric(precision=10, scale=5), nullable=False),
    sa.Column('rib_plate_thickness', sa.Numeric(precision=10, scale=5), nullable=False),
    sa.Column('rib_plate_scallop', sa.Numeric(precision=10, scale=5), nullable=False),
    sa.Column('rib_plate_angle', sa.Numeric(precision=10, scale=5), nullable=True),
    sa.Column('weld_leg_length', sa.Numeric(precision=10, scale=5), nullable=False),
    sa.ForeignKeyConstraint(['calculation_case_id'], ['calculation_cases.id'], name=op.f('fk_calculation_base_plates_calculation_case_id_calculation_cases'), onupdate='CASCADE', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_calculation_base_plates'))
    )

    op.drop_constraint(op.f('ck_calculation_runs_run_type_parent'), 'calculation_runs', type_='check')
    op.execute("DELETE FROM calculation_runs WHERE run_type = 'baseplate'")
    op.execute("ALTER TYPE calculationruntype RENAME TO calculationruntype_old")
    op.execute("CREATE TYPE calculationruntype AS ENUM ('pole', 'opening')")
    op.execute(
        "ALTER TABLE calculation_runs ALTER COLUMN run_type TYPE calculationruntype"
        " USING run_type::text::calculationruntype"
    )
    op.execute("DROP TYPE calculationruntype_old")
    op.create_check_constraint(
        op.f('ck_calculation_runs_run_type_parent'), 'calculation_runs',
        "(run_type = 'pole') = (parent_run_id IS NULL)",
    )

    op.drop_constraint(op.f('ck_calculation_openings_opening_type_dimensions'), 'calculation_openings', type_='check')
    op.execute("DELETE FROM calculation_openings WHERE opening_type = 'smart'")
    op.drop_column('calculation_openings', 'flat_bar_distance_mm')
    op.drop_column('calculation_openings', 'flat_bar_length_mm')
    op.drop_column('calculation_openings', 'flat_bar_thickness_mm')
    op.execute("ALTER TYPE openingparttype RENAME TO openingparttype_old")
    op.execute("CREATE TYPE openingparttype AS ENUM ('box', 'r_type')")
    op.execute(
        "ALTER TABLE calculation_openings ALTER COLUMN opening_type TYPE openingparttype"
        " USING opening_type::text::openingparttype"
    )
    op.execute("DROP TYPE openingparttype_old")
    op.create_check_constraint(
        op.f('ck_calculation_openings_opening_type_dimensions'), 'calculation_openings', _OPENING_DIMENSIONS_OLD,
    )
