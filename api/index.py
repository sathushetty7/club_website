import sys
import os
import traceback
import urllib.parse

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
            query_string = scope.get("query_string", b"").decode("utf-8", errors="ignore")
            query_params = urllib.parse.parse_qs(query_string)

            # 1. Check if Vercel passed the original route via _route rewrite parameter
            if "_route" in query_params and query_params["_route"]:
                target = query_params["_route"][0].split("?")[0]
                # Clean _route from query string so endpoints don't see it
                remaining_params = {k: v for k, v in query_params.items() if k != "_route"}
                clean_query = urllib.parse.urlencode(remaining_params, doseq=True)
                scope["query_string"] = clean_query.encode("utf-8")
                scope["path"] = target
                scope["raw_path"] = target.encode("utf-8")
            elif current_path.startswith("/api/index.py"):
                # 2. Check if headers provided matched path
                headers = dict(scope.get("headers", []))
                raw_path = (
                    headers.get(b"x-matched-path")
                    or headers.get(b"x-forwarded-uri")
                    or headers.get(b"x-vercel-matched-path")
                    or headers.get(b"x-real-origin-path")
                    or b""
                ).decode("utf-8", errors="ignore").split("?")[0]

                if raw_path and raw_path.startswith("/api"):
                    scope["path"] = raw_path
                    scope["raw_path"] = raw_path.encode("utf-8")
                elif current_path.startswith("/api/index.py/"):
                    target = "/api" + current_path[len("/api/index.py"):]
                    scope["path"] = target
                    scope["raw_path"] = target.encode("utf-8")

        try:
            await self.app(scope, receive, send)
        except Exception as e:
            traceback.print_exc()
            raise e

app = VercelPathFixerMiddleware(fastapi_app)
