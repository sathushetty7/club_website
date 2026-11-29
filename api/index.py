import sys
import os
import traceback

# Add repository root to Python path so Vercel can locate main.py
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.append(ROOT_DIR)

from main import app as fastapi_app

class VercelPathFixerMiddleware:
    """
    ASGI middleware ensuring that Vercel internal routing correctly preserves
    the original API request path (e.g. /api/events, /api/auth/login)
    instead of falling back to /api/index.py.
    """
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            current_path = scope.get("path", "")
            # If Vercel rewrote the path to /api/index.py or prefixed it:
            if current_path.startswith("/api/index.py") or current_path in ["/api/index", "/api/index/", "/api/"]:
                headers = dict(scope.get("headers", []))
                raw_path = (
                    headers.get(b"x-matched-path")
                    or headers.get(b"x-forwarded-uri")
                    or headers.get(b"x-vercel-matched-path")
                    or b""
                ).decode("utf-8")
                
                if raw_path and raw_path.startswith("/api"):
                    clean_path = raw_path.split("?")[0]
                    scope["path"] = clean_path
                    scope["raw_path"] = clean_path.encode("utf-8")

        try:
            await self.app(scope, receive, send)
        except Exception as e:
            traceback.print_exc()
            raise e

app = VercelPathFixerMiddleware(fastapi_app)
