"""مربیان از دید بازیکن — فهرست، صفحه مربی، نظر، پیام‌ها و «کلاس‌های من»."""
from fastapi import Form, Request

from app.db import DbSession, Session
from app.models import CoachProfile, User
from app.pages.common import CurrentUser, OptionalUser, field_errors, page_router
from app.services import chat, coaching
from app.services.errors import DomainError
from app.ui import redirect, render
from app.utils.format import FA_SPORT

router = page_router()


def _coach(db: Session, coach_id: int, user: User | None) -> CoachProfile:
    coach = db.get(CoachProfile, coach_id)
    mine = coach is not None and user is not None and coach.user_id == user.id
    if coach is None or not (mine or coaching.is_public(coach)):
        raise DomainError("این مربی پیدا نشد", 404)
    return coach


@router.get("/coaches")
def coaches_page(request: Request, db: Session = DbSession, user: User | None = OptionalUser, sport: str = "", q: str = ""):
    sport = sport if sport in FA_SPORT else ""
    q = " ".join(q.split())[:60]
    found = coaching.search(db, sport or None, q)
    return render(
        request, "coaches.html", db=db, user=user, coaches=found, sport=sport, q=q,
        ratings=coaching.ratings(db, [c.id for c in found]),
    )


def _coach_page(request, db, user, coach, form=None, errors=None, status=200):
    return render(
        request, "coach_public.html", db=db, user=user, coach=coach, is_me=user is not None and user.id == coach.user_id,
        rating=coaching.ratings(db, [coach.id]).get(coach.id, (0, 0)), reviews=coaching.reviews(db, coach),
        can_review=coaching.can_review(db, coach, user), conv=chat.find(db, coach, user) if user else None,
        form=form or {}, errors=errors or {}, status_code=status,
    )


@router.get("/coaches/{coach_id}")
def coach_page(coach_id: int, request: Request, db: Session = DbSession, user: User | None = OptionalUser):
    return _coach_page(request, db, user, _coach(db, coach_id, user))


@router.post("/ui/coaches/{coach_id}/message")
def coach_message(
    coach_id: int, request: Request, db: Session = DbSession, user: User = CurrentUser,
    body: str = Form(""), shares_mobile: bool = Form(False),
):
    coach = _coach(db, coach_id, user)
    try:
        conv = chat.start(db, coach, user, body, shares_mobile)
    except DomainError as exc:
        db.rollback()
        coach = _coach(db, coach_id, user)
        return _coach_page(request, db, user, coach, {"body": body}, field_errors(exc, "body"), exc.status_code)
    return redirect(f"/messages/{conv.id}")


@router.post("/ui/coaches/{coach_id}/review")
def coach_review(coach_id: int, db: Session = DbSession, user: User = CurrentUser, rating: int = Form(0), review: str = Form("")):
    if not 1 <= rating <= 5:
        raise DomainError("یکی از ستاره‌ها را انتخاب کنید")
    coaching.review(db, _coach(db, coach_id, user), user, rating, review.strip()[:500])
    return redirect(f"/coaches/{coach_id}", ok="نظر شما ثبت شد.")


# ---------------------------------------------------------------- پیام‌ها

@router.get("/messages")
def inbox_page(request: Request, db: Session = DbSession, user: User = CurrentUser):
    return render(request, "messages.html", db=db, user=user, items=chat.inbox(db, user))


def _conversation_page(request, db, user, conv, body="", errors=None, status=200):
    as_coach = user.id != conv.user_id
    return render(
        request, "conversation.html", db=db, user=user, conv=conv, as_coach=as_coach,
        other=conv.user if as_coach else conv.coach.user, messages=conv.messages[-200:],
        can_send=not as_coach or conv.coach.is_active,
        is_student=as_coach and any(s.user_id == conv.user_id for s in coaching.students(db, conv.coach)),
        body=body, errors=errors or {}, status_code=status,
    )


@router.get("/messages/{conversation_id}")
def conversation_page(conversation_id: int, request: Request, db: Session = DbSession, user: User = CurrentUser):
    conv = chat.get(db, user, conversation_id)
    chat.mark_read(db, conv, user)
    return _conversation_page(request, db, user, conv)


@router.post("/ui/messages/{conversation_id}")
def conversation_send(
    conversation_id: int, request: Request, db: Session = DbSession, user: User = CurrentUser, body: str = Form("")
):
    try:
        chat.send(db, chat.get(db, user, conversation_id), user, body)
    except DomainError as exc:
        if exc.status_code == 404:
            raise
        db.rollback()
        return _conversation_page(request, db, user, chat.get(db, user, conversation_id), body, field_errors(exc, "body"), exc.status_code)
    return redirect(f"/messages/{conversation_id}#last")


@router.post("/ui/messages/{conversation_id}/share-mobile")
def conversation_share(conversation_id: int, db: Session = DbSession, user: User = CurrentUser):
    conv = chat.get(db, user, conversation_id)
    if conv.user_id != user.id:
        raise DomainError("فقط خود بازیکن می‌تواند شماره‌اش را نشان دهد", 403)
    conv.shares_mobile = not conv.shares_mobile
    return redirect(f"/messages/{conversation_id}", ok="مربی حالا شماره شما را می‌بیند." if conv.shares_mobile else "شماره شما دیگر به مربی نشان داده نمی‌شود.")


# ---------------------------------------------------------------- کلاس‌های من

@router.get("/classes")
def my_classes_page(request: Request, db: Session = DbSession, user: User = CurrentUser):
    return render(
        request, "classes.html", db=db, user=user, upcoming=coaching.my_classes(db, user),
        past=coaching.my_classes(db, user, upcoming=False, limit=30),
    )
