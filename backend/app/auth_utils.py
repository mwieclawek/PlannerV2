from datetime import datetime, timedelta, timezone
from typing import Optional
import asyncio
import os
import jwt
from jwt.exceptions import PyJWTError

from passlib.context import CryptContext
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlmodel import Session, select
from .database import get_session
from .models import User

# ── JWT Configuration ──────────────────────────────────────────────────────────

# Values that must never be used to sign tokens outside local development
_INSECURE_SECRET_MARKERS = ("change-me", "dev-only-insecure", "changeme", "secret")
_IS_PRODUCTION = os.getenv("APP_ENV", "").strip().lower() in ("prod", "production")

SECRET_KEY = os.getenv("JWT_SECRET_KEY")
if not SECRET_KEY:
    if _IS_PRODUCTION:
        raise RuntimeError("JWT_SECRET_KEY must be set when APP_ENV=production")
    import warnings
    warnings.warn(
        "JWT_SECRET_KEY environment variable is not set! "
        "Using an insecure development default. NEVER do this in production.",
        stacklevel=1,
    )
    SECRET_KEY = "dev-only-insecure-key-change-in-production"
elif any(m in SECRET_KEY.lower() for m in _INSECURE_SECRET_MARKERS) or len(SECRET_KEY) < 32:
    if _IS_PRODUCTION:
        raise RuntimeError(
            "JWT_SECRET_KEY looks like a placeholder or is shorter than 32 chars. "
            "Generate one with: openssl rand -hex 32"
        )
    import warnings
    warnings.warn(
        "JWT_SECRET_KEY looks like a placeholder or is shorter than 32 characters. "
        "Generate a strong one (openssl rand -hex 32) before deploying.",
        stacklevel=1,
    )

INACTIVE_DETAIL = "Inactive user or tenant"

ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "60"))
REFRESH_TOKEN_EXPIRE_DAYS = int(os.getenv("REFRESH_TOKEN_EXPIRE_DAYS", "30"))

# ── Password hashing ───────────────────────────────────────────────────────────

# pbkdf2_sha256 is primary (avoids bcrypt issues on Windows)
# bcrypt kept as deprecated so old production hashes still verify
pwd_context = CryptContext(schemes=["pbkdf2_sha256", "bcrypt"], deprecated=["bcrypt"])
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="auth/token")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(plain_password, hashed_password)


def get_password_hash(password: str) -> str:
    return pwd_context.hash(password)


# ── Token helpers ──────────────────────────────────────────────────────────────

def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + (expires_delta or timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES))
    to_encode.update({"exp": expire, "type": "access"})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


def create_refresh_token(data: dict) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS)
    to_encode.update({"exp": expire, "type": "refresh"})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


def create_export_ticket(data: dict, expires_seconds: int = 60) -> str:
    """Create a short-lived JWT scoped strictly to file-export downloads."""
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(seconds=expires_seconds)
    to_encode.update({"exp": expire, "type": "export"})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


def decode_token(token: str, expected_type: str) -> dict:
    """Decode and validate a JWT token. Raises HTTPException on failure."""
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        if payload.get("type") != expected_type:
            raise credentials_exception
        return payload
    except PyJWTError:
        raise credentials_exception


# ── User resolution ────────────────────────────────────────────────────────────

def verify_user_token(token: str, session: Session, expected_type: str = "access") -> User:
    payload = decode_token(token, expected_type=expected_type)
    username: str = payload.get("sub")
    tenant_id: Optional[str] = payload.get("tenant_id")
    
    if not username:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Could not validate credentials")
        
    query = select(User).where(User.username == username)
    if tenant_id is not None:
        try:
            tid = int(tenant_id)
            query = query.where(User.tenant_id == tid)
        except (ValueError, TypeError):
            pass
        
    user = session.exec(query).first()
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Could not validate credentials")
    if int(payload.get("tv", 0)) != int(getattr(user, "token_version", 0) or 0):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Could not validate credentials")
    # A deactivated account must lose access immediately, not only at next login:
    # its (still unexpired) JWT would otherwise keep working.
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=INACTIVE_DETAIL)
    ensure_tenant_active(user, detail=INACTIVE_DETAIL)
    return user


def ensure_tenant_active(
    user: User,
    detail: str = "Restauracja została zablokowana. Skontaktuj się z administratorem systemu.",
) -> None:
    """Raise 403 if the user's restaurant has been blocked by the system owner.

    Superadmins are exempt so they can never lock themselves out of the panel.
    """
    if user.is_superadmin:
        return
    restaurant = user.restaurant_config
    if restaurant is not None and not restaurant.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


async def get_current_user(
    token: str = Depends(oauth2_scheme),
    session: Session = Depends(get_session),
) -> User:
    # Run synchronous SQLAlchemy token verification in a worker thread so a
    # saturated DB pool can never block the asyncio event loop and deadlock.
    user = await asyncio.to_thread(verify_user_token, token, session)
    if user and user.tenant_id:
        from .tenant_context import set_current_tenant_id
        set_current_tenant_id(user.tenant_id)
    return user


def get_current_superadmin(
    current_user: User = Depends(get_current_user),
) -> User:
    """Dependency for global (cross-tenant) system-owner endpoints."""
    if not current_user.is_superadmin or not current_user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Superadmin privileges required",
        )
    return current_user
