import hashlib, os
from uuid import uuid4
from datetime import datetime, timedelta
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session
from pydantic import BaseModel
from src.database.session import get_db
from src.database.models import User

router = APIRouter()

_sessions: dict[str, dict] = {}
SESSION_HOURS = 24


def _hash(password: str) -> str:
    salt = os.urandom(16)
    h = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 260000)
    return salt.hex() + ":" + h.hex()


def _verify(password: str, stored: str) -> bool:
    try:
        salt_hex, h_hex = stored.split(":")
        h = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), 260000)
        return h.hex() == h_hex
    except Exception:
        return False


def create_session(user: User) -> str:
    token = str(uuid4())
    _sessions[token] = {
        "user_id": user.id,
        "username": user.username,
        "is_admin": user.is_admin,
        "expires": datetime.now() + timedelta(hours=SESSION_HOURS),
    }
    return token


def get_session(token: str | None) -> dict | None:
    if not token:
        return None
    s = _sessions.get(token)
    if s and s["expires"] > datetime.now():
        return s
    _sessions.pop(token, None)
    return None


def init_admin(db: Session):
    if not db.query(User).first():
        db.add(User(username="admin", password_hash=_hash("admin1234"), is_admin=True))
        db.commit()


# ── 엔드포인트 ────────────────────────────────────

class LoginIn(BaseModel):
    username: str
    password: str


@router.post("/login")
def login(data: LoginIn, response: Response, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.username == data.username).first()
    if not user or not _verify(data.password, user.password_hash):
        raise HTTPException(status_code=401, detail="아이디 또는 비밀번호가 올바르지 않습니다")
    token = create_session(user)
    response.set_cookie("session_token", token, httponly=True, max_age=SESSION_HOURS * 3600)
    return {"success": True, "username": user.username, "is_admin": user.is_admin}


@router.post("/logout")
def logout(request: Request, response: Response):
    _sessions.pop(request.cookies.get("session_token"), None)
    response.delete_cookie("session_token")
    return {"success": True}


@router.get("/me")
def me(request: Request):
    s = get_session(request.cookies.get("session_token"))
    if not s:
        raise HTTPException(status_code=401)
    return {"username": s["username"], "is_admin": s["is_admin"]}


@router.get("/users")
def list_users(request: Request, db: Session = Depends(get_db)):
    s = get_session(request.cookies.get("session_token"))
    if not s or not s["is_admin"]:
        raise HTTPException(status_code=403)
    return [{"id": u.id, "username": u.username, "is_admin": u.is_admin}
            for u in db.query(User).all()]


class UserIn(BaseModel):
    username: str
    password: str
    is_admin: bool = False


@router.post("/users")
def create_user(data: UserIn, request: Request, db: Session = Depends(get_db)):
    s = get_session(request.cookies.get("session_token"))
    if not s or not s["is_admin"]:
        raise HTTPException(status_code=403)
    if db.query(User).filter(User.username == data.username).first():
        raise HTTPException(status_code=409, detail="이미 존재하는 아이디입니다")
    db.add(User(username=data.username, password_hash=_hash(data.password), is_admin=data.is_admin))
    db.commit()
    return {"success": True}


class PwIn(BaseModel):
    new_password: str


@router.put("/users/{user_id}/password")
def change_password(user_id: int, data: PwIn, request: Request, db: Session = Depends(get_db)):
    s = get_session(request.cookies.get("session_token"))
    if not s:
        raise HTTPException(status_code=401)
    if not s["is_admin"] and s["user_id"] != user_id:
        raise HTTPException(status_code=403)
    u = db.query(User).filter(User.id == user_id).first()
    if not u:
        raise HTTPException(status_code=404)
    u.password_hash = _hash(data.new_password)
    db.commit()
    return {"success": True}


@router.delete("/users/{user_id}")
def delete_user(user_id: int, request: Request, db: Session = Depends(get_db)):
    s = get_session(request.cookies.get("session_token"))
    if not s or not s["is_admin"]:
        raise HTTPException(status_code=403)
    if s["user_id"] == user_id:
        raise HTTPException(status_code=400, detail="본인 계정은 삭제할 수 없습니다")
    u = db.query(User).filter(User.id == user_id).first()
    if not u:
        raise HTTPException(status_code=404)
    db.delete(u)
    db.commit()
    return {"success": True}
