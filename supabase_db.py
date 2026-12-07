"""
ANALYTIX CLUB - LIGHTWEIGHT SUPABASE POSTGREST CLIENT
Uses standard `requests` (urllib3) instead of `httpx`/`supabase-py` so it runs
reliably inside Vercel Python serverless functions without `[Errno 16] Device or resource busy`.
"""

import os
import time
from typing import Optional, Dict, Any, List, Tuple
import requests


class SupabaseRestDB:
    def __init__(self, url: str = "", key: str = ""):
        self.url = (url or "").rstrip("/")
        self.key = key or ""
        self.session = requests.Session()
        self._cache = {"checked_at": 0.0, "status": "unconfigured", "detail": None}

    @property
    def configured(self) -> bool:
        return bool(self.url and self.key)

    def _headers(self, prefer: Optional[str] = None) -> Dict[str, str]:
        headers = {
            "apikey": self.key,
            "Authorization": f"Bearer {self.key}",
            "Content-Type": "application/json",
        }
        if prefer:
            headers["Prefer"] = prefer
        return headers

    def _endpoint(self, table: str) -> str:
        return f"{self.url}/rest/v1/{table}"

    def invalidate_cache(self):
        self._cache["checked_at"] = 0.0

    def health_check(self, force: bool = False) -> Tuple[str, Optional[str]]:
        if not self.configured:
            return "unconfigured", "Missing SUPABASE_URL or SUPABASE_KEY"

        now = time.time()
        if not force and (now - self._cache["checked_at"] < 20.0):
            return self._cache["status"], self._cache["detail"]

        try:
            resp = self.session.get(
                self._endpoint("users"),
                headers=self._headers(),
                params={"select": "id", "limit": "1"},
                timeout=4,
            )
            if resp.status_code == 200:
                status, detail = "connected", None
            elif resp.status_code == 540 or "Project paused" in resp.text:
                status, detail = "paused", "Supabase project is paused. Please resume it in the Supabase Dashboard."
            elif "no such host" in resp.text or "NXDOMAIN" in resp.text:
                status, detail = "paused", "Supabase project is unreachable/paused. Resume it at https://supabase.com/dashboard/project/xqvlzdndukbibndylzfw"
            elif resp.status_code == 404 or "PGRST205" in resp.text:
                status, detail = "tables_pending", "Supabase schema not initialized yet."
            else:
                status, detail = "error", f"HTTP {resp.status_code}: {resp.text[:200]}"
        except Exception as e:
            err = str(e)
            if "paused" in err.lower() or "540" in err:
                status, detail = "paused", "Supabase project is paused."
            elif "NameResolutionError" in err or "nodename" in err or "no such host" in err or "NXDOMAIN" in err:
                status, detail = "paused", "Supabase host unreachable (project may be paused in Supabase Dashboard)."
            else:
                status, detail = "error", err[:200]

        self._cache = {"checked_at": now, "status": status, "detail": detail}
        return status, detail

    def is_ready(self) -> bool:
        status, _ = self.health_check()
        return status == "connected"

    def select(
        self,
        table: str,
        params: Optional[Dict[str, str]] = None,
    ) -> Optional[List[Dict[str, Any]]]:
        if not self.is_ready():
            return None
        for attempt in range(2):
            try:
                resp = self.session.get(
                    self._endpoint(table),
                    headers=self._headers(),
                    params=params or {"select": "*"},
                    timeout=6,
                )
                if resp.status_code == 200:
                    return resp.json()
                if resp.status_code == 540:
                    self._cache = {"checked_at": time.time(), "status": "paused", "detail": resp.text}
                return None
            except Exception:
                if attempt == 0:
                    continue
                self.invalidate_cache()
                return None

    def select_one(
        self,
        table: str,
        filters: Dict[str, str],
        select: str = "*",
    ) -> Optional[Dict[str, Any]]:
        params = {"select": select, "limit": "1"}
        params.update(filters)
        rows = self.select(table, params)
        if rows and len(rows) > 0:
            return rows[0]
        return None

    def insert(
        self,
        table: str,
        data: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        if not self.is_ready():
            return None
        try:
            resp = self.session.post(
                self._endpoint(table),
                headers=self._headers(prefer="return=representation"),
                json=data,
                timeout=6,
            )
            if resp.status_code in (200, 201):
                rows = resp.json()
                return rows[0] if isinstance(rows, list) and rows else data
            print(f"[SupabaseRestDB] INSERT {table} failed ({resp.status_code}): {resp.text[:200]}")
            return None
        except Exception as e:
            print(f"[SupabaseRestDB] INSERT {table} exception: {e}")
            return None

    def upsert(
        self,
        table: str,
        data: Dict[str, Any],
        on_conflict: str = "id",
    ) -> Optional[Dict[str, Any]]:
        if not self.is_ready():
            return None
        try:
            resp = self.session.post(
                self._endpoint(table),
                headers=self._headers(prefer="resolution=merge-duplicates,return=representation"),
                params={"on_conflict": on_conflict},
                json=data,
                timeout=6,
            )
            if resp.status_code in (200, 201):
                rows = resp.json()
                return rows[0] if isinstance(rows, list) and rows else data
            print(f"[SupabaseRestDB] UPSERT {table} failed ({resp.status_code}): {resp.text[:200]}")
            return None
        except Exception as e:
            print(f"[SupabaseRestDB] UPSERT {table} exception: {e}")
            return None

    def update(
        self,
        table: str,
        filters: Dict[str, str],
        data: Dict[str, Any],
    ) -> Optional[List[Dict[str, Any]]]:
        if not self.is_ready():
            return None
        try:
            resp = self.session.patch(
                self._endpoint(table),
                headers=self._headers(prefer="return=representation"),
                params=filters,
                json=data,
                timeout=6,
            )
            if resp.status_code in (200, 204):
                return resp.json() if resp.text else []
            print(f"[SupabaseRestDB] UPDATE {table} failed ({resp.status_code}): {resp.text[:200]}")
            return None
        except Exception as e:
            print(f"[SupabaseRestDB] UPDATE {table} exception: {e}")
            return None

    def delete(
        self,
        table: str,
        filters: Dict[str, str],
    ) -> bool:
        if not self.is_ready():
            return False
        try:
            resp = self.session.delete(
                self._endpoint(table),
                headers=self._headers(),
                params=filters,
                timeout=6,
            )
            return resp.status_code in (200, 204)
        except Exception as e:
            print(f"[SupabaseRestDB] DELETE {table} exception: {e}")
            return False

    def count(
        self,
        table: str,
        filters: Optional[Dict[str, str]] = None,
    ) -> Optional[int]:
        if not self.is_ready():
            return None
        try:
            params = {"select": "id"}
            if filters:
                params.update(filters)
            headers = self._headers(prefer="count=exact")
            headers["Range"] = "0-0"
            resp = self.session.get(
                self._endpoint(table),
                headers=headers,
                params=params,
                timeout=6,
            )
            if resp.status_code in (200, 206):
                cr = resp.headers.get("Content-Range", "")
                if "/" in cr:
                    total = cr.split("/")[-1]
                    return int(total) if total.isdigit() else 0
                return len(resp.json())
            return None
        except Exception:
            return None
