import argparse
import getpass
import hashlib
import hmac
import os
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse

COOKIE_NAME = "ps_session"
SESSION_SECONDS = 12 * 60 * 60
FAILURE_WINDOW = 15 * 60
MAX_FAILURES = 5


@contextmanager
def _db(path: Path):
    with closing(sqlite3.connect(path)) as conn:
        conn.row_factory = sqlite3.Row
        with conn:
            yield conn


def _password_hash(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)


def _validate_password(password: str) -> None:
    if len(password) < 12 or len(password.encode("utf-8")) > 1024:
        raise ValueError("Administrator password must be at least 12 characters and at most 1024 UTF-8 bytes.")


def initialize(path: Path) -> None:
    with _db(path) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS auth_admin (id INTEGER PRIMARY KEY CHECK(id=1), username TEXT NOT NULL, salt BLOB NOT NULL, password_hash BLOB NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS auth_sessions (token_hash TEXT PRIMARY KEY, expires_at REAL NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS auth_failures (client TEXT NOT NULL, occurred_at REAL NOT NULL)")
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM auth_admin WHERE id=1").fetchone():
            return
        password = os.environ.get("PS_ADMIN_PASSWORD", "")
        password_file = os.environ.get("PS_ADMIN_PASSWORD_FILE", "")
        if password and password_file:
            raise RuntimeError("Set only one of PS_ADMIN_PASSWORD and PS_ADMIN_PASSWORD_FILE.")
        if password_file:
            password = Path(password_file).read_text(encoding="utf-8").rstrip("\r\n")
        if not password:
            raise RuntimeError("Set PS_ADMIN_PASSWORD or PS_ADMIN_PASSWORD_FILE to initialize the administrator account.")
        _validate_password(password)
        username = os.environ.get("PS_ADMIN_USERNAME", "admin").strip()
        if not username or len(username) > 120:
            raise ValueError("Administrator username must contain 1 to 120 characters.")
        salt = secrets.token_bytes(16)
        conn.execute("INSERT INTO auth_admin VALUES (1, ?, ?, ?)", (username, salt, _password_hash(password, salt)))


def authenticate(path: Path, username: str, password: str, client: str) -> tuple[str | None, bool]:
    now = time.time()
    with _db(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM auth_failures WHERE occurred_at < ?", (now - FAILURE_WINDOW,))
        failures = conn.execute("SELECT COUNT(*) FROM auth_failures WHERE client=?", (client,)).fetchone()[0]
        if failures >= MAX_FAILURES:
            return None, True
        admin = conn.execute("SELECT username, salt, password_hash FROM auth_admin WHERE id=1").fetchone()
        if admin is None:
            raise RuntimeError("Administrator account is not initialized.")
        valid = len(password.encode("utf-8")) <= 1024 and hmac.compare_digest(
            _password_hash(password, admin["salt"]), admin["password_hash"]
        )
        if not valid or not hmac.compare_digest(username.encode("utf-8"), admin["username"].encode("utf-8")):
            conn.execute("INSERT INTO auth_failures VALUES (?, ?)", (client, now))
            return None, False
        conn.execute("DELETE FROM auth_failures WHERE client=?", (client,))
        conn.execute("DELETE FROM auth_sessions WHERE expires_at <= ?", (now,))
        token = secrets.token_urlsafe(32)
        conn.execute("INSERT INTO auth_sessions VALUES (?, ?)", (hashlib.sha256(token.encode()).hexdigest(), now + SESSION_SECONDS))
        return token, False


def valid_session(path: Path, token: str) -> bool:
    if not token or len(token) > 128:
        return False
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with _db(path) as conn:
        return conn.execute("SELECT 1 FROM auth_sessions WHERE token_hash=? AND expires_at>?", (digest, time.time())).fetchone() is not None


def revoke_session(path: Path, token: str) -> None:
    with _db(path) as conn:
        conn.execute("DELETE FROM auth_sessions WHERE token_hash=?", (hashlib.sha256(token.encode("utf-8")).hexdigest(),))


def reset_password(path: Path, password: str) -> None:
    _validate_password(password)
    if not path.is_file():
        raise FileNotFoundError("Application database does not exist.")
    with _db(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        salt = secrets.token_bytes(16)
        cursor = conn.execute("UPDATE auth_admin SET salt=?, password_hash=? WHERE id=1", (salt, _password_hash(password, salt)))
        if cursor.rowcount != 1:
            raise RuntimeError("Administrator account is not initialized.")
        conn.execute("DELETE FROM auth_sessions")
        conn.execute("DELETE FROM auth_failures")


class AuthMiddleware:
    def __init__(self, app, db_path):
        self.app = app
        self.db_path = db_path

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        original_send = send

        async def send_with_security_headers(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.extend([
                    (b"cache-control", b"no-store"),
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"no-referrer"),
                ])
                message = {**message, "headers": headers}
            await original_send(message)

        send = send_with_security_headers
        request = Request(scope)
        path = request.url.path
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            try:
                parsed = urlsplit(origin) if origin else None
            except ValueError:
                await JSONResponse({"detail": "Invalid origin."}, status_code=403)(scope, receive, send)
                return
            expected_scheme = "https" if os.environ.get("PS_SECURE_COOKIES", "").lower() == "true" else request.url.scheme
            if parsed and (parsed.scheme != expected_scheme or parsed.netloc.lower() != request.headers.get("host", "").lower()
                           or parsed.path or parsed.query or parsed.fragment or parsed.username or parsed.password):
                await JSONResponse({"detail": "Cross-origin request rejected."}, status_code=403)(scope, receive, send)
                return
            if request.method in ("POST", "PUT", "PATCH"):
                content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                has_body = request.headers.get("content-length", "0") != "0" or bool(request.headers.get("transfer-encoding"))
                if (content_type and content_type != "application/json") or (has_body and not content_type):
                    await JSONResponse({"detail": "JSON content type required."}, status_code=415)(scope, receive, send)
                    return
        public = (path == "/login" and request.method in ("GET", "HEAD")) or (path == "/api/auth/login" and request.method == "POST") or (path == "/api/health" and request.method in ("GET", "HEAD"))
        if not public and not valid_session(self.db_path(), request.cookies.get(COOKIE_NAME, "")):
            response = JSONResponse({"detail": "Authentication required."}, status_code=401) if path.startswith("/api/") else RedirectResponse("/login", status_code=303)
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage the Playbook Studio administrator account.")
    parser.add_argument("command", choices=["reset"])
    parser.parse_args()
    password = getpass.getpass("New administrator password: ")
    if password != getpass.getpass("Confirm password: "):
        raise SystemExit("Passwords do not match.")
    try:
        reset_password(Path(os.environ.get("PS_DATA_DIR", "/data")) / "studio.db", password)
    except (ValueError, OSError, sqlite3.Error, RuntimeError) as exc:
        raise SystemExit(str(exc)) from exc
    print("Administrator password reset; existing sessions were revoked.")


if __name__ == "__main__":
    main()
