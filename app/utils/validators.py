from __future__ import annotations


def non_empty(value: str | None) -> bool:
    return bool(value and value.strip())


def allowed_choice(value: str, choices: set[str]) -> bool:
    return value in choices
