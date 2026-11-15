"""double_matches.match_type — درخواست بازی رایگان تکی یا دوبل

Revision ID: d52a9c04e6b1
Revises: c31f8e2b7a91
Create Date: 2026-11-15 17:10:00.000000

تغییرات:
- double_matches.match_type: «singles» (تکی) یا «doubles» (دوبل)؛ رکوردهای قبلی همگی دوبل بودند.
"""
from alembic import op
import sqlalchemy as sa


revision = 'd52a9c04e6b1'
down_revision = 'c31f8e2b7a91'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('double_matches', schema=None) as batch_op:
        batch_op.add_column(sa.Column('match_type', sa.String(length=16), nullable=False, server_default='doubles'))
        batch_op.create_check_constraint('ck_dmatch_match_type', "match_type IN ('singles','doubles')")


def downgrade() -> None:
    with op.batch_alter_table('double_matches', schema=None) as batch_op:
        batch_op.drop_constraint('ck_dmatch_match_type', type_='check')
        batch_op.drop_column('match_type')
