from __future__ import annotations

from app.db.session import SessionLocal, init_db
from app.models.user import User


def main() -> None:
    init_db()
    with SessionLocal() as db:
        user = User(email="admin@local", display_name="Admin")
        db.add(user)
        db.commit()
        db.refresh(user)
        print({"id": user.id, "email": user.email})


if __name__ == "__main__":
    main()
