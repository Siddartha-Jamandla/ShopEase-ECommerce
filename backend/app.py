#!/usr/bin/env python3
"""
ShopEase E-Commerce - Full-stack backend (Python standard library only)
=======================================================================
REST API + SQLite database + static frontend hosting.

Run:        python3 backend/app.py            (from the repo root)
            python3 backend/app.py --port 8000

Then open:  http://localhost:8000/

Modules used (all stdlib): http.server, sqlite3, json, hashlib,
urllib, os, re, mimetypes, threading, datetime, secrets.
"""

import gzip
import hashlib
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from email.utils import formatdate, parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, unquote, quote

import error_bot  # local: automated error monitor + self-healing

# ---------------------------------------------------------------- paths

BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(BACKEND_DIR)          # repo root: serves the frontend
DB_PATH = os.path.join(BACKEND_DIR, "shopease.db")
SCHEMA_PATH = os.path.join(BACKEND_DIR, "schema.sql")

PORT = int(os.environ.get("PORT", os.environ.get("SHOPEASE_PORT", "8000")))
ADMIN_KEY = os.environ.get("SHOPEASE_ADMIN_KEY", "admin-secret-change-me")

# Shipping: free at/above ₹999, otherwise a flat ₹99 fee. The backend is
# the authority on the fee — the storefront previews the same rule, but
# checkout charges what the server computes, never the client’s number.
FREE_SHIPPING_THRESHOLD = 999
SHIPPING_FEE = 99

# Expected delivery: the order date + this many days. The server sets
# it at checkout and the success page / My Orders show it.
ESTIMATED_DELIVERY_DAYS = 4

# Largest JSON request body accepted (64 KiB). The biggest legitimate
# payload is an admin product write with a 10,000-character
# description, so this leaves generous headroom while stopping a
# client from making the server buffer an unbounded body.
MAX_JSON_BODY_BYTES = 64 * 1024

# ---------------------------------------------------------------- database

_db_lock = threading.Lock()


def get_db():
    """One connection per thread, guarded by a lock for writes."""
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _ensure_column(conn, table, column, column_ddl):
    """Idempotent migration: ADD COLUMN when an existing DB predates it.

    init_db() runs schema.sql (all CREATE TABLE IF NOT EXISTS) on every
    startup, but that never adds columns to tables created by older
    schema versions — this fills that gap.
    """
    cols = [r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column_ddl}")
        print(f"[shopease] migrated: added {table}.{column}")


def init_db():
    with _db_lock:
        conn = get_db()
        with open(SCHEMA_PATH, "r", encoding="utf-8") as f:
            conn.executescript(f.read())
        # Backfill columns for DBs created before they existed in schema.sql.
        _ensure_column(conn, "products", "stock", "stock INTEGER NOT NULL DEFAULT 0")
        _ensure_column(conn, "products", "brand", "brand TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "products", "old_price", "old_price REAL")
        _ensure_column(conn, "products", "rating", "rating REAL NOT NULL DEFAULT 0")
        _ensure_column(conn, "products", "reviews_count", "reviews_count INTEGER NOT NULL DEFAULT 0")
        _ensure_column(conn, "products", "badge", "badge TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "orders", "status", "status TEXT NOT NULL DEFAULT 'placed'")
        for _col in ("shipping_name", "shipping_address", "shipping_city",
                     "shipping_state", "shipping_pincode", "shipping_phone"):
            _ensure_column(conn, "orders", _col, f"{_col} TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "orders", "promo_code", "promo_code TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "orders", "discount_amount", "discount_amount REAL NOT NULL DEFAULT 0")
        _ensure_column(conn, "orders", "shipping_fee", "shipping_fee REAL NOT NULL DEFAULT 0")
        _ensure_column(conn, "orders", "delivery_notes", "delivery_notes TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "orders", "estimated_delivery", "estimated_delivery TEXT NOT NULL DEFAULT ''")
        _ensure_updated_at_column(conn)
        _backfill_status_history(conn)
        conn.commit()
        conn.close()
    print(f"[shopease] database ready at {DB_PATH}")
    try:
        error_bot.init_error_bot(DB_PATH)
    except Exception:
        pass


def _ensure_updated_at_column(conn):
    """Idempotent migration for orders.updated_at.

    SQLite forbids non-constant DEFAULTs in ALTER TABLE ADD COLUMN, so the
    column is added nullable and then backfilled from created_at.
    """
    cols = [r["name"] for r in conn.execute("PRAGMA table_info(orders)").fetchall()]
    if "updated_at" not in cols:
        conn.execute("ALTER TABLE orders ADD COLUMN updated_at TEXT")
        print("[shopease] migrated: added orders.updated_at")
    conn.execute("UPDATE orders SET updated_at = created_at WHERE updated_at IS NULL")


def _backfill_status_history(conn):
    """Seed order_status_history for orders that predate the table.

    Every order gets a 'placed' event at its created_at; orders whose current
    status differs also get an event for that status at updated_at.
    Runs once — skipped when the table already has rows.
    """
    n = conn.execute("SELECT COUNT(*) FROM order_status_history").fetchone()[0]
    if n:
        return
    for o in conn.execute(
            "SELECT id, status, created_at, COALESCE(updated_at, created_at) AS ts"
            " FROM orders").fetchall():
        conn.execute(
            "INSERT INTO order_status_history (order_id, status, changed_at)"
            " VALUES (?, 'placed', ?)", (o["id"], o["created_at"]))
        if o["status"] and o["status"] != "placed":
            conn.execute(
                "INSERT INTO order_status_history (order_id, status, changed_at)"
                " VALUES (?, ?, ?)", (o["id"], o["status"], o["ts"]))
    print("[shopease] backfilled order_status_history")


def _record_status_event(conn, order_id, status):
    """Append a status event and stamp orders.status/updated_at (call inside a
    transaction; the caller commits)."""
    conn.execute(
        "INSERT INTO order_status_history (order_id, status) VALUES (?, ?)",
        (order_id, status))
    conn.execute("UPDATE orders SET status = ?, updated_at = ? WHERE id = ?",
                 (status, utcnow(), order_id))


# ---------------------------------------------------------------- auth

SESSIONS = {}  # token -> user_id  (in-memory; a restart logs everyone out)

# Failed-login tracker: email -> {"failures": [epoch, ...], "locked_until": epoch}
# In-memory only (a restart clears it), like SESSIONS above.
_LOGIN_ATTEMPTS = {}
_LOGIN_LOCK = threading.Lock()
LOGIN_MAX_FAILURES = 5          # failures inside the window that trigger a lock
LOGIN_WINDOW_SECONDS = 15 * 60  # failures older than this stop counting
LOGIN_LOCK_SECONDS = 15 * 60    # how long a locked email is rejected with 429


def _login_is_locked(email):
    """True when the email is inside a 15-minute lockout.

    Also prunes failures older than the window, so an old burst of bad
    logins never locks the account forever.
    """
    now = time.time()
    with _LOGIN_LOCK:
        rec = _LOGIN_ATTEMPTS.get(email)
        if not rec:
            return False
        if rec["locked_until"] and now < rec["locked_until"]:
            return True
        rec["failures"] = [t for t in rec["failures"]
                           if now - t < LOGIN_WINDOW_SECONDS]
        return False


def _login_record_failure(email):
    """Count a failed attempt; lock the email once it hits the limit."""
    now = time.time()
    with _LOGIN_LOCK:
        rec = _LOGIN_ATTEMPTS.setdefault(email, {"failures": [], "locked_until": 0})
        rec["failures"] = [t for t in rec["failures"]
                           if now - t < LOGIN_WINDOW_SECONDS]
        rec["failures"].append(now)
        if len(rec["failures"]) >= LOGIN_MAX_FAILURES:
            rec["locked_until"] = now + LOGIN_LOCK_SECONDS


def _login_reset(email):
    """Clear the failure counter after a successful login."""
    with _LOGIN_LOCK:
        _LOGIN_ATTEMPTS.pop(email, None)


def hash_password(password):
    salt = secrets.token_hex(16)
    digest = hashlib.sha256((salt + password).encode("utf-8")).hexdigest()
    return f"{salt}${digest}"


def verify_password(password, stored):
    try:
        salt, digest = stored.split("$", 1)
    except ValueError:
        return False
    return secrets.compare_digest(
        hashlib.sha256((salt + password).encode("utf-8")).hexdigest(), digest
    )


def _admin_key_ok(key):
    """Timing-safe admin-key check.

    secrets.compare_digest takes the same time whatever the key's prefix,
    so a wrong key leaks nothing about how many leading characters match
    (a plain != comparison short-circuits on the first mismatch).
    """
    if not isinstance(key, str):
        return False
    return secrets.compare_digest(key, ADMIN_KEY)


def make_token(user_id):
    token = f"{user_id}:{secrets.token_hex(24)}"
    SESSIONS[token] = user_id
    return token


def auth_user(headers):
    """Return user_id for a valid 'Authorization: Bearer <token>' header, else None."""
    auth = headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return None
    token = auth[len("Bearer "):].strip()
    return SESSIONS.get(token)


# ---------------------------------------------------------------- helpers

def row_to_dict(row):
    return dict(row) if row is not None else None


def utcnow():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _like_escape(text: str) -> str:
    """Escape a user search term for a SQL LIKE pattern.

    `%` and `_` are wildcards in LIKE and backslash is the escape character,
    so a search for e.g. "100%" would otherwise match every product
    containing "100" plus anything. Escaping them makes the search
    literal; callers wrap the result in %...% and add ESCAPE backslash.
    """
    return (text.replace("\\", "\\\\")
                .replace("%", "\\%")
                .replace("_", "\\_"))


def _xml_escape(text: str) -> str:
    """Escape the five XML special characters (sitemap output)."""
    return (text.replace("&", "&amp;").replace("<", "&lt;")
                .replace(">", "&gt;").replace('"', "&quot;")
                .replace("'", "&apos;"))

class ApiError(Exception):
    def __init__(self, status, message, retry_after=None):
        super().__init__(message)
        self.status = status
        self.message = message
        # Seconds a rate-limited (429) client should wait before
        # retrying; sent as the Retry-After header when set.
        self.retry_after = retry_after


# ---------------------------------------------------------------- handler

class ShopEaseHandler(BaseHTTPRequestHandler):
    server_version = "ShopEase/1.0"

    # -- response helpers -------------------------------------------------

    def _gzip_if_accepted(self, body):
        """Return (body, gzipped?) — compress sizable text payloads
        when the client advertises gzip. Small bodies stay identity:
        gzip framing would cost more than it saves."""
        accept = self.headers.get("Accept-Encoding", "")
        if len(body) > 512 and "gzip" in accept.lower():
            return gzip.compress(body, compresslevel=6), True
        return body, False

    def _send_json(self, status, payload, retry_after=None):
        body, gzipped = self._gzip_if_accepted(
            json.dumps(payload).encode("utf-8"))
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        if gzipped:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(body)))
        if retry_after is not None:
            self.send_header("Retry-After", str(int(retry_after)))
        # API payloads are per-user / live data: never cache them.
        self.send_header("Cache-Control", "no-store")
        self._cors_headers()
        self._security_headers()
        self.end_headers()
        self.wfile.write(body)

    def _cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, X-Admin-Key")

    def _security_headers(self):
        # Sent on every response (JSON API, OPTIONS, static files,
        # 404 page): stop MIME sniffing, block framing by other
        # sites, trim referrer leakage, and switch off device APIs
        # the storefront never uses. No CSP: pages rely on inline
        # scripts/styles, so a strict policy would break them.
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("Referrer-Policy",
                         "strict-origin-when-cross-origin")
        self.send_header("Permissions-Policy",
                         "camera=(), microphone=(), geolocation=()")
        self.send_header("Strict-Transport-Security",
                         "max-age=31536000; includeSubDomains")
        # Inline scripts/styles are used, so script/style keep
        # 'unsafe-inline'; everything else is locked to self/https.
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' data: https://fonts.gstatic.com; img-src 'self' data: https:; connect-src 'self'; frame-ancestors 'self'; base-uri 'self'")

    def _ok(self, payload, status=200):
        self._send_json(status, {"ok": True, "data": payload})

    def _fail(self, status, message, retry_after=None):
        self._send_json(status, {"ok": False, "error": message},
                        retry_after=retry_after)

    def _read_json(self):
        """Parse the request body as a JSON object, with hard limits.

        A missing/empty body is {} (several endpoints treat every
        field as optional). A garbled or negative Content-Length, a
        body over MAX_JSON_BODY_BYTES (413), non-JSON bytes, and JSON
        that is not an object (list/string/number — every caller does
        body.get(...), which used to crash into a 500) are rejected
        with a clean 4xx instead.
        """
        raw_length = self.headers.get("Content-Length", "")
        try:
            length = int(raw_length) if raw_length else 0
        except ValueError:
            raise ApiError(400, "Invalid Content-Length header")
        if length < 0:
            raise ApiError(400, "Invalid Content-Length header")
        if length > MAX_JSON_BODY_BYTES:
            raise ApiError(413, "Request body too large")
        if length == 0:
            return {}
        try:
            parsed = json.loads(self.rfile.read(length).decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise ApiError(400, "Invalid JSON body")
        if not isinstance(parsed, dict):
            raise ApiError(400, "JSON body must be an object")
        return parsed

    def _require_auth(self):
        user_id = auth_user(self.headers)
        if user_id is None:
            raise ApiError(401, "Authentication required (send 'Authorization: Bearer <token>')")
        return user_id

    # -- routing -----------------------------------------------------------

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors_headers()
        self._security_headers()
        self.end_headers()


    def do_HEAD(self):
        # HEAD mirrors GET headers without a body (link checkers and
        # SiteScore use it; otherwise BaseHTTPRequestHandler -> 501).
        real_wfile = self.wfile
        captured = []
        class _Capture:
            def write(self, data):
                captured.append(data)
                return len(data)
            def flush(self):
                pass
        self.wfile = _Capture()
        try:
            self.do_GET()
        finally:
            self.wfile = real_wfile
        raw = b"".join(captured)
        head = raw.split(b"\r\n\r\n", 1)[0] + b"\r\n\r\n"
        real_wfile.write(head)
        real_wfile.flush()

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def _dispatch(self, method):
        try:
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            query = parse_qs(parsed.query)

            if path == "/api/health":
                info = {"status": "ok", "time": utcnow()}
                try:
                    info["error_bot"] = error_bot.health_status()
                except Exception:
                    pass
                return self._ok(info)

            if path == "/api/newsletter/subscribe" and method == "POST":
                return self._api_newsletter_subscribe()

            if path == "/api/contact" and method == "POST":
                return self._api_contact_create()

            if path == "/api/errors" and method == "GET":
                # admin-only: needs ?key=ADMIN_KEY or Authorization header
                key = query.get("key", [""])[0] or self.headers.get("X-Admin-Key", "")
                if not _admin_key_ok(key):
                    raise ApiError(403, "Forbidden")
                try:
                    errs = error_bot.get_recent_errors(20)
                except Exception:
                    errs = []
                return self._ok({"errors": errs})

            if path == "/api/admin/stats" and method == "GET":
                return self._api_admin_stats(query)

            if path == "/api/admin/low-stock" and method == "GET":
                return self._api_admin_low_stock(query)

            if path == "/api/products":
                if method == "GET":
                    return self._api_products_list(query)
                if method == "POST":
                    return self._api_products_create()
                raise ApiError(405, "Method not allowed")

            if path == "/api/products/suggest" and method == "GET":
                return self._api_products_suggest(query)

            m = re.fullmatch(r"/api/products/(\d+)/related", path)
            if m and method == "GET":
                return self._api_products_related(int(m.group(1)), query)

            m = re.fullmatch(r"/api/products/(\d+)/reviews", path)
            if m:
                product_id = int(m.group(1))
                if method == "GET":
                    return self._api_reviews_list(product_id, query)
                if method == "POST":
                    return self._api_review_create(product_id)
                if method == "PUT":
                    return self._api_review_update(product_id)
                if method == "DELETE":
                    return self._api_review_delete(product_id)
                raise ApiError(405, "Method not allowed")

            m = re.fullmatch(r"/api/products/(\d+)/notify-me", path)
            if m:
                if method == "POST":
                    return self._api_stock_notify(int(m.group(1)))
                raise ApiError(405, "Method not allowed")

            m = re.fullmatch(r"/api/products/(\d+)", path)
            if m:
                if method == "GET":
                    return self._api_product_get(int(m.group(1)))
                if method == "PUT":
                    return self._api_product_update(int(m.group(1)))
                if method == "DELETE":
                    return self._api_product_delete(int(m.group(1)))
                raise ApiError(405, "Method not allowed")

            if path == "/api/register" and method == "POST":
                return self._api_register()
            if path == "/api/login" and method == "POST":
                return self._api_login()

            if path == "/api/me":
                if method == "GET":
                    return self._api_profile_get()
                if method == "PUT":
                    return self._api_profile_update()
                raise ApiError(405, "Method not allowed")

            if path == "/api/me/change-password" and method == "POST":
                return self._api_change_password()

            if path == "/api/cart":
                if method == "GET":
                    return self._api_cart_get()
                if method == "POST":
                    return self._api_cart_add()
                raise ApiError(405, "Method not allowed")

            m = re.fullmatch(r"/api/cart/(\d+)", path)
            if m:
                item_id = int(m.group(1))
                if method == "PUT":
                    return self._api_cart_update(item_id)
                if method == "DELETE":
                    return self._api_cart_delete(item_id)
                raise ApiError(405, "Method not allowed")

            if path == "/api/checkout" and method == "POST":
                return self._api_checkout()

            if path == "/api/promo-codes/validate" and method == "POST":
                return self._api_promo_validate()

            if path == "/api/wishlist":
                if method == "GET":
                    return self._api_wishlist_list()
                if method == "POST":
                    return self._api_wishlist_add()
                raise ApiError(405, "Method not allowed")

            m = re.fullmatch(r"/api/wishlist/(\d+)", path)
            if m and method == "DELETE":
                return self._api_wishlist_remove(int(m.group(1)))

            if path == "/api/orders" and method == "GET":
                return self._api_orders_list(query)

            m = re.fullmatch(r"/api/orders/(\d+)", path)
            if m and method == "GET":
                return self._api_order_get(int(m.group(1)))

            m = re.fullmatch(r"/api/orders/(\d+)/cancel", path)
            if m:
                if method == "POST":
                    return self._api_order_cancel(int(m.group(1)))
                raise ApiError(405, "Method not allowed")

            m = re.fullmatch(r"/api/orders/(\d+)/timeline", path)
            if m:
                if method == "GET":
                    return self._api_order_timeline(int(m.group(1)))
                raise ApiError(405, "Method not allowed")

            m = re.fullmatch(r"/api/admin/orders/(\d+)/status", path)
            if m:
                if method == "PUT":
                    return self._api_admin_order_status(int(m.group(1)), query)
                raise ApiError(405, "Method not allowed")

            if path == "/api/admin/orders" and method == "GET":
                return self._api_admin_orders_list(query)

            m = re.fullmatch(r"/api/admin/orders/(\d+)", path)
            if m and method == "GET":
                return self._api_admin_order_get(int(m.group(1)), query)

            if path == "/api/admin/customers" and method == "GET":
                return self._api_admin_customers(query)

            if path == "/api/admin/revenue" and method == "GET":
                return self._api_admin_revenue(query)

            m = re.fullmatch(r"/api/admin/promo-codes/(\d+)", path)
            if m:
                if method == "DELETE":
                    return self._api_promo_delete(int(m.group(1)), query)
                raise ApiError(405, "Method not allowed")

            if path == "/api/admin/promo-codes":
                if method == "GET":
                    return self._api_promo_list(query)
                if method == "POST":
                    return self._api_promo_create(query)
                raise ApiError(405, "Method not allowed")

            if path == "/api/addresses":
                if method == "GET":
                    return self._api_addresses_list()
                if method == "POST":
                    return self._api_address_create()
                raise ApiError(405, "Method not allowed")

            m = re.fullmatch(r"/api/addresses/(\d+)", path)
            if m:
                if method == "DELETE":
                    return self._api_address_delete(int(m.group(1)))
                raise ApiError(405, "Method not allowed")

            if path.startswith("/api/"):
                raise ApiError(404, "Unknown API endpoint")

            if path == "/sitemap.xml" and method == "GET":
                return self._serve_sitemap()

            if method != "GET":
                raise ApiError(405, "Method not allowed")
            self._serve_static(path)

        except ApiError as e:
            self._fail(e.status, e.message, retry_after=e.retry_after)
        except BrokenPipeError:
            pass
        except Exception as e:  # error-bot: log + try self-heal, never leak tracebacks
            try:
                eid, fixed, action = error_bot.handle_exception(
                    e, path=self.path, method=method, reinit_db=init_db
                )
                print(f"[shopease] ERROR id={eid} fixed={fixed} {e!r} action={action}")
            except Exception:
                eid, fixed = 0, False
            msg = "Internal server error"
            if eid:
                msg += f" (ref #{eid})"
            if fixed:
                msg += " — auto-fix applied, please retry"
            self._fail(500, msg)

    # -- products ----------------------------------------------------------

    def _validate_product_fields(self, body, current):
        """Merge request body over the current product row and validate.

        Returns the merged field dict. Raises ApiError(400) on bad input.
        'current' is a dict of the existing product columns.
        """
        name = str(body.get("name", current.get("name", ""))).strip()
        description = str(body.get("description", current.get("description", "")))
        category = str(body.get("category", current.get("category", "general"))).strip() or "general"
        image_url = str(body.get("image_url", current.get("image_url", "")))
        if not name:
            raise ApiError(400, "Field 'name' is required and cannot be empty")
        if len(name) > 200:
            raise ApiError(400, "Field 'name' must be at most 200 characters")
        if len(description) > 10000:
            raise ApiError(400, "Field 'description' must be at most 10000 characters")
        if len(category) > 60:
            raise ApiError(400, "Field 'category' must be at most 60 characters")
        if len(image_url) > 2000:
            raise ApiError(400, "Field 'image_url' must be at most 2000 characters")
        if "price" in body or "price" not in current:
            try:
                price = float(body.get("price"))
            except (TypeError, ValueError):
                raise ApiError(400, "Field 'price' must be a number")
        else:
            price = current["price"]
        if price < 0:
            raise ApiError(400, "Field 'price' must be >= 0")
        if "stock" in body or "stock" not in current:
            try:
                stock = int(body.get("stock", 0))
            except (TypeError, ValueError):
                raise ApiError(400, "Field 'stock' must be an integer")
        else:
            stock = current["stock"]
        if stock < 0:
            raise ApiError(400, "Field 'stock' must be >= 0")
        return {
            "name": name, "description": description, "price": price,
            "category": category, "image_url": image_url, "stock": stock,
        }

    # Sort keys accepted by GET /api/products?sort=<key>. rating_* sorts use a
    # correlated subquery on the reviews table (unrated products sort last).
    _AVG_RATING_SQL = ("(SELECT AVG(rating) FROM reviews r"
                       " WHERE r.product_id = products.id)")
    _PRODUCT_SORTS = {
        "newest": "id DESC",
        "price_asc": "price ASC",
        "price_desc": "price DESC",
        "name_asc": "name COLLATE NOCASE ASC",
        "name_desc": "name COLLATE NOCASE DESC",
        "rating_desc": _AVG_RATING_SQL + " DESC",
        "rating_asc": _AVG_RATING_SQL + " IS NULL, " + _AVG_RATING_SQL + " ASC",
    }

    def _api_products_list(self, query):
        category = (query.get("category", [""])[0] or "").strip()
        # `q` is the documented param; `search` is kept as a legacy alias.
        search = (query.get("q", [""])[0] or query.get("search", [""])[0] or "").strip()
        sort = (query.get("sort", [""])[0] or "").strip().lower()
        page_raw = (query.get("page", [""])[0] or "").strip()
        per_page_raw = (query.get("per_page", [""])[0] or "").strip()
        paginate = bool(page_raw or per_page_raw or sort)

        if sort and sort not in self._PRODUCT_SORTS:
            raise ApiError(400, "Invalid 'sort'. Use one of: "
                               + ", ".join(sorted(self._PRODUCT_SORTS)))
        try:
            page = int(page_raw) if page_raw else 1
            per_page = int(per_page_raw) if per_page_raw else 20
        except ValueError:
            raise ApiError(400, "'page' and 'per_page' must be integers")
        if page < 1:
            raise ApiError(400, "'page' must be >= 1")
        if not 1 <= per_page <= 100:
            raise ApiError(400, "'per_page' must be between 1 and 100")
        min_price_raw = (query.get("min_price", [""])[0] or "").strip()
        max_price_raw = (query.get("max_price", [""])[0] or "").strip()
        try:
            min_price = float(min_price_raw) if min_price_raw else None
            max_price = float(max_price_raw) if max_price_raw else None
        except ValueError:
            raise ApiError(400, "'min_price' and 'max_price' must be numbers")
        if min_price is not None and min_price < 0:
            raise ApiError(400, "'min_price' must be >= 0")
        if max_price is not None and max_price < 0:
            raise ApiError(400, "'max_price' must be >= 0")
        if (min_price is not None and max_price is not None
                and min_price > max_price):
            raise ApiError(400, "'min_price' must not exceed 'max_price'")

        sql = "SELECT * FROM products"
        clauses, params = [], []
        if category:
            clauses.append("category = ?")
            params.append(category)
        if search:
            clauses.append("(name LIKE ? ESCAPE '\\' OR description LIKE ? ESCAPE '\\')")
            params += [f"%{_like_escape(search)}%", f"%{_like_escape(search)}%"]
        if min_price is not None:
            clauses.append("price >= ?")
            params.append(min_price)
        if max_price is not None:
            clauses.append("price <= ?")
            params.append(max_price)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        sql += where + " ORDER BY " + (self._PRODUCT_SORTS[sort] if sort else "id")

        with _db_lock:
            conn = get_db()
            if not paginate:
                # Backwards compatible: plain product array, as before.
                rows = conn.execute(sql, params).fetchall()
                conn.close()
                return self._ok([row_to_dict(r) for r in rows])
            total = conn.execute(
                "SELECT COUNT(*) FROM products" + where, params).fetchone()[0]
            offset = (page - 1) * per_page
            rows = conn.execute(
                sql + " LIMIT ? OFFSET ?", params + [per_page, offset]).fetchall()
            conn.close()
        total_pages = (total + per_page - 1) // per_page
        self._ok({"items": [row_to_dict(r) for r in rows], "page": page,
                  "per_page": per_page, "total": total,
                  "total_pages": total_pages})

    def _api_products_suggest(self, query):
        """Search suggestions for the header autocomplete.

        GET /api/products/suggest?q=<text>&limit=<1-8, default 5>
        returns a plain array of {id, name, price, image_url,
        category, stock}, ranked name-prefix first, then
        name-contains, then description-contains, in-stock
        before out-of-stock, then by name. An empty query
        returns [] (the frontend only calls with typed text).
        """
        q = (query.get("q", [""])[0] or "").strip()
        if not q:
            return self._ok([])
        limit_raw = (query.get("limit", [""])[0] or "").strip()
        try:
            limit = int(limit_raw) if limit_raw else 5
        except ValueError:
            raise ApiError(400, "'limit' must be an integer")
        if not 1 <= limit <= 8:
            raise ApiError(400, "'limit' must be between 1 and 8")
        prefix, contains = _like_escape(q) + "%", "%" + _like_escape(q) + "%"
        with _db_lock:
            conn = get_db()
            rows = conn.execute(
                """SELECT id, name, price, image_url, category, stock
                   FROM products
                   WHERE name LIKE ? ESCAPE '\\' COLLATE NOCASE
                      OR description LIKE ? ESCAPE '\\' COLLATE NOCASE
                   ORDER BY CASE
                       WHEN name LIKE ? ESCAPE '\\' COLLATE NOCASE THEN 0
                       WHEN name LIKE ? ESCAPE '\\' COLLATE NOCASE THEN 1
                       ELSE 2 END,
                       (stock <= 0), name COLLATE NOCASE ASC
                   LIMIT ?""",
                (contains, contains, prefix, contains, limit)).fetchall()
            conn.close()
        self._ok([row_to_dict(r) for r in rows])

    def _api_products_related(self, product_id, query):
        """Related products for the product-details page.

        GET /api/products/:id/related?limit=<1-8, default 4>
        Same category, excludes the product itself, in-stock first,
        then by rating desc, then name. 404 for an unknown product.
        """
        limit_raw = (query.get("limit", [""])[0] or "").strip()
        try:
            limit = int(limit_raw) if limit_raw else 4
        except ValueError:
            raise ApiError(400, "'limit' must be an integer")
        if not 1 <= limit <= 8:
            raise ApiError(400, "'limit' must be between 1 and 8")
        with _db_lock:
            conn = get_db()
            product = conn.execute(
                "SELECT id, category FROM products WHERE id = ?",
                (product_id,)).fetchone()
            if product is None:
                conn.close()
                raise ApiError(404, "Product not found")
            rows = conn.execute(
                """SELECT id, name, price, image_url, category, stock, rating
                   FROM products
                   WHERE category = ? AND id != ?
                   ORDER BY (stock <= 0), rating DESC, name COLLATE NOCASE ASC
                   LIMIT ?""",
                (product["category"], product_id, limit)).fetchall()
            conn.close()
        self._ok([row_to_dict(r) for r in rows])

    def _api_product_get(self, product_id):
        with _db_lock:
            row = get_db().execute(
                """SELECT p.*,
                          (SELECT ROUND(AVG(rating), 2) FROM reviews
                           WHERE product_id = p.id) AS average_rating,
                          (SELECT COUNT(*) FROM reviews
                           WHERE product_id = p.id) AS review_count
                   FROM products p WHERE p.id = ?""", (product_id,)).fetchone()
        if row is None:
            raise ApiError(404, "Product not found")
        self._ok(row_to_dict(row))

    def _api_products_create(self):
        if not _admin_key_ok(self.headers.get("X-Admin-Key", "")):
            raise ApiError(403, "Admin key required (X-Admin-Key header)")
        body = self._read_json()
        name = str(body.get("name", "")).strip()
        price = body.get("price")
        if not name:
            raise ApiError(400, "Field 'name' is required")
        try:
            price = float(price)
        except (TypeError, ValueError):
            raise ApiError(400, "Field 'price' must be a number")
        if price < 0:
            raise ApiError(400, "Field 'price' must be >= 0")
        description = str(body.get("description", ""))
        category = str(body.get("category", "general")).strip() or "general"
        image_url = str(body.get("image_url", ""))
        if len(name) > 200:
            raise ApiError(400, "Field 'name' must be at most 200 characters")
        if len(description) > 10000:
            raise ApiError(400, "Field 'description' must be at most 10000 characters")
        if len(category) > 60:
            raise ApiError(400, "Field 'category' must be at most 60 characters")
        if len(image_url) > 2000:
            raise ApiError(400, "Field 'image_url' must be at most 2000 characters")
        try:
            stock = int(body.get("stock", 0))
        except (TypeError, ValueError):
            raise ApiError(400, "Field 'stock' must be an integer")
        if stock < 0:
            raise ApiError(400, "Field 'stock' must be >= 0")
        with _db_lock:
            conn = get_db()
            cur = conn.execute(
                "INSERT INTO products (name, description, price, category, image_url, stock)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (name, description, price, category, image_url, stock),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM products WHERE id = ?", (cur.lastrowid,)).fetchone()
            conn.close()
        self._ok(row_to_dict(row), status=201)

    def _api_product_update(self, product_id):
        if not _admin_key_ok(self.headers.get("X-Admin-Key", "")):
            raise ApiError(403, "Admin key required (X-Admin-Key header)")
        body = self._read_json()
        with _db_lock:
            conn = get_db()
            row = conn.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
            conn.close()
        if row is None:
            raise ApiError(404, "Product not found")
        fields = self._validate_product_fields(body, row_to_dict(row))
        with _db_lock:
            conn = get_db()
            conn.execute(
                "UPDATE products SET name = ?, description = ?, price = ?,"
                " category = ?, image_url = ?, stock = ? WHERE id = ?",
                (fields["name"], fields["description"], fields["price"],
                 fields["category"], fields["image_url"], fields["stock"], product_id),
            )
            conn.commit()
            updated = row_to_dict(conn.execute(
                "SELECT * FROM products WHERE id = ?", (product_id,)).fetchone())
            conn.close()
        self._ok(updated)

    def _api_product_delete(self, product_id):
        if not _admin_key_ok(self.headers.get("X-Admin-Key", "")):
            raise ApiError(403, "Admin key required (X-Admin-Key header)")
        with _db_lock:
            conn = get_db()
            row = conn.execute(
                "SELECT id, name FROM products WHERE id = ?", (product_id,)).fetchone()
            if row is None:
                conn.close()
                raise ApiError(404, "Product not found")
            # Never delete a product that appears in a past order: the order
            # history (with its price snapshots) must stay intact.
            ordered = conn.execute(
                "SELECT 1 FROM order_items WHERE product_id = ? LIMIT 1",
                (product_id,)).fetchone()
            if ordered is not None:
                conn.close()
                raise ApiError(409, "Cannot delete: product is referenced in past orders")
            # cart_items cascade automatically (ON DELETE CASCADE in schema).
            try:
                conn.execute("DELETE FROM products WHERE id = ?", (product_id,))
                conn.commit()
            except sqlite3.IntegrityError:
                conn.close()
                raise ApiError(409, "Cannot delete: product is still referenced elsewhere")
            conn.close()
        self._ok({"deleted": True, "id": product_id, "name": row["name"]})

    # -- reviews -------------------------------------------------------------

    def _validate_review_fields(self, body):
        """Validate a review body. Returns {'rating','title','comment'}."""
        try:
            rating = int(body.get("rating"))
        except (TypeError, ValueError):
            raise ApiError(400, "Field 'rating' must be an integer from 1 to 5")
        if not 1 <= rating <= 5:
            raise ApiError(400, "Field 'rating' must be between 1 and 5")
        title = str(body.get("title", "")).strip()
        comment = str(body.get("comment", "")).strip()
        if len(title) > 120:
            raise ApiError(400, "Field 'title' must be at most 120 characters")
        if len(comment) > 2000:
            raise ApiError(400, "Field 'comment' must be at most 2000 characters")
        return {"rating": rating, "title": title, "comment": comment}

    def _require_product(self, conn, product_id):
        """Raise ApiError(404) when the product is missing (closes conn first)."""
        row = conn.execute("SELECT id FROM products WHERE id = ?",
                           (product_id,)).fetchone()
        if row is None:
            conn.close()
            raise ApiError(404, "Product not found")

    def _api_reviews_list(self, product_id, query):
        try:
            page = int((query.get("page", [""])[0] or "").strip() or 1)
            per_page = int((query.get("per_page", [""])[0] or "").strip() or 20)
        except ValueError:
            raise ApiError(400, "'page' and 'per_page' must be integers")
        if page < 1:
            raise ApiError(400, "'page' must be >= 1")
        if not 1 <= per_page <= 100:
            raise ApiError(400, "'per_page' must be between 1 and 100")
        with _db_lock:
            conn = get_db()
            if conn.execute("SELECT id FROM products WHERE id = ?",
                            (product_id,)).fetchone() is None:
                conn.close()
                raise ApiError(404, "Product not found")
            total = conn.execute("SELECT COUNT(*) FROM reviews WHERE product_id = ?",
                                 (product_id,)).fetchone()[0]
            rows = conn.execute(
                """SELECT r.id, r.user_id, r.product_id, r.rating, r.title,
                          r.comment, r.created_at, u.name AS user_name
                   FROM reviews r JOIN users u ON u.id = r.user_id
                   WHERE r.product_id = ? ORDER BY r.id DESC
                   LIMIT ? OFFSET ?""",
                (product_id, per_page, (page - 1) * per_page)).fetchall()
            avg = conn.execute("SELECT ROUND(AVG(rating), 2) FROM reviews"
                               " WHERE product_id = ?", (product_id,)).fetchone()[0]
            conn.close()
        self._ok({"items": [row_to_dict(r) for r in rows], "page": page,
                  "per_page": per_page, "total": total,
                  "total_pages": (total + per_page - 1) // per_page,
                  "average_rating": avg})

    def _api_review_create(self, product_id):
        user_id = self._require_auth()
        fields = self._validate_review_fields(self._read_json())
        with _db_lock:
            conn = get_db()
            self._require_product(conn, product_id)
            if conn.execute("SELECT id FROM reviews WHERE user_id = ? AND product_id = ?",
                            (user_id, product_id)).fetchone():
                conn.close()
                raise ApiError(409, "You have already reviewed this product"
                                    " (use PUT to update your review)")
            cur = conn.execute(
                "INSERT INTO reviews (user_id, product_id, rating, title, comment)"
                " VALUES (?, ?, ?, ?, ?)",
                (user_id, product_id, fields["rating"], fields["title"], fields["comment"]))
            conn.commit()
            row = conn.execute("SELECT * FROM reviews WHERE id = ?",
                               (cur.lastrowid,)).fetchone()
            conn.close()
        self._ok(row_to_dict(row), status=201)

    def _api_review_update(self, product_id):
        user_id = self._require_auth()
        fields = self._validate_review_fields(self._read_json())
        with _db_lock:
            conn = get_db()
            self._require_product(conn, product_id)
            cur = conn.execute(
                "UPDATE reviews SET rating = ?, title = ?, comment = ?"
                " WHERE user_id = ? AND product_id = ?",
                (fields["rating"], fields["title"], fields["comment"], user_id, product_id))
            conn.commit()
            row = conn.execute("SELECT * FROM reviews WHERE user_id = ? AND product_id = ?",
                               (user_id, product_id)).fetchone()
            conn.close()
        if row is None:
            raise ApiError(404, "Review not found (you have not reviewed this product)")
        self._ok(row_to_dict(row))

    def _api_review_delete(self, product_id):
        user_id = self._require_auth()
        with _db_lock:
            conn = get_db()
            cur = conn.execute("DELETE FROM reviews WHERE user_id = ? AND product_id = ?",
                               (user_id, product_id))
            conn.commit()
            conn.close()
        if cur.rowcount == 0:
            raise ApiError(404, "Review not found (you have not reviewed this product)")
        self._ok({"deleted": True})

    # -- wishlist ------------------------------------------------------------

    def _api_wishlist_list(self):
        user_id = self._require_auth()
        with _db_lock:
            rows = get_db().execute(
                """SELECT w.id, w.product_id, w.created_at AS added_at,
                          p.name, p.description, p.price, p.category,
                          p.image_url, p.stock,
                          (SELECT ROUND(AVG(rating), 2) FROM reviews
                           WHERE product_id = p.id) AS average_rating,
                          (SELECT COUNT(*) FROM reviews
                           WHERE product_id = p.id) AS review_count
                   FROM wishlist w JOIN products p ON p.id = w.product_id
                   WHERE w.user_id = ? ORDER BY w.id DESC""",
                (user_id,)).fetchall()
        self._ok([row_to_dict(r) for r in rows])

    def _api_wishlist_add(self):
        user_id = self._require_auth()
        body = self._read_json()
        try:
            product_id = int(body.get("product_id"))
        except (TypeError, ValueError):
            raise ApiError(400, "Field 'product_id' must be an integer")
        if product_id <= 0:
            raise ApiError(400, "Field 'product_id' must be a positive integer")
        with _db_lock:
            conn = get_db()
            self._require_product(conn, product_id)
            try:
                conn.execute(
                    "INSERT INTO wishlist (user_id, product_id) VALUES (?, ?)",
                    (user_id, product_id))
                conn.commit()
                added = True
                status = 201
            except sqlite3.IntegrityError:
                # Already wishlisted: idempotent, not an error.
                added = False
                status = 200
            row = conn.execute(
                """SELECT w.id, w.product_id, w.created_at AS added_at,
                          p.name, p.price, p.image_url, p.stock
                   FROM wishlist w JOIN products p ON p.id = w.product_id
                   WHERE w.user_id = ? AND w.product_id = ?""",
                (user_id, product_id)).fetchone()
            conn.close()
        item = row_to_dict(row)
        item["added"] = added
        self._ok(item, status=status)

    def _api_wishlist_remove(self, product_id):
        user_id = self._require_auth()
        with _db_lock:
            conn = get_db()
            cur = conn.execute(
                "DELETE FROM wishlist WHERE user_id = ? AND product_id = ?",
                (user_id, product_id))
            conn.commit()
            conn.close()
        if cur.rowcount == 0:
            raise ApiError(404, "Product is not in your wishlist")
        self._ok({"deleted": True, "product_id": product_id})

    # -- auth --------------------------------------------------------------

    def _api_register(self):
        body = self._read_json()
        name = str(body.get("name", "")).strip()
        email = str(body.get("email", "")).strip().lower()
        password = str(body.get("password", ""))
        if not name:
            raise ApiError(400, "Field 'name' is required")
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email or ""):
            raise ApiError(400, "A valid 'email' is required")
        if len(name) > 100:
            raise ApiError(400, "Field 'name' must be at most 100 characters")
        if len(password) < 6:
            raise ApiError(400, "Password must be at least 6 characters")
        if len(password) > 128:
            raise ApiError(400, "Password must be at most 128 characters")
        with _db_lock:
            conn = get_db()
            if conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone():
                conn.close()
                raise ApiError(409, "An account with this email already exists")
            cur = conn.execute(
                "INSERT INTO users (name, email, password_hash) VALUES (?, ?, ?)",
                (name, email, hash_password(password)),
            )
            conn.commit()
            user = row_to_dict(conn.execute(
                "SELECT id, name, email, created_at FROM users WHERE id = ?",
                (cur.lastrowid,)).fetchone())
            conn.close()
        token = make_token(user["id"])
        self._ok({"user": user, "token": token}, status=201)

    def _api_login(self):
        body = self._read_json()
        email = str(body.get("email", "")).strip().lower()
        password = str(body.get("password", ""))
        if not email or not password:
            raise ApiError(400, "Fields 'email' and 'password' are required")
        # Brute-force protection: 5 failures within 15 minutes locks the
        # email for 15 minutes (429). Checked before the password check, so
        # a locked account never reveals whether the email exists.
        if _login_is_locked(email):
            raise ApiError(429, "Too many failed login attempts. Try again in 15 minutes",
                           retry_after=LOGIN_LOCK_SECONDS)
        with _db_lock:
            conn = get_db()
            row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
            conn.close()
        if row is None or not verify_password(password, row["password_hash"]):
            # Same generic 401 whether the email exists or not, and failed
            # attempts count for unknown emails too — so the 429 gives
            # nothing away about which emails are registered.
            _login_record_failure(email)
            raise ApiError(401, "Invalid email or password")
        _login_reset(email)
        user = {"id": row["id"], "name": row["name"],
                "email": row["email"], "created_at": row["created_at"]}
        self._ok({"user": user, "token": make_token(user["id"])})

    # -- profile -----------------------------------------------------------

    def _api_profile_get(self):
        user_id = self._require_auth()
        with _db_lock:
            conn = get_db()
            user = row_to_dict(conn.execute(
                "SELECT id, name, email, created_at FROM users WHERE id = ?",
                (user_id,)).fetchone())
            conn.close()
        if user is None:
            raise ApiError(404, "User not found")
        self._ok({"user": user})

    def _api_profile_update(self):
        user_id = self._require_auth()
        body = self._read_json()
        name = str(body.get("name", "")).strip()
        email = str(body.get("email", "")).strip().lower()
        if not name:
            raise ApiError(400, "Field 'name' is required and cannot be empty")
        if len(name) > 100:
            raise ApiError(400, "Field 'name' must be at most 100 characters")
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email or ""):
            raise ApiError(400, "A valid 'email' is required")
        with _db_lock:
            conn = get_db()
            clash = conn.execute(
                "SELECT id FROM users WHERE email = ? AND id != ?",
                (email, user_id)).fetchone()
            if clash:
                conn.close()
                raise ApiError(409, "An account with this email already exists")
            conn.execute("UPDATE users SET name = ?, email = ? WHERE id = ?",
                         (name, email, user_id))
            conn.commit()
            user = row_to_dict(conn.execute(
                "SELECT id, name, email, created_at FROM users WHERE id = ?",
                (user_id,)).fetchone())
            conn.close()
        self._ok({"user": user})

    def _api_change_password(self):
        user_id = self._require_auth()
        body = self._read_json()
        current = str(body.get("current_password", ""))
        new = str(body.get("new_password", ""))
        if not current or not new:
            raise ApiError(400, "Fields 'current_password' and 'new_password' are required")
        if len(new) < 6:
            raise ApiError(400, "New password must be at least 6 characters")
        if len(new) > 128:
            raise ApiError(400, "New password must be at most 128 characters")
        with _db_lock:
            conn = get_db()
            row = conn.execute("SELECT password_hash FROM users WHERE id = ?",
                               (user_id,)).fetchone()
            if row is None or not verify_password(current, row["password_hash"]):
                conn.close()
                raise ApiError(401, "Current password is incorrect")
            conn.execute("UPDATE users SET password_hash = ? WHERE id = ?",
                         (hash_password(new), user_id))
            conn.commit()
            conn.close()
        self._ok({"message": "Password changed successfully"})

    # -- cart --------------------------------------------------------------

    def _cart_rows(self, conn, user_id):
        return conn.execute(
            """SELECT ci.id, ci.product_id, ci.quantity,
                      p.name, p.description, p.price, p.category, p.image_url, p.stock
               FROM cart_items ci JOIN products p ON p.id = ci.product_id
               WHERE ci.user_id = ? ORDER BY ci.id""",
            (user_id,)).fetchall()

    def _api_cart_get(self):
        user_id = self._require_auth()
        with _db_lock:
            conn = get_db()
            rows = self._cart_rows(conn, user_id)
            conn.close()
        items = [row_to_dict(r) for r in rows]
        total = sum(i["price"] * i["quantity"] for i in items)
        self._ok({"items": items, "total": round(total, 2), "count": len(items)})

    def _api_cart_add(self):
        user_id = self._require_auth()
        body = self._read_json()
        try:
            product_id = int(body.get("product_id"))
        except (TypeError, ValueError):
            raise ApiError(400, "Field 'product_id' must be an integer")
        if product_id <= 0:
            raise ApiError(400, "Field 'product_id' must be a positive integer")
        try:
            quantity = int(body.get("quantity", 1))
        except (TypeError, ValueError):
            raise ApiError(400, "Field 'quantity' must be an integer")
        if quantity <= 0:
            raise ApiError(400, "Field 'quantity' must be > 0")
        if quantity > 99:
            raise ApiError(400, "Field 'quantity' must be at most 99")
        with _db_lock:
            conn = get_db()
            product = conn.execute("SELECT id, stock FROM products WHERE id = ?",
                                   (product_id,)).fetchone()
            if product is None:
                conn.close()
                raise ApiError(404, "Product not found")
            existing = conn.execute(
                "SELECT id, quantity FROM cart_items WHERE user_id = ? AND product_id = ?",
                (user_id, product_id)).fetchone()
            new_qty = quantity + (existing["quantity"] if existing else 0)
            if new_qty > product["stock"]:
                conn.close()
                raise ApiError(400, f"Only {product['stock']} in stock")
            if existing:
                conn.execute("UPDATE cart_items SET quantity = ? WHERE id = ?",
                             (new_qty, existing["id"]))
                item_id = existing["id"]
            else:
                cur = conn.execute(
                    "INSERT INTO cart_items (user_id, product_id, quantity) VALUES (?, ?, ?)",
                    (user_id, product_id, quantity))
                item_id = cur.lastrowid
            conn.commit()
            row = conn.execute(
                """SELECT ci.id, ci.product_id, ci.quantity,
                          p.name, p.price, p.image_url
                   FROM cart_items ci JOIN products p ON p.id = ci.product_id
                   WHERE ci.id = ?""", (item_id,)).fetchone()
            conn.close()
        self._ok(row_to_dict(row), status=201)

    def _api_cart_update(self, item_id):
        user_id = self._require_auth()
        body = self._read_json()
        try:
            quantity = int(body.get("quantity"))
        except (TypeError, ValueError):
            raise ApiError(400, "Field 'quantity' must be an integer")
        if quantity > 99:
            raise ApiError(400, "Field 'quantity' must be at most 99")
        with _db_lock:
            conn = get_db()
            item = conn.execute(
                "SELECT ci.id, ci.product_id, p.stock FROM cart_items ci"
                " JOIN products p ON p.id = ci.product_id"
                " WHERE ci.id = ? AND ci.user_id = ?", (item_id, user_id)).fetchone()
            if item is None:
                conn.close()
                raise ApiError(404, "Cart item not found")
            if quantity <= 0:
                conn.execute("DELETE FROM cart_items WHERE id = ?", (item_id,))
                conn.commit()
                conn.close()
                return self._ok({"deleted": True})
            if quantity > item["stock"]:
                conn.close()
                raise ApiError(400, f"Only {item['stock']} in stock")
            conn.execute("UPDATE cart_items SET quantity = ? WHERE id = ?", (quantity, item_id))
            conn.commit()
            row = conn.execute(
                """SELECT ci.id, ci.product_id, ci.quantity,
                          p.name, p.price, p.image_url
                   FROM cart_items ci JOIN products p ON p.id = ci.product_id
                   WHERE ci.id = ?""", (item_id,)).fetchone()
            conn.close()
        self._ok(row_to_dict(row))

    def _api_cart_delete(self, item_id):
        user_id = self._require_auth()
        with _db_lock:
            conn = get_db()
            cur = conn.execute("DELETE FROM cart_items WHERE id = ? AND user_id = ?",
                               (item_id, user_id))
            conn.commit()
            conn.close()
        if cur.rowcount == 0:
            raise ApiError(404, "Cart item not found")
        self._ok({"deleted": True})

    # -- checkout & orders ---------------------------------------------------

    def _validate_delivery_notes(self, body):
        """Optional delivery instructions for the courier (max 500 chars).

        Returns the cleaned string ('' when absent). Non-string values and
        over-long notes are rejected, like every other checkout field.
        """
        notes = body.get("delivery_notes")
        if notes is None:
            return ""
        if not isinstance(notes, str):
            raise ApiError(400, "Field 'delivery_notes' must be a string")
        notes = notes.strip()
        if len(notes) > 500:
            raise ApiError(400, "Field 'delivery_notes' must be at most 500 characters")
        return notes

    def _validate_shipping(self, body):
        """Validate the optional `shipping` object from a checkout request.

        Returns a cleaned dict, or None when no shipping was sent (legacy
        checkouts without an address keep working). Raises ApiError(400).
        Phone accepts an optional +91/91 prefix; it is stored as 10 digits.
        """
        shipping = body.get("shipping")
        if shipping is None:
            return None
        if not isinstance(shipping, dict):
            raise ApiError(400, "Field 'shipping' must be an object")
        name = str(shipping.get("name", "")).strip()
        address = str(shipping.get("address", "")).strip()
        city = str(shipping.get("city", "")).strip()
        state = str(shipping.get("state", "")).strip()
        pincode = str(shipping.get("pincode", "")).strip()
        phone = re.sub(r"[\s\-]", "", str(shipping.get("phone", "")).strip())
        if phone.startswith("+91"):
            phone = phone[3:]
        elif phone.startswith("91") and len(phone) == 12:
            phone = phone[2:]
        if not name:
            raise ApiError(400, "Field 'shipping.name' is required")
        if len(name) > 100:
            raise ApiError(400, "Field 'shipping.name' must be at most 100 characters")
        if len(address) < 5:
            raise ApiError(400, "Field 'shipping.address' must be at least 5 characters")
        if len(address) > 500:
            raise ApiError(400, "Field 'shipping.address' must be at most 500 characters")
        if not city:
            raise ApiError(400, "Field 'shipping.city' is required")
        if len(city) > 60:
            raise ApiError(400, "Field 'shipping.city' must be at most 60 characters")
        if not state:
            raise ApiError(400, "Field 'shipping.state' is required")
        if len(state) > 60:
            raise ApiError(400, "Field 'shipping.state' must be at most 60 characters")
        if not re.fullmatch(r"\d{6}", pincode):
            raise ApiError(400, "Field 'shipping.pincode' must be a 6-digit PIN code")
        if not re.fullmatch(r"[6-9]\d{9}", phone):
            raise ApiError(400, "Field 'shipping.phone' must be a valid 10-digit mobile number")
        return {"name": name, "address": address, "city": city,
                "state": state, "pincode": pincode, "phone": phone}

    def _order_view(self, order, items_count=None):
        """Attach the persisted shipping address + order summary to an order
        dict. `shipping` is None when the order was placed without one."""
        has_shipping = any(order.get(f"shipping_{f}")
                           for f in ("name", "address", "city", "state",
                                     "pincode", "phone"))
        order["shipping"] = (
            {"name": order.get("shipping_name", ""),
             "address": order.get("shipping_address", ""),
             "city": order.get("shipping_city", ""),
             "state": order.get("shipping_state", ""),
             "pincode": order.get("shipping_pincode", ""),
             "phone": order.get("shipping_phone", "")}
            if has_shipping else None)
        order["summary"] = {"items_count": items_count if items_count is not None else 0,
                            "subtotal": round(order.get("total", 0)
                                            - order.get("shipping_fee", 0)
                                            + order.get("discount_amount", 0), 2),
                            "discount_amount": order.get("discount_amount", 0),
                            "shipping_fee": round(order.get("shipping_fee", 0), 2)}
        # Delivery instructions ride along with the order, like the
        # shipping snapshot above.
        order["delivery_notes"] = order.get("delivery_notes", "") or ""
        # Expected delivery date ("" for orders placed before this
        # field existed — the migration backfills the column).
        order["estimated_delivery"] = order.get("estimated_delivery", "") or ""
        return order

    def _api_checkout(self):
        user_id = self._require_auth()
        body = self._read_json()
        shipping = self._validate_shipping(body)
        delivery_notes = self._validate_delivery_notes(body)
        with _db_lock:
            conn = get_db()
            # A saved address can supply the shipping details; an explicit
            # `shipping` object wins when both are sent.
            try:
                address_shipping = self._resolve_checkout_address(conn, user_id, body)
            except ApiError:
                conn.close()
                raise
            # The storefront cart lives in the browser's localStorage, so a
            # checkout may carry its own explicit `items` list
            # [{product_id, quantity}]. Without one, the server-side cart
            # (used by the API client) is the source. Prices are always
            # snapshotted from the products table — never trusted from the
            # client.
            if "items" in body and body.get("items") is not None:
                items_arg = body.get("items")
                if not isinstance(items_arg, list) or not items_arg:
                    conn.close()
                    raise ApiError(400, "Field 'items' must be a non-empty list")
                rows = []
                for entry in items_arg:
                    if not isinstance(entry, dict):
                        conn.close()
                        raise ApiError(400, "Each item must be an object with product_id and quantity")
                    try:
                        product_id = int(entry.get("product_id"))
                    except (TypeError, ValueError):
                        conn.close()
                        raise ApiError(400, "Field 'product_id' must be an integer")
                    if product_id <= 0:
                        conn.close()
                        raise ApiError(400, "Field 'product_id' must be a positive integer")
                    try:
                        quantity = int(entry.get("quantity", 1))
                    except (TypeError, ValueError):
                        conn.close()
                        raise ApiError(400, "Field 'quantity' must be an integer")
                    if quantity <= 0 or quantity > 99:
                        conn.close()
                        raise ApiError(400, "Field 'quantity' must be between 1 and 99")
                    product = conn.execute(
                        "SELECT id, name, price, stock FROM products WHERE id = ?",
                        (product_id,)).fetchone()
                    if product is None:
                        conn.close()
                        raise ApiError(404, f"Product {product_id} not found")
                    if quantity > product["stock"]:
                        conn.close()
                        raise ApiError(400, f"Insufficient stock for '{product['name']}'")
                    rows.append({"product_id": product["id"], "quantity": quantity,
                                 "price": product["price"], "name": product["name"],
                                 "stock": product["stock"]})
            else:
                rows = self._cart_rows(conn, user_id)
                if not rows:
                    conn.close()
                    raise ApiError(400, "Cart is empty")
                for r in rows:
                    if r["quantity"] > r["stock"]:
                        conn.close()
                        raise ApiError(400, f"Insufficient stock for '{r['name']}'")
            subtotal = round(sum(r["price"] * r["quantity"] for r in rows), 2)
            # Optional promo code: validated against the subtotal; the
            # percentage discount comes off the total and the code + amount
            # are stored on the order (uses is incremented in the same
            # transaction, so a failed checkout never consumes a use).
            promo_code = body.get("promo_code")
            discount = 0.0
            applied_code = ""
            if promo_code:
                if not isinstance(promo_code, str):
                    conn.close()
                    raise ApiError(400, "Field 'promo_code' must be a string")
                _promo, discount = self._apply_promo_code(conn, promo_code, subtotal)
                applied_code = _promo["code"]
            # Shipping is charged by the server, never trusted from the
            # client: free at/above FREE_SHIPPING_THRESHOLD, otherwise the
            # flat SHIPPING_FEE. (The storefront previews the same rule;
            # before this change the server charged no delivery fee at
            # all while the page showed ₹99 below ₹999.)
            shipping_fee = 0 if subtotal == 0 or subtotal >= FREE_SHIPPING_THRESHOLD else SHIPPING_FEE
            total = round(subtotal + shipping_fee - discount, 2)
            # Expected delivery is decided by the server, never the
            # client: the order date + ESTIMATED_DELIVERY_DAYS.
            estimated_delivery = (datetime.now(timezone.utc)
                                + timedelta(days=ESTIMATED_DELIVERY_DAYS)).date().isoformat()
            ship = shipping or address_shipping or {}
            cur = conn.execute(
                "INSERT INTO orders (user_id, total, status, shipping_name,"
                " shipping_address, shipping_city, shipping_state,"
                " shipping_pincode, shipping_phone, promo_code, discount_amount,"
                " shipping_fee, delivery_notes, estimated_delivery)"
                " VALUES (?, ?, 'placed', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (user_id, total, ship.get("name", ""), ship.get("address", ""),
                 ship.get("city", ""), ship.get("state", ""),
                 ship.get("pincode", ""), ship.get("phone", ""),
                 applied_code, discount, shipping_fee, delivery_notes,
                 estimated_delivery))
            order_id = cur.lastrowid
            conn.execute(
                "INSERT INTO order_status_history (order_id, status) VALUES (?, 'placed')",
                (order_id,))
            for r in rows:
                conn.execute(
                    "INSERT INTO order_items (order_id, product_id, quantity, price)"
                    " VALUES (?, ?, ?, ?)",
                    (order_id, r["product_id"], r["quantity"], r["price"]))
                conn.execute("UPDATE products SET stock = stock - ? WHERE id = ?",
                             (r["quantity"], r["product_id"]))
            conn.execute("DELETE FROM cart_items WHERE user_id = ?", (user_id,))
            conn.commit()
            order = row_to_dict(conn.execute(
                "SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone())
            items = [row_to_dict(r) for r in conn.execute(
                """SELECT oi.id, oi.product_id, oi.quantity, oi.price, p.name, p.image_url
                   FROM order_items oi JOIN products p ON p.id = oi.product_id
                   WHERE oi.order_id = ?""", (order_id,)).fetchall()]
            conn.close()
        order["items"] = items
        self._ok(self._order_view(order, items_count=len(items)), status=201)

    def _api_orders_list(self, query):
        """The caller's orders, newest first.

        Filters: ?status=placed|shipped|delivered|cancelled. Pagination:
        ?page=&per_page= (per_page capped at 50). A plain request with no
        query params returns the plain order array, as before; any filter
        or pagination param switches to the paginated object
        {items, page, per_page, total, total_pages}.
        """
        user_id = self._require_auth()
        status = (query.get("status", [""])[0] or "").strip().lower()
        if status and status not in self._ORDER_STATUSES:
            raise ApiError(400, "Invalid 'status'. Use one of: "
                                + ", ".join(self._ORDER_STATUSES))
        page_raw = (query.get("page", [""])[0] or "").strip()
        per_page_raw = (query.get("per_page", [""])[0] or "").strip()
        paginate = bool(status or page_raw or per_page_raw)
        try:
            page = int(page_raw) if page_raw else 1
            per_page = int(per_page_raw) if per_page_raw else 20
        except ValueError:
            raise ApiError(400, "'page' and 'per_page' must be integers")
        if page < 1:
            raise ApiError(400, "'page' must be >= 1")
        if per_page < 1:
            raise ApiError(400, "'per_page' must be >= 1")
        per_page = min(per_page, 50)  # cap: never return more than 50 per page

        sql = """SELECT o.*, (SELECT COUNT(*) FROM order_items oi
                               WHERE oi.order_id = o.id) AS items_count
                   FROM orders o WHERE o.user_id = ?"""
        params = [user_id]
        if status:
            sql += " AND o.status = ?"
            params.append(status)
        sql += " ORDER BY o.id DESC"
        with _db_lock:
            conn = get_db()
            if not paginate:
                rows = conn.execute(sql, params).fetchall()
                conn.close()
                orders = []
                for r in rows:
                    d = row_to_dict(r)
                    orders.append(self._order_view(d, items_count=d.pop("items_count")))
                return self._ok(orders)
            total = conn.execute(
                "SELECT COUNT(*) FROM orders o WHERE o.user_id = ?"
                + (" AND o.status = ?" if status else ""),
                params).fetchone()[0]
            rows = conn.execute(sql + " LIMIT ? OFFSET ?",
                                params + [per_page, (page - 1) * per_page]).fetchall()
            conn.close()
        orders = []
        for r in rows:
            d = row_to_dict(r)
            orders.append(self._order_view(d, items_count=d.pop("items_count")))
        self._ok({"items": orders, "page": page, "per_page": per_page,
                  "total": total,
                  "total_pages": (total + per_page - 1) // per_page})

    def _api_order_get(self, order_id):
        user_id = self._require_auth()
        with _db_lock:
            conn = get_db()
            order = conn.execute("SELECT * FROM orders WHERE id = ? AND user_id = ?",
                                 (order_id, user_id)).fetchone()
            if order is None:
                conn.close()
                raise ApiError(404, "Order not found")
            items = [row_to_dict(r) for r in conn.execute(
                """SELECT oi.id, oi.product_id, oi.quantity, oi.price, p.name, p.image_url
                   FROM order_items oi JOIN products p ON p.id = oi.product_id
                   WHERE oi.order_id = ?""", (order_id,)).fetchall()]
            conn.close()
        data = row_to_dict(order)
        data["items"] = items
        self._ok(self._order_view(data, items_count=len(items)))

    def _api_order_cancel(self, order_id):
        """Cancel the caller's own order while it is still 'placed'.

        Restores product stock from the order's items and records a
        'cancelled' status event. 401 unauthenticated, 403 another user's
        order, 404 missing order, 409 already shipped/delivered/cancelled.
        """
        user_id = self._require_auth()
        with _db_lock:
            conn = get_db()
            order = conn.execute(
                "SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if order is None:
                conn.close()
                raise ApiError(404, "Order not found")
            if order["user_id"] != user_id:
                conn.close()
                raise ApiError(403, "Not your order")
            if order["status"] != "placed":
                conn.close()
                raise ApiError(
                    409, f"Order is already '{order['status']}' and cannot be cancelled")
            for it in conn.execute(
                    "SELECT product_id, quantity FROM order_items WHERE order_id = ?",
                    (order_id,)).fetchall():
                conn.execute("UPDATE products SET stock = stock + ? WHERE id = ?",
                             (it["quantity"], it["product_id"]))
            _record_status_event(conn, order_id, "cancelled")
            conn.commit()
            updated = row_to_dict(conn.execute(
                "SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone())
            items_count = conn.execute(
                "SELECT COUNT(*) FROM order_items WHERE order_id = ?",
                (order_id,)).fetchone()[0]
            conn.close()
        self._ok(self._order_view(updated, items_count=items_count))

    # Admin order statuses move forward only: placed -> shipped -> delivered,
    # or placed -> cancelled (which restores stock, like a customer cancel).
    _ORDER_TRANSITIONS = {
        "placed": {"shipped", "cancelled"},
        "shipped": {"delivered"},
        "delivered": set(),
        "cancelled": set(),
    }
    _ORDER_STATUSES = ("placed", "shipped", "delivered", "cancelled")

    def _api_admin_order_status(self, order_id, query):
        """Admin: move any order to its next status.

        Same key auth as /api/admin/stats: ?key=<ADMIN_KEY> or X-Admin-Key
        header. Body: {"status": "shipped" | "delivered" | "cancelled"}.
        400 unknown status value, 403 wrong/missing key, 404 missing order,
        409 illegal transition (e.g. placed -> delivered, or any move out of
        a delivered/cancelled order). A move to 'cancelled' restores product
        stock from the order's items, exactly like a customer cancel. Every
        move records an order_status_history event and stamps updated_at.
        """
        key = query.get("key", [""])[0] or self.headers.get("X-Admin-Key", "")
        if not _admin_key_ok(key):
            raise ApiError(403, "Forbidden")
        body = self._read_json()
        status = str(body.get("status", "")).strip().lower()
        if status not in self._ORDER_STATUSES:
            raise ApiError(
                400, "Field 'status' must be one of: "
                     + ", ".join(self._ORDER_STATUSES))
        with _db_lock:
            conn = get_db()
            order = conn.execute("SELECT * FROM orders WHERE id = ?",
                                 (order_id,)).fetchone()
            if order is None:
                conn.close()
                raise ApiError(404, "Order not found")
            current = order["status"]
            if status not in self._ORDER_TRANSITIONS.get(current, set()):
                conn.close()
                raise ApiError(
                    409, f"Cannot move order from '{current}' to '{status}'")
            if status == "cancelled":
                for it in conn.execute(
                        "SELECT product_id, quantity FROM order_items"
                        " WHERE order_id = ?", (order_id,)).fetchall():
                    conn.execute("UPDATE products SET stock = stock + ? WHERE id = ?",
                                 (it["quantity"], it["product_id"]))
            _record_status_event(conn, order_id, status)
            conn.commit()
            updated = row_to_dict(conn.execute(
                "SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone())
            items_count = conn.execute(
                "SELECT COUNT(*) FROM order_items WHERE order_id = ?",
                (order_id,)).fetchone()[0]
            conn.close()
        self._ok(self._order_view(updated, items_count=items_count))

    def _api_admin_orders_list(self, query):
        """Admin: every order, newest first, with the buyer's email.

        Filters: ?status=placed|shipped|delivered|cancelled (400 otherwise).
        Pagination: ?page=&per_page= (per_page capped at 50) — always the
        paginated object {items, page, per_page, total, total_pages}. Each
        item carries user_email, items_count, total and the shipping
        snapshot (via _order_view). Admin-key auth (?key= or X-Admin-Key).
        """
        self._require_admin_key(query)
        status = (query.get("status", [""])[0] or "").strip().lower()
        if status and status not in self._ORDER_STATUSES:
            raise ApiError(400, "Invalid 'status'. Use one of: "
                                + ", ".join(self._ORDER_STATUSES))
        page_raw = (query.get("page", [""])[0] or "").strip()
        per_page_raw = (query.get("per_page", [""])[0] or "").strip()
        try:
            page = int(page_raw) if page_raw else 1
            per_page = int(per_page_raw) if per_page_raw else 20
        except ValueError:
            raise ApiError(400, "'page' and 'per_page' must be integers")
        if page < 1:
            raise ApiError(400, "'page' must be >= 1")
        if per_page < 1:
            raise ApiError(400, "'per_page' must be >= 1")
        per_page = min(per_page, 50)  # cap: never return more than 50 per page

        sql = """SELECT o.*, u.email AS user_email,
                        (SELECT COUNT(*) FROM order_items oi
                         WHERE oi.order_id = o.id) AS items_count
                 FROM orders o JOIN users u ON u.id = o.user_id"""
        params = []
        if status:
            sql += " WHERE o.status = ?"
            params.append(status)
        sql += " ORDER BY o.id DESC"
        with _db_lock:
            conn = get_db()
            total = conn.execute(
                "SELECT COUNT(*) FROM orders o"
                + (" WHERE o.status = ?" if status else ""),
                params).fetchone()[0]
            rows = conn.execute(sql + " LIMIT ? OFFSET ?",
                                params + [per_page, (page - 1) * per_page]).fetchall()
            conn.close()
        orders = []
        for r in rows:
            d = row_to_dict(r)
            orders.append(self._order_view(d, items_count=d.pop("items_count")))
        self._ok({"items": orders, "page": page, "per_page": per_page,
                  "total": total,
                  "total_pages": (total + per_page - 1) // per_page})

    def _api_admin_order_get(self, order_id, query):
        """Admin: one order in full — items, customer and timeline.

        Admin-key auth (?key= or X-Admin-Key). 404 when the order does not
        exist. Returns the order (with shipping snapshot + summary) plus
        customer {id, name, email}, items [{product_id, name, image_url,
        quantity, price}] and timeline events (oldest first).
        """
        self._require_admin_key(query)
        with _db_lock:
            conn = get_db()
            row = conn.execute(
                """SELECT o.*, u.id AS customer_id, u.name AS customer_name,
                          u.email AS customer_email
                   FROM orders o JOIN users u ON u.id = o.user_id
                   WHERE o.id = ?""", (order_id,)).fetchone()
            if row is None:
                conn.close()
                raise ApiError(404, "Order not found")
            data = row_to_dict(row)
            items = [row_to_dict(r) for r in conn.execute(
                """SELECT oi.id, oi.product_id, oi.quantity, oi.price,
                          p.name, p.image_url
                   FROM order_items oi JOIN products p ON p.id = oi.product_id
                   WHERE oi.order_id = ?""", (order_id,)).fetchall()]
            events = [row_to_dict(r) for r in conn.execute(
                "SELECT status, changed_at FROM order_status_history"
                " WHERE order_id = ? ORDER BY id", (order_id,)).fetchall()]
            conn.close()
        customer = {"id": data.pop("customer_id"),
                    "name": data.pop("customer_name"),
                    "email": data.pop("customer_email")}
        data["customer"] = customer
        data["items"] = items
        data["timeline"] = events
        self._ok(self._order_view(data, items_count=len(items)))

    def _api_admin_customers(self, query):
        """Admin: every registered customer with order stats.

        Admin-key auth (?key= or X-Admin-Key). Filters: ?q= matches name or
        email (case-insensitive; `%` and `_` match literally, not as
        wildcards). Pagination: ?page=&per_page= (per_page
        capped at 50). Each customer carries order_count, total_spent (INR,
        non-cancelled orders only) and last_order_at (null when never
        ordered). Ordered by total spent, highest first.
        """
        self._require_admin_key(query)
        search = (query.get("q", [""])[0] or "").strip()
        page_raw = (query.get("page", [""])[0] or "").strip()
        per_page_raw = (query.get("per_page", [""])[0] or "").strip()
        try:
            page = int(page_raw) if page_raw else 1
            per_page = int(per_page_raw) if per_page_raw else 20
        except ValueError:
            raise ApiError(400, "'page' and 'per_page' must be integers")
        if page < 1:
            raise ApiError(400, "'page' must be >= 1")
        if per_page < 1:
            raise ApiError(400, "'per_page' must be >= 1")
        per_page = min(per_page, 50)
        where, params = "", []
        if search:
            where = " WHERE u.name LIKE ? ESCAPE '\\' OR u.email LIKE ? ESCAPE '\\'"
            params = [f"%{_like_escape(search)}%", f"%{_like_escape(search)}%"]
        base = """FROM users u
                  LEFT JOIN orders o
                    ON o.user_id = u.id AND o.status != 'cancelled'"""
        with _db_lock:
            conn = get_db()
            total = conn.execute(
                "SELECT COUNT(*) FROM users u" + where, params).fetchone()[0]
            rows = conn.execute(
                """SELECT u.id, u.name, u.email, u.created_at,
                          COUNT(o.id) AS order_count,
                          COALESCE(SUM(o.total), 0) AS total_spent,
                          MAX(o.created_at) AS last_order_at
                   """ + base + where +
                """ GROUP BY u.id
                    ORDER BY total_spent DESC, u.created_at DESC
                    LIMIT ? OFFSET ?""",
                params + [per_page, (page - 1) * per_page]).fetchall()
            conn.close()
        customers = []
        for r in rows:
            d = row_to_dict(r)
            d["total_spent"] = round(d["total_spent"] or 0, 2)
            customers.append(d)
        self._ok({"items": customers, "page": page, "per_page": per_page,
                  "total": total,
                  "total_pages": (total + per_page - 1) // per_page})

    def _api_admin_revenue(self, query):
        """Admin: revenue breakdown for the dashboard.

        Admin-key auth (?key= or X-Admin-Key). ?days= window (default 30,
        1-90). Returns by_day [{day, revenue, orders}] for each of the last
        N days (zero-filled), by_category [{category, revenue, orders}]
        over the same window, plus today and last-7-days totals. Only
        non-cancelled orders count as revenue.
        """
        self._require_admin_key(query)
        days_raw = (query.get("days", [""])[0] or "").strip()
        try:
            days = int(days_raw) if days_raw else 30
        except ValueError:
            raise ApiError(400, "'days' must be an integer")
        if not 1 <= days <= 90:
            raise ApiError(400, "'days' must be between 1 and 90")
        with _db_lock:
            conn = get_db()
            day_rows = conn.execute(
                """SELECT date(created_at) AS day,
                          COALESCE(SUM(total), 0) AS revenue,
                          COUNT(*) AS orders
                   FROM orders
                   WHERE status != 'cancelled'
                     AND date(created_at) >= date('now', ?)
                   GROUP BY day""", (f"-{days - 1} days",)).fetchall()
            cat_rows = conn.execute(
                """SELECT p.category AS category,
                          ROUND(SUM(oi.quantity * oi.price), 2) AS revenue,
                          COUNT(DISTINCT o.id) AS orders
                   FROM order_items oi
                   JOIN orders o ON o.id = oi.order_id
                   JOIN products p ON p.id = oi.product_id
                   WHERE o.status != 'cancelled'
                     AND date(o.created_at) >= date('now', ?)
                   GROUP BY p.category
                   ORDER BY revenue DESC""", (f"-{days - 1} days",)).fetchall()
            today = conn.execute(
                """SELECT COALESCE(SUM(total), 0) AS revenue, COUNT(*) AS orders
                   FROM orders
                   WHERE status != 'cancelled'
                     AND date(created_at) = date('now')""").fetchone()
            week = conn.execute(
                """SELECT COALESCE(SUM(total), 0) AS revenue, COUNT(*) AS orders
                   FROM orders
                   WHERE status != 'cancelled'
                     AND date(created_at) >= date('now', '-6 days')""").fetchone()
            conn.close()
        by_day_map = {r["day"]: {"day": r["day"],
                                 "revenue": round(r["revenue"] or 0, 2),
                                 "orders": r["orders"]} for r in day_rows}
        by_day = []
        for i in range(days - 1, -1, -1):
            day = (datetime.utcnow() - timedelta(days=i)).date().isoformat()
            by_day.append(by_day_map.get(day, {"day": day,
                                               "revenue": 0, "orders": 0}))
        self._ok({
            "days": days,
            "by_day": by_day,
            "by_category": [row_to_dict(r) for r in cat_rows],
            "today": {"revenue": round(today["revenue"] or 0, 2),
                      "orders": today["orders"]},
            "week": {"revenue": round(week["revenue"] or 0, 2),
                     "orders": week["orders"]},
        })

    def _api_promo_delete(self, promo_id, query):
        """Admin: deactivate (delete) a promo code by id.

        Admin-key auth (?key= or X-Admin-Key). 404 when the code does not
        exist. Deleted codes can no longer be used at checkout.
        """
        self._require_admin_key(query)
        with _db_lock:
            conn = get_db()
            row = conn.execute("SELECT * FROM promo_codes WHERE id = ?",
                               (promo_id,)).fetchone()
            if row is None:
                conn.close()
                raise ApiError(404, "Promo code not found")
            conn.execute("DELETE FROM promo_codes WHERE id = ?", (promo_id,))
            conn.commit()
            conn.close()
        self._ok({"deleted": promo_id, "code": row["code"]})

    def _api_order_timeline(self, order_id):
        """Status timeline for the caller's own order.

        Returns the current status, the recorded status events (oldest first)
        and the stage list placed → shipped → delivered (or placed →
        cancelled) with reached flags and timestamps. 401 unauthenticated,
        403 another user's order, 404 missing order.
        """
        user_id = self._require_auth()
        with _db_lock:
            conn = get_db()
            order = conn.execute(
                "SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if order is None:
                conn.close()
                raise ApiError(404, "Order not found")
            if order["user_id"] != user_id:
                conn.close()
                raise ApiError(403, "Not your order")
            events = [row_to_dict(r) for r in conn.execute(
                "SELECT status, changed_at FROM order_status_history"
                " WHERE order_id = ? ORDER BY id", (order_id,)).fetchall()]
            conn.close()
        current = order["status"]
        stages = (["placed", "cancelled"] if current == "cancelled"
                  else ["placed", "shipped", "delivered"])
        first_at = {}
        for e in events:
            first_at.setdefault(e["status"], e["changed_at"])
        self._ok({
            "order_id": order_id,
            "current_status": current,
            "events": events,
            "stages": [{"status": s, "reached": s in first_at,
                        "at": first_at.get(s)} for s in stages],
        })

    def _api_admin_stats(self, query):
        """Store-wide stats for the admin dashboard.

        Same key auth as /api/errors: ?key=<ADMIN_KEY> or X-Admin-Key header.
        Returns total revenue (non-cancelled orders), order counts by status,
        top 10 products by units sold (with gross revenue) and the user count.
        """
        key = query.get("key", [""])[0] or self.headers.get("X-Admin-Key", "")
        if not _admin_key_ok(key):
            raise ApiError(403, "Forbidden")
        with _db_lock:
            conn = get_db()
            total_revenue = conn.execute(
                "SELECT COALESCE(SUM(total), 0) FROM orders WHERE status != 'cancelled'"
            ).fetchone()[0]
            orders_by_status = {
                r["status"]: r["n"] for r in conn.execute(
                    "SELECT status, COUNT(*) AS n FROM orders GROUP BY status").fetchall()
            }
            top_products = [row_to_dict(r) for r in conn.execute(
                """SELECT p.id, p.name,
                          SUM(oi.quantity) AS units_sold,
                          ROUND(SUM(oi.quantity * oi.price), 2) AS gross_revenue
                   FROM order_items oi
                   JOIN orders o ON o.id = oi.order_id
                   JOIN products p ON p.id = oi.product_id
                   WHERE o.status != 'cancelled'
                   GROUP BY p.id, p.name
                   ORDER BY units_sold DESC
                   LIMIT 10""").fetchall()]
            user_count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            conn.close()
        self._ok({
            "total_revenue": round(total_revenue or 0, 2),
            "orders_by_status": orders_by_status,
            "top_products": top_products,
            "user_count": user_count,
        })

    def _api_admin_low_stock(self, query):
        """Products at or below a stock threshold, lowest stock first.

        Admin-key auth, same as /api/admin/stats: ?key=<ADMIN_KEY> or
        X-Admin-Key header. ?threshold= (default 5, 1-100). Returns
        {threshold, count, items: [{id, name, price, category, stock,
        image_url}]} — stock <= threshold, ordered by stock asc, then name.
        """
        self._require_admin_key(query)
        raw = (query.get("threshold", [""])[0] or "").strip()
        try:
            threshold = int(raw) if raw else 5
        except ValueError:
            raise ApiError(400, "'threshold' must be an integer")
        if not 1 <= threshold <= 100:
            raise ApiError(400, "'threshold' must be between 1 and 100")
        with _db_lock:
            conn = get_db()
            rows = conn.execute(
                "SELECT id, name, price, category, stock, image_url"
                " FROM products WHERE stock <= ? ORDER BY stock ASC, name ASC",
                (threshold,)).fetchall()
            conn.close()
        self._ok({"threshold": threshold, "count": len(rows),
                  "items": [row_to_dict(r) for r in rows]})

    # -- promo codes ---------------------------------------------------------

    def _require_admin_key(self, query):
        """Admin-key auth, same as /api/admin/stats: ?key=<ADMIN_KEY> or
        X-Admin-Key header. Raises ApiError(403) otherwise."""
        key = query.get("key", [""])[0] or self.headers.get("X-Admin-Key", "")
        if not _admin_key_ok(key):
            raise ApiError(403, "Forbidden")

    def _validate_promo_fields(self, body):
        """Validate a promo-code body. Returns the cleaned field dict.

        code: 3-30 chars, letters/digits/hyphen/underscore, stored upper-case.
        discount_percent: 1-90. min_order_amount: >= 0 (default 0).
        expires_at: optional ISO timestamp; a plain YYYY-MM-DD date means
        the end of that day. max_uses: optional int >= 1 (None = unlimited).
        """
        code = str(body.get("code", "")).strip().upper()
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9_\-]{2,29}", code):
            raise ApiError(400, "Field 'code' must be 3-30 characters"
                                " (letters, digits, hyphen, underscore)")
        try:
            discount_percent = float(body.get("discount_percent"))
        except (TypeError, ValueError):
            raise ApiError(400, "Field 'discount_percent' must be a number")
        if not 1 <= discount_percent <= 90:
            raise ApiError(400, "Field 'discount_percent' must be between 1 and 90")
        try:
            min_order_amount = float(body.get("min_order_amount", 0))
        except (TypeError, ValueError):
            raise ApiError(400, "Field 'min_order_amount' must be a number")
        if min_order_amount < 0:
            raise ApiError(400, "Field 'min_order_amount' must be >= 0")
        expires_at = body.get("expires_at")
        if expires_at is not None:
            expires_at = str(expires_at).strip()
            if not expires_at:
                expires_at = None
            elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", expires_at):
                expires_at += "T23:59:59Z"  # a date means the end of that day
            elif not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z",
                                  expires_at):
                raise ApiError(400, "Field 'expires_at' must be an ISO timestamp"
                                    " (YYYY-MM-DD or YYYY-MM-DDTHH:MM:SSZ)")
        max_uses = body.get("max_uses")
        if max_uses is not None:
            try:
                max_uses = int(max_uses)
            except (TypeError, ValueError):
                raise ApiError(400, "Field 'max_uses' must be an integer")
            if max_uses < 1:
                raise ApiError(400, "Field 'max_uses' must be >= 1")
        return {"code": code, "discount_percent": discount_percent,
                "min_order_amount": min_order_amount,
                "expires_at": expires_at, "max_uses": max_uses}

    def _api_promo_create(self, query):
        """Admin: create a promo code. 400 bad fields, 403 wrong/missing key,
        409 when the code already exists."""
        self._require_admin_key(query)
        fields = self._validate_promo_fields(self._read_json())
        with _db_lock:
            conn = get_db()
            try:
                cur = conn.execute(
                    "INSERT INTO promo_codes (code, discount_percent,"
                    " min_order_amount, expires_at, max_uses)"
                    " VALUES (?, ?, ?, ?, ?)",
                    (fields["code"], fields["discount_percent"],
                     fields["min_order_amount"], fields["expires_at"],
                     fields["max_uses"]))
                conn.commit()
            except sqlite3.IntegrityError:
                conn.close()
                raise ApiError(409, f"Promo code '{fields['code']}' already exists")
            row = conn.execute("SELECT * FROM promo_codes WHERE id = ?",
                               (cur.lastrowid,)).fetchone()
            conn.close()
        self._ok(row_to_dict(row), status=201)

    def _api_promo_list(self, query):
        """Admin: list all promo codes, newest first."""
        self._require_admin_key(query)
        with _db_lock:
            rows = get_db().execute(
                "SELECT * FROM promo_codes ORDER BY id DESC").fetchall()
        self._ok([row_to_dict(r) for r in rows])

    def _api_promo_validate(self):
        """Validate a promo code against a cart subtotal WITHOUT consuming
        a use: only a completed checkout increments `uses` (see
        _apply_promo_code), so merely checking a code never burns it.
        401 when not signed in; 400 when the code is unknown, expired,
        fully used, or the subtotal is below its minimum."""
        self._require_auth()
        body = self._read_json()
        code = body.get("code")
        if not isinstance(code, str) or not code.strip():
            raise ApiError(400, "Field 'code' is required")
        try:
            subtotal = float(body.get("subtotal", 0))
        except (TypeError, ValueError):
            raise ApiError(400, "Field 'subtotal' must be a number")
        if subtotal < 0:
            raise ApiError(400, "Field 'subtotal' must be >= 0")
        with _db_lock:
            conn = get_db()
            row = conn.execute("SELECT * FROM promo_codes WHERE code = ?",
                               (code.strip().upper(),)).fetchone()
            conn.close()
        if row is None:
            raise ApiError(400, f"Promo code '{code}' is not valid")
        if row["expires_at"] and row["expires_at"] < utcnow():
            raise ApiError(400, f"Promo code '{row['code']}' has expired")
        if row["max_uses"] is not None and row["uses"] >= row["max_uses"]:
            raise ApiError(400,
                           f"Promo code '{row['code']}' has reached its usage limit")
        if subtotal < row["min_order_amount"]:
            raise ApiError(400, "Promo code requires a minimum order of "
                                f"₹{row['min_order_amount']:g}")
        discount = round(subtotal * row["discount_percent"] / 100, 2)
        self._ok({"code": row["code"],
                  "discount_percent": row["discount_percent"],
                  "min_order_amount": row["min_order_amount"],
                  "subtotal": round(subtotal, 2),
                  "discount_amount": discount})

    def _apply_promo_code(self, conn, code, subtotal):
        """Validate a promo code against an order subtotal and return
        (promo_row, discount_amount). Raises ApiError(400) when the code is
        unknown, expired, fully used, or the subtotal is below its minimum.
        Call inside the checkout transaction; the caller commits (which also
        persists the incremented uses count)."""
        row = conn.execute("SELECT * FROM promo_codes WHERE code = ?",
                           (code.strip().upper(),)).fetchone()
        if row is None:
            raise ApiError(400, f"Promo code '{code}' is not valid")
        if row["expires_at"] and row["expires_at"] < utcnow():
            raise ApiError(400, f"Promo code '{row['code']}' has expired")
        if row["max_uses"] is not None and row["uses"] >= row["max_uses"]:
            raise ApiError(400, f"Promo code '{row['code']}' has reached its usage limit")
        if subtotal < row["min_order_amount"]:
            raise ApiError(400, "Promo code requires a minimum order of "
                                f"₹{row['min_order_amount']:g}")
        discount = round(subtotal * row["discount_percent"] / 100, 2)
        conn.execute("UPDATE promo_codes SET uses = uses + 1 WHERE id = ?",
                     (row["id"],))
        return row, discount

    # -- saved addresses -----------------------------------------------------

    def _validate_address_fields(self, body):
        """Validate a saved-address body. Returns the cleaned field dict."""
        label = str(body.get("label", "")).strip()
        full_name = str(body.get("full_name", "")).strip()
        address_line1 = str(body.get("address_line1", "")).strip()
        address_line2 = body.get("address_line2")
        address_line2 = "" if address_line2 is None else str(address_line2).strip()
        city = str(body.get("city", "")).strip()
        state = str(body.get("state", "")).strip()
        pincode = str(body.get("pincode", "")).strip()
        if not label:
            raise ApiError(400, "Field 'label' is required")
        if len(label) > 30:
            raise ApiError(400, "Field 'label' must be at most 30 characters")
        if not full_name:
            raise ApiError(400, "Field 'full_name' is required")
        if len(full_name) > 100:
            raise ApiError(400, "Field 'full_name' must be at most 100 characters")
        if len(address_line1) < 5:
            raise ApiError(400, "Field 'address_line1' must be at least 5 characters")
        if len(address_line1) > 500:
            raise ApiError(400, "Field 'address_line1' must be at most 500 characters")
        if len(address_line2) > 500:
            raise ApiError(400, "Field 'address_line2' must be at most 500 characters")
        if not city:
            raise ApiError(400, "Field 'city' is required")
        if len(city) > 60:
            raise ApiError(400, "Field 'city' must be at most 60 characters")
        if not state:
            raise ApiError(400, "Field 'state' is required")
        if len(state) > 60:
            raise ApiError(400, "Field 'state' must be at most 60 characters")
        if not re.fullmatch(r"\d{6}", pincode):
            raise ApiError(400, "Field 'pincode' must be a 6-digit PIN code")
        is_default = body.get("is_default", False)
        if isinstance(is_default, str):
            is_default = is_default.strip().lower() in ("1", "true", "yes")
        return {"label": label, "full_name": full_name,
                "address_line1": address_line1,
                "address_line2": address_line2 or None,
                "city": city, "state": state, "pincode": pincode,
                "is_default": bool(is_default)}

    def _api_addresses_list(self):
        """Your saved addresses, default first, then newest first."""
        user_id = self._require_auth()
        with _db_lock:
            rows = get_db().execute(
                "SELECT * FROM addresses WHERE user_id = ?"
                " ORDER BY is_default DESC, id DESC",
                (user_id,)).fetchall()
        self._ok([row_to_dict(r) for r in rows])

    def _api_address_create(self):
        """Save a new address. Setting is_default clears the default flag
        on your other addresses; your very first address becomes the
        default automatically."""
        user_id = self._require_auth()
        fields = self._validate_address_fields(self._read_json())
        with _db_lock:
            conn = get_db()
            existing = conn.execute(
                "SELECT COUNT(*) FROM addresses WHERE user_id = ?",
                (user_id,)).fetchone()[0]
            if fields["is_default"]:
                conn.execute("UPDATE addresses SET is_default = 0 WHERE user_id = ?",
                             (user_id,))
            elif existing == 0:
                fields["is_default"] = True  # first address is the default
            cur = conn.execute(
                "INSERT INTO addresses (user_id, label, full_name, address_line1,"
                " address_line2, city, state, pincode, is_default)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (user_id, fields["label"], fields["full_name"],
                 fields["address_line1"], fields["address_line2"],
                 fields["city"], fields["state"], fields["pincode"],
                 1 if fields["is_default"] else 0))
            conn.commit()
            row = conn.execute("SELECT * FROM addresses WHERE id = ?",
                               (cur.lastrowid,)).fetchone()
            conn.close()
        self._ok(row_to_dict(row), status=201)

    def _api_address_delete(self, address_id):
        """Delete one of your addresses. Deleting the default promotes your
        oldest remaining address to default. 403 for someone else's
        address, 404 when missing."""
        user_id = self._require_auth()
        with _db_lock:
            conn = get_db()
            row = conn.execute("SELECT * FROM addresses WHERE id = ?",
                               (address_id,)).fetchone()
            if row is None:
                conn.close()
                raise ApiError(404, "Address not found")
            if row["user_id"] != user_id:
                conn.close()
                raise ApiError(403, "Not your address")
            was_default = row["is_default"]
            conn.execute("DELETE FROM addresses WHERE id = ?", (address_id,))
            if was_default:
                nxt = conn.execute(
                    "SELECT id FROM addresses WHERE user_id = ? ORDER BY id LIMIT 1",
                    (user_id,)).fetchone()
                if nxt is not None:
                    conn.execute("UPDATE addresses SET is_default = 1 WHERE id = ?",
                                 (nxt["id"],))
            conn.commit()
            conn.close()
        self._ok({"deleted": True, "id": address_id})

    # -- customer communications --------------------------------------------

    def _api_newsletter_subscribe(self):
        """Store a newsletter subscriber. Re-submitting an address is safe
        and returns the same successful response, so the form remains friendly
        after a refresh or intermittent connection."""
        email = str(self._read_json().get("email", "")).strip().lower()
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email) or len(email) > 254:
            raise ApiError(400, "Please enter a valid email address")
        with _db_lock:
            conn = get_db()
            conn.execute("INSERT OR IGNORE INTO newsletter_subscribers (email) VALUES (?)",
                         (email,))
            conn.commit()
            conn.close()
        self._ok({"subscribed": True, "email": email}, status=201)

    def _api_stock_notify(self, product_id):
        """Register an email for a back-in-stock alert on one product.

        POST /api/products/:id/notify-me {"email": "..."} — no login
        needed (the alert is keyed by email, not by account).
        404 for an unknown product; 400 for a missing/invalid email, and
        400 when the product is in stock (there is nothing to wait for).
        Re-registering the same email+product is duplicate-safe: the
        UNIQUE(product_id, email) constraint plus INSERT OR IGNORE keeps
        a single row and the response reports already_registered=true.
        The alert list is never listed by any endpoint.
        """
        body = self._read_json()
        email = str(body.get("email", "") or "").strip().lower()
        if not email:
            raise ApiError(400, "Field 'email' is required")
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email) or len(email) > 254:
            raise ApiError(400, "Please enter a valid email address")
        with _db_lock:
            conn = get_db()
            product = conn.execute(
                "SELECT id, stock FROM products WHERE id = ?",
                (product_id,)).fetchone()
            if product is None:
                conn.close()
                raise ApiError(404, "Product not found")
            if product["stock"] is not None and int(product["stock"]) > 0:
                conn.close()
                raise ApiError(400, "Product is in stock — no notification needed")
            cur = conn.execute(
                "INSERT OR IGNORE INTO stock_alerts (product_id, email)"
                " VALUES (?, ?)", (product_id, email))
            conn.commit()
            conn.close()
        self._ok({"subscribed": True, "already_registered": cur.rowcount == 0,
                  "product_id": product_id, "email": email})

    def _api_contact_create(self):
        """Persist a validated customer-support request from contact.html."""
        body = self._read_json()
        name = str(body.get("name", "")).strip()
        email = str(body.get("email", "")).strip().lower()
        subject = str(body.get("subject", "")).strip()
        message = str(body.get("message", "")).strip()
        if not 2 <= len(name) <= 100:
            raise ApiError(400, "Name must be between 2 and 100 characters")
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email) or len(email) > 254:
            raise ApiError(400, "Please enter a valid email address")
        if not 3 <= len(subject) <= 160:
            raise ApiError(400, "Subject must be between 3 and 160 characters")
        if not 10 <= len(message) <= 5000:
            raise ApiError(400, "Message must be between 10 and 5000 characters")
        with _db_lock:
            conn = get_db()
            cur = conn.execute(
                "INSERT INTO contact_messages (name, email, subject, message)"
                " VALUES (?, ?, ?, ?)", (name, email, subject, message))
            conn.commit()
            message_id = cur.lastrowid
            conn.close()
        self._ok({"submitted": True, "id": message_id}, status=201)

    def _resolve_checkout_address(self, conn, user_id, body):
        """Resolve an optional checkout `address_id` to a shipping dict.

        Returns None when no address_id was sent. The address must exist
        (404) and belong to the caller (403). The saved address has no
        phone number, so shipping_phone is empty — send an explicit
        `shipping` object as well when a phone is needed.
        """
        address_id = body.get("address_id")
        if address_id is None:
            return None
        try:
            address_id = int(address_id)
        except (TypeError, ValueError):
            raise ApiError(400, "Field 'address_id' must be an integer")
        row = conn.execute("SELECT * FROM addresses WHERE id = ?",
                           (address_id,)).fetchone()
        if row is None:
            raise ApiError(404, "Address not found")
        if row["user_id"] != user_id:
            raise ApiError(403, "Not your address")
        address = row["address_line1"]
        if row["address_line2"]:
            address += ", " + row["address_line2"]
        return {"name": row["full_name"], "address": address,
                "city": row["city"], "state": row["state"],
                "pincode": row["pincode"], "phone": ""}

    # -- sitemap -------------------------------------------------------------

    def _serve_sitemap(self):
        """Dynamic sitemap.xml: static pages, categories, products.

        Absolute URLs are built from the request Host (plus
        X-Forwarded-Proto behind a proxy), so the same code is
        correct on localhost, PythonAnywhere, or any domain.
        """
        proto = (self.headers.get("X-Forwarded-Proto", "") or "http")
        proto = proto.split(",")[0].strip() or "http"
        host = self.headers.get("Host", "localhost")
        base = f"{proto}://{host}"
        pages = ["/", "/shop.html", "/categories.html", "/about.html",
                 "/contact.html", "/faq.html", "/terms.html",
                 "/privacy-policy.html"]
        urls = [(base + page, None) for page in pages]
        with _db_lock:
            conn = get_db()
            categories = [row[0] for row in conn.execute(
                "SELECT DISTINCT category FROM products "
                "ORDER BY category")]
            products = conn.execute(
                "SELECT id, created_at FROM products ORDER BY id"
            ).fetchall()
            conn.close()
        for category in categories:
            urls.append((f"{base}/shop.html?category={quote(category)}",
                         None))
        for row in products:
            lastmod = (row["created_at"] or "")[:10] or None
            urls.append((
                f"{base}/product-details.html?id={row['id']}", lastmod))
        lines = ['<?xml version="1.0" encoding="UTF-8"?>',
                 '<urlset xmlns="http://www.sitemaps.org/schemas/'
                 'sitemap/0.9">']
        for loc, lastmod in urls:
            lines.append("  <url>")
            lines.append(f"    <loc>{_xml_escape(loc)}</loc>")
            if lastmod:
                lines.append(f"    <lastmod>{lastmod}</lastmod>")
            lines.append("  </url>")
        lines.append("</urlset>")
        body = ("\n".join(lines) + "\n").encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/xml; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self._cors_headers()
        self._security_headers()
        self.end_headers()
        self.wfile.write(body)

    # -- static files ----------------------------------------------------------

    def _serve_static(self, path):
        rel = path.lstrip("/") or "index.html"
        if rel.endswith("/"):
            rel += "index.html"
        # prevent path traversal
        safe = os.path.normpath(rel)
        if safe.startswith("..") or os.path.isabs(safe):
            raise ApiError(403, "Forbidden")
        full = os.path.join(ROOT_DIR, safe)
        if os.path.isdir(full):
            full = os.path.join(full, "index.html")
        if not os.path.isfile(full):
            # Serve the branded 404 page when it exists.
            not_found = os.path.join(ROOT_DIR, "404.html")
            if os.path.isfile(not_found):
                with open(not_found, "rb") as f:
                    body = f.read()
                self.send_response(404)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self._cors_headers()
                self._security_headers()
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self._cors_headers()
            self._security_headers()
            self.end_headers()
            self.wfile.write(b"<h1>404 - Not Found</h1>")
            return
        ctype, _ = mimetypes.guess_type(full)
        stat = os.stat(full)
        etag = f'"{stat.st_mtime_ns:x}-{stat.st_size:x}"'
        ext = os.path.splitext(full)[1].lower()
        # HTML must revalidate so deploys show at once; assets get a
        # short shared cache and revalidate cheaply via the ETag.
        if ext in (".css", ".js", ".jpg", ".jpeg", ".png", ".gif",
                   ".svg", ".webp", ".ico", ".woff", ".woff2"):
            cache_control = "public, max-age=3600"
        else:
            cache_control = "no-cache"
        if self._not_modified(etag, stat.st_mtime):
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", cache_control)
            self._cors_headers()
            self._security_headers()
            self.end_headers()
            return
        with open(full, "rb") as f:
            body = f.read()
        # Compress text assets only; images/fonts are already dense.
        gzipped = False
        if ext in (".html", ".css", ".js", ".json", ".xml", ".txt",
                   ".svg", ".md"):
            body, gzipped = self._gzip_if_accepted(body)
        self.send_response(200)
        self.send_header("Content-Type", ctype or "application/octet-stream")
        if gzipped:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("ETag", etag)
        self.send_header("Last-Modified",
                         formatdate(stat.st_mtime, usegmt=True))
        self.send_header("Cache-Control", cache_control)
        self._cors_headers()
        self._security_headers()
        self.end_headers()
        self.wfile.write(body)

    def _not_modified(self, etag, mtime):
        """True when the client's cached copy is still current.

        If-None-Match wins when present (exact tag or '*'); otherwise
        fall back to If-Modified-Since at one-second precision, which
        is all an HTTP date can express. A garbled date is ignored.
        """
        inm = self.headers.get("If-None-Match", "")
        if inm:
            tags = [t.strip().removeprefix("W/") for t in inm.split(",")]
            return etag in tags or "*" in tags
        ims = self.headers.get("If-Modified-Since", "")
        if ims:
            try:
                since = parsedate_to_datetime(ims)
            except (TypeError, ValueError):
                return False
            if since is not None:
                if since.tzinfo is None:
                    since = since.replace(tzinfo=timezone.utc)
                return int(mtime) <= int(since.timestamp())
        return False

    # -- quieter logging --------------------------------------------------------

    def log_message(self, fmt, *args):
        if self.path == "/api/health":
            return
        print(f"[shopease] {self.address_string()} {self.command} {self.path}")


# ---------------------------------------------------------------- main

def main():
    import sys
    port = PORT
    for i, arg in enumerate(sys.argv):
        if arg == "--port" and i + 1 < len(sys.argv):
            port = int(sys.argv[i + 1])
    init_db()
    server = ThreadingHTTPServer(("127.0.0.1", port), ShopEaseHandler)
    print(f"[shopease] serving frontend from {ROOT_DIR}")
    print(f"[shopease] API + shop live at http://localhost:{port}/")
    print("[shopease] press Ctrl+C to stop")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[shopease] stopped")


if __name__ == "__main__":
    main()

