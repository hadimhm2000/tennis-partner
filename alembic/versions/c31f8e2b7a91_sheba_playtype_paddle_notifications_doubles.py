"""sheba, play_type/match_type, paddle sport, payment purpose, site notifications, double matches

Revision ID: c31f8e2b7a91
Revises: a76db6abf602
Create Date: 2026-11-15 09:30:00.000000

تغییرات:
- users.sheba: شماره شبا برای واریز برداشت‌ها
- partner_profiles: رشته «paddle» (پدل) + ستون play_type (تکی/دوبل/هر دو)
- bookings.match_type: تکی یا دوبل
- payments: purpose (topup/booking/package) + partner_id + slot_start_at + result_note
  برای پرداخت مستقیم رزرو/بسته از درگاه وقتی کیف پول کافی ندارد
- withdrawal_requests.sheba: شبا ثبت‌شده هنگام درخواست
- جدول‌های جدید: site_notifications (اعلان درون‌سایتی) و
  double_matches + double_match_players (پیدا کردن هم‌بازی برای دوبل)
"""
from alembic import op
import sqlalchemy as sa


revision = 'c31f8e2b7a91'
down_revision = 'a76db6abf602'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # users.sheba
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.add_column(sa.Column('sheba', sa.String(length=26), nullable=True))

    # partner_profiles: ستون play_type + گسترش قید sport به پدل (بازسازی جدول در SQLite)
    with op.batch_alter_table('partner_profiles', schema=None) as batch_op:
        batch_op.add_column(sa.Column('play_type', sa.String(length=16), nullable=False, server_default='both'))
        batch_op.drop_constraint('ck_partner_sport', type_='check')
        batch_op.create_check_constraint('ck_partner_sport', "sport IN ('tennis','beach_tennis','paddle')")
        batch_op.create_check_constraint('ck_partner_play_type', "play_type IN ('singles','doubles','both')")

    # bookings.match_type
    with op.batch_alter_table('bookings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('match_type', sa.String(length=16), nullable=False, server_default='singles'))
        batch_op.create_check_constraint('ck_booking_match_type', "match_type IN ('singles','doubles')")

    # payments: purpose و اطلاعات عملیات خودکار پس از پرداخت
    with op.batch_alter_table('payments', schema=None) as batch_op:
        batch_op.add_column(sa.Column('purpose', sa.String(length=16), nullable=False, server_default='topup'))
        batch_op.add_column(sa.Column('partner_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('slot_start_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('match_type', sa.String(length=16), nullable=False, server_default='singles'))
        batch_op.add_column(sa.Column('result_note', sa.String(length=255), nullable=False, server_default=''))
        batch_op.create_check_constraint('ck_payment_purpose', "purpose IN ('topup','booking','package')")
        batch_op.create_foreign_key('fk_payment_partner', 'partner_profiles', ['partner_id'], ['id'])

    # withdrawal_requests.sheba
    with op.batch_alter_table('withdrawal_requests', schema=None) as batch_op:
        batch_op.add_column(sa.Column('sheba', sa.String(length=26), nullable=False, server_default=''))

    # اعلان‌های درون‌سایتی
    op.create_table('site_notifications',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('kind', sa.String(length=24), nullable=False),
    sa.Column('title', sa.String(length=160), nullable=False),
    sa.Column('body', sa.Text(), nullable=False),
    sa.Column('link', sa.String(length=160), nullable=False),
    sa.Column('booking_id', sa.Integer(), nullable=True),
    sa.Column('read_at', sa.DateTime(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint("kind IN ('request','accept','decline','cancel','complete','expired','payment','doubles','info')", name='ck_notif_kind'),
    sa.ForeignKeyConstraint(['booking_id'], ['bookings.id'], ),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('site_notifications', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_site_notifications_created_at'), ['created_at'], unique=False)
        batch_op.create_index(batch_op.f('ix_site_notifications_user_id'), ['user_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_site_notifications_booking_id'), ['booking_id'], unique=False)

    # بازی دوبل — دعوت‌نامه‌ها و شرکت‌کنندگان
    op.create_table('double_matches',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('creator_id', sa.Integer(), nullable=False),
    sa.Column('sport', sa.String(length=16), nullable=False),
    sa.Column('date', sa.Date(), nullable=False),
    sa.Column('start_hour', sa.Integer(), nullable=False),
    sa.Column('location', sa.String(length=120), nullable=False),
    sa.Column('level', sa.String(length=16), nullable=False),
    sa.Column('players_needed', sa.Integer(), nullable=False),
    sa.Column('note', sa.Text(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint("level IN ('beginner','intermediate','advanced','pro')", name='ck_dmatch_level'),
    sa.CheckConstraint("players_needed >= 1 AND players_needed <= 3", name='ck_dmatch_needed'),
    sa.CheckConstraint("sport IN ('tennis','beach_tennis','paddle')", name='ck_dmatch_sport'),
    sa.CheckConstraint("start_hour >= 0 AND start_hour <= 23", name='ck_dmatch_hour'),
    sa.CheckConstraint("status IN ('open','full','cancelled')", name='ck_dmatch_status'),
    sa.ForeignKeyConstraint(['creator_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('double_matches', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_double_matches_creator_id'), ['creator_id'], unique=False)
        batch_op.create_index('ix_dmatch_date', ['date', 'status'], unique=False)

    op.create_table('double_match_players',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('match_id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('joined_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['match_id'], ['double_matches.id'], ),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('match_id', 'user_id', name='uq_dmatch_player')
    )
    with op.batch_alter_table('double_match_players', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_double_match_players_match_id'), ['match_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_double_match_players_user_id'), ['user_id'], unique=False)


def downgrade() -> None:
    op.drop_table('double_match_players')
    op.drop_table('double_matches')
    op.drop_table('site_notifications')
    with op.batch_alter_table('withdrawal_requests', schema=None) as batch_op:
        batch_op.drop_column('sheba')
    with op.batch_alter_table('payments', schema=None) as batch_op:
        batch_op.drop_constraint('fk_payment_partner', type_='foreignkey')
        batch_op.drop_constraint('ck_payment_purpose', type_='check')
        batch_op.drop_column('result_note')
        batch_op.drop_column('match_type')
        batch_op.drop_column('slot_start_at')
        batch_op.drop_column('partner_id')
        batch_op.drop_column('purpose')
    with op.batch_alter_table('bookings', schema=None) as batch_op:
        batch_op.drop_constraint('ck_booking_match_type', type_='check')
        batch_op.drop_column('match_type')
    with op.batch_alter_table('partner_profiles', schema=None) as batch_op:
        batch_op.drop_constraint('ck_partner_play_type', type_='check')
        batch_op.drop_constraint('ck_partner_sport', type_='check')
        batch_op.create_check_constraint('ck_partner_sport', "sport IN ('tennis','beach_tennis')")
        batch_op.drop_column('play_type')
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_column('sheba')
