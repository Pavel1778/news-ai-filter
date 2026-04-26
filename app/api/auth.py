from __future__ import annotations

from fastapi import APIRouter

from app.api.routes import auth as telegram_auth


router = APIRouter(tags=["auth"])
router.include_router(telegram_auth.router)


@router.get("/auth/google/login")
def google_login_stub() -> dict:
    return {
        "provider": "google",
        "enabled": False,
        "message": "Google OAuth boundary is reserved for production auth.",
    }


@router.post("/auth/logout")
def logout() -> dict:
    return {"ok": True}
