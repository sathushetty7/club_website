"""
ANALYTIX CLUB - SUPABASE SYNC UTILITY
Syncs all club data (users, events, hackathons, announcements, registrations, activities)
from local SQLite (analytix.db) to Supabase Cloud PostgreSQL via PostgREST.
"""

import os
import sqlite3
from dotenv import load_dotenv
from supabase_db import SupabaseRestDB

load_dotenv()

SUPABASE_URL = os.environ.get("SUPABASE_URL", "")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "")
DB_FILE = os.path.join(os.path.dirname(__file__), "analytix.db")


def get_supabase_client() -> SupabaseRestDB:
    if not SUPABASE_URL or not SUPABASE_KEY:
        raise ValueError("SUPABASE_URL and SUPABASE_KEY must be set in your .env file")
    return SupabaseRestDB(SUPABASE_URL, SUPABASE_KEY)


def sync_data() -> bool:
    db = get_supabase_client()
    status_val, detail = db.health_check(force=True)
    if status_val != "connected":
        print(f"[!] Supabase status: {status_val} ({detail})")
        return False

    print("[+] All Supabase tables exist and are reachable!")

    if not os.path.exists(DB_FILE):
        print(f"[!] SQLite file {DB_FILE} not found.")
        return True

    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()

    for table, conflict_col in [
        ("users", "id"),
        ("events", "id"),
        ("hackathons", "id"),
        ("announcements", "id"),
        ("event_registrations", "id"),
    ]:
        c.execute(f"SELECT * FROM {table}")
        rows = [dict(row) for row in c.fetchall()]
        for r in rows:
            if table == "users" and r.get("team") not in ("Tech", "Design", "MOC", "POC", "None"):
                r["team"] = "Tech"
            if table == "hackathons":
                mode = (r.get("mode") or "hybrid").lower()
                r["mode"] = mode if mode in ("online", "in-person", "hybrid") else "hybrid"
            db.upsert(table, r, on_conflict=conflict_col)
        print(f"  [+] Synced {len(rows)} rows to {table}")

    conn.close()
    print("\n[SUCCESS] Supabase database sync completed!")
    return True


if __name__ == "__main__":
    sync_data()
