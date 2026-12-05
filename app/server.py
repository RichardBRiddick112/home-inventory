"""Home Inventory: a tiny self-hosted app for tracking what is where.

Rooms > Bins > Items (items can also sit directly in a room).
Python standard library only: http.server + sqlite3.
"""
import json
import os
import sqlite3
import threading
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

DATA_DIR = os.environ.get("DATA_DIR", "/data")
DB_PATH = os.path.join(DATA_DIR, "inventory.db")
PORT = int(os.environ.get("PORT", "8080"))
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")

_lock = threading.Lock()


def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    os.makedirs(DATA_DIR, exist_ok=True)
    with db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS rooms (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS bins (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                room_id INTEGER NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
                name TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                room_id INTEGER NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
                bin_id INTEGER REFERENCES bins(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                quantity INTEGER NOT NULL DEFAULT 1,
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX IF NOT EXISTS idx_bins_room ON bins(room_id);
            CREATE INDEX IF NOT EXISTS idx_items_room ON items(room_id);
            CREATE INDEX IF NOT EXISTS idx_items_bin ON items(bin_id);
            """
        )


ITEM_SELECT = """
    SELECT i.id, i.name, i.quantity, i.notes, i.room_id, i.bin_id,
           r.name AS room_name, b.name AS bin_name
    FROM items i
    JOIN rooms r ON r.id = i.room_id
    LEFT JOIN bins b ON b.id = i.bin_id
"""


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def clean_name(body, field="name"):
    name = str(body.get(field) or "").strip()
    if not name:
        raise ApiError(400, f"'{field}' is required")
    return name[:200]


def to_int(value, field):
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ApiError(400, f"'{field}' must be a number")


def resolve_location(conn, room_id, bin_id):
    """Validate a room/bin pair. If a bin is given, its room wins."""
    if bin_id not in (None, ""):
        b = conn.execute("SELECT id, room_id FROM bins WHERE id=?", (to_int(bin_id, "bin_id"),)).fetchone()
        if not b:
            raise ApiError(404, "Bin not found")
        return b["room_id"], b["id"]
    if room_id in (None, ""):
        raise ApiError(400, "'room_id' or 'bin_id' is required")
    r = conn.execute("SELECT id FROM rooms WHERE id=?", (to_int(room_id, "room_id"),)).fetchone()
    if not r:
        raise ApiError(404, "Room not found")
    return r["id"], None


def row(r):
    return dict(r) if r else None


# ---------- API handlers ----------

def list_rooms(conn, q, body):
    rows = conn.execute(
        """
        SELECT r.id, r.name,
               (SELECT COUNT(*) FROM bins b WHERE b.room_id = r.id) AS bin_count,
               (SELECT COUNT(*) FROM items i WHERE i.room_id = r.id) AS item_count
        FROM rooms r ORDER BY r.name COLLATE NOCASE
        """
    ).fetchall()
    return [dict(r) for r in rows]


def create_room(conn, q, body):
    cur = conn.execute("INSERT INTO rooms(name) VALUES (?)", (clean_name(body),))
    return row(conn.execute("SELECT * FROM rooms WHERE id=?", (cur.lastrowid,)).fetchone())


def get_room(conn, q, body, room_id):
    room = conn.execute("SELECT * FROM rooms WHERE id=?", (room_id,)).fetchone()
    if not room:
        raise ApiError(404, "Room not found")
    bins = conn.execute(
        """
        SELECT b.id, b.name, b.room_id,
               (SELECT COUNT(*) FROM items i WHERE i.bin_id = b.id) AS item_count
        FROM bins b WHERE b.room_id=? ORDER BY b.name COLLATE NOCASE
        """,
        (room_id,),
    ).fetchall()
    bins = [dict(b) for b in bins]
    for b in bins:  # each bin's items, so the room page can show them in collapsible sections
        b["items"] = [dict(i) for i in conn.execute(
            ITEM_SELECT + " WHERE i.bin_id=? ORDER BY i.name COLLATE NOCASE", (b["id"],)).fetchall()]
    loose = conn.execute(
        ITEM_SELECT + " WHERE i.room_id=? AND i.bin_id IS NULL ORDER BY i.name COLLATE NOCASE",
        (room_id,),
    ).fetchall()
    return {"room": dict(room), "bins": bins, "items": [dict(i) for i in loose]}


def update_room(conn, q, body, room_id):
    cur = conn.execute("UPDATE rooms SET name=? WHERE id=?", (clean_name(body), room_id))
    if not cur.rowcount:
        raise ApiError(404, "Room not found")
    return {"ok": True}


def delete_room(conn, q, body, room_id):
    cur = conn.execute("DELETE FROM rooms WHERE id=?", (room_id,))
    if not cur.rowcount:
        raise ApiError(404, "Room not found")
    return {"ok": True}


def create_bin(conn, q, body):
    room_id = to_int(body.get("room_id"), "room_id")
    if not conn.execute("SELECT 1 FROM rooms WHERE id=?", (room_id,)).fetchone():
        raise ApiError(404, "Room not found")
    cur = conn.execute("INSERT INTO bins(room_id, name) VALUES (?, ?)", (room_id, clean_name(body)))
    return row(conn.execute("SELECT * FROM bins WHERE id=?", (cur.lastrowid,)).fetchone())


def list_bins(conn, q, body):
    rows = conn.execute(
        """
        SELECT b.id, b.name, b.room_id, r.name AS room_name
        FROM bins b JOIN rooms r ON r.id = b.room_id
        ORDER BY r.name COLLATE NOCASE, b.name COLLATE NOCASE
        """
    ).fetchall()
    return [dict(r) for r in rows]


def get_bin(conn, q, body, bin_id):
    b = conn.execute(
        "SELECT b.*, r.name AS room_name FROM bins b JOIN rooms r ON r.id=b.room_id WHERE b.id=?",
        (bin_id,),
    ).fetchone()
    if not b:
        raise ApiError(404, "Bin not found")
    items = conn.execute(ITEM_SELECT + " WHERE i.bin_id=? ORDER BY i.name COLLATE NOCASE", (bin_id,)).fetchall()
    return {"bin": dict(b), "items": [dict(i) for i in items]}


def update_bin(conn, q, body, bin_id):
    b = conn.execute("SELECT * FROM bins WHERE id=?", (bin_id,)).fetchone()
    if not b:
        raise ApiError(404, "Bin not found")
    name = clean_name(body) if "name" in body else b["name"]
    room_id = b["room_id"]
    if body.get("room_id") not in (None, ""):
        room_id = to_int(body["room_id"], "room_id")
        if not conn.execute("SELECT 1 FROM rooms WHERE id=?", (room_id,)).fetchone():
            raise ApiError(404, "Room not found")
    conn.execute("UPDATE bins SET name=?, room_id=? WHERE id=?", (name, room_id, bin_id))
    # Items in a bin follow the bin to its new room.
    conn.execute("UPDATE items SET room_id=? WHERE bin_id=?", (room_id, bin_id))
    return {"ok": True}


def delete_bin(conn, q, body, bin_id):
    b = conn.execute("SELECT * FROM bins WHERE id=?", (bin_id,)).fetchone()
    if not b:
        raise ApiError(404, "Bin not found")
    if (q.get("keep_items") or ["0"])[0] == "1":
        # Move the bin's items loose into the room instead of deleting them.
        conn.execute("UPDATE items SET bin_id=NULL WHERE bin_id=?", (bin_id,))
    conn.execute("DELETE FROM bins WHERE id=?", (bin_id,))
    return {"ok": True}


def create_item(conn, q, body):
    room_id, bin_id = resolve_location(conn, body.get("room_id"), body.get("bin_id"))
    qty = max(1, to_int(body.get("quantity") or 1, "quantity"))
    notes = str(body.get("notes") or "").strip()[:1000]
    cur = conn.execute(
        "INSERT INTO items(room_id, bin_id, name, quantity, notes) VALUES (?,?,?,?,?)",
        (room_id, bin_id, clean_name(body), qty, notes),
    )
    return row(conn.execute(ITEM_SELECT + " WHERE i.id=?", (cur.lastrowid,)).fetchone())


def update_item(conn, q, body, item_id):
    it = conn.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
    if not it:
        raise ApiError(404, "Item not found")
    name = clean_name(body) if "name" in body else it["name"]
    qty = max(1, to_int(body["quantity"], "quantity")) if "quantity" in body else it["quantity"]
    notes = str(body.get("notes") or "").strip()[:1000] if "notes" in body else it["notes"]
    room_id, bin_id = it["room_id"], it["bin_id"]
    if "room_id" in body or "bin_id" in body:  # a move
        room_id, bin_id = resolve_location(conn, body.get("room_id"), body.get("bin_id"))
    conn.execute(
        "UPDATE items SET name=?, quantity=?, notes=?, room_id=?, bin_id=? WHERE id=?",
        (name, qty, notes, room_id, bin_id, item_id),
    )
    return row(conn.execute(ITEM_SELECT + " WHERE i.id=?", (item_id,)).fetchone())


def delete_item(conn, q, body, item_id):
    cur = conn.execute("DELETE FROM items WHERE id=?", (item_id,))
    if not cur.rowcount:
        raise ApiError(404, "Item not found")
    return {"ok": True}


def search(conn, q, body):
    term = (q.get("q") or [""])[0].strip()
    if not term:
        return []
    like = "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    rows = conn.execute(
        ITEM_SELECT
        + """ WHERE i.name LIKE ? ESCAPE '\\' OR i.notes LIKE ? ESCAPE '\\'
              ORDER BY i.name COLLATE NOCASE LIMIT 200""",
        (like, like),
    ).fetchall()
    return [dict(r) for r in rows]


ROUTES = {
    ("GET", "rooms"): list_rooms,
    ("POST", "rooms"): create_room,
    ("GET", "bins"): list_bins,
    ("POST", "bins"): create_bin,
    ("POST", "items"): create_item,
    ("GET", "search"): search,
}
ID_ROUTES = {
    ("GET", "rooms"): get_room,
    ("PATCH", "rooms"): update_room,
    ("DELETE", "rooms"): delete_room,
    ("GET", "bins"): get_bin,
    ("PATCH", "bins"): update_bin,
    ("DELETE", "bins"): delete_bin,
    ("PATCH", "items"): update_item,
    ("DELETE", "items"): delete_item,
}

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/manifest+json",
    ".png": "image/png",
}


class Handler(BaseHTTPRequestHandler):
    server_version = "HomeInventory/1.0"

    def log_message(self, fmt, *args):
        if os.environ.get("QUIET") != "1":
            super().log_message(fmt, *args)

    def send_json(self, status, payload):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def serve_static(self, path):
        if path in ("", "/"):
            path = "/index.html"
        full = os.path.normpath(os.path.join(STATIC_DIR, path.lstrip("/")))
        if not full.startswith(STATIC_DIR + os.sep) or not os.path.isfile(full):
            full = os.path.join(STATIC_DIR, "index.html")  # SPA fallback
        with open(full, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", CONTENT_TYPES.get(os.path.splitext(full)[1], "application/octet-stream"))
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_api(self, method):
        url = urlparse(self.path)
        parts = [p for p in url.path.split("/") if p][1:]  # drop "api"
        q = parse_qs(url.query)
        body = {}
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError
            except ValueError:
                return self.send_json(400, {"error": "Invalid JSON body"})
        try:
            with _lock, db() as conn:
                if len(parts) == 1 and (method, parts[0]) in ROUTES:
                    result = ROUTES[(method, parts[0])](conn, q, body)
                elif len(parts) == 2 and (method, parts[0]) in ID_ROUTES:
                    result = ID_ROUTES[(method, parts[0])](conn, q, body, to_int(parts[1], "id"))
                elif parts == ["health"]:
                    result = {"ok": True}
                else:
                    raise ApiError(404, "Not found")
            self.send_json(200, result)
        except ApiError as e:
            self.send_json(e.status, {"error": e.message})
        except Exception as e:  # pragma: no cover
            self.send_json(500, {"error": str(e)})

    def route(self, method):
        if self.path.startswith("/api/"):
            self.handle_api(method)
        elif method == "GET":
            self.serve_static(urlparse(self.path).path)
        else:
            self.send_json(405, {"error": "Method not allowed"})

    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    def do_PATCH(self):
        self.route("PATCH")

    def do_DELETE(self):
        self.route("DELETE")


if __name__ == "__main__":
    init_db()
    print(f"Home Inventory running on http://0.0.0.0:{PORT} (data: {DB_PATH})", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
