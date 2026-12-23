"""foundation caissons

Revision ID: c3a9d1f47b62
Revises: 58cf36c6cf28
Create Date: 2026-12-23 18:13:53.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'c3a9d1f47b62'
down_revision: Union[str, Sequence[str], None] = '58cf36c6cf28'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Bangun ulang calculation_foundations mengikuti kontrak foundation caisson
    dan tambah tipe run foundation_caisson."""
    # Tolak jika masih ada baris lama karena formatnya tidak bisa dikonversi otomatis.
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM calculation_foundations) THEN
                RAISE EXCEPTION 'Cannot migrate calculation_foundations: table is not empty and legacy rows cannot be converted automatically.';
            END IF;
        END $$;
        """
    )

    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE calculationruntype ADD VALUE IF NOT EXISTS 'foundation_caisson'")

    op.drop_table('calculation_foundations')
    op.create_table('calculation_foundations',
    sa.Column('id', sa.String(), nullable=False),
    sa.Column('calculation_case_id', sa.String(), nullable=False),
    sa.Column('name', sa.String(), nullable=False),
    sa.Column('caisson_type', sa.Enum('round', 'square', name='calculationcaissontype'), nullable=False),
    sa.Column('width_a_mm', sa.Numeric(precision=10, scale=5), nullable=False),
    sa.Column('width_b_mm', sa.Numeric(precision=10, scale=5), nullable=False),
    sa.Column('depth_mm', sa.Numeric(precision=10, scale=5), nullable=False),
    sa.Column('soil_n_value', sa.Numeric(precision=10, scale=5), nullable=False),
    sa.Column('soil_unit_weight_kn_m3', sa.Numeric(precision=10, scale=5), nullable=False),
    sa.Column('foundation_unit_weight_kn_m3', sa.Numeric(precision=10, scale=5), nullable=False),
    sa.Column('ground_reaction_coefficient_factor', sa.Numeric(precision=10, scale=5), nullable=False),
    sa.ForeignKeyConstraint(['calculation_case_id'], ['calculation_cases.id'], name=op.f('fk_calculation_foundations_calculation_case_id_calculation_cases'), onupdate='CASCADE', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_calculation_foundations')),
    sa.UniqueConstraint('calculation_case_id', 'name', name='uq_calculation_foundations_name')
    )


def downgrade() -> None:
    """Kembalikan tabel calculation_foundations lama dan hapus tipe run foundation_caisson."""
    op.drop_table('calculation_foundations')
    op.execute("DROP TYPE calculationcaissontype")
    op.create_table('calculation_foundations',
    sa.Column('id', sa.String(), nullable=False),
    sa.Column('calculation_case_id', sa.String(), nullable=False),
    sa.Column('type', postgresql.ENUM('square', 'circle', name='foundationtype', create_type=False), nullable=False),
    sa.Column('embedment_depth', sa.Numeric(precision=10, scale=5), nullable=False),
    sa.Column('n_value', sa.Numeric(precision=10, scale=5), nullable=False),
    sa.Column('gamma_c', sa.Numeric(precision=10, scale=5), nullable=False),
    sa.Column('gamma', sa.Numeric(precision=10, scale=5), nullable=False),
    sa.Column('alpha', sa.Numeric(precision=10, scale=5), nullable=False),
    sa.Column('foundation_width', sa.Numeric(precision=10, scale=5), nullable=True),
    sa.Column('foundation_width_x', sa.Numeric(precision=10, scale=5), nullable=True),
    sa.Column('foundation_width_y', sa.Numeric(precision=10, scale=5), nullable=True),
    sa.ForeignKeyConstraint(['calculation_case_id'], ['calculation_cases.id'], name=op.f('fk_calculation_foundations_calculation_case_id_calculation_cases'), onupdate='CASCADE', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_calculation_foundations'))
    )

    op.drop_constraint(op.f('ck_calculation_runs_run_type_parent'), 'calculation_runs', type_='check')
    op.execute("DELETE FROM calculation_runs WHERE run_type = 'foundation_caisson'")
    op.execute("ALTER TYPE calculationruntype RENAME TO calculationruntype_old")
    op.execute("CREATE TYPE calculationruntype AS ENUM ('pole', 'opening', 'baseplate')")
    op.execute(
        "ALTER TABLE calculation_runs ALTER COLUMN run_type TYPE calculationruntype"
        " USING run_type::text::calculationruntype"
    )
    op.execute("DROP TYPE calculationruntype_old")
    op.create_check_constraint(
        op.f('ck_calculation_runs_run_type_parent'), 'calculation_runs',
        "(run_type = 'pole') = (parent_run_id IS NULL)",
    )
