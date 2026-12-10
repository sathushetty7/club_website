"""
ANALYTIX CLUB - FASTAPI BACKEND SERVER
Complete production backend implementation with role-based access control (RBAC),
Kinobi-style Club Admin Portal endpoints, Member Dashboard endpoints,
CRUD operations, activity feeds, and file uploads.
"""

import os
import re
import uuid
import sqlite3
import hashlib
import shutil
import tempfile
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Optional, List, Dict, Any

from fastapi import FastAPI, HTTPException, Depends, Header, UploadFile, File, Form, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, EmailStr, Field
import jwt
from dotenv import load_dotenv

# Load environment configuration (.env)
load_dotenv()

# ==============================================================================
# CONFIGURATION & SECURITY
# ==============================================================================

SECRET_KEY = os.environ.get("SECRET_KEY", os.environ.get("JWT_SECRET", "analytix-secret-key-2026-2027-super-secure"))
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24 * 7  # 7 days

IS_VERCEL = bool(os.environ.get("VERCEL"))
if IS_VERCEL:
    # Vercel Serverless environment: filesystem is read-only except /tmp
    TMP_DIR = tempfile.gettempdir() or "/tmp"
    UPLOAD_DIR = os.path.join(TMP_DIR, "uploads")
    DB_FILE = os.path.join(TMP_DIR, "analytix.db")
    
    # Copy seed database from deployment package to writable /tmp
    SRC_DB = os.path.join(os.path.dirname(__file__), "analytix.db")
    if os.path.exists(SRC_DB) and not os.path.exists(DB_FILE):
        try:
            shutil.copy2(SRC_DB, DB_FILE)
            print("[Vercel] Successfully copied analytix.db to /tmp")
        except Exception as e:
            print(f"[Vercel] Warning copying DB to /tmp: {e}")
else:
    DB_FILE = os.path.join(os.path.dirname(__file__), "analytix.db")
    UPLOAD_DIR = os.path.join(os.path.dirname(__file__), "assets", "uploads")

try:
    os.makedirs(UPLOAD_DIR, exist_ok=True)
except Exception:
    pass

from supabase_db import SupabaseRestDB

# Supabase Production Cloud Database Configuration
SUPABASE_URL = os.environ.get("SUPABASE_URL", "")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "")
SUPABASE_ANON_KEY = os.environ.get("SUPABASE_ANON_KEY", "")

supadb = SupabaseRestDB(SUPABASE_URL, SUPABASE_KEY)
if supadb.configured:
    print(f"[Supabase] Initialized PostgREST adapter for project: {SUPABASE_URL}")


app = FastAPI(
    title="Analytix Club API",
    description="Backend API for Analytix Club - Where Data Turns Into Impact & Innovation.",
    version="2.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.middleware("http")
async def vercel_route_rewrite_middleware(request: Request, call_next):
    if request.url.path == "/api/index.py":
        route = request.query_params.get("_route")
        if not route and "path" in request.query_params:
            route = f"/api/{request.query_params['path']}"
        if route:
            request.scope["path"] = route
            request.scope["raw_path"] = route.encode("utf-8")
            params = [(k, v) for k, v in request.query_params.multi_items() if k not in ("_route", "path")]
            clean_qs = urllib.parse.urlencode(params)
            request.scope["query_string"] = clean_qs.encode("utf-8")
    return await call_next(request)

@app.middleware("http")
async def add_no_cache_headers(request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    if any(request.url.path.endswith(ext) for ext in [".js", ".css", ".html"]):
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response

# ==============================================================================
# DATABASE SETUP & SEEDING
# ==============================================================================

def get_db():
    conn = sqlite3.connect(DB_FILE, timeout=15.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA foreign_keys = ON")
    except Exception:
        pass
    return conn

def hash_password(password: str) -> str:
    return hashlib.sha256(password.encode("utf-8")).hexdigest()

def verify_password(plain: str, hashed: str) -> bool:
    return hash_password(plain) == hashed

def create_access_token(data: dict, expires_delta: Optional[timedelta] = None):
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + (expires_delta or timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES))
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

def log_activity(conn, act_type: str, message: str, user_id: Optional[str] = None):
    now = datetime.now(timezone.utc).isoformat()
    act_id = str(uuid.uuid4())
    try:
        conn.cursor().execute(
            "INSERT INTO activities (id, type, message, user_id, created_at) VALUES (?, ?, ?, ?, ?)",
            (act_id, act_type, message, user_id, now)
        )
    except Exception:
        pass
    if supadb.is_ready():
        supadb.insert("activities", {
            "id": act_id,
            "type": act_type,
            "message": message,
            "user_id": user_id,
            "created_at": now,
        })

def _sqlite_upsert_user(conn, u: dict):
    try:
        conn.cursor().execute("""
            INSERT OR REPLACE INTO users (id, email, password_hash, full_name, role, team, department, year, phone, skills, bio, profile_photo, points, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            u["id"],
            (u.get("email") or "").lower(),
            u.get("password_hash", ""),
            u.get("full_name", "Member"),
            u.get("role", "member"),
            u.get("team", "Tech") or "Tech",
            u.get("department", "") or "",
            u.get("year", "2nd Year") or "2nd Year",
            u.get("phone", "") or "",
            u.get("skills", "") or "",
            u.get("bio", "") or "",
            u.get("profile_photo", "") or "",
            int(u.get("points") or 0),
            u.get("created_at") or datetime.now(timezone.utc).isoformat(),
        ))
        conn.commit()
    except Exception:
        pass

def init_db():
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                email TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                full_name TEXT NOT NULL,
                role TEXT DEFAULT 'member',
                team TEXT DEFAULT 'Tech',
                department TEXT DEFAULT '',
                year TEXT DEFAULT '2nd Year',
                phone TEXT DEFAULT '',
                skills TEXT DEFAULT '',
                bio TEXT DEFAULT '',
                profile_photo TEXT DEFAULT '',
                points INTEGER DEFAULT 0,
                created_at TEXT NOT NULL
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS events (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                venue TEXT NOT NULL,
                event_date TEXT NOT NULL,
                registration_deadline TEXT NOT NULL,
                instructions TEXT DEFAULT '',
                status TEXT DEFAULT 'published',
                poster_url TEXT DEFAULT '',
                category TEXT DEFAULT 'Analytix Core',
                capacity INTEGER DEFAULT 0,
                created_by TEXT,
                created_at TEXT NOT NULL
            )
        """)

        # Migration: ensure category & capacity exist if table was created previously
        try:
            cursor.execute("ALTER TABLE events ADD COLUMN category TEXT DEFAULT 'Analytix Core'")
        except Exception:
            pass
        try:
            cursor.execute("ALTER TABLE events ADD COLUMN capacity INTEGER DEFAULT 0")
        except Exception:
            pass

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS hackathons (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                organizer TEXT NOT NULL,
                description TEXT NOT NULL,
                start_date TEXT NOT NULL,
                deadline TEXT NOT NULL,
                location TEXT NOT NULL,
                mode TEXT DEFAULT 'hybrid',
                registration_link TEXT DEFAULT '',
                eligibility TEXT DEFAULT '',
                required_skills TEXT DEFAULT '',
                status TEXT DEFAULT 'published',
                poster_url TEXT DEFAULT '',
                prize_pool TEXT DEFAULT '₹1,50,000',
                created_by TEXT,
                created_at TEXT NOT NULL
            )
        """)

        try:
            cursor.execute("ALTER TABLE hackathons ADD COLUMN prize_pool TEXT DEFAULT '₹1,50,000'")
        except Exception:
            pass

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS announcements (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                category TEXT DEFAULT 'Notice',
                image_url TEXT DEFAULT '',
                status TEXT DEFAULT 'published',
                created_by TEXT,
                created_at TEXT NOT NULL
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS event_registrations (
                id TEXT PRIMARY KEY,
                event_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                status TEXT DEFAULT 'approved',
                created_at TEXT NOT NULL,
                UNIQUE(event_id, user_id)
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS hackathon_registrations (
                id TEXT PRIMARY KEY,
                hackathon_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                team_name TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS activities (
                id TEXT PRIMARY KEY,
                type TEXT NOT NULL,
                message TEXT NOT NULL,
                user_id TEXT,
                created_at TEXT NOT NULL
            )
        """)

        conn.commit()

        # Seed only primary Admin account if database is empty (no sample members/events/hackathons)
        cursor.execute("SELECT COUNT(*) FROM users")
        if cursor.fetchone()[0] == 0:
            now = datetime.now(timezone.utc).isoformat()
            admin_pwd = hash_password("Analytix@2026")

            cursor.execute(
                "INSERT INTO users VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("00000000-0000-0000-0000-000000000001", "analytix63@gmail.com", admin_pwd, "admin", "admin", "Tech", "Computer Science & Engineering", "4th Year", "+91 98765 43210", "Python, FastAPI, Machine Learning, Leadership", "Lead coordinator of Analytix Club. Passionate about AI & Big Data.", "assets/uploads/sathwik_avatar.jpg", 0, now)
            )
            conn.commit()

        # Always verify admin email, role, password and profile photo match user requirement
        admin_pwd = hash_password("Analytix@2026")
        cursor.execute("""
            UPDATE users 
            SET role = 'admin',
                password_hash = ?, 
                full_name = 'admin', 
                profile_photo = 'assets/uploads/sathwik_avatar.jpg' 
            WHERE email = 'analytix63@gmail.com'
        """, (admin_pwd,))
        conn.commit()

init_db()

# ==============================================================================
# AUTH DEPENDENCY & MODELS
# ==============================================================================

class UserLogin(BaseModel):
    email: EmailStr
    password: str

class UserRegister(BaseModel):
    email: EmailStr
    password: str
    full_name: str
    department: Optional[str] = ""
    year: Optional[str] = "2nd Year"
    phone: Optional[str] = ""
    skills: Optional[str] = ""
    bio: Optional[str] = ""

class UserRoleUpdate(BaseModel):
    role: str

class UserTeamUpdate(BaseModel):
    team: str

class LeaderboardAward(BaseModel):
    member_id: str
    points: int
    reason: Optional[str] = "Activity points"

class EventCreate(BaseModel):
    title: str
    description: str
    venue: str
    event_date: str
    registration_deadline: str
    instructions: Optional[str] = ""
    status: Optional[str] = "published"
    poster_url: Optional[str] = ""
    category: Optional[str] = "Analytix Core"
    capacity: Optional[int] = 0
    registration_link: Optional[str] = ""

class EventUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    venue: Optional[str] = None
    event_date: Optional[str] = None
    registration_deadline: Optional[str] = None
    instructions: Optional[str] = None
    status: Optional[str] = None
    poster_url: Optional[str] = None
    category: Optional[str] = None
    capacity: Optional[int] = None
    registration_link: Optional[str] = None

_REG_URL_RE = re.compile(r"(?:\|\s*)?Registration Link:\s*(https?://[^\s|]+)", re.IGNORECASE)
_TEAM_MARKER_RE = re.compile(r"(?:\s*\|\s*)?\[TEAM:(POC)\]", re.IGNORECASE)

def _resolve_user_team(u: dict) -> dict:
    if not isinstance(u, dict):
        return u
    bio = u.get("bio") or ""
    m = _TEAM_MARKER_RE.search(bio)
    if m:
        u["team"] = m.group(1).upper()
        u["bio"] = _TEAM_MARKER_RE.sub("", bio).strip(" |").strip()
    return u

def _merge_user_bio_team(bio: Optional[str], team: Optional[str]) -> str:
    clean_bio = _TEAM_MARKER_RE.sub("", bio or "").strip(" |").strip()
    if (team or "").upper() == "POC":
        return f"{clean_bio} | [TEAM:POC]".lstrip(" |")
    return clean_bio

def _supa_update_user_safe(user_id: str, patch_data: Dict[str, Any], existing_bio: str = "", preserve_poc: bool = False):
    payload = dict(patch_data)
    target_team = payload.get("team")
    if "bio" in payload:
        base_bio = payload["bio"]
    else:
        base_bio = existing_bio

    if target_team is not None:
        if target_team.upper() == "POC":
            payload["team"] = "POC"
            payload["bio"] = _TEAM_MARKER_RE.sub("", base_bio or "").strip(" |").strip()
            res = supadb.update("users", {"id": f"eq.{user_id}"}, payload)
            if res is None:
                fallback_payload = dict(payload)
                fallback_payload["team"] = "MOC"
                fallback_payload["bio"] = _merge_user_bio_team(base_bio, "POC")
                return supadb.update("users", {"id": f"eq.{user_id}"}, fallback_payload)
            return res
        else:
            payload["bio"] = _merge_user_bio_team(base_bio, target_team)
    elif preserve_poc and "bio" in payload:
        payload["bio"] = _merge_user_bio_team(base_bio, "POC")

    return supadb.update("users", {"id": f"eq.{user_id}"}, payload)

def _merge_event_instructions(instructions: Optional[str], registration_link: Optional[str]) -> str:
    clean_instr = _REG_URL_RE.sub("", instructions or "").strip(" |").strip()
    reg_url = (registration_link or "").strip()
    if reg_url:
        return f"{clean_instr} | Registration Link: {reg_url}".lstrip(" |")
    return clean_instr

def _enrich_event_record(ev: dict) -> dict:
    if not isinstance(ev, dict):
        return ev
    instr = ev.get("instructions") or ""
    m = _REG_URL_RE.search(instr)
    ev["registration_link"] = ev.get("registration_link") or (m.group(1).strip() if m else "")
    ev["instructions"] = _REG_URL_RE.sub("", instr).strip(" |").strip()
    return ev

class HackathonCreate(BaseModel):
    title: str
    organizer: str
    description: str
    start_date: str
    deadline: str
    location: str
    mode: Optional[str] = "hybrid"
    registration_link: Optional[str] = ""
    eligibility: Optional[str] = ""
    required_skills: Optional[str] = ""
    status: Optional[str] = "published"
    poster_url: Optional[str] = ""
    prize_pool: Optional[str] = "₹1,50,000"

class HackathonUpdate(BaseModel):
    title: Optional[str] = None
    organizer: Optional[str] = None
    description: Optional[str] = None
    start_date: Optional[str] = None
    deadline: Optional[str] = None
    location: Optional[str] = None
    mode: Optional[str] = None
    registration_link: Optional[str] = None
    eligibility: Optional[str] = None
    required_skills: Optional[str] = None
    status: Optional[str] = None
    poster_url: Optional[str] = None
    prize_pool: Optional[str] = None

class AnnouncementCreate(BaseModel):
    title: str
    description: str
    category: Optional[str] = "Notice"
    image_url: Optional[str] = ""
    status: Optional[str] = "published"

class AnnouncementUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    category: Optional[str] = None
    image_url: Optional[str] = None
    status: Optional[str] = None

class MemberCreate(BaseModel):
    full_name: str
    email: EmailStr
    password: Optional[str] = "analytix2026"
    role: Optional[str] = "member"
    team: Optional[str] = "Tech"
    department: Optional[str] = ""
    year: Optional[str] = "2nd Year"
    phone: Optional[str] = ""
    skills: Optional[str] = ""
    bio: Optional[str] = ""
    points: Optional[int] = 10

class MemberUpdate(BaseModel):
    full_name: Optional[str] = None
    password: Optional[str] = None
    role: Optional[str] = None
    team: Optional[str] = None
    department: Optional[str] = None
    year: Optional[str] = None
    phone: Optional[str] = None
    skills: Optional[str] = None
    bio: Optional[str] = None
    points: Optional[int] = None
    profile_photo: Optional[str] = None

class MemberSelfUpdate(BaseModel):
    full_name: Optional[str] = None
    phone: Optional[str] = None
    department: Optional[str] = None
    year: Optional[str] = None
    team: Optional[str] = None
    skills: Optional[str] = None
    bio: Optional[str] = None
    profile_photo: Optional[str] = None

class RegistrationStatusUpdate(BaseModel):
    status: str

def get_current_user(authorization: Optional[str] = Header(None)) -> dict:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing or invalid authentication token")
    
    token = authorization.split(" ")[1]
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id = payload.get("sub")
        if not user_id:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token payload")
    except jwt.PyJWTError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token expired or invalid")

    # 1. Try Supabase Cloud DB first when active
    if supadb.is_ready():
        cloud_user = supadb.select_one("users", {"id": f"eq.{user_id}"})
        if cloud_user:
            _resolve_user_team(cloud_user)
            if (cloud_user.get("email") or "").lower() == "analytix63@gmail.com":
                cloud_user["role"] = "admin"
            return cloud_user

    # 2. Check local SQLite (and rehydrate from signed JWT profile if serverless instance rotated)
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM users WHERE id = ?", (user_id,))
        row = cursor.fetchone()
        if row:
            user = _resolve_user_team(dict(row))
            if (user.get("email") or "").lower() == "analytix63@gmail.com":
                user["role"] = "admin"
            return user

        jwt_profile = payload.get("profile")
        if isinstance(jwt_profile, dict) and jwt_profile.get("id") == user_id:
            safe_user = {
                "id": user_id,
                "email": (jwt_profile.get("email") or "").lower(),
                "password_hash": "",
                "full_name": jwt_profile.get("full_name", "Member"),
                "role": "admin" if ((jwt_profile.get("email") or "").lower() == "analytix63@gmail.com" or jwt_profile.get("role") == "admin") else "member",
                "team": jwt_profile.get("team", "Tech") or "Tech",
                "department": jwt_profile.get("department", "") or "",
                "year": jwt_profile.get("year", "2nd Year") or "2nd Year",
                "phone": jwt_profile.get("phone", "") or "",
                "skills": jwt_profile.get("skills", "") or "",
                "bio": jwt_profile.get("bio", "") or "",
                "profile_photo": jwt_profile.get("profile_photo", "") or "",
                "points": int(jwt_profile.get("points") or 10),
                "created_at": jwt_profile.get("created_at") or datetime.now(timezone.utc).isoformat(),
            }
            _sqlite_upsert_user(conn, safe_user)
            return safe_user

        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")

def get_current_admin(user: dict = Depends(get_current_user)) -> dict:
    if user.get("role") != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin privileges required")
    return user

def get_optional_user_id(authorization: Optional[str] = None) -> Optional[str]:
    if not authorization or not authorization.startswith("Bearer "):
        return None
    token = authorization.split(" ", 1)[1].strip()
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        return payload.get("sub")
    except jwt.PyJWTError:
        return None

# ==============================================================================
# API ENDPOINTS
# ==============================================================================

def check_cached_supabase_status():
    status_val, _ = supadb.health_check()
    return status_val

@app.get("/api/health")
def api_health():
    supabase_status, detail = supadb.health_check()

    return {
        "status": "healthy",
        "version": "2.0.0",
        "environment": "production",
        "database_connected": True,
        "database": {
            "primary": "supabase" if supabase_status == "connected" else "sqlite_fallback",
            "supabase_status": supabase_status,
            "supabase_detail": detail,
            "supabase_project": "xqvlzdndukbibndylzfw" if SUPABASE_URL else None
        },
        "mode": "operational"
    }

@app.get("/api/supabase/status")
def api_supabase_status():
    if not supadb.configured:
        return {"configured": False, "status": "no_credentials"}
    status_val, detail = supadb.health_check(force=True)
    if status_val == "connected":
        return {"configured": True, "status": "connected", "tables_exist": True}
    if status_val == "paused":
        return {
            "configured": True,
            "status": "paused",
            "tables_exist": False,
            "action_required": "Supabase project is paused. Resume it at https://supabase.com/dashboard/project/xqvlzdndukbibndylzfw"
        }
    if status_val == "tables_pending":
        return {
            "configured": True,
            "status": "tables_pending",
            "tables_exist": False,
            "action_required": "Run supabase_schema.sql in Supabase SQL Editor: https://supabase.com/dashboard/project/xqvlzdndukbibndylzfw/sql/new"
        }
    return {"configured": True, "status": "error", "error": detail}

@app.post("/api/admin/supabase/sync")
def api_admin_supabase_sync(admin_user: dict = Depends(get_current_admin)):
    try:
        from sync_to_supabase import sync_data
        success = sync_data()
        if success:
            return {"status": "success", "message": "All data synchronized with Supabase cloud database!"}
        else:
            return {"status": "pending", "message": "Supabase tables not detected or project is paused. Check Supabase Dashboard."}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Sync error: {str(e)}")


@app.get("/api/stats")
def api_stats():
    if supadb.is_ready():
        m_cnt = supadb.count("users", {"role": "neq.admin"})
        e_cnt = supadb.count("events")
        h_cnt = supadb.count("hackathons")
        if m_cnt is not None and e_cnt is not None and h_cnt is not None:
            return {
                "members_count": m_cnt,
                "events_count": e_cnt,
                "hackathons_count": h_cnt,
                "teams_count": 3
            }

    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT COUNT(*) FROM users WHERE role != 'admin'")
        members = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM events")
        events = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM hackathons")
        hackathons = c.fetchone()[0]
        return {
            "members_count": members,
            "events_count": events,
            "hackathons_count": hackathons,
            "teams_count": 3
        }

# --- Authentication ---

@app.post("/api/auth/register")
def api_register(req: UserRegister):
    clean_email = str(req.email).strip().lower()
    clean_name = req.full_name.strip()

    if supadb.is_ready():
        existing = supadb.select_one("users", {"email": f"ilike.{clean_email}"})
        if existing:
            raise HTTPException(status_code=400, detail="An account with this email already exists.")

    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT id FROM users WHERE LOWER(email) = ?", (clean_email,))
        if c.fetchone():
            raise HTTPException(status_code=400, detail="An account with this email already exists.")

        user_id = str(uuid.uuid4())
        pwd_hash = hash_password(req.password)
        now = datetime.now(timezone.utc).isoformat()

        new_user_row = {
            "id": user_id,
            "email": clean_email,
            "password_hash": pwd_hash,
            "full_name": clean_name,
            "role": "member",
            "team": "Tech",
            "department": req.department or "",
            "year": req.year or "2nd Year",
            "phone": req.phone or "",
            "skills": req.skills or "",
            "bio": req.bio or "",
            "profile_photo": "",
            "points": 10,
            "created_at": now,
        }

        if supadb.is_ready():
            supadb.insert("users", new_user_row)

        c.execute("""
            INSERT INTO users (id, email, password_hash, full_name, role, team, department, year, phone, skills, bio, profile_photo, points, created_at)
            VALUES (?, ?, ?, ?, 'member', 'Tech', ?, ?, ?, ?, ?, '', 10, ?)
        """, (user_id, clean_email, pwd_hash, clean_name, req.department or "", req.year or "2nd Year", req.phone or "", req.skills or "", req.bio or "", now))
        log_activity(conn, "member", f"New club member joined: {clean_name} ({clean_email})", user_id)
        conn.commit()

        user_data = {
            "id": user_id,
            "email": clean_email,
            "full_name": clean_name,
            "role": "member",
            "team": "Tech",
            "department": req.department or "",
            "year": req.year or "2nd Year",
            "phone": req.phone or "",
            "skills": req.skills or "",
            "bio": req.bio or "",
            "profile_photo": "",
            "points": 10,
            "created_at": now,
        }
        token = create_access_token({"sub": user_id, "profile": user_data})
        return {
            "access_token": token,
            "token_type": "bearer",
            "user": user_data
        }

@app.post("/api/auth/login")
def api_login(req: UserLogin):
    clean_email = str(req.email).strip().lower()
    user_row = None

    if supadb.is_ready():
        user_row = supadb.select_one("users", {"email": f"ilike.{clean_email}"})

    with get_db() as conn:
        c = conn.cursor()
        if not user_row:
            c.execute("SELECT * FROM users WHERE LOWER(email) = ?", (clean_email,))
            row = c.fetchone()
            if row:
                user_row = dict(row)
        else:
            _sqlite_upsert_user(conn, user_row)

        if not user_row or not verify_password(req.password, user_row.get("password_hash", "")):
            raise HTTPException(status_code=401, detail="Invalid email or password.")

        user = _resolve_user_team(dict(user_row))
        if (user.get("email") or "").lower() == "analytix63@gmail.com":
            user["role"] = "admin"
        user.pop("password_hash", None)
        jwt_profile = dict(user)
        if str(jwt_profile.get("profile_photo") or "").startswith("data:"):
            jwt_profile["profile_photo"] = ""
        token = create_access_token({"sub": user["id"], "profile": jwt_profile})
        return {
            "access_token": token,
            "token_type": "bearer",
            "user": user
        }

@app.get("/api/auth/me")
def api_auth_me(user: dict = Depends(get_current_user)):
    user.pop("password_hash", None)
    return user

@app.post("/api/auth/logout")
def api_logout():
    return {"message": "Logged out successfully"}

def _email_delivery_configured() -> bool:
    resend_key = os.environ.get("RESEND_API_KEY", "").strip()
    smtp_user = os.environ.get("SMTP_USER", "").strip()
    smtp_pass = os.environ.get("SMTP_PASS", "").strip()
    return bool(resend_key or (smtp_user and smtp_pass))

def _send_password_reset_email(to_email: str, full_name: str, reset_link: str) -> bool:
    import smtplib
    from email.mime.text import MIMEText
    from email.mime.multipart import MIMEMultipart

    subject = "Reset Your Analytix Club Password"
    html_body = f"""
    <div style="font-family: Inter, Arial, sans-serif; max-width: 520px; margin: 0 auto; padding: 24px; background: #0f172a; color: #f8fafc; border-radius: 12px;">
      <h2 style="margin: 0 0 12px; color: #c4b5fd;">Analytix Club Password Reset</h2>
      <p style="color: #cbd5e1; line-height: 1.5;">Hi {full_name or 'Member'},</p>
      <p style="color: #cbd5e1; line-height: 1.5;">We received a request to reset your Analytix Club account password. Click the button below to choose a new password (valid for 15 minutes):</p>
      <p style="margin: 24px 0;">
        <a href="{reset_link}" style="background: #6d28d9; color: #ffffff; text-decoration: none; padding: 12px 24px; border-radius: 8px; font-weight: 700; display: inline-block;">Reset Password</a>
      </p>
      <p style="color: #94a3b8; font-size: 12px;">Or copy this link into your browser:<br>{reset_link}</p>
      <p style="color: #64748b; font-size: 12px; margin-top: 20px;">If you did not request this, you can safely ignore this email.</p>
    </div>
    """
    text_body = f"Hi {full_name or 'Member'},\n\nReset your Analytix Club password using this link (valid for 15 minutes):\n{reset_link}\n"

    resend_key = os.environ.get("RESEND_API_KEY", "").strip()
    if resend_key:
        import requests
        from_addr = os.environ.get("EMAIL_FROM", "Analytix Club <onboarding@resend.dev>")
        resp = requests.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {resend_key}", "Content-Type": "application/json"},
            json={"from": from_addr, "to": [to_email], "subject": subject, "html": html_body, "text": text_body},
            timeout=8,
        )
        if resp.status_code not in (200, 201):
            raise RuntimeError(f"Resend error ({resp.status_code}): {resp.text[:200]}")
        return True

    smtp_user = os.environ.get("SMTP_USER", "").strip()
    smtp_pass = os.environ.get("SMTP_PASS", "").strip()
    if smtp_user and smtp_pass:
        smtp_host = os.environ.get("SMTP_HOST", "smtp.gmail.com").strip()
        smtp_port = int(os.environ.get("SMTP_PORT", "465"))
        from_addr = os.environ.get("EMAIL_FROM", smtp_user).strip()

        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = from_addr
        msg["To"] = to_email
        msg.attach(MIMEText(text_body, "plain"))
        msg.attach(MIMEText(html_body, "html"))

        if smtp_port == 465:
            with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=10) as server:
                server.login(smtp_user, smtp_pass)
                server.sendmail(from_addr, [to_email], msg.as_string())
        else:
            with smtplib.SMTP(smtp_host, smtp_port, timeout=10) as server:
                server.starttls()
                server.login(smtp_user, smtp_pass)
                server.sendmail(from_addr, [to_email], msg.as_string())
        return True

    return False

@app.post("/api/auth/forgot-password")
def api_forgot_password(body: dict, request: Request):
    clean_email = (body.get("email") or "").strip().lower()
    if not clean_email or "@" not in clean_email:
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")

    if not _email_delivery_configured():
        return {
            "email_configured": False,
            "email_sent": False,
            "message": "Email sending is not configured on this server yet. Add SMTP_USER & SMTP_PASS (Gmail App Password) or RESEND_API_KEY in Vercel Environment Variables, or ask the Club Admin to reset your password."
        }

    user_row = None
    if supadb.is_ready():
        user_row = supadb.select_one("users", {"email": f"ilike.{clean_email}"})
    if not user_row:
        with get_db() as conn:
            row = conn.cursor().execute("SELECT * FROM users WHERE LOWER(email) = ?", (clean_email,)).fetchone()
            if row:
                user_row = dict(row)

    if user_row:
        origin = (body.get("origin") or str(request.base_url)).rstrip("/")
        reset_token = create_access_token(
            {"sub": user_row["id"], "email": clean_email, "purpose": "password_reset"},
            expires_delta=timedelta(minutes=15)
        )
        reset_link = f"{origin}/reset-password.html?token={reset_token}"
        try:
            _send_password_reset_email(clean_email, user_row.get("full_name", "Member"), reset_link)
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Failed to send recovery email: {str(e)}")

    return {
        "email_configured": True,
        "email_sent": True,
        "message": "If this email is registered, a password reset link has been sent. Please check your inbox and spam folder."
    }

@app.post("/api/auth/reset-password")
def api_reset_password(body: dict, authorization: Optional[str] = Header(None)):
    token = ""
    if authorization and authorization.startswith("Bearer "):
        token = authorization.split(" ", 1)[1].strip()
    elif body.get("token"):
        token = str(body.get("token")).strip()

    if not token:
        raise HTTPException(status_code=401, detail="Missing password recovery token.")

    new_password = body.get("new_password") or ""
    if len(new_password) < 6:
        raise HTTPException(status_code=400, detail="New password must be at least 6 characters long.")

    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        if payload.get("purpose") != "password_reset":
            raise HTTPException(status_code=401, detail="Invalid recovery token type.")
        user_id = payload.get("sub")
        if not user_id:
            raise HTTPException(status_code=401, detail="Invalid recovery token.")
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Recovery link has expired. Please request a new one.")
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Invalid or tampered recovery link.")

    new_hash = hash_password(new_password)

    if supadb.is_ready():
        supadb.update("users", {"id": f"eq.{user_id}"}, {"password_hash": new_hash})

    with get_db() as conn:
        c = conn.cursor()
        c.execute("UPDATE users SET password_hash = ? WHERE id = ?", (new_hash, user_id))
        log_activity(conn, "auth", "Member completed password reset", user_id)
        conn.commit()

    return {"message": "Password updated successfully. You can now sign in with your new password."}

# --- File Uploads ---

@app.post("/api/events/upload-poster")
@app.post("/api/hackathons/upload-poster")
@app.post("/api/announcements/upload-image")
async def api_upload_media(file: UploadFile = File(...)):
    import base64
    ext = os.path.splitext(file.filename)[1].lower() or ".jpg"
    safe_name = f"{uuid.uuid4().hex}{ext}"
    content = await file.read()

    if IS_VERCEL:
        mime = "image/jpeg" if ext in [".jpg", ".jpeg"] else f"image/{ext.lstrip('.')}"
        b64 = base64.b64encode(content).decode("utf-8")
        return {"url": f"data:{mime};base64,{b64}", "filename": safe_name}

    dest_path = os.path.join(UPLOAD_DIR, safe_name)
    with open(dest_path, "wb") as buffer:
        buffer.write(content)
    url = f"assets/uploads/{safe_name}"
    return {"url": url, "filename": safe_name}

@app.post("/api/members/upload-photo")
@app.post("/api/users/upload-photo")
@app.post("/api/auth/upload-avatar")
async def api_upload_profile_photo(file: UploadFile = File(...), user: dict = Depends(get_current_user)):
    import base64
    ext = os.path.splitext(file.filename)[1].lower()
    if ext not in [".jpg", ".jpeg", ".png", ".webp", ".gif"]:
        ext = ".jpg"
    safe_name = f"avatar_{user['id'][:8]}_{uuid.uuid4().hex[:8]}{ext}"
    
    content = await file.read()
    
    if not IS_VERCEL:
        try:
            os.makedirs(UPLOAD_DIR, exist_ok=True)
            dest_path = os.path.join(UPLOAD_DIR, safe_name)
            with open(dest_path, "wb") as buffer:
                buffer.write(content)
            url = f"assets/uploads/{safe_name}"
        except Exception:
            mime = "image/jpeg" if ext in [".jpg", ".jpeg"] else f"image/{ext[1:]}"
            b64 = base64.b64encode(content).decode("utf-8")
            url = f"data:{mime};base64,{b64}"
    else:
        mime = "image/jpeg" if ext in [".jpg", ".jpeg"] else f"image/{ext[1:]}"
        b64 = base64.b64encode(content).decode("utf-8")
        url = f"data:{mime};base64,{b64}"

    supa_ready = supadb.is_ready()
    if supa_ready:
        res = supadb.update("users", {"id": f"eq.{user['id']}"}, {"profile_photo": url})
        if res is None:
            raise HTTPException(status_code=500, detail="Failed to save profile photo to cloud database.")

    updated_user = dict(user)
    updated_user["profile_photo"] = url
    updated_user.pop("password_hash", None)

    with get_db() as conn:
        if supa_ready:
            _sqlite_upsert_user(conn, {**updated_user, "password_hash": user.get("password_hash", "")})
        else:
            c = conn.cursor()
            c.execute("UPDATE users SET profile_photo = ? WHERE id = ?", (url, user["id"]))
            conn.commit()
            c.execute("SELECT * FROM users WHERE id = ?", (user["id"],))
            row = c.fetchone()
            if row:
                updated_user = dict(row)
                updated_user.pop("password_hash", None)

    return {"url": url, "user": updated_user, "message": "Profile photo updated successfully"}


# --- Events (Full CRUD) ---

@app.get("/api/events")
def api_get_events(authorization: Optional[str] = Header(None)):
    uid = get_optional_user_id(authorization)
    if supadb.is_ready():
        events = supadb.select("events", {"select": "*", "order": "event_date.asc"})
        regs = supadb.select("event_registrations", {"select": "event_id,user_id,status"})
        if events is not None:
            reg_counts = {}
            my_regs = {}
            for r in (regs or []):
                eid = r.get("event_id")
                reg_counts[eid] = reg_counts.get(eid, 0) + 1
                if uid and r.get("user_id") == uid:
                    my_regs[eid] = r.get("status", "approved")
            for ev in events:
                eid = ev.get("id")
                ev["registrations_count"] = reg_counts.get(eid, 0)
                ev["is_registered"] = eid in my_regs
                if eid in my_regs:
                    ev["my_registration_status"] = my_regs[eid]
                _enrich_event_record(ev)
            return events

    with get_db() as conn:
        c = conn.cursor()
        c.execute("""
            SELECT e.*, 
                   (SELECT COUNT(*) FROM event_registrations r WHERE r.event_id = e.id) as registrations_count
            FROM events e
            ORDER BY e.event_date ASC
        """)
        rows = [dict(r) for r in c.fetchall()]
        my_regs = {}
        if uid:
            c.execute("SELECT event_id, status FROM event_registrations WHERE user_id = ?", (uid,))
            for r in c.fetchall():
                my_regs[r["event_id"]] = r["status"] or "approved"
        for ev in rows:
            eid = ev["id"]
            ev["is_registered"] = eid in my_regs
            if eid in my_regs:
                ev["my_registration_status"] = my_regs[eid]
            _enrich_event_record(ev)
        return rows

@app.get("/api/events/{event_id}")
def api_get_event(event_id: str):
    if supadb.is_ready():
        ev = supadb.select_one("events", {"id": f"eq.{event_id}"})
        if ev:
            cnt = supadb.count("event_registrations", {"event_id": f"eq.{event_id}"})
            ev["registrations_count"] = cnt or 0
            return _enrich_event_record(ev)

    with get_db() as conn:
        c = conn.cursor()
        c.execute("""
            SELECT e.*, 
                   (SELECT COUNT(*) FROM event_registrations r WHERE r.event_id = e.id) as registrations_count
            FROM events e
            WHERE e.id = ?
        """, (event_id,))
        row = c.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Event not found")
        return _enrich_event_record(dict(row))

@app.post("/api/events")
def api_create_event(event: EventCreate, admin: dict = Depends(get_current_admin)):
    eid = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    merged_instructions = _merge_event_instructions(event.instructions, event.registration_link)
    row_data = {
        "id": eid,
        "title": event.title,
        "description": event.description,
        "venue": event.venue,
        "event_date": event.event_date,
        "registration_deadline": event.registration_deadline,
        "instructions": merged_instructions,
        "status": event.status or "published",
        "poster_url": event.poster_url or "",
        "category": event.category or "Analytix Core",
        "capacity": event.capacity or 0,
        "created_by": admin["id"],
        "created_at": now,
    }
    if supadb.is_ready():
        supadb.insert("events", row_data)

    with get_db() as conn:
        c = conn.cursor()
        c.execute("""
            INSERT INTO events (id, title, description, venue, event_date, registration_deadline, instructions, status, poster_url, category, capacity, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (eid, event.title, event.description, event.venue, event.event_date, event.registration_deadline, merged_instructions, event.status or 'published', event.poster_url, event.category or 'Analytix Core', event.capacity or 0, admin["id"], now))
        log_activity(conn, "event", f"Created event '{event.title}' scheduled for {event.event_date[:10]}", admin["id"])
        conn.commit()
        return {"id": eid, "message": "Event created and published successfully"}

@app.put("/api/events/{event_id}")
def api_update_event(event_id: str, event: EventUpdate, admin: dict = Depends(get_current_admin)):
    patch_data = {k: v for k, v in event.dict(exclude_unset=True).items() if v is not None}
    has_reg_link = "registration_link" in patch_data
    reg_link_val = patch_data.pop("registration_link", None)

    if supadb.is_ready():
        existing = supadb.select_one("events", {"id": f"eq.{event_id}"})
        if existing:
            if has_reg_link:
                base_instr = patch_data.get("instructions", existing.get("instructions", ""))
                patch_data["instructions"] = _merge_event_instructions(base_instr, reg_link_val)
            if patch_data:
                supadb.update("events", {"id": f"eq.{event_id}"}, patch_data)
            with get_db() as conn:
                c = conn.cursor()
                if patch_data:
                    updates = [f"{f} = ?" for f in patch_data]
                    params = list(patch_data.values()) + [event_id]
                    c.execute(f"UPDATE events SET {', '.join(updates)} WHERE id = ?", params)
                log_activity(conn, "event", f"Updated event '{existing['title']}'", admin["id"])
                conn.commit()
            return {"message": "Event updated successfully"}

    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT * FROM events WHERE id = ?", (event_id,))
        row = c.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Event not found")

        if has_reg_link:
            base_instr = patch_data.get("instructions", row["instructions"] or "")
            patch_data["instructions"] = _merge_event_instructions(base_instr, reg_link_val)

        updates = []
        params = []
        for field, value in patch_data.items():
            updates.append(f"{field} = ?")
            params.append(value)

        if updates:
            params.append(event_id)
            c.execute(f"UPDATE events SET {', '.join(updates)} WHERE id = ?", params)
            log_activity(conn, "event", f"Updated event '{row['title']}'", admin["id"])
            conn.commit()

        return {"message": "Event updated successfully"}

@app.delete("/api/events/{event_id}")
def api_delete_event(event_id: str, admin: dict = Depends(get_current_admin)):
    title = "Event"
    if supadb.is_ready():
        ev = supadb.select_one("events", {"id": f"eq.{event_id}"})
        if ev:
            title = ev.get("title", "Event")
        supadb.delete("event_registrations", {"event_id": f"eq.{event_id}"})
        supadb.delete("events", {"id": f"eq.{event_id}"})

    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT title FROM events WHERE id = ?", (event_id,))
        row = c.fetchone()
        if row:
            title = row["title"]
        c.execute("DELETE FROM event_registrations WHERE event_id = ?", (event_id,))
        c.execute("DELETE FROM events WHERE id = ?", (event_id,))
        log_activity(conn, "event", f"Deleted event '{title}'", admin["id"])
        conn.commit()
        return {"message": "Event deleted successfully"}

@app.get("/api/events/{event_id}/registrations")
def api_get_event_registrations(event_id: str, admin: dict = Depends(get_current_admin)):
    if supadb.is_ready():
        regs = supadb.select("event_registrations", {"event_id": f"eq.{event_id}", "order": "created_at.desc"})
        users = supadb.select("users", {"select": "id,full_name,email,department,year,team,phone"})
        if regs is not None and users is not None:
            umap = {u["id"]: u for u in users}
            rows = []
            for r in regs:
                u = umap.get(r.get("user_id"), {})
                rows.append({
                    "id": r["id"],
                    "status": r.get("status", "approved"),
                    "registered_at": r.get("created_at"),
                    "member": {
                        "id": u.get("id", r.get("user_id")),
                        "full_name": u.get("full_name", "Member"),
                        "email": u.get("email", ""),
                        "department": u.get("department", ""),
                        "year": u.get("year", ""),
                        "team": u.get("team", ""),
                        "phone": u.get("phone", "")
                    }
                })
            return rows

    with get_db() as conn:
        c = conn.cursor()
        c.execute("""
            SELECT r.id, r.status, r.created_at as registered_at,
                   u.id as user_id, u.full_name, u.email, u.department, u.year, u.team, u.phone
            FROM event_registrations r
            JOIN users u ON r.user_id = u.id
            WHERE r.event_id = ?
            ORDER BY r.created_at DESC
        """, (event_id,))
        rows = []
        for r in c.fetchall():
            rows.append({
                "id": r["id"],
                "status": r["status"],
                "registered_at": r["registered_at"],
                "member": {
                    "id": r["user_id"],
                    "full_name": r["full_name"],
                    "email": r["email"],
                    "department": r["department"],
                    "year": r["year"],
                    "team": r["team"],
                    "phone": r["phone"]
                }
            })
        return rows

# --- Hackathons (Full CRUD) ---

@app.get("/api/hackathons")
def api_get_hackathons(authorization: Optional[str] = Header(None)):
    uid = get_optional_user_id(authorization)
    if supadb.is_ready():
        hacks = supadb.select("hackathons", {"select": "*", "order": "start_date.asc"})
        regs = supadb.select("hackathon_registrations", {"select": "hackathon_id,user_id,status"})
        if hacks is not None:
            rc = {}
            my_regs = {}
            for r in (regs or []):
                hid = r.get("hackathon_id")
                rc[hid] = rc.get(hid, 0) + 1
                if uid and r.get("user_id") == uid:
                    my_regs[hid] = r.get("status", "approved")
            for h in hacks:
                hid = h.get("id")
                h["registrations_count"] = rc.get(hid, 0)
                h["is_registered"] = hid in my_regs
                if hid in my_regs:
                    h["my_registration_status"] = my_regs[hid]
            return hacks

    with get_db() as conn:
        c = conn.cursor()
        c.execute("""
            SELECT h.*,
                   (SELECT COUNT(*) FROM hackathon_registrations r WHERE r.hackathon_id = h.id) as registrations_count
            FROM hackathons h
            ORDER BY h.start_date ASC
        """)
        rows = [dict(r) for r in c.fetchall()]
        my_regs = {}
        if uid:
            c.execute("SELECT hackathon_id FROM hackathon_registrations WHERE user_id = ?", (uid,))
            for r in c.fetchall():
                my_regs[r["hackathon_id"]] = "approved"
        for h in rows:
            hid = h["id"]
            h["is_registered"] = hid in my_regs
            if hid in my_regs:
                h["my_registration_status"] = my_regs[hid]
        return rows

@app.get("/api/hackathons/{hackathon_id}")
def api_get_hackathon(hackathon_id: str):
    if supadb.is_ready():
        h = supadb.select_one("hackathons", {"id": f"eq.{hackathon_id}"})
        if h:
            return h

    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT * FROM hackathons WHERE id = ?", (hackathon_id,))
        row = c.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Hackathon not found")
        return dict(row)

@app.post("/api/hackathons")
def api_create_hackathon(h: HackathonCreate, admin: dict = Depends(get_current_admin)):
    hid = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    mode_val = (h.mode or "hybrid").lower()
    if mode_val not in ("online", "in-person", "hybrid"):
        mode_val = "hybrid"

    if supadb.is_ready():
        supadb.insert("hackathons", {
            "id": hid,
            "title": h.title,
            "organizer": h.organizer,
            "description": h.description,
            "start_date": h.start_date,
            "deadline": h.deadline,
            "location": h.location,
            "mode": mode_val,
            "registration_link": h.registration_link or "",
            "eligibility": h.eligibility or "",
            "required_skills": h.required_skills or "",
            "status": h.status or "published",
            "poster_url": h.poster_url or "",
            "prize_pool": h.prize_pool or "₹1,50,000",
            "created_by": admin["id"],
            "created_at": now,
        })

    with get_db() as conn:
        c = conn.cursor()
        c.execute("""
            INSERT INTO hackathons (id, title, organizer, description, start_date, deadline, location, mode, registration_link, eligibility, required_skills, status, poster_url, prize_pool, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (hid, h.title, h.organizer, h.description, h.start_date, h.deadline, h.location, mode_val, h.registration_link, h.eligibility, h.required_skills, h.status or 'published', h.poster_url, h.prize_pool or '₹1,50,000', admin["id"], now))
        log_activity(conn, "hackathon", f"Listed hackathon '{h.title}' by {h.organizer}", admin["id"])
        conn.commit()
        return {"id": hid, "message": "Hackathon created successfully"}

@app.put("/api/hackathons/{hackathon_id}")
def api_update_hackathon(hackathon_id: str, h: HackathonUpdate, admin: dict = Depends(get_current_admin)):
    patch_data = {k: v for k, v in h.dict(exclude_unset=True).items() if v is not None}
    if supadb.is_ready():
        existing = supadb.select_one("hackathons", {"id": f"eq.{hackathon_id}"})
        if existing:
            if patch_data:
                supadb.update("hackathons", {"id": f"eq.{hackathon_id}"}, patch_data)
            with get_db() as conn:
                c = conn.cursor()
                if patch_data:
                    updates = [f"{f} = ?" for f in patch_data]
                    params = list(patch_data.values()) + [hackathon_id]
                    c.execute(f"UPDATE hackathons SET {', '.join(updates)} WHERE id = ?", params)
                log_activity(conn, "hackathon", f"Updated hackathon '{existing['title']}'", admin["id"])
                conn.commit()
            return {"message": "Hackathon updated successfully"}

    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT * FROM hackathons WHERE id = ?", (hackathon_id,))
        row = c.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Hackathon not found")

        updates = []
        params = []
        for field, value in h.dict(exclude_unset=True).items():
            updates.append(f"{field} = ?")
            params.append(value)

        if updates:
            params.append(hackathon_id)
            c.execute(f"UPDATE hackathons SET {', '.join(updates)} WHERE id = ?", params)
            log_activity(conn, "hackathon", f"Updated hackathon '{row['title']}'", admin["id"])
            conn.commit()

        return {"message": "Hackathon updated successfully"}

@app.delete("/api/hackathons/{hackathon_id}")
def api_delete_hackathon(hackathon_id: str, admin: dict = Depends(get_current_admin)):
    title = "Hackathon"
    if supadb.is_ready():
        existing = supadb.select_one("hackathons", {"id": f"eq.{hackathon_id}"})
        if existing:
            title = existing.get("title", "Hackathon")
        supadb.delete("hackathon_registrations", {"hackathon_id": f"eq.{hackathon_id}"})
        supadb.delete("hackathons", {"id": f"eq.{hackathon_id}"})

    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT title FROM hackathons WHERE id = ?", (hackathon_id,))
        row = c.fetchone()
        if row:
            title = row["title"]
        c.execute("DELETE FROM hackathon_registrations WHERE hackathon_id = ?", (hackathon_id,))
        c.execute("DELETE FROM hackathons WHERE id = ?", (hackathon_id,))
        log_activity(conn, "hackathon", f"Deleted hackathon '{title}'", admin["id"])
        conn.commit()
        return {"message": "Hackathon deleted"}

@app.get("/api/hackathons/{hackathon_id}/registrations")
def api_get_hackathon_registrations(hackathon_id: str, admin: dict = Depends(get_current_admin)):
    if supadb.is_ready():
        regs = supadb.select("hackathon_registrations", {"hackathon_id": f"eq.{hackathon_id}", "order": "created_at.desc"})
        users = supadb.select("users", {"select": "id,full_name,email,department,year,team,phone"})
        if regs is not None and users is not None:
            umap = {u["id"]: u for u in users}
            rows = []
            for r in regs:
                u = umap.get(r.get("user_id"), {})
                rows.append({
                    "id": r["id"],
                    "team_name": r.get("team_name", ""),
                    "created_at": r.get("created_at"),
                    "user_id": r.get("user_id"),
                    "full_name": u.get("full_name", ""),
                    "email": u.get("email", ""),
                    "department": u.get("department", ""),
                    "year": u.get("year", ""),
                    "team": u.get("team", ""),
                    "phone": u.get("phone", ""),
                })
            return rows

    with get_db() as conn:
        c = conn.cursor()
        c.execute("""
            SELECT r.id, r.team_name, r.created_at,
                   u.id as user_id, u.full_name, u.email, u.department, u.year, u.team, u.phone
            FROM hackathon_registrations r
            JOIN users u ON r.user_id = u.id
            WHERE r.hackathon_id = ?
            ORDER BY r.created_at DESC
        """, (hackathon_id,))
        return [dict(r) for r in c.fetchall()]

# --- Announcements (Full CRUD) ---

@app.get("/api/announcements")
def api_get_announcements():
    if supadb.is_ready():
        anns = supadb.select("announcements", {"select": "*", "order": "created_at.desc"})
        if anns is not None:
            return anns

    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT * FROM announcements ORDER BY created_at DESC")
        return [dict(r) for r in c.fetchall()]

@app.get("/api/announcements/{announcement_id}")
def api_get_announcement(announcement_id: str):
    if supadb.is_ready():
        a = supadb.select_one("announcements", {"id": f"eq.{announcement_id}"})
        if a:
            return a

    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT * FROM announcements WHERE id = ?", (announcement_id,))
        row = c.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Announcement not found")
        return dict(row)

@app.post("/api/announcements")
def api_create_announcement(a: AnnouncementCreate, admin: dict = Depends(get_current_admin)):
    aid = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    if supadb.is_ready():
        supadb.insert("announcements", {
            "id": aid,
            "title": a.title,
            "description": a.description,
            "category": a.category or "Notice",
            "image_url": a.image_url or "",
            "status": a.status or "published",
            "created_by": admin["id"],
            "created_at": now,
        })

    with get_db() as conn:
        c = conn.cursor()
        c.execute("""
            INSERT INTO announcements (id, title, description, category, image_url, status, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (aid, a.title, a.description, a.category or 'Notice', a.image_url, a.status or 'published', admin["id"], now))
        log_activity(conn, "announcement", f"Posted announcement '{a.title}'", admin["id"])
        conn.commit()
        return {"id": aid, "message": "Announcement posted successfully"}

@app.put("/api/announcements/{announcement_id}")
def api_update_announcement(announcement_id: str, a: AnnouncementUpdate, admin: dict = Depends(get_current_admin)):
    patch_data = {k: v for k, v in a.dict(exclude_unset=True).items() if v is not None}
    if supadb.is_ready() and patch_data:
        supadb.update("announcements", {"id": f"eq.{announcement_id}"}, patch_data)

    with get_db() as conn:
        c = conn.cursor()
        updates = []
        params = []
        for field, value in a.dict(exclude_unset=True).items():
            updates.append(f"{field} = ?")
            params.append(value)

        if updates:
            params.append(announcement_id)
            c.execute(f"UPDATE announcements SET {', '.join(updates)} WHERE id = ?", params)
            conn.commit()

        return {"message": "Announcement updated"}

@app.delete("/api/announcements/{announcement_id}")
def api_delete_announcement(announcement_id: str, admin: dict = Depends(get_current_admin)):
    if supadb.is_ready():
        supadb.delete("announcements", {"id": f"eq.{announcement_id}"})

    with get_db() as conn:
        c = conn.cursor()
        c.execute("DELETE FROM announcements WHERE id = ?", (announcement_id,))
        conn.commit()
        return {"message": "Announcement deleted"}

# --- Admin Members Directory & Permissions ---

@app.get("/api/admin/members")
def api_admin_members(
    search: Optional[str] = Query(None),
    team: Optional[str] = Query(None),
    admin: dict = Depends(get_current_admin)
):
    if supadb.is_ready():
        users = supadb.select("users", {
            "select": "id,full_name,email,role,team,department,year,phone,skills,bio,points,profile_photo,created_at",
            "order": "points.desc,created_at.desc"
        })
        regs = supadb.select("event_registrations", {"select": "user_id"})
        if users is not None:
            rc = {}
            for r in (regs or []):
                uid = r.get("user_id")
                rc[uid] = rc.get(uid, 0) + 1
            term = (search or "").strip().lower()
            team_filter = (team or "").strip().lower()
            filtered = []
            for u in users:
                _resolve_user_team(u)
                if term and not (
                    term in (u.get("full_name") or "").lower()
                    or term in (u.get("email") or "").lower()
                    or term in (u.get("department") or "").lower()
                ):
                    continue
                if team_filter and team_filter != "all" and (u.get("team") or "").lower() != team_filter:
                    continue
                u["registrations_count"] = rc.get(u.get("id"), 0)
                filtered.append(u)
            return filtered

    with get_db() as conn:
        c = conn.cursor()
        query = """
            SELECT u.id, u.full_name, u.email, u.role, u.team, u.department, u.year, u.phone, u.skills, u.bio, u.points, u.profile_photo, u.created_at,
                   (SELECT COUNT(*) FROM event_registrations r WHERE r.user_id = u.id) as registrations_count
            FROM users u
            WHERE 1=1
        """
        params = []
        if search:
            query += " AND (u.full_name LIKE ? OR u.email LIKE ? OR u.department LIKE ?)"
            term = f"%{search.strip()}%"
            params.extend([term, term, term])
        if team and team != "All":
            query += " AND LOWER(u.team) = LOWER(?)"
            params.append(team)

        query += " ORDER BY u.points DESC, u.created_at DESC"
        c.execute(query, params)
        return [dict(r) for r in c.fetchall()]

@app.post("/api/admin/members")
def api_admin_create_member(m: MemberCreate, admin: dict = Depends(get_current_admin)):
    clean_email = str(m.email).strip().lower()
    if supadb.is_ready():
        if supadb.select_one("users", {"email": f"ilike.{clean_email}"}):
            raise HTTPException(status_code=400, detail="A member with this email already exists.")

    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT id FROM users WHERE LOWER(email) = ?", (clean_email,))
        if c.fetchone():
            raise HTTPException(status_code=400, detail="A member with this email already exists.")

        mid = str(uuid.uuid4())
        now = datetime.now(timezone.utc).isoformat()
        pwd_hash = hash_password(m.password or "analytix2026")
        team_val = m.team if m.team in ("Tech", "Design", "MOC", "POC", "None") else "Tech"
        role_val = m.role if m.role in ("admin", "member") else "member"

        if supadb.is_ready():
            supa_row = {
                "id": mid,
                "email": clean_email,
                "password_hash": pwd_hash,
                "full_name": m.full_name.strip(),
                "role": role_val,
                "team": team_val,
                "department": m.department or "",
                "year": m.year or "2nd Year",
                "phone": m.phone or "",
                "skills": m.skills or "",
                "bio": m.bio or "",
                "profile_photo": "",
                "points": m.points if m.points is not None else 10,
                "created_at": now,
            }
            if supadb.insert("users", supa_row) is None and team_val == "POC":
                supa_row["team"] = "MOC"
                supa_row["bio"] = _merge_user_bio_team(m.bio, "POC")
                supadb.insert("users", supa_row)

        c.execute("""
            INSERT INTO users (id, email, password_hash, full_name, role, team, department, year, phone, skills, bio, points, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (mid, clean_email, pwd_hash, m.full_name.strip(), role_val, team_val, m.department or '', m.year or '2nd Year', m.phone or '', m.skills or '', m.bio or '', m.points if m.points is not None else 10, now))
        log_activity(conn, "member", f"Admin created member account for {m.full_name} ({clean_email})", admin["id"])
        conn.commit()
        return {"id": mid, "message": "Member added successfully"}

@app.put("/api/admin/members/{member_id}")
def api_admin_update_member(member_id: str, m: MemberUpdate, admin: dict = Depends(get_current_admin)):
    patch_data = {k: v for k, v in m.dict(exclude_unset=True).items() if v is not None}
    raw_pwd = patch_data.pop("password", None)
    if raw_pwd and raw_pwd.strip():
        if len(raw_pwd.strip()) < 6:
            raise HTTPException(status_code=400, detail="Password must be at least 6 characters.")
        patch_data["password_hash"] = hash_password(raw_pwd.strip())

    if supadb.is_ready():
        existing = supadb.select_one("users", {"id": f"eq.{member_id}"})
        if existing:
            if patch_data:
                was_poc = _resolve_user_team(dict(existing)).get("team") == "POC"
                _supa_update_user_safe(
                    member_id,
                    patch_data,
                    existing_bio=existing.get("bio") or "",
                    preserve_poc=was_poc and "team" not in patch_data,
                )
            with get_db() as conn:
                c = conn.cursor()
                if patch_data:
                    updates = [f"{f} = ?" for f in patch_data]
                    params = list(patch_data.values()) + [member_id]
                    c.execute(f"UPDATE users SET {', '.join(updates)} WHERE id = ?", params)
                log_activity(conn, "member", f"Updated details for member {existing.get('full_name', 'Member')}", admin["id"])
                conn.commit()
            return {"message": "Member updated successfully"}

    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT * FROM users WHERE id = ?", (member_id,))
        user = c.fetchone()
        if not user:
            raise HTTPException(status_code=404, detail="Member not found")

        updates = []
        params = []
        for field, value in patch_data.items():
            updates.append(f"{field} = ?")
            params.append(value)

        if updates:
            params.append(member_id)
            c.execute(f"UPDATE users SET {', '.join(updates)} WHERE id = ?", params)
            log_activity(conn, "member", f"Updated details for member {user['full_name']}", admin["id"])
            conn.commit()

        return {"message": "Member updated successfully"}

@app.delete("/api/admin/members/{member_id}")
def api_admin_delete_member(member_id: str, admin: dict = Depends(get_current_admin)):
    if member_id == admin["id"]:
        raise HTTPException(status_code=400, detail="You cannot delete your own admin account.")

    name = "Member"
    if supadb.is_ready():
        existing = supadb.select_one("users", {"id": f"eq.{member_id}"})
        if existing:
            name = existing.get("full_name", "Member")
        supadb.delete("event_registrations", {"user_id": f"eq.{member_id}"})
        supadb.delete("hackathon_registrations", {"user_id": f"eq.{member_id}"})
        supadb.delete("users", {"id": f"eq.{member_id}"})

    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT full_name FROM users WHERE id = ?", (member_id,))
        row = c.fetchone()
        if row:
            name = row["full_name"]
        c.execute("DELETE FROM event_registrations WHERE user_id = ?", (member_id,))
        c.execute("DELETE FROM hackathon_registrations WHERE user_id = ?", (member_id,))
        c.execute("DELETE FROM users WHERE id = ?", (member_id,))
        log_activity(conn, "member", f"Removed member {name} from club roster", admin["id"])
        conn.commit()
        return {"message": "Member removed successfully"}

@app.patch("/api/admin/members/{member_id}/role")
def api_admin_update_role(member_id: str, req: UserRoleUpdate, admin: dict = Depends(get_current_admin)):
    if req.role not in ("admin", "member"):
        raise HTTPException(status_code=400, detail="Role must be 'admin' or 'member'")
    name = "Member"
    if supadb.is_ready():
        existing = supadb.select_one("users", {"id": f"eq.{member_id}"})
        if existing:
            name = existing.get("full_name", "Member")
            if (existing.get("email") or "").lower() == "analytix63@gmail.com" and req.role != "admin":
                raise HTTPException(status_code=400, detail="Primary admin role cannot be revoked.")
        res = supadb.update("users", {"id": f"eq.{member_id}"}, {"role": req.role})
        if res is None:
            raise HTTPException(status_code=500, detail="Failed to update member role in database.")

    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT full_name FROM users WHERE id = ?", (member_id,))
        row = c.fetchone()
        if row:
            name = row["full_name"]
        c.execute("UPDATE users SET role = ? WHERE id = ?", (req.role, member_id))
        log_activity(conn, "member", f"Changed role of {name} to {req.role.upper()}", admin["id"])
        conn.commit()
        return {"message": f"Role updated to {req.role}"}

@app.patch("/api/admin/members/{member_id}/team")
def api_admin_update_team(member_id: str, req: UserTeamUpdate, admin: dict = Depends(get_current_admin)):
    if supadb.is_ready():
        existing = supadb.select_one("users", {"id": f"eq.{member_id}"})
        existing_bio = existing.get("bio", "") if existing else ""
        res = _supa_update_user_safe(member_id, {"team": req.team}, existing_bio=existing_bio)
        if res is None:
            raise HTTPException(status_code=500, detail=f"Failed to update team to {req.team}")

    with get_db() as conn:
        c = conn.cursor()
        c.execute("UPDATE users SET team = ? WHERE id = ?", (req.team, member_id))
        conn.commit()
        return {"message": f"Team updated to {req.team}"}

@app.put("/api/admin/members/{member_id}/points")
def api_admin_set_points(member_id: str, body: dict, admin: dict = Depends(get_current_admin)):
    points = int(body.get("points", 0))
    if supadb.is_ready():
        supadb.update("users", {"id": f"eq.{member_id}"}, {"points": points})

    with get_db() as conn:
        c = conn.cursor()
        c.execute("UPDATE users SET points = ? WHERE id = ?", (points, member_id))
        conn.commit()
        return {"message": f"Points updated to {points}"}

@app.post("/api/admin/leaderboard/award")
def api_award_leaderboard_points(req: LeaderboardAward, admin: dict = Depends(get_current_admin)):
    name = "Member"
    if supadb.is_ready():
        existing = supadb.select_one("users", {"id": f"eq.{req.member_id}"})
        if existing:
            name = existing.get("full_name", "Member")
            new_pts = int(existing.get("points") or 0) + int(req.points)
            supadb.update("users", {"id": f"eq.{req.member_id}"}, {"points": new_pts})

    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT full_name FROM users WHERE id = ?", (req.member_id,))
        user = c.fetchone()
        if user:
            name = user["full_name"]
        c.execute("UPDATE users SET points = points + ? WHERE id = ?", (req.points, req.member_id))
        log_activity(conn, "award", f"Awarded {req.points} points to {name}: {req.reason}", admin["id"])
        conn.commit()
        return {"message": f"Awarded {req.points} points to {name}"}

# --- Registrations & Applications Management ---

@app.get("/api/registrations/admin/all")
def api_admin_registrations(admin: dict = Depends(get_current_admin)):
    if supadb.is_ready():
        ev_regs = supadb.select("event_registrations", {"order": "created_at.desc"}) or []
        hk_regs = supadb.select("hackathon_registrations", {"order": "created_at.desc"}) or []
        users = supadb.select("users", {"select": "id,full_name,email,department,team,year"})
        events = supadb.select("events", {"select": "id,title,event_date,venue"})
        hacks = supadb.select("hackathons", {"select": "id,title,start_date,location"})
        if users is not None and events is not None and hacks is not None:
            umap = {u["id"]: u for u in users}
            emap = {e["id"]: e for e in events}
            hmap = {h["id"]: h for h in hacks}
            combined = []
            for r in ev_regs:
                u = umap.get(r.get("user_id"), {})
                e = emap.get(r.get("event_id"), {})
                combined.append({
                    "id": r["id"], "status": r.get("status", "approved"), "created_at": r.get("created_at", ""),
                    "type": "event", "user_id": r.get("user_id"),
                    "member_name": u.get("full_name", "Member"), "member_email": u.get("email", ""),
                    "department": u.get("department", ""), "team": u.get("team", ""), "year": u.get("year", ""),
                    "item_id": r.get("event_id"), "event_title": e.get("title", "Event"),
                    "event_date": e.get("event_date", ""), "venue": e.get("venue", ""), "team_name": ""
                })
            for r in hk_regs:
                u = umap.get(r.get("user_id"), {})
                h = hmap.get(r.get("hackathon_id"), {})
                combined.append({
                    "id": r["id"], "status": r.get("status", "approved"), "created_at": r.get("created_at", ""),
                    "type": "hackathon", "user_id": r.get("user_id"),
                    "member_name": u.get("full_name", "Member"), "member_email": u.get("email", ""),
                    "department": u.get("department", ""), "team": u.get("team", ""), "year": u.get("year", ""),
                    "item_id": r.get("hackathon_id"), "event_title": h.get("title", "Hackathon"),
                    "event_date": h.get("start_date", ""), "venue": h.get("location", ""), "team_name": r.get("team_name", "")
                })
            combined.sort(key=lambda x: x.get("created_at", ""), reverse=True)
            return combined

    with get_db() as conn:
        c = conn.cursor()
        # 1. Event registrations
        c.execute("""
            SELECT r.id, r.status, r.created_at, 'event' as type,
                   u.id as user_id, u.full_name as member_name, u.email as member_email, u.department, u.team, u.year,
                   e.id as item_id, e.title as event_title, e.event_date as event_date, e.venue as venue, '' as team_name
            FROM event_registrations r
            JOIN users u ON r.user_id = u.id
            JOIN events e ON r.event_id = e.id
            ORDER BY r.created_at DESC
        """)
        event_regs = [dict(r) for r in c.fetchall()]

        # 2. Hackathon team registrations
        c.execute("""
            SELECT r.id, 'approved' as status, r.created_at, 'hackathon' as type,
                   u.id as user_id, u.full_name as member_name, u.email as member_email, u.department, u.team, u.year,
                   h.id as item_id, h.title as event_title, h.start_date as event_date, h.location as venue, r.team_name
            FROM hackathon_registrations r
            JOIN users u ON r.user_id = u.id
            JOIN hackathons h ON r.hackathon_id = h.id
            ORDER BY r.created_at DESC
        """)
        hack_regs = [dict(r) for r in c.fetchall()]

        combined = event_regs + hack_regs
        combined.sort(key=lambda x: x["created_at"], reverse=True)
        return combined

@app.patch("/api/registrations/events/{reg_id}/status")
@app.put("/api/registrations/{reg_id}/status")
def api_update_registration_status(reg_id: str, req: RegistrationStatusUpdate, admin: dict = Depends(get_current_admin)):
    if supadb.is_ready():
        supadb.update("event_registrations", {"id": f"eq.{reg_id}"}, {"status": req.status})

    with get_db() as conn:
        c = conn.cursor()
        c.execute("UPDATE event_registrations SET status = ? WHERE id = ?", (req.status, reg_id))
        conn.commit()
        return {"message": f"Status updated to {req.status}"}

@app.delete("/api/registrations/{reg_id}")
def api_delete_registration(reg_id: str, admin: dict = Depends(get_current_admin)):
    if supadb.is_ready():
        supadb.delete("event_registrations", {"id": f"eq.{reg_id}"})
        supadb.delete("hackathon_registrations", {"id": f"eq.{reg_id}"})

    with get_db() as conn:
        c = conn.cursor()
        c.execute("DELETE FROM event_registrations WHERE id = ?", (reg_id,))
        c.execute("DELETE FROM hackathon_registrations WHERE id = ?", (reg_id,))
        conn.commit()
        return {"message": "Registration record removed"}

# --- Member Self Services & Dashboard ---

@app.get("/api/members/overview")
def api_member_overview(user: dict = Depends(get_current_user)):
    ist_tz = timezone(timedelta(hours=5, minutes=30))
    today_date = datetime.now(ist_tz).date().isoformat()
    if supadb.is_ready():
        profile = supadb.select_one("users", {"id": f"eq.{user['id']}"})
        if profile:
            _resolve_user_team(profile)
            profile.pop("password_hash", None)
            all_users = supadb.select("users", {"select": "id,points,role"}) or []
            pts = int(profile.get("points") or 0)
            rank = sum(1 for u in all_users if u.get("role") != "admin" and int(u.get("points") or 0) > pts) + 1
            my_regs = supadb.select("event_registrations", {"select": "event_id,status", "user_id": f"eq.{user['id']}"}) or []
            reg_map = {r["event_id"]: r.get("status", "approved") for r in my_regs}
            published_events = supadb.select("events", {
                "select": "*",
                "status": "eq.published",
                "order": "event_date.asc",
            }) or []
            upcoming = [
                ev for ev in published_events
                if (ev.get("event_date") or "")[:10] >= today_date
            ][:6]
            for ev in upcoming:
                ev["is_registered"] = ev.get("id") in reg_map
                if ev["is_registered"]:
                    ev["my_registration_status"] = reg_map[ev["id"]]
                _enrich_event_record(ev)
            latest_anns = supadb.select("announcements", {
                "select": "*",
                "status": "eq.published",
                "order": "created_at.desc",
                "limit": "3"
            }) or []
            return {
                "member": profile,
                "total_points": pts,
                "rank": rank,
                "team": profile.get("team", "Tech"),
                "registered_events_count": len(my_regs),
                "upcoming_events": upcoming,
                "latest_announcements": latest_anns,
            }

    with get_db() as conn:
        c = conn.cursor()
        # User details
        c.execute("SELECT * FROM users WHERE id = ?", (user["id"],))
        row = c.fetchone()
        profile = dict(row) if row else dict(user)
        profile.pop("password_hash", None)

        # User rank (excluding admins)
        c.execute("SELECT COUNT(*) + 1 FROM users WHERE role != 'admin' AND points > ?", (profile.get("points", 0),))
        rank = c.fetchone()[0]

        # Registered events count & map
        c.execute("SELECT event_id, status FROM event_registrations WHERE user_id = ?", (user["id"],))
        reg_rows = c.fetchall()
        reg_map = {r["event_id"]: r["status"] or "approved" for r in reg_rows}

        # Upcoming club events (only non-expired events)
        c.execute("SELECT * FROM events WHERE status = 'published' ORDER BY event_date ASC")
        published = [dict(r) for r in c.fetchall()]
        upcoming = [ev for ev in published if (ev.get("event_date") or "")[:10] >= today_date][:6]
        for ev in upcoming:
            ev["is_registered"] = ev["id"] in reg_map
            if ev["is_registered"]:
                ev["my_registration_status"] = reg_map[ev["id"]]
            _enrich_event_record(ev)

        c.execute("SELECT * FROM announcements WHERE status = 'published' ORDER BY created_at DESC LIMIT 3")
        latest_anns = [dict(r) for r in c.fetchall()]

        return {
            "member": profile,
            "total_points": profile.get("points", 0),
            "rank": rank,
            "team": profile.get("team", "Tech"),
            "registered_events_count": len(reg_rows),
            "upcoming_events": upcoming,
            "latest_announcements": latest_anns,
        }

@app.put("/api/members/me")
def api_update_own_profile(body: MemberSelfUpdate, user: dict = Depends(get_current_user)):
    patch_data = {k: v for k, v in body.dict(exclude_unset=True).items() if v is not None}
    supa_ready = supadb.is_ready()
    if supa_ready and patch_data:
        existing = supadb.select_one("users", {"id": f"eq.{user['id']}"})
        existing_bio = existing.get("bio", "") if existing else (user.get("bio") or "")
        was_poc = (user.get("team") == "POC") or bool(_TEAM_MARKER_RE.search(existing_bio))
        _supa_update_user_safe(
            user["id"],
            patch_data,
            existing_bio=existing_bio,
            preserve_poc=was_poc and "team" not in patch_data,
        )

    with get_db() as conn:
        c = conn.cursor()
        updates = []
        params = []
        for field, value in patch_data.items():
            updates.append(f"{field} = ?")
            params.append(value)

        if updates:
            params.append(user["id"])
            c.execute(f"UPDATE users SET {', '.join(updates)} WHERE id = ?", params)
            conn.commit()

        if supa_ready:
            cloud = supadb.select_one("users", {"id": f"eq.{user['id']}"})
            updated = _resolve_user_team(cloud) if cloud else _resolve_user_team({**user, **patch_data})
        else:
            c.execute("SELECT * FROM users WHERE id = ?", (user["id"],))
            row = c.fetchone()
            updated = _resolve_user_team(dict(row)) if row else _resolve_user_team({**user, **patch_data})
        updated.pop("password_hash", None)
        return updated

@app.get("/api/members/teams")
def api_get_teams():
    rows = None
    if supadb.is_ready():
        rows = supadb.select("users", {"select": "id,email,full_name,profile_photo,department,year,skills,bio,role,team"})

    if rows is None:
        with get_db() as conn:
            c = conn.cursor()
            c.execute("SELECT id, email, full_name, profile_photo, department, year, skills, bio, role, team FROM users")
            rows = [dict(r) for r in c.fetchall()]

    teams = {"tech": [], "design": [], "moc": [], "poc": []}
    for u in rows:
        _resolve_user_team(u)
        email_lower = (u.pop("email", "") or "").lower()
        if email_lower == "analytix63@gmail.com":
            continue
        t = (u.get("team") or "tech").lower()
        if t in teams:
            teams[t].append(u)
        else:
            teams["tech"].append(u)
    return teams

@app.get("/api/leaderboard")
@app.get("/api/members/leaderboard")
def api_get_leaderboard():
    if supadb.is_ready():
        users = supadb.select("users", {
            "select": "id,full_name,team,bio,department,points,profile_photo,role",
            "order": "points.desc"
        })
        if users is not None:
            rows = []
            idx = 1
            for u in users:
                _resolve_user_team(u)
                if u.get("role") != "admin":
                    rows.append({
                        "member_id": u["id"],
                        "full_name": u.get("full_name", ""),
                        "team": u.get("team", "Tech"),
                        "department": u.get("department", ""),
                        "points": int(u.get("points") or 0),
                        "avatar": u.get("profile_photo", ""),
                        "rank": idx,
                    })
                    idx += 1
            return rows

    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT id as member_id, full_name, team, department, points, profile_photo as avatar FROM users WHERE role != 'admin' ORDER BY points DESC")
        rows = [dict(r) for r in c.fetchall()]
        for idx, r in enumerate(rows, 1):
            r["rank"] = idx
        return rows

@app.post("/api/registrations/events/{event_id}")
def api_register_event(event_id: str, body: Optional[dict] = None, user: dict = Depends(get_current_user)):
    rid = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    ev_title = None

    if supadb.is_ready():
        ev = supadb.select_one("events", {"id": f"eq.{event_id}"})
        if not ev:
            raise HTTPException(status_code=404, detail="Event not found")
        ev_title = ev.get("title", "Event")
        if ev.get("capacity") and int(ev["capacity"]) > 0:
            current_regs = supadb.count("event_registrations", {"event_id": f"eq.{event_id}"}) or 0
            if current_regs >= int(ev["capacity"]):
                raise HTTPException(status_code=400, detail="Event registration is full.")
        existing_reg = supadb.select_one("event_registrations", {"event_id": f"eq.{event_id}", "user_id": f"eq.{user['id']}"})
        if existing_reg:
            raise HTTPException(status_code=400, detail="You are already registered for this event.")
        supadb.insert("event_registrations", {
            "id": rid, "event_id": event_id, "user_id": user["id"], "status": "approved", "created_at": now
        })
        u_row = supadb.select_one("users", {"id": f"eq.{user['id']}"})
        if u_row:
            supadb.update("users", {"id": f"eq.{user['id']}"}, {"points": int(u_row.get("points") or 0) + 15})

    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT title, capacity FROM events WHERE id = ?", (event_id,))
        ev = c.fetchone()
        if not ev and not ev_title:
            raise HTTPException(status_code=404, detail="Event not found")
        final_title = ev["title"] if ev else ev_title

        if ev and ev["capacity"] and ev["capacity"] > 0 and not supadb.is_ready():
            c.execute("SELECT COUNT(*) FROM event_registrations WHERE event_id = ?", (event_id,))
            if c.fetchone()[0] >= ev["capacity"]:
                raise HTTPException(status_code=400, detail="Event registration is full.")

        try:
            c.execute("INSERT INTO event_registrations VALUES (?, ?, ?, 'approved', ?)", (rid, event_id, user["id"], now))
            c.execute("UPDATE users SET points = points + 15 WHERE id = ?", (user["id"],))
            log_activity(conn, "reg", f"{user['full_name']} registered for event '{final_title}'", user["id"])
            conn.commit()
            return {"id": rid, "message": f"Successfully registered for {final_title}! +15 activity points awarded."}
        except sqlite3.IntegrityError:
            if supadb.is_ready():
                return {"id": rid, "message": f"Successfully registered for {final_title}! +15 activity points awarded."}
            raise HTTPException(status_code=400, detail="You are already registered for this event.")

@app.post("/api/registrations/hackathons/{hackathon_id}")
def api_register_hackathon(hackathon_id: str, body: dict, user: dict = Depends(get_current_user)):
    rid = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    team_name = body.get("team_name", f"{user['full_name']}'s Team")
    h_title = None

    if supadb.is_ready():
        h = supadb.select_one("hackathons", {"id": f"eq.{hackathon_id}"})
        if not h:
            raise HTTPException(status_code=404, detail="Hackathon not found")
        h_title = h.get("title", "Hackathon")
        supadb.insert("hackathon_registrations", {
            "id": rid,
            "hackathon_id": hackathon_id,
            "user_id": user["id"],
            "team_name": team_name,
            "team_members": body.get("team_members", user.get("full_name", "")),
            "submission_link": body.get("submission_link", ""),
            "status": "approved",
            "created_at": now,
        })

    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT title FROM hackathons WHERE id = ?", (hackathon_id,))
        h = c.fetchone()
        if not h and not h_title:
            raise HTTPException(status_code=404, detail="Hackathon not found")
        final_title = h["title"] if h else h_title

        c.execute("INSERT INTO hackathon_registrations VALUES (?, ?, ?, ?, ?)", (rid, hackathon_id, user["id"], team_name, now))
        log_activity(conn, "reg", f"{user['full_name']} registered team '{team_name}' for hackathon '{final_title}'", user["id"])
        conn.commit()
        return {"id": rid, "message": f"Team '{team_name}' registered for {final_title}!"}

@app.get("/api/registrations/my")
def api_my_registrations(user: dict = Depends(get_current_user)):
    if supadb.is_ready():
        regs = supadb.select("event_registrations", {"user_id": f"eq.{user['id']}", "order": "created_at.desc"})
        events = supadb.select("events", {"select": "id,title,event_date,venue"})
        hack_regs = supadb.select("hackathon_registrations", {"user_id": f"eq.{user['id']}", "order": "created_at.desc"})
        hacks = supadb.select("hackathons", {"select": "id,title,start_date,location"})
        if regs is not None and events is not None:
            emap = {e["id"]: e for e in events}
            hmap = {h["id"]: h for h in (hacks or [])}
            event_rows = []
            for r in regs:
                e = emap.get(r.get("event_id"), {})
                event_rows.append({
                    "id": r["id"],
                    "status": r.get("status", "approved"),
                    "created_at": r.get("created_at", ""),
                    "event_id": r.get("event_id"),
                    "title": e.get("title", "Event"),
                    "event_date": e.get("event_date", ""),
                    "venue": e.get("venue", "")
                })
            hack_rows = []
            for hr in (hack_regs or []):
                h = hmap.get(hr.get("hackathon_id"), {})
                hack_rows.append({
                    "id": hr["id"],
                    "status": hr.get("status", "approved"),
                    "team_name": hr.get("team_name", "Individual"),
                    "created_at": hr.get("created_at", ""),
                    "hackathon_id": hr.get("hackathon_id"),
                    "title": h.get("title", "Hackathon"),
                    "start_date": h.get("start_date", ""),
                    "location": h.get("location", "")
                })
            return {"events": event_rows, "hackathons": hack_rows}

    with get_db() as conn:
        c = conn.cursor()
        c.execute("""
            SELECT r.id, r.status, r.created_at, e.id as event_id, e.title, e.event_date, e.venue
            FROM event_registrations r
            JOIN events e ON r.event_id = e.id
            WHERE r.user_id = ?
            ORDER BY r.created_at DESC
        """, (user["id"],))
        event_rows = [dict(r) for r in c.fetchall()]
        c.execute("""
            SELECT r.id, r.team_name, r.created_at, h.id as hackathon_id, h.title, h.start_date, h.location
            FROM hackathon_registrations r
            JOIN hackathons h ON r.hackathon_id = h.id
            WHERE r.user_id = ?
            ORDER BY r.created_at DESC
        """, (user["id"],))
        hack_rows = [dict(r) for r in c.fetchall()]
        return {"events": event_rows, "hackathons": hack_rows}

# --- Admin Overview ---

@app.get("/api/admin/overview")
def api_admin_overview(admin: dict = Depends(get_current_admin)):
    if supadb.is_ready():
        now_str = datetime.now(timezone.utc).isoformat()
        members = supadb.count("users", {"role": "neq.admin"}) or 0
        events = supadb.count("events") or 0
        upcoming_events = supadb.count("events", {"status": "eq.published", "event_date": f"gte.{now_str}"}) or 0
        hackathons = supadb.count("hackathons") or 0
        upcoming_hackathons = supadb.count("hackathons", {"deadline": f"gte.{now_str}"}) or 0
        registrations = supadb.count("event_registrations") or 0
        acts = supadb.select("activities", {"select": "id,type,message,created_at", "order": "created_at.desc", "limit": "10"}) or []
        recent_activities = [
            {"id": a["id"], "type": a["type"], "message": a["message"], "timestamp": a["created_at"]}
            for a in acts
        ]
        return {
            "members": members,
            "events": events,
            "hackathons": hackathons,
            "registrations": registrations,
            "total_members": members,
            "total_events": events,
            "upcoming_events": upcoming_events,
            "total_hackathons": hackathons,
            "upcoming_hackathons": upcoming_hackathons,
            "total_event_registrations": registrations,
            "recent_activities": recent_activities
        }
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT COUNT(*) FROM users WHERE role != 'admin'")
        members = c.fetchone()[0]

        c.execute("SELECT COUNT(*) FROM events")
        events = c.fetchone()[0]

        now_str = datetime.now(timezone.utc).isoformat()
        c.execute("SELECT COUNT(*) FROM events WHERE status = 'published' AND event_date >= ?", (now_str,))
        upcoming_events = c.fetchone()[0]

        c.execute("SELECT COUNT(*) FROM hackathons")
        hackathons = c.fetchone()[0]

        c.execute("SELECT COUNT(*) FROM hackathons WHERE deadline >= ?", (now_str,))
        upcoming_hackathons = c.fetchone()[0]

        c.execute("SELECT COUNT(*) FROM event_registrations")
        registrations = c.fetchone()[0]

        # Recent activities
        c.execute("SELECT id, type, message, created_at as timestamp FROM activities ORDER BY created_at DESC LIMIT 10")
        recent_activities = [dict(r) for r in c.fetchall()]

        return {
            # Legacy/compatible keys
            "members": members,
            "events": events,
            "hackathons": hackathons,
            "registrations": registrations,
            # Enhanced keys for UI
            "total_members": members,
            "total_events": events,
            "upcoming_events": upcoming_events,
            "total_hackathons": hackathons,
            "upcoming_hackathons": upcoming_hackathons,
            "total_event_registrations": registrations,
            "recent_activities": recent_activities
        }

# ==============================================================================
# DATABASE MANAGEMENT & EXPLORER API (ADMIN ONLY)
# ==============================================================================

ALLOWED_TABLES = {
    "users": "Club Members & Admins",
    "events": "Events & Workshops",
    "hackathons": "Hackathons & Sprints",
    "announcements": "Club Bulletins & Announcements",
    "event_registrations": "Event Registrations",
    "hackathon_registrations": "Hackathon Team Registrations",
    "activities": "Club Activity Log"
}

@app.get("/api/admin/database/status")
def api_admin_database_status(admin: dict = Depends(get_current_admin)):
    """Returns database connection health, engine info, table statistics, and record counts."""
    supa_status, supa_detail = supadb.health_check()
    if supa_status == "connected":
        table_counts = {}
        total_records = 0
        for tbl in ALLOWED_TABLES:
            cnt = supadb.count(tbl)
            table_counts[tbl] = cnt if cnt is not None else 0
            total_records += table_counts[tbl]
        return {
            "status": "connected",
            "engine": "Supabase PostgreSQL",
            "database_file": "xqvlzdndukbibndylzfw.supabase.co",
            "database_path": SUPABASE_URL,
            "database_size_bytes": 0,
            "database_size_human": "Cloud Managed",
            "journal_mode": "Cloud Sync",
            "supabase_status": supa_status,
            "tables": table_counts,
            "total_tables": len(ALLOWED_TABLES),
            "total_records": total_records,
            "timestamp": datetime.now(timezone.utc).isoformat()
        }

    with get_db() as conn:
        c = conn.cursor()
        table_counts = {}
        total_records = 0
        for tbl in ALLOWED_TABLES:
            try:
                c.execute(f"SELECT COUNT(*) FROM {tbl}")
                cnt = c.fetchone()[0]
                table_counts[tbl] = cnt
                total_records += cnt
            except Exception:
                table_counts[tbl] = 0

        db_size_bytes = os.path.getsize(DB_FILE) if os.path.exists(DB_FILE) else 0

        return {
            "status": "connected",
            "engine": "SQLite 3 (Fallback)" if supa_status != "unconfigured" else "SQLite 3",
            "database_file": os.path.basename(DB_FILE),
            "database_path": DB_FILE,
            "database_size_bytes": db_size_bytes,
            "database_size_human": f"{db_size_bytes / 1024:.1f} KB" if db_size_bytes < 1024*1024 else f"{db_size_bytes / (1024*1024):.2f} MB",
            "journal_mode": "WAL",
            "supabase_status": supa_status,
            "supabase_detail": supa_detail,
            "tables": table_counts,
            "total_tables": len(ALLOWED_TABLES),
            "total_records": total_records,
            "timestamp": datetime.now(timezone.utc).isoformat()
        }

@app.get("/api/admin/database/tables")
def api_admin_database_tables(admin: dict = Depends(get_current_admin)):
    """Returns all database tables with column names, column types, and row counts."""
    with get_db() as conn:
        c = conn.cursor()
        tables_meta = []
        for tbl, label in ALLOWED_TABLES.items():
            c.execute(f"PRAGMA table_info({tbl})")
            columns = [{"name": r["name"], "type": r["type"], "pk": bool(r["pk"]), "notnull": bool(r["notnull"])} for r in c.fetchall()]
            c.execute(f"SELECT COUNT(*) FROM {tbl}")
            count = c.fetchone()[0]
            tables_meta.append({
                "table_name": tbl,
                "display_label": label,
                "columns": columns,
                "row_count": count
            })
        return tables_meta

@app.get("/api/admin/database/tables/{table_name}")
def api_admin_get_table_data(
    table_name: str,
    search: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    admin: dict = Depends(get_current_admin)
):
    """Returns raw rows and column definitions for any database table with optional search."""
    if table_name not in ALLOWED_TABLES:
        raise HTTPException(status_code=404, detail=f"Table '{table_name}' does not exist or is not exposed.")

    if supadb.is_ready():
        with get_db() as conn:
            c = conn.cursor()
            c.execute(f"PRAGMA table_info({table_name})")
            default_cols = [r["name"] for r in c.fetchall()]
        cloud_rows = supadb.select(table_name, {"select": "*", "order": "created_at.desc"})
        if cloud_rows is not None:
            columns = list(cloud_rows[0].keys()) if cloud_rows else default_cols
            term = (search or "").strip().lower()
            filtered = []
            for row in cloud_rows:
                d = dict(row)
                if "password_hash" in d:
                    d["password_hash"] = "•••••••••••••••• (Hashed)"
                if term:
                    if not any(term in str(v or "").lower() for v in d.values()):
                        continue
                filtered.append(d)
            total_matching = len(filtered)
            paged = filtered[offset:offset + limit]
            return {
                "table_name": table_name,
                "display_label": ALLOWED_TABLES[table_name],
                "columns": columns,
                "rows": paged,
                "total_count": total_matching,
                "limit": limit,
                "offset": offset
            }

    with get_db() as conn:
        c = conn.cursor()
        c.execute(f"PRAGMA table_info({table_name})")
        columns = [r["name"] for r in c.fetchall()]

        # Query all rows with search if provided
        query = f"SELECT * FROM {table_name}"
        params = []
        if search and search.strip():
            # Search across all text columns
            search_clause = " OR ".join([f"CAST({col} AS TEXT) LIKE ?" for col in columns])
            query += f" WHERE {search_clause}"
            params = [f"%{search.strip()}%"] * len(columns)

        query += f" ORDER BY ROWID DESC LIMIT {limit} OFFSET {offset}"
        c.execute(query, params)
        raw_rows = c.fetchall()

        # Sanitize sensitive fields such as password hashes
        sanitized_rows = []
        for r in raw_rows:
            d = dict(r)
            if "password_hash" in d:
                d["password_hash"] = "•••••••••••••••• (Hashed SHA-256)"
            sanitized_rows.append(d)

        # Count total matching
        count_query = f"SELECT COUNT(*) FROM {table_name}"
        count_params = []
        if search and search.strip():
            search_clause = " OR ".join([f"CAST({col} AS TEXT) LIKE ?" for col in columns])
            count_query += f" WHERE {search_clause}"
            count_params = [f"%{search.strip()}%"] * len(columns)
        c.execute(count_query, count_params)
        total_matching = c.fetchone()[0]

        return {
            "table_name": table_name,
            "display_label": ALLOWED_TABLES[table_name],
            "columns": columns,
            "rows": sanitized_rows,
            "total_count": total_matching,
            "limit": limit,
            "offset": offset
        }

@app.delete("/api/admin/database/tables/{table_name}/{record_id}")
def api_admin_delete_table_row(table_name: str, record_id: str, admin: dict = Depends(get_current_admin)):
    """Deletes an entry by ID from any table."""
    if table_name not in ALLOWED_TABLES:
        raise HTTPException(status_code=404, detail="Invalid table")

    deleted_cloud = False
    if supadb.is_ready():
        deleted_cloud = supadb.delete(table_name, {"id": f"eq.{record_id}"})

    with get_db() as conn:
        c = conn.cursor()
        c.execute(f"DELETE FROM {table_name} WHERE id = ?", (record_id,))
        if c.rowcount == 0 and not deleted_cloud:
            raise HTTPException(status_code=404, detail=f"Record not found in {table_name}")
        log_activity(conn, "db_delete", f"Deleted record {record_id} from table '{table_name}'", admin["id"])
        conn.commit()
        return {"message": f"Record deleted successfully from {table_name}"}

@app.get("/api/admin/database/export")
def api_admin_export_database(admin: dict = Depends(get_current_admin)):
    """Exports the entire database as a complete JSON dump."""
    with get_db() as conn:
        c = conn.cursor()
        full_dump = {
            "database": "analytix.db",
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "exported_by": admin["email"],
            "tables": {}
        }
        for tbl in ALLOWED_TABLES:
            c.execute(f"SELECT * FROM {tbl}")
            rows = [dict(r) for r in c.fetchall()]
            for r in rows:
                if "password_hash" in r:
                    r["password_hash"] = "[PROTECTED]"
            full_dump["tables"][tbl] = {
                "count": len(rows),
                "data": rows
            }

        from fastapi.responses import Response
        import json
        content = json.dumps(full_dump, indent=2, ensure_ascii=False)
        return Response(
            content=content,
            media_type="application/json",
            headers={
                "Content-Disposition": f"attachment; filename=analytix_database_dump_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
            }
        )

@app.get("/api/admin/database/tables/{table_name}/export")
def api_admin_export_table_csv(table_name: str, admin: dict = Depends(get_current_admin)):
    """Exports any table as CSV."""
    if table_name not in ALLOWED_TABLES:
        raise HTTPException(status_code=404, detail="Invalid table")

    with get_db() as conn:
        c = conn.cursor()
        c.execute(f"SELECT * FROM {table_name}")
        rows = [dict(r) for r in c.fetchall()]

        import csv
        import io
        from fastapi.responses import Response

        output = io.StringIO()
        if rows:
            writer = csv.DictWriter(output, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            for r in rows:
                if "password_hash" in r:
                    r["password_hash"] = "[PROTECTED]"
                writer.writerow(r)

        return Response(
            content=output.getvalue(),
            media_type="text/csv",
            headers={
                "Content-Disposition": f"attachment; filename={table_name}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
            }
        )

# ==============================================================================
# STATIC FILES & HOMEPAGE SERVING
# ==============================================================================

app.mount("/css", StaticFiles(directory="css"), name="css")
app.mount("/js", StaticFiles(directory="js"), name="js")
if os.path.exists("assets"):
    app.mount("/assets", StaticFiles(directory="assets"), name="assets")

@app.get("/")
def serve_index():
    return FileResponse("index.html")

@app.get("/{filename}")
@app.get("/{filename}.html")
def serve_html(filename: str):
    candidates = [f"{filename}.html", filename]
    for c in candidates:
        if os.path.exists(c) and os.path.isfile(c):
            return FileResponse(c)
    raise HTTPException(status_code=404, detail="Page not found")

@app.api_route("/{full_path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
async def catch_all_handler(request: Request, full_path: str):
    raise HTTPException(status_code=404, detail=f"Path '/{full_path}' not found")

if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run("main:app", host="0.0.0.0", port=port, reload=True)
