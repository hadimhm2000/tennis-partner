"""چند رشته با نرخ جدا، پیکل‌بال، رمز عبور، افتخارات، بخش مربیان و پیام‌ها

Revision ID: f4c2a8d91b07
Revises: e81b5d20f3aa
Create Date: 2026-12-23 20:15:00.000000

تغییرات:
- partner_sports: هر پارتنر چند رشته با نرخ و سطح جدا. رشته، سطح و قیمت فعلی هر پارتنر منتقل
  و ستون‌های قدیمی partner_profiles حذف می‌شوند. محدوده ۳۰۰ تا ۶۰۰ هزار تومان برداشته شد.
- bookings.sport، session_packages.sport و payments.sport از رشته فعلی پارتنر پر می‌شوند.
- رشته pickleball؛ users.password_hash و session_version؛ login_attempts؛ credentials.
- مربیان: پروفایل، اشتراک، شاگرد، کلاس، حضور، دفتر حساب، نظر؛ و گفت‌وگو با مربی.

بازگشت (downgrade) داده‌های مربیان، پیام‌ها، افتخارات و رشته‌های دوم به بعد پارتنرها را پاک می‌کند.
"""
from alembic import op
import sqlalchemy as sa


revision = 'f4c2a8d91b07'
down_revision = 'e81b5d20f3aa'
branch_labels = None
depends_on = None

OLD_SPORTS = "sport IN ('tennis','beach_tennis','paddle')"
NEW_SPORTS = "sport IN ('tennis','beach_tennis','paddle','pickleball')"
LEVELS = "level IN ('beginner','intermediate','advanced','pro')"
CHECKS = {  # (جدول، قید): (قبل، بعد)
    ('double_matches', 'ck_dmatch_sport'): (OLD_SPORTS, NEW_SPORTS),
    ('ledger_entries', 'ck_ledger_type'): (
        "entry_type IN ('topup','reserve','refund','partner_share','commission','penalty','withdrawal')",
        "entry_type IN ('topup','reserve','refund','partner_share','commission','penalty','withdrawal','subscription')"),
    ('payments', 'ck_payment_purpose'): (
        "purpose IN ('topup','booking','package')", "purpose IN ('topup','booking','package','subscription')"),
    ('site_notifications', 'ck_notif_kind'): (
        "kind IN ('request','accept','decline','cancel','complete','expired','payment','doubles','info')",
        "kind IN ('request','accept','decline','cancel','complete','expired','payment','doubles','class','message','info')"),
}


def _set_checks(index: int) -> None:
    for (table, name), variants in CHECKS.items():
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.drop_constraint(name, type_='check')
            batch_op.create_check_constraint(name, variants[index])


def upgrade() -> None:
    op.create_table('login_attempts',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('mobile', sa.String(length=16), nullable=False),
    sa.Column('ip', sa.String(length=45), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('login_attempts', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_login_attempts_created_at'), ['created_at'], unique=False)
        batch_op.create_index(batch_op.f('ix_login_attempts_ip'), ['ip'], unique=False)
        batch_op.create_index(batch_op.f('ix_login_attempts_mobile'), ['mobile'], unique=False)

    op.create_table('coach_profiles',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('sports_csv', sa.String(length=80), nullable=False),
    sa.Column('formats_csv', sa.String(length=60), nullable=False),
    sa.Column('years_experience', sa.Integer(), nullable=False),
    sa.Column('location', sa.String(length=160), nullable=False),
    sa.Column('bio', sa.Text(), nullable=False),
    sa.Column('session_price', sa.BigInteger(), nullable=True),
    sa.Column('is_listed', sa.Boolean(), nullable=False),
    sa.Column('trial_ends_at', sa.DateTime(), nullable=False),
    sa.Column('active_until', sa.DateTime(), nullable=False),
    sa.Column('expiry_notice_for', sa.DateTime(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint('session_price IS NULL OR session_price > 0', name='ck_coach_price'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('coach_profiles', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_coach_profiles_active_until'), ['active_until'], unique=False)
        batch_op.create_index(batch_op.f('ix_coach_profiles_user_id'), ['user_id'], unique=True)

    op.create_table('credentials',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('title', sa.String(length=120), nullable=False),
    sa.Column('issuer', sa.String(length=120), nullable=False),
    sa.Column('year', sa.Integer(), nullable=True),
    sa.Column('verified_at', sa.DateTime(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint("kind IN ('honor','coaching','referee','other')", name='ck_credential_kind'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('credentials', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_credentials_user_id'), ['user_id'], unique=False)

    op.create_table('coach_classes',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('coach_id', sa.Integer(), nullable=False),
    sa.Column('sport', sa.String(length=16), nullable=False),
    sa.Column('start_at', sa.DateTime(), nullable=False),
    sa.Column('end_at', sa.DateTime(), nullable=False),
    sa.Column('location', sa.String(length=160), nullable=False),
    sa.Column('court_fee', sa.BigInteger(), nullable=False),
    sa.Column('note', sa.String(length=500), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('series', sa.String(length=32), nullable=True),
    sa.Column('reminder_sent', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint("sport IN ('tennis','beach_tennis','paddle','pickleball')", name='ck_class_sport'),
    sa.CheckConstraint("status IN ('scheduled','cancelled')", name='ck_class_status'),
    sa.CheckConstraint('court_fee >= 0', name='ck_class_fee'),
    sa.CheckConstraint('end_at > start_at', name='ck_class_time'),
    sa.ForeignKeyConstraint(['coach_id'], ['coach_profiles.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('coach_classes', schema=None) as batch_op:
        batch_op.create_index('ix_class_coach_start', ['coach_id', 'start_at'], unique=False)
        batch_op.create_index('ix_class_reminder', ['reminder_sent', 'start_at'], unique=False)
        batch_op.create_index(batch_op.f('ix_coach_classes_coach_id'), ['coach_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_coach_classes_series'), ['series'], unique=False)

    op.create_table('coach_reviews',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('coach_id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('rating', sa.Integer(), nullable=False),
    sa.Column('body', sa.String(length=500), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint('rating >= 1 AND rating <= 5', name='ck_coach_review_rating'),
    sa.ForeignKeyConstraint(['coach_id'], ['coach_profiles.id'], ),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('coach_id', 'user_id', name='uq_coach_review')
    )
    with op.batch_alter_table('coach_reviews', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_coach_reviews_coach_id'), ['coach_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_coach_reviews_user_id'), ['user_id'], unique=False)

    op.create_table('coach_students',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('coach_id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=True),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('mobile', sa.String(length=16), nullable=True),
    sa.Column('session_price', sa.BigInteger(), nullable=True),
    sa.Column('note', sa.String(length=500), nullable=False),
    sa.Column('is_active', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['coach_id'], ['coach_profiles.id'], ),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('coach_id', 'mobile', name='uq_coach_student_mobile')
    )
    with op.batch_alter_table('coach_students', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_coach_students_coach_id'), ['coach_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_coach_students_mobile'), ['mobile'], unique=False)
        batch_op.create_index(batch_op.f('ix_coach_students_user_id'), ['user_id'], unique=False)

    op.create_table('coach_subscriptions',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('coach_id', sa.Integer(), nullable=False),
    sa.Column('plan', sa.String(length=16), nullable=False),
    sa.Column('amount', sa.BigInteger(), nullable=False),
    sa.Column('starts_at', sa.DateTime(), nullable=False),
    sa.Column('ends_at', sa.DateTime(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint("plan IN ('monthly','yearly')", name='ck_coachsub_plan'),
    sa.ForeignKeyConstraint(['coach_id'], ['coach_profiles.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('coach_subscriptions', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_coach_subscriptions_coach_id'), ['coach_id'], unique=False)

    op.create_table('conversations',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('coach_id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('shares_mobile', sa.Boolean(), nullable=False),
    sa.Column('last_at', sa.DateTime(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['coach_id'], ['coach_profiles.id'], ),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('coach_id', 'user_id', name='uq_conversation')
    )
    with op.batch_alter_table('conversations', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_conversations_coach_id'), ['coach_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_conversations_last_at'), ['last_at'], unique=False)
        batch_op.create_index(batch_op.f('ix_conversations_user_id'), ['user_id'], unique=False)

    op.create_table('partner_sports',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('partner_id', sa.Integer(), nullable=False),
    sa.Column('sport', sa.String(length=16), nullable=False),
    sa.Column('level', sa.String(length=16), nullable=False),
    sa.Column('hourly_price', sa.BigInteger(), nullable=False),
    sa.CheckConstraint("level IN ('beginner','intermediate','advanced','pro')", name='ck_psport_level'),
    sa.CheckConstraint("sport IN ('tennis','beach_tennis','paddle','pickleball')", name='ck_psport_sport'),
    sa.CheckConstraint('hourly_price > 0', name='ck_psport_price'),
    sa.ForeignKeyConstraint(['partner_id'], ['partner_profiles.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('partner_id', 'sport', name='uq_partner_sport')
    )
    with op.batch_alter_table('partner_sports', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_partner_sports_partner_id'), ['partner_id'], unique=False)
        batch_op.create_index('ix_psport_search', ['sport', 'hourly_price'], unique=False)

    op.create_table('coach_class_students',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('class_id', sa.Integer(), nullable=False),
    sa.Column('student_id', sa.Integer(), nullable=False),
    sa.Column('fee', sa.BigInteger(), nullable=False),
    sa.Column('present', sa.Boolean(), nullable=False),
    sa.CheckConstraint('fee >= 0', name='ck_seat_fee'),
    sa.ForeignKeyConstraint(['class_id'], ['coach_classes.id'], ),
    sa.ForeignKeyConstraint(['student_id'], ['coach_students.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('class_id', 'student_id', name='uq_class_student')
    )
    with op.batch_alter_table('coach_class_students', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_coach_class_students_class_id'), ['class_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_coach_class_students_student_id'), ['student_id'], unique=False)

    op.create_table('coach_entries',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('coach_id', sa.Integer(), nullable=False),
    sa.Column('student_id', sa.Integer(), nullable=True),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('amount', sa.BigInteger(), nullable=False),
    sa.Column('on_date', sa.Date(), nullable=False),
    sa.Column('note', sa.String(length=200), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint("kind IN ('received','expense')", name='ck_coach_entry_kind'),
    sa.CheckConstraint('amount > 0', name='ck_coach_entry_amount'),
    sa.ForeignKeyConstraint(['coach_id'], ['coach_profiles.id'], ),
    sa.ForeignKeyConstraint(['student_id'], ['coach_students.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('coach_entries', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_coach_entries_coach_id'), ['coach_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_coach_entries_student_id'), ['student_id'], unique=False)
        batch_op.create_index('ix_coach_entry_date', ['coach_id', 'on_date'], unique=False)

    op.create_table('messages',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('conversation_id', sa.Integer(), nullable=False),
    sa.Column('sender_id', sa.Integer(), nullable=False),
    sa.Column('body', sa.Text(), nullable=False),
    sa.Column('read_at', sa.DateTime(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['conversation_id'], ['conversations.id'], ),
    sa.ForeignKeyConstraint(['sender_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('messages', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_messages_conversation_id'), ['conversation_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_messages_created_at'), ['created_at'], unique=False)
        batch_op.create_index(batch_op.f('ix_messages_sender_id'), ['sender_id'], unique=False)

    # ---------------- رشته‌های پارتنر: اول انتقال داده، بعد حذف ستون‌های قدیمی
    op.execute(
        "INSERT INTO partner_sports (partner_id, sport, level, hourly_price) "
        "SELECT id, sport, level, hourly_price FROM partner_profiles"
    )
    for table in ('bookings', 'session_packages'):
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.add_column(sa.Column('sport', sa.String(length=16), nullable=False, server_default='tennis'))
        op.execute(
            f"UPDATE {table} SET sport = (SELECT p.sport FROM partner_profiles p WHERE p.id = {table}.partner_id)"
        )
    with op.batch_alter_table('bookings', schema=None) as batch_op:
        batch_op.create_check_constraint('ck_booking_sport', NEW_SPORTS)
    with op.batch_alter_table('payments', schema=None) as batch_op:
        batch_op.add_column(sa.Column('sport', sa.String(length=16), nullable=True))
        batch_op.add_column(sa.Column('plan', sa.String(length=16), nullable=True))
    op.execute(
        "UPDATE payments SET sport = (SELECT p.sport FROM partner_profiles p WHERE p.id = payments.partner_id) "
        "WHERE partner_id IS NOT NULL"
    )
    with op.batch_alter_table('partner_profiles', schema=None) as batch_op:
        batch_op.add_column(sa.Column('is_listed', sa.Boolean(), nullable=False, server_default=sa.true()))
        batch_op.drop_constraint('ck_partner_sport', type_='check')
        batch_op.drop_constraint('ck_partner_level', type_='check')
        batch_op.drop_constraint('ck_partner_price_range', type_='check')
        batch_op.drop_column('sport')
        batch_op.drop_column('level')
        batch_op.drop_column('hourly_price')

    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.add_column(sa.Column('password_hash', sa.String(length=200), nullable=True))
        batch_op.add_column(sa.Column('session_version', sa.Integer(), nullable=False, server_default='0'))
    with op.batch_alter_table('sms_logs', schema=None) as batch_op:
        batch_op.add_column(sa.Column('sender_id', sa.Integer(), nullable=True))
        batch_op.create_index('ix_sms_logs_sender_id', ['sender_id'], unique=False)
        batch_op.create_foreign_key('fk_sms_logs_sender', 'users', ['sender_id'], ['id'])
    _set_checks(1)


def downgrade() -> None:
    op.execute("UPDATE double_matches SET sport = 'tennis' WHERE sport = 'pickleball'")
    op.execute("UPDATE ledger_entries SET entry_type = 'commission' WHERE entry_type = 'subscription' AND amount > 0")
    op.execute("UPDATE ledger_entries SET entry_type = 'reserve' WHERE entry_type = 'subscription'")
    op.execute("UPDATE payments SET purpose = 'topup' WHERE purpose = 'subscription'")
    op.execute("UPDATE site_notifications SET kind = 'info' WHERE kind IN ('class','message')")
    _set_checks(0)
    with op.batch_alter_table('sms_logs', schema=None) as batch_op:
        batch_op.drop_constraint('fk_sms_logs_sender', type_='foreignkey')
        batch_op.drop_index('ix_sms_logs_sender_id')
        batch_op.drop_column('sender_id')
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_column('session_version')
        batch_op.drop_column('password_hash')

    with op.batch_alter_table('partner_profiles', schema=None) as batch_op:
        batch_op.add_column(sa.Column('sport', sa.String(length=16), nullable=False, server_default='tennis'))
        batch_op.add_column(sa.Column('level', sa.String(length=16), nullable=False, server_default='intermediate'))
        batch_op.add_column(sa.Column('hourly_price', sa.BigInteger(), nullable=False, server_default='300000'))
        batch_op.drop_column('is_listed')
    first = "(SELECT MIN(f.id) FROM partner_sports f WHERE f.partner_id = partner_profiles.id)"
    op.execute(
        "UPDATE partner_profiles SET "
        f"sport = COALESCE((SELECT CASE WHEN s.sport = 'pickleball' THEN 'tennis' ELSE s.sport END FROM partner_sports s WHERE s.id = {first}), 'tennis'), "
        f"level = COALESCE((SELECT s.level FROM partner_sports s WHERE s.id = {first}), 'intermediate'), "
        "hourly_price = COALESCE((SELECT CASE WHEN s.hourly_price < 300000 THEN 300000 WHEN s.hourly_price > 600000 THEN 600000 "
        f"ELSE s.hourly_price END FROM partner_sports s WHERE s.id = {first}), 300000)"
    )
    with op.batch_alter_table('partner_profiles', schema=None) as batch_op:
        batch_op.create_check_constraint('ck_partner_sport', OLD_SPORTS)
        batch_op.create_check_constraint('ck_partner_level', LEVELS)
        batch_op.create_check_constraint('ck_partner_price_range', "hourly_price >= 300000 AND hourly_price <= 600000")
    with op.batch_alter_table('payments', schema=None) as batch_op:
        batch_op.drop_column('plan')
        batch_op.drop_column('sport')
    with op.batch_alter_table('session_packages', schema=None) as batch_op:
        batch_op.drop_column('sport')
    with op.batch_alter_table('bookings', schema=None) as batch_op:
        batch_op.drop_constraint('ck_booking_sport', type_='check')
        batch_op.drop_column('sport')
    for table in ('messages', 'coach_entries', 'coach_class_students', 'partner_sports', 'conversations', 'coach_subscriptions', 'coach_students', 'coach_reviews', 'coach_classes', 'credentials', 'coach_profiles', 'login_attempts'):
        op.drop_table(table)
