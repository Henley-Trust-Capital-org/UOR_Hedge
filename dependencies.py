"""Reusable dependencies that routes ask for with Depends(...)."""
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

import auth
import models
from database import SessionLocal, get_db

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="login")


def _credentials_exception() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_current_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)) -> models.User:
    """Dependency that decodes the JWT token and verifies the logged-in user."""
    payload = auth.decode_access_token(token)
    if payload is None:
        raise _credentials_exception()

    user_id: str | None = payload.get("sub")
    if user_id is None:
        raise _credentials_exception()

    user = db.query(models.User).filter(models.User.id == user_id).first()
    if user is None:
        raise _credentials_exception()
    return user


def get_current_user_id(token: str = Depends(oauth2_scheme)) -> str:
    """Verify the JWT and release the DB connection immediately (for routes that call external APIs)."""
    payload = auth.decode_access_token(token)
    if payload is None:
        raise _credentials_exception()

    user_id: str | None = payload.get("sub")
    if user_id is None:
        raise _credentials_exception()

    with SessionLocal() as db:
        exists = db.query(models.User.id).filter(models.User.id == user_id).first()
    if exists is None:
        raise _credentials_exception()
    return user_id