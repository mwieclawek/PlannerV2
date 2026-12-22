import re
from sqlmodel import Session, select

from ..models import User


def generate_unique_username(session: Session, tenant_id: int, email: str) -> str:
    """Derive a username from the e-mail local part, unique within the restaurant."""
    base = re.sub(r"[^a-z0-9._-]", "", email.split("@", 1)[0].lower())
    if len(base) < 3:
        base = f"{base}user"
    candidate, suffix = base, 2
    while session.exec(
        select(User.id).where(User.tenant_id == tenant_id, User.username == candidate)
    ).first():
        candidate = f"{base}{suffix}"
        suffix += 1
    return candidate
