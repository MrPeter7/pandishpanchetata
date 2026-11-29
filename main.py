import hashlib
import hmac
import json
import math
import os
import re
import secrets
import time
import urllib.parse
import urllib.request
from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Float,
    Integer,
    String,
    create_engine,
    text,
)
from sqlalchemy.orm import Session, declarative_base, sessionmaker

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./safehome.db")

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

DEFAULT_FAMILY_ID = "fam_01"
DEFAULT_LAT = 42.6977
DEFAULT_LON = 23.3219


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


class FriendLink(Base):
    __tablename__ = "friend_links"

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, index=True, nullable=False)
    friend_email = Column(String, index=True, nullable=False)
    friend_user_id = Column(Integer, index=True, nullable=True)
    friend_name = Column(String, nullable=False, default="")
    created_at = Column(BigInteger, nullable=False)


class FamilyHubMeta(Base):
    __tablename__ = "family_hub_meta"

    family_id = Column(String, primary_key=True)
    weather_alert = Column(String, nullable=True)
    weather_condition = Column(String, nullable=True)
    weather_text = Column(String, nullable=True)
    current_location = Column(String, nullable=True)
    last_lat = Column(Float, nullable=True)
    last_lon = Column(Float, nullable=True)
    nearest_hospital = Column(String, nullable=True)
    hospital_lat = Column(Float, nullable=True)
    hospital_lon = Column(Float, nullable=True)
    emergency_active = Column(Boolean, nullable=False, default=False)


class RoomState(Base):
    __tablename__ = "room_states"

    id = Column(Integer, primary_key=True, index=True)
    family_id = Column(String, index=True, nullable=False)
    room_code = Column(String, nullable=False)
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
    owner_user_id = Column(Integer, index=True, nullable=True)
    room_code = Column(String, nullable=False)
    place = Column(String, nullable=False)
    member_name = Column(String, nullable=False)
    contact_phone = Column(String, nullable=True)
    reason = Column(String, nullable=False, default="FALL")
    watch_source = Column(Boolean, nullable=False, default=False)
    lat = Column(Float, nullable=True)
    lon = Column(Float, nullable=True)
    weather_summary = Column(String, nullable=True)
    nearest_hospital = Column(String, nullable=True)
    hospital_lat = Column(Float, nullable=True)
    hospital_lon = Column(Float, nullable=True)
    active = Column(Boolean, nullable=False, default=True)
    acknowledged_by = Column(String, nullable=True)
    created_at = Column(BigInteger, nullable=False)


Base.metadata.create_all(bind=engine)

with engine.begin() as conn:
    for stmt in [
        "ALTER TABLE family_hub_meta ADD COLUMN weather_condition TEXT",
        "ALTER TABLE family_hub_meta ADD COLUMN weather_text TEXT",
        "ALTER TABLE family_hub_meta ADD COLUMN current_location TEXT",
        "ALTER TABLE family_hub_meta ADD COLUMN last_lat REAL",
        "ALTER TABLE family_hub_meta ADD COLUMN last_lon REAL",
        "ALTER TABLE family_hub_meta ADD COLUMN nearest_hospital TEXT",
        "ALTER TABLE family_hub_meta ADD COLUMN hospital_lat REAL",
        "ALTER TABLE family_hub_meta ADD COLUMN hospital_lon REAL",
        "ALTER TABLE fall_events ADD COLUMN owner_user_id INTEGER",
        "ALTER TABLE fall_events ADD COLUMN contact_phone TEXT",
        "ALTER TABLE fall_events ADD COLUMN weather_summary TEXT",
        "ALTER TABLE fall_events ADD COLUMN nearest_hospital TEXT",
        "ALTER TABLE fall_events ADD COLUMN hospital_lat REAL",
        "ALTER TABLE fall_events ADD COLUMN hospital_lon REAL",
    ]:
        try:
            conn.execute(text(stmt))
        except Exception:
            pass


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def format_distance(km: float) -> str:
    if km < 1.0:
        return f"{int(round(km * 1000))} м"
    return f"{km:.1f} км"


def fetch_weather_summary(lat: float, lon: float) -> tuple[str, str]:
    try:
        url = (
            f"https://api.open-meteo.com/v1/forecast"
            f"?latitude={lat}&longitude={lon}"
            f"&current=temperature_2m,precipitation,rain,snowfall,weather_code"
        )
        req = urllib.request.Request(url, headers={"User-Agent": "SafeHomeApp/1.0"})
        with urllib.request.urlopen(req, timeout=3) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        cur = data.get("current", {})
        temp = float(cur.get("temperature_2m", 10.0))
        precip = float(cur.get("precipitation", 0.0))
        rain = float(cur.get("rain", 0.0))
        snow = float(cur.get("snowfall", 0.0))
        wmo = int(cur.get("weather_code", 0))

        ice_codes = {56, 57, 66, 67, 71, 73, 75, 77, 85, 86}
        wet_codes = {51, 53, 55, 61, 63, 65, 80, 81, 82, 95, 96, 99}

        if snow > 0 or wmo in ice_codes or (temp <= 0.5 and (precip > 0 or rain > 0)):
            return ("ice", f"{temp:.1f}°C · Опасно: хлъзгаво / заледено")
        if temp <= 1.5:
            return ("ice", f"{temp:.1f}°C · Студено, възможна поледица (хлъзгаво)")
        if rain > 0 or precip > 0 or wmo in wet_codes:
            return ("wet", f"{temp:.1f}°C · Мокро и хлъзгаво (проходимо с внимание)")
        return ("normal", f"{temp:.1f}°C · Сухо и проходимо")
    except Exception:
        return ("normal", "Няма данни за времето")


def fetch_nearest_hospital(lat: float, lon: float) -> tuple[Optional[str], Optional[float], Optional[float]]:
    try:
        query = (
            f'[out:json][timeout:4];'
            f'(node["amenity"="hospital"](around:10000,{lat},{lon});'
            f'way["amenity"="hospital"](around:10000,{lat},{lon}););'
            f'out center 15;'
        )
        body = urllib.parse.urlencode({"data": query}).encode("utf-8")
        req = urllib.request.Request(
            "https://overpass-api.de/api/interpreter",
            data=body,
            headers={"User-Agent": "SafeHomeApp/1.0"},
        )
        with urllib.request.urlopen(req, timeout=4) as resp:
            data = json.loads(resp.read().decode("utf-8"))

        best = None
        for el in data.get("elements", []):
            tags = el.get("tags", {})
            name = tags.get("name:bg") or tags.get("name")
            if not name:
                continue
            h_lat = el.get("lat") or el.get("center", {}).get("lat")
            h_lon = el.get("lon") or el.get("center", {}).get("lon")
            if h_lat is None or h_lon is None:
                continue
            dist = haversine_km(lat, lon, float(h_lat), float(h_lon))
            if best is None or dist < best[0]:
                best = (dist, name, float(h_lat), float(h_lon))

        if best is not None:
            dist, name, h_lat, h_lon = best
            return (f"{name} ({format_distance(dist)})", h_lat, h_lon)
    except Exception:
        pass

    try:
        d = 0.09
        url = (
            f"https://nominatim.openstreetmap.org/search?q=hospital&format=json&limit=5"
            f"&viewbox={lon - d},{lat + d},{lon + d},{lat - d}&bounded=1"
        )
        req = urllib.request.Request(url, headers={"User-Agent": "SafeHomeApp/1.0"})
        with urllib.request.urlopen(req, timeout=3) as resp:
            items = json.loads(resp.read().decode("utf-8"))
        best = None
        for it in items:
            h_lat = float(it["lat"])
            h_lon = float(it["lon"])
            name = (it.get("display_name") or "Болница").split(",")[0].strip()
            dist = haversine_km(lat, lon, h_lat, h_lon)
            if best is None or dist < best[0]:
                best = (dist, name, h_lat, h_lon)
        if best is not None:
            dist, name, h_lat, h_lon = best
            return (f"{name} ({format_distance(dist)})", h_lat, h_lon)
    except Exception:
        pass

    return (None, None, None)


def refresh_meta_environment(meta: FamilyHubMeta, lat: float, lon: float):
    meta.last_lat = lat
    meta.last_lon = lon
    cond, w_text = fetch_weather_summary(lat, lon)
    if w_text != "Няма данни за времето" or not meta.weather_text:
        meta.weather_condition = cond
        meta.weather_text = w_text
    h_name, h_lat, h_lon = fetch_nearest_hospital(lat, lon)
    if h_name:
        meta.nearest_hospital = h_name
        meta.hospital_lat = h_lat
        meta.hospital_lon = h_lon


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
        meta = FamilyHubMeta(
            family_id=family_id,
            weather_alert=None,
            weather_condition="normal",
            weather_text=None,
            current_location=None,
            last_lat=DEFAULT_LAT,
            last_lon=DEFAULT_LON,
            nearest_hospital=None,
            hospital_lat=None,
            hospital_lon=None,
            emergency_active=False,
        )
        db.add(meta)

    existing_rooms = {
        r.room_code: r for r in db.query(RoomState).filter(RoomState.family_id == family_id).all()
    }
    defaults = {"HALL": True, "BEDROOM": False, "BATHROOM": False}
    for code, occ in defaults.items():
        if code not in existing_rooms:
            db.add(RoomState(family_id=family_id, room_code=code, occupied=occ))
    db.commit()


def link_pending_friends_for_user(db: Session, user: User):
    pending = (
        db.query(FriendLink)
        .filter(FriendLink.friend_email == user.email.lower())
        .all()
    )
    for link in pending:
        link.friend_user_id = user.id
        link.friend_name = user.name


def add_friend_link(db: Session, owner_user: User, raw_email: str) -> FriendLink:
    clean_email = raw_email.strip().lower()
    if not clean_email or "@" not in clean_email:
        raise HTTPException(status_code=400, detail="Моля, въведете валиден имейл адрес")
    if clean_email == owner_user.email.lower():
        raise HTTPException(status_code=400, detail="Не можете да добавите собствения си имейл")

    existing = (
        db.query(FriendLink)
        .filter(
            FriendLink.owner_user_id == owner_user.id,
            FriendLink.friend_email == clean_email,
        )
        .first()
    )
    if existing:
        raise HTTPException(status_code=400, detail="Този човек вече е в списъка")

    target = db.query(User).filter(User.email == clean_email).first()
    link = FriendLink(
        owner_user_id=owner_user.id,
        friend_email=clean_email,
        friend_user_id=target.id if target else None,
        friend_name=target.name if target else clean_email,
        created_at=int(time.time() * 1000),
    )
    db.add(link)
    db.commit()
    db.refresh(link)
    return link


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


class AddFriendRequest(BaseModel):
    email: str


class MemberLocationRequest(BaseModel):
    member_id: str
    member_name: str
    at_home: bool
    lat: Optional[float] = None
    lon: Optional[float] = None


class EnvironmentUpdateRequest(BaseModel):
    current_location: str
    weather_condition: Optional[str] = None
    weather_text: Optional[str] = None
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

    user.family_id = DEFAULT_FAMILY_ID if user.id == 1 else f"fam_{user.id:02d}"
    link_pending_friends_for_user(db, user)
    db.commit()

    for candidate in re.split(r"[,;\s]+", req.family_members.strip()):
        if "@" in candidate and candidate.lower() != clean_email:
            try:
                add_friend_link(db, user, candidate)
            except HTTPException:
                pass

    ensure_family_initialized(db, user.family_id)

    lat = req.lat if req.lat and req.lat != 0.0 else DEFAULT_LAT
    lon = req.lon if req.lon and req.lon != 0.0 else DEFAULT_LON
    meta = db.query(FamilyHubMeta).filter(FamilyHubMeta.family_id == user.family_id).first()
    if meta:
        meta.last_lat = lat
        meta.last_lon = lon

    member_state = FamilyMemberState(
        family_id=user.family_id,
        member_id=str(user.id),
        name=user.name,
        at_home=True,
        status="OK",
        lat=lat,
        lon=lon,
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

    link_pending_friends_for_user(db, user)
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


@app.get("/friends")
def get_friends(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    my_links = (
        db.query(FriendLink)
        .filter(FriendLink.owner_user_id == current_user.id)
        .order_by(FriendLink.created_at.desc())
        .all()
    )
    friends_out = []
    for link in my_links:
        target = None
        if link.friend_user_id:
            target = db.query(User).filter(User.id == link.friend_user_id).first()
        elif link.friend_email:
            target = db.query(User).filter(User.email == link.friend_email).first()
        friends_out.append(
            {
                "id": str(link.id),
                "email": link.friend_email,
                "name": target.name if target else (link.friend_name or link.friend_email),
                "registered": target is not None,
            }
        )

    incoming_links = (
        db.query(FriendLink)
        .filter(
            (FriendLink.friend_user_id == current_user.id)
            | (FriendLink.friend_email == current_user.email.lower())
        )
        .all()
    )
    watching_out = []
    seen_owners = set()
    for link in incoming_links:
        if link.owner_user_id in seen_owners:
            continue
        seen_owners.add(link.owner_user_id)
        owner = db.query(User).filter(User.id == link.owner_user_id).first()
        if not owner:
            continue
        owner_meta = db.query(FamilyHubMeta).filter(FamilyHubMeta.family_id == owner.family_id).first()
        watching_out.append(
            {
                "user_id": str(owner.id),
                "name": owner.name,
                "email": owner.email,
                "emergency_active": bool(owner_meta and owner_meta.emergency_active),
            }
        )

    return {"friends": friends_out, "watching": watching_out}


@app.post("/friends")
def add_friend(
    req: AddFriendRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    link = add_friend_link(db, current_user, req.email)
    return {
        "status": "ok",
        "friend": {
            "id": str(link.id),
            "email": link.friend_email,
            "name": link.friend_name,
            "registered": link.friend_user_id is not None,
        },
    }


@app.delete("/friends/{link_id}")
def delete_friend(
    link_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    deleted = (
        db.query(FriendLink)
        .filter(FriendLink.id == link_id, FriendLink.owner_user_id == current_user.id)
        .delete()
    )
    db.commit()
    if not deleted:
        raise HTTPException(status_code=404, detail="Контактът не е намерен")
    return {"status": "ok"}


@app.get("/families/{family_id}/state")
def get_family_state(
    family_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ensure_family_initialized(db, family_id)
    meta = db.query(FamilyHubMeta).filter(FamilyHubMeta.family_id == family_id).first()

    if meta and (not meta.weather_text or not meta.nearest_hospital):
        lat = meta.last_lat or DEFAULT_LAT
        lon = meta.last_lon or DEFAULT_LON
        refresh_meta_environment(meta, lat, lon)
        db.commit()

    rooms = {
        r.room_code: r.occupied
        for r in db.query(RoomState).filter(RoomState.family_id == family_id).all()
    }

    incoming_links = (
        db.query(FriendLink)
        .filter(
            (FriendLink.friend_user_id == current_user.id)
            | (FriendLink.friend_email == current_user.email.lower())
        )
        .all()
    )
    watched_owner_ids = {l.owner_user_id for l in incoming_links}
    watched_family_ids = set()
    for oid in watched_owner_ids:
        owner = db.query(User).filter(User.id == oid).first()
        if owner:
            watched_family_ids.add(owner.family_id)

    relevant_families = list({family_id} | watched_family_ids)

    events = (
        db.query(FallEventModel)
        .filter(FallEventModel.family_id.in_(relevant_families))
        .order_by(FallEventModel.created_at.desc())
        .limit(50)
        .all()
    )

    active_friend_event = next(
        (e for e in events if e.active and e.family_id in watched_family_ids),
        None,
    )
    own_emergency = bool(meta and meta.emergency_active)
    emergency_active = own_emergency or (active_friend_event is not None)

    return {
        "hall_occupied": rooms.get("HALL", False),
        "bedroom_occupied": rooms.get("BEDROOM", False),
        "bathroom_occupied": rooms.get("BATHROOM", False),
        "weather_alert": meta.weather_alert if meta else None,
        "weather_condition": meta.weather_condition if meta else None,
        "weather_text": meta.weather_text if meta else None,
        "current_location": meta.current_location if meta else None,
        "nearest_hospital": meta.nearest_hospital if meta else None,
        "hospital_lat": meta.hospital_lat if meta else None,
        "hospital_lon": meta.hospital_lon if meta else None,
        "emergency_active": emergency_active,
        "events": [
            {
                "id": str(e.id),
                "date_time": e.created_at,
                "place": e.place,
                "member_name": e.member_name,
                "contact_phone": e.contact_phone or "",
                "watch_source": e.watch_source,
                "lat": e.lat,
                "lon": e.lon,
                "weather_summary": e.weather_summary,
                "nearest_hospital": e.nearest_hospital,
                "hospital_lat": e.hospital_lat,
                "hospital_lon": e.hospital_lon,
                "active": e.active,
            }
            for e in events
        ],
    }


@app.post("/families/{family_id}/environment")
def update_environment(
    family_id: str,
    req: EnvironmentUpdateRequest,
    db: Session = Depends(get_db),
):
    ensure_family_initialized(db, family_id)
    meta = db.query(FamilyHubMeta).filter(FamilyHubMeta.family_id == family_id).first()
    if meta:
        if req.current_location and req.current_location not in ("Определяне на локация...", "Неуспешна локация"):
            meta.current_location = req.current_location
        lat = req.lat if req.lat and req.lat != 0.0 else (meta.last_lat or DEFAULT_LAT)
        lon = req.lon if req.lon and req.lon != 0.0 else (meta.last_lon or DEFAULT_LON)
        refresh_meta_environment(meta, lat, lon)
        if not meta.weather_text and req.weather_text:
            meta.weather_condition = req.weather_condition or "normal"
            meta.weather_text = req.weather_text
        db.commit()
    return {
        "status": "ok",
        "weather_condition": meta.weather_condition if meta else "normal",
        "weather_text": meta.weather_text if meta else None,
        "nearest_hospital": meta.nearest_hospital if meta else None,
        "hospital_lat": meta.hospital_lat if meta else None,
        "hospital_lon": meta.hospital_lon if meta else None,
    }


@app.post("/families/{family_id}/member-location")
def update_member_location(
    family_id: str,
    req: MemberLocationRequest,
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

    meta = db.query(FamilyHubMeta).filter(FamilyHubMeta.family_id == family_id).first()
    if meta and req.lat and req.lon and req.lat != 0.0 and req.lon != 0.0:
        meta.last_lat = req.lat
        meta.last_lon = req.lon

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
    meta = db.query(FamilyHubMeta).filter(FamilyHubMeta.family_id == family_id).first()
    owner = db.query(User).filter(User.family_id == family_id).first()

    lat = req.lat if req.lat and req.lat != 0.0 else (meta.last_lat if meta and meta.last_lat else DEFAULT_LAT)
    lon = req.lon if req.lon and req.lon != 0.0 else (meta.last_lon if meta and meta.last_lon else DEFAULT_LON)

    cond, w_text = fetch_weather_summary(lat, lon)
    if w_text == "Няма данни за времето" and meta and meta.weather_text:
        w_text = meta.weather_text
        cond = meta.weather_condition or "normal"

    h_name, h_lat, h_lon = fetch_nearest_hospital(lat, lon)
    if not h_name and meta and meta.nearest_hospital:
        h_name = meta.nearest_hospital
        h_lat = meta.hospital_lat
        h_lon = meta.hospital_lon

    place = req.place
    if req.watch_source and (not place or place in ("Определяне на локация...", "Неуспешна локация")):
        place = (meta.current_location if meta and meta.current_location else None) or f"Навън ({lat:.4f}, {lon:.4f})"

    member_name = req.member_name
    if owner and (not member_name or member_name == "Домашни сензори"):
        member_name = owner.name

    now_ms = int(time.time() * 1000)
    event = FallEventModel(
        family_id=family_id,
        owner_user_id=owner.id if owner else None,
        room_code=req.room_code,
        place=place,
        member_name=member_name,
        contact_phone=owner.emergency_phone if owner else "",
        reason=req.reason,
        watch_source=req.watch_source,
        lat=lat,
        lon=lon,
        weather_summary=w_text,
        nearest_hospital=h_name or "Няма данни (отвори карта)",
        hospital_lat=h_lat,
        hospital_lon=h_lon,
        active=True,
        created_at=now_ms,
    )
    db.add(event)

    if meta:
        meta.emergency_active = True
        meta.last_lat = lat
        meta.last_lon = lon
        meta.weather_condition = cond
        meta.weather_text = w_text
        if h_name:
            meta.nearest_hospital = h_name
            meta.hospital_lat = h_lat
            meta.hospital_lon = h_lon

    db.commit()
    db.refresh(event)
    return {
        "status": "ok",
        "event_id": str(event.id),
        "weather_summary": event.weather_summary,
        "nearest_hospital": event.nearest_hospital,
    }


@app.post("/families/{family_id}/acknowledge")
def acknowledge_emergency(
    family_id: str,
    req: AcknowledgeRequest,
    authorization: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    ensure_family_initialized(db, family_id)
    target_families = {family_id}

    if authorization and authorization.startswith("Bearer "):
        token = authorization.removeprefix("Bearer ").strip()
        session = db.query(SessionToken).filter(SessionToken.token == token).first()
        if session:
            user = db.query(User).filter(User.id == session.user_id).first()
            if user:
                incoming = (
                    db.query(FriendLink)
                    .filter(
                        (FriendLink.friend_user_id == user.id)
                        | (FriendLink.friend_email == user.email.lower())
                    )
                    .all()
                )
                for link in incoming:
                    owner = db.query(User).filter(User.id == link.owner_user_id).first()
                    if owner:
                        target_families.add(owner.family_id)

    for fid in target_families:
        meta = db.query(FamilyHubMeta).filter(FamilyHubMeta.family_id == fid).first()
        if meta:
            meta.emergency_active = False

    active_events = (
        db.query(FallEventModel)
        .filter(FallEventModel.family_id.in_(list(target_families)), FallEventModel.active == True)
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