"""calculation openings for opening part

Revision ID: 7956f6075e54
Revises: ab05ac7b01ce
Create Date: 2026-12-03 22:56:05.045954

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '7956f6075e54'
down_revision: Union[str, Sequence[str], None] = 'ab05ac7b01ce'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """calculation_openings dibuat ulang mengikuti kontrak Opening Part (tabel lama kosong,
    tanpa penulis). Run bertipe opening menunjuk run pole induknya."""
    op.drop_table('calculation_openings')
    op.create_table('calculation_openings',
    sa.Column('id', sa.String(), nullable=False),
    sa.Column('calculation_case_id', sa.String(), nullable=False),
    sa.Column('name', sa.String(), nullable=False),
    sa.Column('opening_type', sa.Enum('box', 'r_type', name='openingparttype'), nullable=False),
    sa.Column('evaluation_height_m', sa.Numeric(precision=10, scale=5), nullable=False),
    sa.Column('moment_source', sa.Enum('lowest_evaluated_height', 'actual_opening_height', name='openingmomentsource'), nullable=False),
    sa.Column('opening_width_mm', sa.Numeric(precision=10, scale=5), nullable=False),
    sa.Column('box_width_mm', sa.Numeric(precision=10, scale=5), nullable=True),
    sa.Column('box_dehaba_mm', sa.Numeric(precision=10, scale=5), nullable=True),
    sa.Column('box_thickness_mm', sa.Numeric(precision=10, scale=5), nullable=True),
    sa.CheckConstraint("(opening_type = 'box' AND box_width_mm IS NOT NULL AND box_dehaba_mm IS NOT NULL AND box_thickness_mm IS NOT NULL) OR (opening_type = 'r_type' AND box_width_mm IS NULL AND box_dehaba_mm IS NULL AND box_thickness_mm IS NULL)", name=op.f('ck_calculation_openings_opening_type_dimensions')),
    sa.ForeignKeyConstraint(['calculation_case_id'], ['calculation_cases.id'], name=op.f('fk_calculation_openings_calculation_case_id_calculation_cases'), onupdate='CASCADE', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_calculation_openings')),
    sa.UniqueConstraint('calculation_case_id', 'name', name='uq_calculation_openings_name')
    )

    # Autogenerate tidak mendeteksi nilai enum baru maupun perubahan isi CHECK.
    op.execute("ALTER TYPE calculationruntype ADD VALUE IF NOT EXISTS 'opening'")
    op.drop_constraint(op.f('ck_calculation_runs_run_type_parent'), 'calculation_runs', type_='check')
    op.create_check_constraint(
        op.f('ck_calculation_runs_run_type_parent'), 'calculation_runs',
        "(run_type = 'pole') = (parent_run_id IS NULL)",
    )


def downgrade() -> None:
    """Run opening ikut terhapus. Postgres tidak bisa menghapus satu nilai enum, jadi
    calculationruntype dibuat ulang hanya dengan pole."""
    op.drop_constraint(op.f('ck_calculation_runs_run_type_parent'), 'calculation_runs', type_='check')
    op.execute("DELETE FROM calculation_runs WHERE run_type = 'opening'")
    op.execute("ALTER TYPE calculationruntype RENAME TO calculationruntype_old")
    op.execute("CREATE TYPE calculationruntype AS ENUM ('pole')")
    op.execute(
        "ALTER TABLE calculation_runs ALTER COLUMN run_type TYPE calculationruntype"
        " USING run_type::text::calculationruntype"
    )
    op.execute("DROP TYPE calculationruntype_old")
    op.create_check_constraint(
        op.f('ck_calculation_runs_run_type_parent'), 'calculation_runs',
        "run_type <> 'pole' OR parent_run_id IS NULL",
    )

    op.drop_table('calculation_openings')
    op.execute("DROP TYPE openingparttype")
    op.execute("DROP TYPE openingmomentsource")
    op.create_table('calculation_openings',
    sa.Column('id', sa.String(), nullable=False),
    sa.Column('calculation_case_id', sa.String(), nullable=False),
    sa.Column('type', postgresql.ENUM('box', 'rounded', name='openingtype', create_type=False), nullable=False),
    sa.Column('opening_width', sa.Numeric(precision=10, scale=5), nullable=False),
    sa.Column('box_width', sa.Numeric(precision=10, scale=5), nullable=True),
    sa.Column('opening_surface_height', sa.Numeric(precision=10, scale=5), nullable=False),
    sa.Column('box_thickness', sa.Numeric(precision=10, scale=5), nullable=True),
    sa.Column('opening_length', sa.Numeric(precision=10, scale=5), nullable=False),
    sa.ForeignKeyConstraint(['calculation_case_id'], ['calculation_cases.id'], name=op.f('fk_calculation_openings_calculation_case_id_calculation_cases'), onupdate='CASCADE', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_calculation_openings'))
    )
