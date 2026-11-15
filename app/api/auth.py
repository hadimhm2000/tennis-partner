"""روتر احراز هویت — POST /auth/otp/request و POST /auth/otp/verify (بخش ۵)."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db import get_db
from app.schemas import OTPRequestIn, OTPVerifyIn
from app.security import create_access_token
from app.services import otp as otp_service
from app.services import wallet as wallet_service

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/otp/request", summary="درخواست کد ورود پیامکی")
def request_otp(payload: OTPRequestIn, db: Session = Depends(get_db)):
    return otp_service.request_otp(db, payload.mobile)


@router.post("/otp/verify", summary="تأیید کد و دریافت توکن")
def verify_otp(payload: OTPVerifyIn, db: Session = Depends(get_db)):
    user = otp_service.verify_otp(db, payload.mobile, payload.code)
    token = create_access_token(user.id, user.role)
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "id": user.id,
            "mobile": user.mobile,
            "full_name": user.full_name,
            "role": user.role,
            "wallet_balance": wallet_service.ensure_wallet(db, user).balance,
        },
    }
