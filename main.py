import hashlib
import hmac
import os
import secrets
import time
from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy import (
    Boolean,
    Column,
    Float,
    Integer,
    String,
    BigInteger,
    create_engine,
)
from sqlalchemy.orm import Session, declarative_base, sessionmaker

# За PostgreSQL смени с: postgresql://user:password@localhost/safehome
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./safehome.db")

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

DEFAULT_FAMILY_ID = "fam_01"


# -------------------- SQL МОДЕЛИ --------------------

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    email = Column(String, unique=True, index=True, nullable=False)
    password_hash = Column(String, nullable=False)
    family_members = Column(String, nullable=False, default="")
    emergency_phone = Column(String, nullable=False, default="")
    family_id = Column(String, nullable=False, default=DEFAULT_FAMILY_ID)


class SessionToken(Base):
    __tablename__ = "sessions"

    token = Column(String, primary_key=True, index=True)
    user_id = Column(Integer, nullable=False, index=True)
    created_at = Column(BigInteger, nullable=False)


class FamilyHubMeta(Base):
    __tablename__ = "family_hub_meta"

    family_id = Column(String, primary_key=True)
    weather_alert = Column(String, nullable=True)
    emergency_active = Column(Boolean, nullable=False, default=False)


class RoomState(Base):
    __tablename__ = "room_states"

    id = Column(Integer, primary_key=True, index=True)
    family_id = Column(String, index=True, nullable=False)
    room_code = Column(String, nullable=False)  # HALL, BEDROOM, BATHROOM
    occupied = Column(Boolean, nullable=False, default=False)


class FamilyMemberState(Base):
    __tablename__ = "family_member_states"

    id = Column(Integer, primary_key=True, index=True)
    family_id = Column(String, index=True, nullable=False)
    member_id = Column(String, index=True, nullable=False)
    name = Column(String, nullable=False)
    at_home = Column(Boolean, nullable=False, default=True)
    status = Column(String, nullable=False, default="OK")
    lat = Column(Float, nullable=True)
    lon = Column(Float, nullable=True)
    updated_at = Column(BigInteger, nullable=False)


class FallEventModel(Base):
    __tablename__ = "fall_events"

    id = Column(Integer, primary_key=True, index=True)
    family_id = Column(String, index=True, nullable=False)
    room_code = Column(String, nullable=False)
    place = Column(String, nullable=False)
    member_name = Column(String, nullable=False)
    reason = Column(String, nullable=False, default="FALL")
    watch_source = Column(Boolean, nullable=False, default=False)
    lat = Column(Float, nullable=True)
    lon = Column(Float, nullable=True)
    active = Column(Boolean, nullable=False, default=True)
    acknowledged_by = Column(String, nullable=True)
    created_at = Column(BigInteger, nullable=False)


Base.metadata.create_all(bind=engine)


# -------------------- ПОМОЩНИ ФУНКЦИИ --------------------

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000)
    return f"{salt}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt, expected_hex = stored.split("$", 1)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000)
        return hmac.compare_digest(dk.hex(), expected_hex)
    except Exception:
        return False


def ensure_family_initialized(db: Session, family_id: str):
    meta = db.query(FamilyHubMeta).filter(FamilyHubMeta.family_id == family_id).first()
    if not meta:
        meta = FamilyHubMeta(family_id=family_id, weather_alert=None, emergency_active=False)
        db.add(meta)

    existing_rooms = {
        r.room_code: r for r in db.query(RoomState).filter(RoomState.family_id == family_id).all()
    }
    defaults = {"HALL": True, "BEDROOM": False, "BATHROOM": False}
    for code, occ in defaults.items():
        if code not in existing_rooms:
            db.add(RoomState(family_id=family_id, room_code=code, occupied=occ))
    db.commit()


def get_current_user(
    authorization: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
) -> User:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Липсва токен за достъп")
    token = authorization.removeprefix("Bearer ").strip()
    session = db.query(SessionToken).filter(SessionToken.token == token).first()
    if not session:
        raise HTTPException(status_code=401, detail="Невалидна или изтекла сесия")
    user = db.query(User).filter(User.id == session.user_id).first()
    if not user:
        raise HTTPException(status_code=401, detail="Потребителят не е намерен")
    return user


# -------------------- PYDANTIC СХЕМИ --------------------

class RegisterRequest(BaseModel):
    name: str
    email: str
    password: str
    family_members: str
    emergency_phone: str
    lat: Optional[float] = None
    lon: Optional[float] = None


class LoginRequest(BaseModel):
    email: str
    password: str


class AuthResponse(BaseModel):
    token: str
    user_id: str
    name: str
    emergency_phone: str
    family_id: str


class MemberLocationRequest(BaseModel):
    member_id: str
    member_name: str
    at_home: bool
    lat: Optional[float] = None
    lon: Optional[float] = None


class FallEventCreateRequest(BaseModel):
    room_code: str
    place: str
    member_name: str
    reason: str = "SIMULATED FALL"
    watch_source: bool = False
    lat: Optional[float] = None
    lon: Optional[float] = None


class AcknowledgeRequest(BaseModel):
    member_id: str


class RoomUpdateRequest(BaseModel):
    occupied: bool


# -------------------- FASTAPI ПРИЛОЖЕНИЕ --------------------

app = FastAPI(title="SafeHome API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.post("/auth/register", response_model=AuthResponse)
def register(req: RegisterRequest, db: Session = Depends(get_db)):
    clean_email = req.email.strip().lower()
    if db.query(User).filter(User.email == clean_email).first():
        raise HTTPException(status_code=400, detail="Този имейл адрес вече е регистриран")

    user = User(
        name=req.name.strip(),
        email=clean_email,
        password_hash=hash_password(req.password),
        family_members=req.family_members.strip(),
        emergency_phone=req.emergency_phone.strip(),
        family_id=DEFAULT_FAMILY_ID,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    ensure_family_initialized(db, user.family_id)

    member_state = FamilyMemberState(
        family_id=user.family_id,
        member_id=str(user.id),
        name=user.name,
        at_home=True,
        status="OK",
        lat=req.lat,
        lon=req.lon,
        updated_at=int(time.time() * 1000),
    )
    db.add(member_state)

    token = secrets.token_urlsafe(32)
    db.add(SessionToken(token=token, user_id=user.id, created_at=int(time.time() * 1000)))
    db.commit()

    return AuthResponse(
        token=token,
        user_id=str(user.id),
        name=user.name,
        emergency_phone=user.emergency_phone,
        family_id=user.family_id,
    )


@app.post("/auth/login", response_model=AuthResponse)
def login(req: LoginRequest, db: Session = Depends(get_db)):
    clean_email = req.email.strip().lower()
    user = db.query(User).filter(User.email == clean_email).first()
    if not user or not verify_password(req.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Грешен имейл или парола")

    ensure_family_initialized(db, user.family_id)

    token = secrets.token_urlsafe(32)
    db.add(SessionToken(token=token, user_id=user.id, created_at=int(time.time() * 1000)))
    db.commit()

    return AuthResponse(
        token=token,
        user_id=str(user.id),
        name=user.name,
        emergency_phone=user.emergency_phone,
        family_id=user.family_id,
    )


@app.post("/auth/logout")
def logout(
    authorization: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    if authorization and authorization.startswith("Bearer "):
        token = authorization.removeprefix("Bearer ").strip()
        db.query(SessionToken).filter(SessionToken.token == token).delete()
        db.commit()
    return {"status": "ok"}


@app.get("/families/{family_id}/state")
def get_family_state(
    family_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ensure_family_initialized(db, family_id)
    meta = db.query(FamilyHubMeta).filter(FamilyHubMeta.family_id == family_id).first()
    rooms = {
        r.room_code: r.occupied
        for r in db.query(RoomState).filter(RoomState.family_id == family_id).all()
    }
    events = (
        db.query(FallEventModel)
        .filter(FallEventModel.family_id == family_id)
        .order_by(FallEventModel.created_at.desc())
        .limit(50)
        .all()
    )

    return {
        "hall_occupied": rooms.get("HALL", False),
        "bedroom_occupied": rooms.get("BEDROOM", False),
        "bathroom_occupied": rooms.get("BATHROOM", False),
        "weather_alert": meta.weather_alert if meta else None,
        "emergency_active": meta.emergency_active if meta else False,
        "events": [
            {
                "id": str(e.id),
                "date_time": e.created_at,
                "place": e.place,
                "member_name": e.member_name,
                "watch_source": e.watch_source,
                "lat": e.lat,
                "lon": e.lon,
                "active": e.active,
            }
            for e in events
        ],
    }


@app.post("/families/{family_id}/member-location")
def update_member_location(
    family_id: str,
    req: MemberLocationRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ensure_family_initialized(db, family_id)
    member = (
        db.query(FamilyMemberState)
        .filter(
            FamilyMemberState.family_id == family_id,
            FamilyMemberState.member_id == req.member_id,
        )
        .first()
    )
    now_ms = int(time.time() * 1000)
    if not member:
        member = FamilyMemberState(
            family_id=family_id,
            member_id=req.member_id,
            name=req.member_name,
            at_home=req.at_home,
            status="OK",
            lat=req.lat,
            lon=req.lon,
            updated_at=now_ms,
        )
        db.add(member)
    else:
        member.name = req.member_name
        member.at_home = req.at_home
        member.lat = req.lat
        member.lon = req.lon
        member.updated_at = now_ms

    rooms = db.query(RoomState).filter(RoomState.family_id == family_id).all()
    if not req.at_home:
        for r in rooms:
            r.occupied = False
    else:
        if not any(r.occupied for r in rooms):
            for r in rooms:
                if r.room_code == "HALL":
                    r.occupied = True

    db.commit()
    return {"status": "ok"}


@app.post("/families/{family_id}/rooms/{room_code}")
def update_room_state(
    family_id: str,
    room_code: str,
    req: RoomUpdateRequest,
    db: Session = Depends(get_db),
):
    """Удобен endpoint за външни домашни сензори (ESP32/Raspberry Pi)."""
    ensure_family_initialized(db, family_id)
    room = (
        db.query(RoomState)
        .filter(RoomState.family_id == family_id, RoomState.room_code == room_code.upper())
        .first()
    )
    if not room:
        raise HTTPException(status_code=404, detail="Непозната стая")
    room.occupied = req.occupied
    db.commit()
    return {"status": "ok"}


@app.post("/families/{family_id}/events")
def create_fall_event(
    family_id: str,
    req: FallEventCreateRequest,
    db: Session = Depends(get_db),
):
    ensure_family_initialized(db, family_id)
    now_ms = int(time.time() * 1000)

    event = FallEventModel(
        family_id=family_id,
        room_code=req.room_code,
        place=req.place,
        member_name=req.member_name,
        reason=req.reason,
        watch_source=req.watch_source,
        lat=req.lat,
        lon=req.lon,
        active=True,
        created_at=now_ms,
    )
    db.add(event)

    meta = db.query(FamilyHubMeta).filter(FamilyHubMeta.family_id == family_id).first()
    if meta:
        meta.emergency_active = True

    db.commit()
    db.refresh(event)
    return {"status": "ok", "event_id": str(event.id)}


@app.post("/families/{family_id}/acknowledge")
def acknowledge_emergency(
    family_id: str,
    req: AcknowledgeRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ensure_family_initialized(db, family_id)
    meta = db.query(FamilyHubMeta).filter(FamilyHubMeta.family_id == family_id).first()
    if meta:
        meta.emergency_active = False

    active_events = (
        db.query(FallEventModel)
        .filter(FallEventModel.family_id == family_id, FallEventModel.active == True)
        .all()
    )
    for ev in active_events:
        ev.active = False
        ev.acknowledged_by = req.member_id

    db.commit()
    return {"status": "ok"}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)