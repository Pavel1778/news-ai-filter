from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.personalization.presets import list_presets
from app.services.user_service import UserService


router = APIRouter(prefix="/onboarding", tags=["onboarding"])


class OnboardingComplete(BaseModel):
    interests: list[str] = Field(default_factory=list)
    summary_length: str = Field(default="medium", pattern="^(short|medium|detailed)$")


@router.get("/presets")
def onboarding_presets() -> dict:
    return {"items": list_presets()}


@router.post("/complete")
def complete_onboarding(payload: OnboardingComplete) -> dict:
    preferences = UserService().update_preferences(
        {
            "interests": payload.interests,
            "summary_length": payload.summary_length,
        }
    )
    return {"ok": True, "preferences": preferences}
