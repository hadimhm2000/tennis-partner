"""برداشت مسدودشده، «خبرم کن»، لغو توسط ادمین، نتیجه پرداخت خودکار و سقف OTP هر شبکه

Revision ID: e81b5d20f3aa
Revises: d52a9c04e6b1
Create Date: 2026-12-23 19:00:00.000000

تغییرات:
- withdrawal_requests.held: مبلغ هنگام درخواست کنار گذاشته می‌شود؛ درخواست‌های قبلی False می‌مانند
  و مثل گذشته هنگام تسویه کسر می‌شوند.
- payments.result_ok: آیا رزرو/بسته پس از پرداخت واقعاً ثبت شد؟
- otp_requests.ip
- bookings: وضعیت cancelled_by_admin
- جدول slot_alerts
- پوشاندن کدهای ورودی که پیش‌تر به‌صورت متن در sms_logs ذخیره شده‌اند.
"""
from alembic import op
import sqlalchemy as sa


revision = 'e81b5d20f3aa'
down_revision = 'd52a9c04e6b1'
branch_labels = None
depends_on = None

OLD = ("status IN ('pending','accepted','declined','done',"
       "'cancelled_by_partner','cancelled_by_requester','expired')")
NEW = ("status IN ('pending','accepted','declined','done',"
       "'cancelled_by_partner','cancelled_by_requester','cancelled_by_admin','expired')")


def upgrade() -> None:
    with op.batch_alter_table('withdrawal_requests', schema=None) as batch_op:
        batch_op.add_column(sa.Column('held', sa.Boolean(), nullable=False, server_default=sa.false()))
    with op.batch_alter_table('payments', schema=None) as batch_op:
        batch_op.add_column(sa.Column('result_ok', sa.Boolean(), nullable=True))
    with op.batch_alter_table('otp_requests', schema=None) as batch_op:
        batch_op.add_column(sa.Column('ip', sa.String(length=45), nullable=True))
        batch_op.create_index('ix_otp_requests_ip', ['ip'], unique=False)
    with op.batch_alter_table('bookings', schema=None) as batch_op:
        batch_op.drop_constraint('ck_booking_status', type_='check')
        batch_op.create_check_constraint('ck_booking_status', NEW)

    op.create_table(
        'slot_alerts',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('partner_id', sa.Integer(), nullable=False),
        sa.Column('start_at', sa.DateTime(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.ForeignKeyConstraint(['partner_id'], ['partner_profiles.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', 'partner_id', 'start_at', name='uq_slot_alert'),
    )
    op.create_index('ix_slot_alerts_user_id', 'slot_alerts', ['user_id'], unique=False)
    op.create_index('ix_slot_alert_slot', 'slot_alerts', ['partner_id', 'start_at'], unique=False)

    op.execute("UPDATE sms_logs SET body = 'کد ورود (پوشیده شد)' WHERE body LIKE 'کد ورود شما به%'")


def downgrade() -> None:
    op.drop_table('slot_alerts')
    op.execute("UPDATE bookings SET status = 'cancelled_by_partner' WHERE status = 'cancelled_by_admin'")
    with op.batch_alter_table('bookings', schema=None) as batch_op:
        batch_op.drop_constraint('ck_booking_status', type_='check')
        batch_op.create_check_constraint('ck_booking_status', OLD)
    with op.batch_alter_table('otp_requests', schema=None) as batch_op:
        batch_op.drop_index('ix_otp_requests_ip')
        batch_op.drop_column('ip')
    with op.batch_alter_table('payments', schema=None) as batch_op:
        batch_op.drop_column('result_ok')
    with op.batch_alter_table('withdrawal_requests', schema=None) as batch_op:
        batch_op.drop_column('held')
