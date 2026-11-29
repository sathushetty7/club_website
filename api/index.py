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
    instead of falling back to /api/index.py or failing with 404.
    """
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            current_path = scope.get("path", "")
            headers = dict(scope.get("headers", []))

            # 1. Check if Vercel provided the original matched path
            raw_path = (
                headers.get(b"x-matched-path")
                or headers.get(b"x-forwarded-uri")
                or headers.get(b"x-vercel-matched-path")
                or headers.get(b"x-real-origin-path")
                or b""
            ).decode("utf-8", errors="ignore").split("?")[0]

            target = raw_path if (raw_path and raw_path.startswith("/api")) else current_path

            # 2. Strip /api/index.py prefix if Vercel routed to function filename
            if target.startswith("/api/index.py/"):
                target = "/api" + target[len("/api/index.py"):]
            elif target in ["/api/index.py", "/api/index", "/api/index/"]:
                target = "/api"

            # 3. Ensure API endpoints keep their /api prefix if stripped
            known_api_roots = [
                "/stats", "/events", "/hackathons", "/announcements",
                "/leaderboard", "/members", "/registrations", "/admin", "/auth"
            ]
            for root in known_api_roots:
                if target == root or target.startswith(f"{root}/"):
                    target = f"/api{target}"
                    break

            scope["path"] = target
            scope["raw_path"] = target.encode("utf-8")

        try:
            await self.app(scope, receive, send)
        except Exception as e:
            traceback.print_exc()
            raise e

app = VercelPathFixerMiddleware(fastapi_app)
