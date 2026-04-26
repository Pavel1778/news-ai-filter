from __future__ import annotations

from pydantic import BaseModel


class UserRead(BaseModel):
    id: int
    email: str | None
    display_name: str | None

    model_config = {"from_attributes": True}

