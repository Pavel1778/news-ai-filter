from __future__ import annotations

from typing import Any

from app.personalization.user_profile_service import UserProfileService


class UserService:
    def __init__(self) -> None:
        self.profile_service = UserProfileService()

    def current_user(self) -> dict[str, Any]:
        return {"id": 1, "display_name": "MVP user", "preferences": self.profile_service.get_profile()}

    def preferences(self) -> dict[str, Any]:
        return self.profile_service.get_profile()

    def update_preferences(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.profile_service.update_preferences(payload)
