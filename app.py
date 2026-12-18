import os
import sqlite3
import base64
import time
from collections import defaultdict
import requests
from flask import Flask, g, jsonify, request, session, render_template
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.middleware.proxy_fix import ProxyFix
from dotenv import load_dotenv

load_dotenv()
app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-only-change-me")  # ค่าจริงอยู่ใน .env ไม่ขึ้น GitHub
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)  # อยู่หลังพร็อกซีของโฮสต์ (Render ฯลฯ) จะได้ IP/HTTPS ถูกต้อง
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE") == "1",  # ตั้ง COOKIE_SECURE=1 เมื่อขึ้นเว็บจริง (HTTPS)
)
DB_PATH = os.environ.get("DB_PATH", "data.db")  # ใช้เมื่อไม่ได้ตั้งค่า Turso (รันในเครื่อง)

# ---- Turso: กรอกค่าเหล่านี้ในไฟล์ .env (ดู .env.example) ----
TURSO_URL = os.environ.get("TURSO_DATABASE_URL", "").strip()   # ลิงก์ฐานข้อมูล เช่น libsql://xxx.turso.io
TURSO_TOKEN = os.environ.get("TURSO_AUTH_TOKEN", "").strip()   # Token ที่สร้างจาก app.turso.tech
USE_TURSO = bool(TURSO_URL)

# เว็บที่เปิดให้คนอื่นใช้ (ต่อ Turso) ต้องมี SECRET_KEY ที่สุ่มและเป็นความลับ ไม่งั้นคนอื่นปลอม session ได้
_BAD_KEYS = {"", "dev-only-change-me", "เปลี่ยนเป็นข้อความสุ่มยาวๆ"}
if USE_TURSO and app.secret_key in _BAD_KEYS:
    raise SystemExit("ยังไม่ได้ตั้ง SECRET_KEY ที่เป็นความลับ (สร้างด้วย: python -c \"import secrets;print(secrets.token_hex(32))\")")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, pw_hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS levels(id INTEGER PRIMARY KEY, tier TEXT NOT NULL, title TEXT NOT NULL, prompt TEXT NOT NULL, answer TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS progress(user_id INTEGER, level_id INTEGER, attempts INTEGER DEFAULT 0, passed INTEGER DEFAULT 0, PRIMARY KEY(user_id, level_id));
"""

# (tier, title, โค้ดที่ให้ดู, เฉลย — หลายคำตอบคั่นด้วย ||)
LEVELS = [
    ("easy", "ต่อข้อความ", 'print("Hi" + "!")', "Hi!"),
    ("easy", "ตัวแปร", "x = 3\ny = 4\nprint(x * y)", "12"),
    ("easy", "หารปัดเศษ", "print(10 // 3)", "3"),
    ("mid", "ลูป", 'for i in range(3):\n    print(i, end=" ")', "0 1 2"),
    ("mid", "ลิสต์", "nums = [4, 1, 7]\nprint(max(nums) - min(nums))", "6"),
    ("mid", "ฟังก์ชันซ้อน", "def f(n):\n    return n * 2\nprint(f(f(3)))", "12"),
    ("hard", "List comprehension", "print([n * n for n in range(5) if n % 2 == 0])", "[0, 4, 16]"),
    ("hard", "Recursion", "def fact(n):\n    return 1 if n <= 1 else n * fact(n - 1)\nprint(fact(5))", "120"),
    ("hard", "สตริงขั้นสูง", 's = "banana"\nprint(s.count("an"), s[::-1])', "2 ananab"),
]


# ---------- ตัวเชื่อม Turso (SQL over HTTP) หน้าตาเหมือน sqlite3 ----------
class _Cursor:
    def __init__(self, rows, lastrowid=None):
        self.rows, self.lastrowid = rows, lastrowid

    def __iter__(self):
        return iter(self.rows)

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


def _enc(v):
    if v is None:
        return {"type": "null"}
    if isinstance(v, bool):
        return {"type": "integer", "value": str(int(v))}
    if isinstance(v, int):
        return {"type": "integer", "value": str(v)}
    if isinstance(v, float):
        return {"type": "float", "value": v}
    return {"type": "text", "value": str(v)}


def _dec(v):
    t = v.get("type")
    if t == "null":
        return None
    if t == "integer":
        return int(v["value"])
    if t == "float":
        return float(v["value"])
    if t == "blob":
        return base64.b64decode(v["base64"] + "=" * (-len(v["base64"]) % 4))
    return v["value"]


class TursoDB:
    def __init__(self, url, token):
        self.base = url.replace("libsql://", "https://", 1).rstrip("/")
        self.http = requests.Session()
        self.http.headers["Authorization"] = "Bearer " + token

    def _run(self, stmts):
        reqs = [
            {"type": "execute", "stmt": {"sql": s, "args": [_enc(a) for a in args]}}
            for s, args in stmts
        ] + [{"type": "close"}]
        r = self.http.post(self.base + "/v2/pipeline", json={"requests": reqs}, timeout=15)
        if r.status_code in (401, 403):
            raise RuntimeError("Turso ไม่รับ Token: ตรวจ TURSO_AUTH_TOKEN ว่าถูกต้องและยังไม่หมดอายุ")
        r.raise_for_status()
        out = []
        for res in r.json()["results"]:
            if res["type"] == "ok" and res["response"]["type"] != "execute":
                continue  # ข้ามผลของคำสั่ง close
            if res["type"] == "error":
                err = res["error"]
                msg = err.get("message", "")
                if "CONSTRAINT" in err.get("code", "") or "UNIQUE" in msg:
                    raise sqlite3.IntegrityError(msg)
                raise RuntimeError("Turso error: " + msg)
            result = res["response"]["result"]
            cols = [c["name"] for c in result["cols"]]
            rows = [{c: _dec(v) for c, v in zip(cols, row)} for row in result["rows"]]
            lid = result.get("last_insert_rowid")
            out.append(_Cursor(rows, int(lid) if lid is not None else None))
        return out

    def execute(self, sql, args=()):
        return self._run([(sql, args)])[0]

    def executemany(self, sql, seq):
        self._run([(sql, a) for a in seq])

    def executescript(self, script):
        self._run([(s.strip(), ()) for s in script.split(";") if s.strip()])

    def commit(self):
        pass  # แต่ละคำสั่งบน Turso บันทึกทันทีอยู่แล้ว

    def close(self):
        self.http.close()


def connect():
    if USE_TURSO:
        if not TURSO_TOKEN:
            raise SystemExit("ตั้งค่า TURSO_DATABASE_URL แล้ว แต่ยังไม่ได้ใส่ TURSO_AUTH_TOKEN ในไฟล์ .env")
        return TursoDB(TURSO_URL, TURSO_TOKEN)
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    con = connect()
    con.executescript(SCHEMA)
    # ใส่ id ตายตัว + INSERT OR IGNORE: รันซ้ำหรือเปิดหลายโปรเซสพร้อมกันก็ไม่เกิดเลเวลซ้ำ
    con.executemany(
        "INSERT OR IGNORE INTO levels(id,tier,title,prompt,answer) VALUES(?,?,?,?,?)",
        [(i + 1,) + lv for i, lv in enumerate(LEVELS)],
    )
    con.commit()
    con.close()


# ---------- ชั้นซ่อนฐานข้อมูล: โค้ดส่วนอื่นแตะ DB ผ่านฟังก์ชันพวกนี้เท่านั้น ----------
def db():
    if "db" not in g:
        g.db = connect()
    return g.db


@app.teardown_appcontext
def close_db(_):
    con = g.pop("db", None)
    if con:
        con.close()


def level_state(uid):
    """รายการเลเวลของผู้ใช้ — ไม่เคย SELECT คอลัมน์ answer ออกมาเลย"""
    passed = {
        r["level_id"]
        for r in db().execute(
            "SELECT level_id FROM progress WHERE user_id=? AND passed=1", (uid,)
        )
    }
    rows, unlocked = [], True
    for r in db().execute("SELECT id,tier,title,prompt FROM levels ORDER BY id"):
        rows.append(
            dict(
                id=r["id"], tier=r["tier"], title=r["title"],
                passed=r["id"] in passed, unlocked=unlocked,
                prompt=r["prompt"] if unlocked else None,
            )
        )
        unlocked = r["id"] in passed  # ผ่านเลเวลนี้ ถึงจะเปิดเลเวลถัดไป
    return rows


_hits = defaultdict(list)


def too_many(bucket, who, limit, window=300):
    """จำกัดจำนวนครั้งต่อช่วงเวลา กันคนเดารหัสผ่านหรือสมัครรัว ๆ"""
    key, now = (bucket, who), time.time()
    _hits[key] = [t for t in _hits[key] if now - t < window]
    if len(_hits[key]) >= limit:
        return True
    _hits[key].append(now)
    return False


def norm(s):
    return "".join(str(s).split()).lower()


# ---------- API ----------
@app.get("/")
def index():
    return render_template("index.html")


@app.post("/api/register")
def register():
    d = request.get_json(silent=True) or {}
    u, p = str(d.get("username", "")).strip(), str(d.get("password", ""))
    if too_many("register", request.remote_addr, 60):
        return jsonify(error="ลองบ่อยเกินไป รอสักครู่แล้วลองใหม่"), 429
    if len(u) < 3 or len(p) < 6:
        return jsonify(error="ชื่อผู้ใช้อย่างน้อย 3 ตัว และรหัสผ่านอย่างน้อย 6 ตัว"), 400
    try:
        cur = db().execute(
            "INSERT INTO users(username,pw_hash) VALUES(?,?)",
            (u, generate_password_hash(p)),  # เก็บเฉพาะค่าแฮช ไม่เก็บรหัสผ่านจริง
        )
        db().commit()
    except sqlite3.IntegrityError:
        return jsonify(error="ชื่อนี้มีคนใช้แล้ว"), 409
    session["uid"] = cur.lastrowid
    return jsonify(ok=True)


@app.post("/api/login")
def login():
    d = request.get_json(silent=True) or {}
    if too_many("login", (request.remote_addr, str(d.get("username", "")).strip().lower()), 8):
        return jsonify(error="ลองบ่อยเกินไป รอสักครู่แล้วลองใหม่"), 429
    r = db().execute(
        "SELECT id,pw_hash FROM users WHERE username=?", (str(d.get("username", "")).strip(),)
    ).fetchone()
    if not r or not check_password_hash(r["pw_hash"], str(d.get("password", ""))):
        return jsonify(error="ชื่อผู้ใช้หรือรหัสผ่านไม่ถูกต้อง"), 401
    session["uid"] = r["id"]
    return jsonify(ok=True)


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify(ok=True)


@app.get("/api/levels")
def levels():
    uid = session.get("uid")
    if not uid:
        return jsonify(error="กรุณาเข้าสู่ระบบ"), 401
    return jsonify(level_state(uid))


@app.post("/api/submit")
def submit():
    uid = session.get("uid")
    if not uid:
        return jsonify(error="กรุณาเข้าสู่ระบบ"), 401
    d = request.get_json(silent=True) or {}
    lv = next((l for l in level_state(uid) if l["id"] == d.get("level_id")), None)
    if not lv or not lv["unlocked"]:
        return jsonify(error="เลเวลนี้ยังล็อกอยู่"), 403
    ans = db().execute("SELECT answer FROM levels WHERE id=?", (lv["id"],)).fetchone()["answer"]
    correct = norm(d.get("answer", "")) in [norm(a) for a in ans.split("||")]  # ตรวจฝั่งเซิร์ฟเวอร์เท่านั้น
    db().execute(
        "INSERT INTO progress(user_id,level_id,attempts,passed) VALUES(?,?,1,?) "
        "ON CONFLICT(user_id,level_id) DO UPDATE SET attempts=attempts+1, passed=MAX(passed,excluded.passed)",
        (uid, lv["id"], int(correct)),
    )
    db().commit()
    return jsonify(correct=correct)


init_db()
print("ฐานข้อมูล:", "Turso (" + TURSO_URL + ")" if USE_TURSO else "SQLite ในเครื่อง (" + DB_PATH + ")")
if __name__ == "__main__":
    app.run(debug=False)
