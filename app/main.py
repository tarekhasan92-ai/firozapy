"""Mobile Dealer ERP - Phase 1 MVP backend (Python + FastAPI + SQLite).

Production note: SQLite is used for the local MVP. The same API is designed to
move to PostgreSQL for the online deployment in a later step.
"""
import base64
import csv
import re
import hmac
import json
import shutil
import struct
import urllib.parse
import urllib.request
import time
import hashlib
import io
import os
import secrets
import sqlite3
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi import Depends, FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

BASE = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.environ.get("ERP_DB", BASE / "data" / "erp.db"))
STATIC = Path(__file__).resolve().parent / "static"
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="Mobile Dealer ERP", version="1.8.0")


DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()

class _PgRow(dict):
    """Row supporting both r['col'] and r[0] like sqlite3.Row."""
    def __init__(self, cols, vals):
        super().__init__(zip(cols, vals)); self._vals = list(vals)
    def __getitem__(self, k):
        return self._vals[k] if isinstance(k, int) else super().__getitem__(k)

class _PgCursor:
    def __init__(self, cur, lastrowid=None):
        self._cur = cur; self.lastrowid = lastrowid
        self.rowcount = cur.rowcount if cur else 0
    def fetchone(self):
        if not self._cur or not self._cur.description: return None
        vals = self._cur.fetchone()
        return _PgRow([d.name for d in self._cur.description], vals) if vals else None
    def __iter__(self):
        return iter(self.fetchall())
    def fetchall(self):
        if not self._cur or not self._cur.description: return []
        cols = [d.name for d in self._cur.description]
        return [_PgRow(cols, v) for v in self._cur.fetchall()]

_NO_ID_TABLES = {"settings", "sessions", "sync_events"}

def _pg_translate(sql):
    import re as _re
    q = sql.strip()
    m = _re.match(r"PRAGMA table_info\((\w+)\)", q, _re.I)
    if m:
        return ("SELECT 0 AS cid, column_name AS name FROM information_schema.columns "
                f"WHERE table_schema='public' AND table_name='{m.group(1)}' ORDER BY ordinal_position"), False
    if q.upper().startswith("PRAGMA integrity_check"):
        return "SELECT 'ok'", False
    if q.upper().startswith("PRAGMA"):
        return "SELECT 1", False
    q = q.replace("sqlite_master WHERE type='table'",
                  "information_schema.tables WHERE table_schema='public'")
    q = _re.sub(r"date\('now','([+-])(\d+) day'\)",
                lambda m: f"(CURRENT_DATE {m.group(1)} INTERVAL '{m.group(2)} day')::text", q)
    q = _re.sub(r"julianday\('now'\)-julianday\(([\w.]+)\)",
                r"(CURRENT_DATE - \1::date)", q)
    q = _re.sub(r"\bMAX\(([^,()]+),0\)", r"GREATEST(\1,0)", q, flags=_re.I)
    q = _re.sub(r"(?<![\w.'])month(?![\w'])", '"month"', q)
    q = q.replace("INTEGER PRIMARY KEY", "BIGSERIAL PRIMARY KEY")
    returning = False
    m = _re.match(r"INSERT OR REPLACE INTO (\w+)\(([^)]+)\)\s*VALUES\s*(\(.+\))\s*$", q, _re.I | _re.S)
    if m:
        table, cols, vals = m.group(1), [c.strip() for c in m.group(2).split(",")], m.group(3)
        if table == "settings":
            q = f"INSERT INTO settings({m.group(2)}) VALUES {vals} ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value"
        elif table == "budgets":
            q = f"INSERT INTO budgets({m.group(2)}) VALUES {vals} ON CONFLICT(month,head) DO UPDATE SET amount=EXCLUDED.amount"
        else:
            q = f"INSERT INTO {table}({m.group(2)}) VALUES {vals} ON CONFLICT DO NOTHING"
    elif _re.match(r"INSERT OR IGNORE INTO", q, _re.I):
        q = _re.sub(r"INSERT OR IGNORE INTO", "INSERT INTO", q, flags=_re.I) + " ON CONFLICT DO NOTHING"
    m = _re.match(r"INSERT INTO (\w+)", q, _re.I)
    if m and m.group(1) not in _NO_ID_TABLES and "RETURNING" not in q.upper() \
            and "ON CONFLICT" not in q.upper():
        q = q.rstrip(";") + " RETURNING id"; returning = True
    q = q.replace("?", "%s")
    return q, returning

class _PgCon:
    def __init__(self, url):
        import psycopg
        self._con = psycopg.connect(url, connect_timeout=15, prepare_threshold=None)
    def execute(self, sql, params=()):
        q, returning = _pg_translate(sql)
        cur = self._con.cursor()
        cur.execute(q, tuple(params) if params else None)
        lastrowid = None
        if returning:
            row = cur.fetchone(); lastrowid = row[0] if row else None
            return _PgCursor(None, lastrowid)
        return _PgCursor(cur)
    def executescript(self, script):
        for stmt in script.split(";"):
            if stmt.strip():
                try: self.execute(stmt)
                except Exception: self._con.rollback()
        self._con.commit()
    def commit(self): self._con.commit()
    def rollback(self): self._con.rollback()
    def close(self):
        try: self._con.close()
        except Exception: pass

def db():
    if DATABASE_URL:
        return _PgCon(DATABASE_URL)
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con


def rows(cur):
    return [dict(r) for r in cur.fetchall()]


def one(cur):
    r = cur.fetchone()
    return dict(r) if r else None


def now():
    return datetime.now().isoformat(timespec="seconds")


def money(v):
    return round(float(v or 0), 2)


SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE, name TEXT, role TEXT, password_hash TEXT, is_active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, user_id INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS branches(id INTEGER PRIMARY KEY, name TEXT, type TEXT DEFAULT 'shop', address TEXT, phone TEXT, is_active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS brands(id INTEGER PRIMARY KEY, name TEXT UNIQUE, is_active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS models(id INTEGER PRIMARY KEY, brand_id INTEGER, name TEXT, warranty_months INTEGER DEFAULT 12);
CREATE TABLE IF NOT EXISTS variants(id INTEGER PRIMARY KEY, model_id INTEGER, color TEXT, ram TEXT, rom TEXT, purchase_price REAL DEFAULT 0, dealer_price REAL DEFAULT 0, retail_price REAL DEFAULT 0, reorder_level INTEGER DEFAULT 2);
CREATE TABLE IF NOT EXISTS parties(id INTEGER PRIMARY KEY, type TEXT, name TEXT, mobile TEXT, address TEXT, area TEXT, credit_limit REAL DEFAULT 0, opening_balance REAL DEFAULT 0, is_active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS accounts(id INTEGER PRIMARY KEY, branch_id INTEGER, type TEXT, name TEXT, account_no TEXT, opening_balance REAL DEFAULT 0, is_active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS purchases(id INTEGER PRIMARY KEY, uuid TEXT UNIQUE, invoice_no TEXT, supplier_id INTEGER, branch_id INTEGER, date TEXT, total REAL, paid REAL, due REAL, narration TEXT, created_by INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS sales(id INTEGER PRIMARY KEY, uuid TEXT UNIQUE, invoice_no TEXT, party_id INTEGER, branch_id INTEGER, sr_name TEXT, date TEXT, total REAL, paid REAL, due REAL, discount REAL DEFAULT 0, narration TEXT, created_by INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS imei_units(id INTEGER PRIMARY KEY, imei1 TEXT UNIQUE, imei2 TEXT, variant_id INTEGER, branch_id INTEGER, purchase_id INTEGER, sale_id INTEGER, cost_price REAL, sale_price REAL, status TEXT DEFAULT 'in_stock', warranty_end TEXT, created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS stock_movements(id INTEGER PRIMARY KEY, imei_unit_id INTEGER, branch_id INTEGER, type TEXT, ref_type TEXT, ref_id INTEGER, date TEXT, narration TEXT);
CREATE TABLE IF NOT EXISTS collections(id INTEGER PRIMARY KEY, uuid TEXT UNIQUE, party_id INTEGER, branch_id INTEGER, account_id INTEGER, date TEXT, amount REAL, method TEXT, reference TEXT, narration TEXT, created_by INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS payments(id INTEGER PRIMARY KEY, uuid TEXT UNIQUE, kind TEXT, party_id INTEGER, branch_id INTEGER, account_id INTEGER, date TEXT, amount REAL, head TEXT, reference TEXT, narration TEXT, created_by INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS account_movements(id INTEGER PRIMARY KEY, account_id INTEGER, branch_id INTEGER, date TEXT, amount REAL, ref_type TEXT, ref_id INTEGER, narration TEXT);
CREATE TABLE IF NOT EXISTS daily_ledgers(id INTEGER PRIMARY KEY, branch_id INTEGER, date TEXT, opening_ija REAL DEFAULT 0, UNIQUE(branch_id,date));
CREATE TABLE IF NOT EXISTS daily_ledger_lines(id INTEGER PRIMARY KEY, uuid TEXT UNIQUE, branch_id INTEGER, date TEXT, type TEXT, name TEXT, amount REAL, narration TEXT, created_by INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS sync_events(uuid TEXT PRIMARY KEY, type TEXT, status TEXT, message TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS products(id INTEGER PRIMARY KEY, name TEXT, category TEXT, unit TEXT DEFAULT 'pcs', purchase_price REAL DEFAULT 0, sale_price REAL DEFAULT 0, stock_qty REAL DEFAULT 0, reorder_level REAL DEFAULT 5, is_active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS product_transactions(id INTEGER PRIMARY KEY, uuid TEXT UNIQUE, product_id INTEGER, branch_id INTEGER, party_id INTEGER, account_id INTEGER, type TEXT, date TEXT, qty REAL, rate REAL, total REAL, paid REAL, narration TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS cheques(id INTEGER PRIMARY KEY, uuid TEXT UNIQUE, party_id INTEGER, branch_id INTEGER, type TEXT, bank TEXT, cheque_no TEXT, cheque_date TEXT, receive_date TEXT, amount REAL, status TEXT DEFAULT 'in_hand', reference TEXT, narration TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS cheque_events(id INTEGER PRIMARY KEY, cheque_id INTEGER, event_type TEXT, event_date TEXT, narration TEXT);
CREATE TABLE IF NOT EXISTS service_jobs(id INTEGER PRIMARY KEY, job_no TEXT, imei1 TEXT, customer_name TEXT, mobile TEXT, problem TEXT, service_centre TEXT, status TEXT DEFAULT 'received', charge REAL DEFAULT 0, receive_date TEXT, delivery_date TEXT, narration TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS targets(id INTEGER PRIMARY KEY, sr_name TEXT, month TEXT, sales_target REAL DEFAULT 0, collection_target REAL DEFAULT 0, commission_percent REAL DEFAULT 0, UNIQUE(sr_name,month));
CREATE TABLE IF NOT EXISTS ledgers(id INTEGER PRIMARY KEY, code TEXT UNIQUE, name TEXT, type TEXT, opening_balance REAL DEFAULT 0, is_active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS journal_vouchers(id INTEGER PRIMARY KEY, voucher_no TEXT, date TEXT, type TEXT, ref_type TEXT, ref_id INTEGER, narration TEXT, created_by INTEGER, created_at TEXT, UNIQUE(ref_type,ref_id,type));
CREATE TABLE IF NOT EXISTS journal_lines(id INTEGER PRIMARY KEY, voucher_id INTEGER, ledger_id INTEGER, debit REAL DEFAULT 0, credit REAL DEFAULT 0, narration TEXT);
CREATE TABLE IF NOT EXISTS employees(id INTEGER PRIMARY KEY, name TEXT, designation TEXT, branch_id INTEGER, mobile TEXT, join_date TEXT, basic_salary REAL DEFAULT 0, allowance REAL DEFAULT 0, is_active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS attendance(id INTEGER PRIMARY KEY, employee_id INTEGER, month TEXT, present_days REAL DEFAULT 0, absent_days REAL DEFAULT 0, leave_days REAL DEFAULT 0, UNIQUE(employee_id,month));
CREATE TABLE IF NOT EXISTS payrolls(id INTEGER PRIMARY KEY, employee_id INTEGER, month TEXT, basic_salary REAL, allowance REAL, gross REAL, deduction REAL DEFAULT 0, advance REAL DEFAULT 0, net REAL, status TEXT DEFAULT 'generated', paid_date TEXT, account_id INTEGER, UNIQUE(employee_id,month));
CREATE TABLE IF NOT EXISTS audit_logs(id INTEGER PRIMARY KEY, user_id INTEGER, action TEXT, entity TEXT, entity_id TEXT, details TEXT, created_at TEXT);
"""


def pw_hash(password, salt="mobile-dealer-erp"):
    return hashlib.sha256(f"{salt}:{password}".encode()).hexdigest()


def init_db():
    con = db()
    con.executescript(SCHEMA)
    for table, col in (("sales", "paid_at_sale"), ("purchases", "paid_at_purchase")):
        cols = [r[1] for r in con.execute(f"PRAGMA table_info({table})")]
        if col not in cols:
            con.execute(f"ALTER TABLE {table} ADD COLUMN {col} REAL DEFAULT 0")
            con.execute(f"UPDATE {table} SET {col}=paid")
    if not con.execute("SELECT id FROM users WHERE username='admin'").fetchone():
        con.execute("INSERT INTO users(username,name,role,password_hash) VALUES(?,?,?,?)",
                    (os.environ.get("ADMIN_USERNAME", "admin"), "Helal (Admin)", "owner",
                     pw_hash(os.environ.get("ADMIN_PASSWORD", "admin123"))))
    if not con.execute("SELECT id FROM branches").fetchone():
        con.execute("INSERT INTO branches(name,type,address) VALUES('Main Shop','shop','')")
        con.execute("INSERT INTO branches(name,type,address) VALUES('Godown','godown','')")
        for name in ["Tecno", "OPPO", "itel", "Honor"]:
            con.execute("INSERT INTO brands(name) VALUES(?)", (name,))
        # sample models/variants (editable demo master data)
        samples = [(1, "Spark 20", "Black", "8GB", "128GB", 13500, 14200, 14999),
                   (2, "A58", "Glowing Black", "6GB", "128GB", 15500, 16300, 16999),
                   (3, "A70", "Azure Blue", "4GB", "128GB", 9200, 9800, 10499),
                   (4, "X6b", "Forest Green", "6GB", "256GB", 14200, 15000, 15999)]
        for brand_id, model, color, ram, rom, pp, dp, rp in samples:
            cur = con.execute("INSERT INTO models(brand_id,name) VALUES(?,?)", (brand_id, model))
            con.execute("INSERT INTO variants(model_id,color,ram,rom,purchase_price,dealer_price,retail_price) VALUES(?,?,?,?,?,?,?)",
                        (cur.lastrowid, color, ram, rom, pp, dp, rp))
        con.execute("INSERT INTO parties(type,name,mobile,credit_limit) VALUES('supplier','Demo Distributor','',0)")
        con.execute("INSERT INTO parties(type,name,mobile,credit_limit) VALUES('dealer','Demo Dealer','',200000)")
        con.execute("INSERT INTO parties(type,name,mobile,credit_limit) VALUES('customer','Walk-in Customer','',0)")
        con.execute("INSERT INTO accounts(branch_id,type,name,opening_balance) VALUES(1,'cash','Cash',0)")
        con.execute("INSERT INTO accounts(branch_id,type,name,opening_balance) VALUES(1,'mobile_banking','bKash',0)")
        con.execute("INSERT INTO accounts(branch_id,type,name,opening_balance) VALUES(1,'bank','Bank Account',0)")
    chart = [
        ("101", "Cash", "asset"), ("102", "Bank", "asset"), ("103", "Mobile Banking", "asset"),
        ("110", "Accounts Receivable (Dealer/Customer Due)", "asset"),
        ("120", "Inventory (IMEI + Accessories)", "asset"),
        ("130", "Fixed Assets", "asset"), ("140", "Employee Advance", "asset"),
        ("201", "Accounts Payable (Supplier Due)", "liability"),
        ("210", "Salary Payable", "liability"), ("220", "Loans", "liability"),
        ("301", "Capital", "equity"), ("310", "Retained Earnings", "equity"),
        ("401", "Sales Revenue", "income"), ("402", "Accessory Sales", "income"),
        ("403", "Service Income", "income"), ("404", "Other Income", "income"),
        ("501", "Cost of Goods Sold", "expense"), ("502", "Accessory COGS", "expense"),
        ("115", "Cheque in Hand", "asset"), ("116", "Advance Paid", "asset"),
        ("131", "Accumulated Depreciation", "asset"),
        ("202", "Advance Received", "liability"), ("203", "VAT Payable", "liability"),
        ("204", "Input VAT", "asset"), ("405", "Scheme/Back-margin Income", "income"),
        ("406", "Discount Received", "income"), ("407", "Sales Return", "income"),
        ("503", "Purchase Return", "expense"), ("504", "Stock Loss/Damage", "expense"),
        ("505", "Discount Allowed", "expense"), ("506", "Depreciation Expense", "expense"),
        ("507", "Commission Expense", "expense"),
        ("601", "Salary Expense", "expense"), ("602", "Rent Expense", "expense"),
        ("603", "Transport Expense", "expense"), ("699", "Other Expense", "expense"),
    ]
    for code, name, typ in chart:
        con.execute("INSERT OR IGNORE INTO ledgers(code,name,type) VALUES(?,?,?)", (code, name, typ))
    con.commit(); con.close()


def _migrate_security():
    con=db()
    cols=[r[1] for r in con.execute("PRAGMA table_info(users)")]
    for col,typ in [("totp_secret","TEXT"),("totp_enabled","INTEGER DEFAULT 0"),
                    ("failed_attempts","INTEGER DEFAULT 0"),("locked_until","TEXT")]:
        if col not in cols: con.execute(f"ALTER TABLE users ADD COLUMN {col} {typ}")
    scols=[r[1] for r in con.execute("PRAGMA table_info(sessions)")]
    if "expires_at" not in scols: con.execute("ALTER TABLE sessions ADD COLUMN expires_at TEXT")
    con.executescript("""
CREATE TABLE IF NOT EXISTS approvals(id INTEGER PRIMARY KEY, type TEXT, title TEXT, amount REAL,
  payload TEXT, requested_by INTEGER, requested_at TEXT, status TEXT DEFAULT 'pending',
  decided_by INTEGER, decided_at TEXT, decision_note TEXT);
CREATE TABLE IF NOT EXISTS sms_logs(id INTEGER PRIMARY KEY, mobile TEXT, message TEXT,
  template TEXT, status TEXT, provider_response TEXT, created_by INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS payment_requests(id INTEGER PRIMARY KEY, provider TEXT, party_id INTEGER,
  amount REAL, reference TEXT UNIQUE, status TEXT DEFAULT 'pending', trx_id TEXT,
  created_by INTEGER, created_at TEXT, verified_at TEXT);
CREATE TABLE IF NOT EXISTS exchange_sales(id INTEGER PRIMARY KEY, sale_id INTEGER, party_id INTEGER,
  old_imei TEXT, old_model TEXT, old_condition TEXT, exchange_value REAL, branch_id INTEGER,
  date TEXT, created_by INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS warranty_claims(id INTEGER PRIMARY KEY, imei TEXT, party_id INTEGER,
  supplier_id INTEGER, problem TEXT, claim_date TEXT, status TEXT DEFAULT 'sent',
  resolution TEXT, cost REAL DEFAULT 0, returned_date TEXT, created_by INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS financial_years(id INTEGER PRIMARY KEY, name TEXT, start_date TEXT,
  end_date TEXT, status TEXT DEFAULT 'open', closed_by INTEGER, closed_at TEXT, profit REAL);
CREATE TABLE IF NOT EXISTS report_templates(id INTEGER PRIMARY KEY, name TEXT, orientation TEXT DEFAULT 'portrait',
  paper TEXT DEFAULT 'A4', show_company INTEGER DEFAULT 1, show_totals INTEGER DEFAULT 1,
  footer TEXT, created_by INTEGER, created_at TEXT);
""")
    con.commit(); con.close()

init_db()
_migrate_security()
def _auto_ledger_setup():
    con=db()
    for table in ("parties","accounts"):
        cols=[r[1] for r in con.execute(f"PRAGMA table_info({table})")]
        if "ledger_id" not in cols:
            try: con.execute(f"ALTER TABLE {table} ADD COLUMN ledger_id INTEGER")
            except Exception: pass
    # chart additions for existing DBs
    chart=[("115","Cheque in Hand","asset"),("116","Advance Paid","asset"),
      ("131","Accumulated Depreciation","asset"),("202","Advance Received","liability"),
      ("203","VAT Payable","liability"),("204","Input VAT","asset"),
      ("405","Scheme/Back-margin Income","income"),("406","Discount Received","income"),
      ("407","Sales Return","income"),("503","Purchase Return","expense"),
      ("504","Stock Loss/Damage","expense"),("505","Discount Allowed","expense"),
      ("506","Depreciation Expense","expense"),("507","Commission Expense","expense")]
    for code,name,typ in chart:
        con.execute("INSERT OR IGNORE INTO ledgers(code,name,type) VALUES(?,?,?)",(code,name,typ))
    for party in rows(con.execute("SELECT * FROM parties WHERE ledger_id IS NULL")):
        ensure_party_ledger(con,party)
    for acc in rows(con.execute("SELECT * FROM accounts WHERE ledger_id IS NULL")):
        ensure_account_ledger(con,acc)
    con.commit(); con.close()
def _indexes():
    con=db()
    for sql in [
      "CREATE INDEX IF NOT EXISTS idx_jl_ledger ON journal_lines(ledger_id)",
      "CREATE INDEX IF NOT EXISTS idx_jl_voucher ON journal_lines(voucher_id)",
      "CREATE INDEX IF NOT EXISTS idx_jv_date ON journal_vouchers(date)",
      "CREATE INDEX IF NOT EXISTS idx_sales_party_date ON sales(party_id,date)",
      "CREATE INDEX IF NOT EXISTS idx_sales_date ON sales(date)",
      "CREATE INDEX IF NOT EXISTS idx_purchases_supplier ON purchases(supplier_id,date)",
      "CREATE INDEX IF NOT EXISTS idx_imei_status_branch ON imei_units(status,branch_id)",
      "CREATE INDEX IF NOT EXISTS idx_imei_imei1 ON imei_units(imei1)",
      "CREATE INDEX IF NOT EXISTS idx_parties_name ON parties(name)",
      "CREATE INDEX IF NOT EXISTS idx_payments_date ON payments(date)",
      "CREATE INDEX IF NOT EXISTS idx_collections_party ON collections(party_id,date)",
      "CREATE INDEX IF NOT EXISTS idx_ledger_lines_date ON daily_ledger_lines(branch_id,date)",
    ]:
        try: con.execute(sql)
        except Exception: pass
    con.commit(); con.close()
_indexes()



def totp_code(secret_b32, at=None):
    key=base64.b32decode(secret_b32)
    counter=int((at or time.time())//30)
    digest=hmac.new(key,struct.pack(">Q",counter),hashlib.sha1).digest()
    offset=digest[-1]&0x0f
    code=struct.unpack(">I",digest[offset:offset+4])[0]&0x7fffffff
    return f"{code%1000000:06d}"

def totp_verify(secret_b32, code):
    if not secret_b32 or not code: return False
    return any(hmac.compare_digest(totp_code(secret_b32,time.time()+delta),str(code).strip())
               for delta in (-30,0,30))

SESSION_HOURS=12
MAX_FAILED=5
LOCK_MINUTES=15

def current_user(authorization: str = Header(default="")):
    token = authorization.replace("Bearer ", "").strip()
    con = db()
    user = one(con.execute("SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=? AND u.is_active=1", (token,)))
    con.close()
    if not user:
        raise HTTPException(401, "Login required")
    return user


def audit(con, user, action, entity, entity_id, details=""):
    con.execute("INSERT INTO audit_logs(user_id,action,entity,entity_id,details,created_at) VALUES(?,?,?,?,?,?)",
                (user["id"], action, entity, str(entity_id), details, now()))


def move_money(con, account_id, branch_id, dt, amount, ref_type, ref_id, narration=""):
    if account_id and money(amount):
        con.execute("INSERT INTO account_movements(account_id,branch_id,date,amount,ref_type,ref_id,narration) VALUES(?,?,?,?,?,?,?)",
                    (account_id, branch_id, dt, money(amount), ref_type, ref_id, narration))


class LoginIn(BaseModel):
    username: str
    password: str
    totp_code: str = ""


@app.post("/api/login")
def login(data: LoginIn):
    con = db()
    user = one(con.execute("SELECT * FROM users WHERE username=? AND is_active=1", (data.username.strip(),)))
    if user and user.get("locked_until") and user["locked_until"] > now():
        con.close(); raise HTTPException(423, f"অ্যাকাউন্ট Lock আছে {user['locked_until']} পর্যন্ত (বারবার ভুল Password)")
    if not user or user["password_hash"] != pw_hash(data.password):
        if user:
            attempts=(user.get("failed_attempts") or 0)+1
            locked=(datetime.now()+timedelta(minutes=LOCK_MINUTES)).isoformat(timespec="seconds") if attempts>=MAX_FAILED else None
            con.execute("UPDATE users SET failed_attempts=?,locked_until=? WHERE id=?",(attempts,locked,user["id"]))
            con.commit()
            if locked:
                con.close(); raise HTTPException(423, f"{MAX_FAILED}বার ভুল Password, অ্যাকাউন্ট {LOCK_MINUTES} মিনিট Lock")
        con.close(); raise HTTPException(401, "ভুল Username বা Password")
    if user.get("totp_enabled"):
        if not data.totp_code:
            con.close(); raise HTTPException(401, "2FA Code দিতে হবে (Authenticator App-এর ৬ সংখ্যার Code)")
        if not totp_verify(user.get("totp_secret"), data.totp_code):
            con.close(); raise HTTPException(401, "2FA Code সঠিক নয়")
    con.execute("UPDATE users SET failed_attempts=0,locked_until=NULL WHERE id=?",(user["id"],))
    token = secrets.token_urlsafe(32)
    expires=(datetime.now()+timedelta(hours=SESSION_HOURS)).isoformat(timespec="seconds")
    con.execute("INSERT INTO sessions(token,user_id,created_at,expires_at) VALUES(?,?,?,?)",
                (token, user["id"], now(), expires))
    con.commit(); con.close()
    return {"token": token, "expires_at": expires,
            "user": {"id": user["id"], "name": user["name"], "role": user["role"]}}


@app.get("/api/bootstrap")
def bootstrap(user=Depends(current_user)):
    con = db()
    data = {
        "branches": rows(con.execute("SELECT * FROM branches WHERE is_active=1 ORDER BY name")),
        "brands": rows(con.execute("SELECT * FROM brands WHERE is_active=1 ORDER BY name")),
        "models": rows(con.execute("SELECT m.*,b.name brand_name FROM models m JOIN brands b ON b.id=m.brand_id ORDER BY b.name,m.name")),
        "variants": rows(con.execute("""SELECT v.*,m.name model_name,b.name brand_name FROM variants v
            JOIN models m ON m.id=v.model_id JOIN brands b ON b.id=m.brand_id ORDER BY b.name,m.name""")),
        "parties": rows(con.execute("SELECT * FROM parties WHERE is_active=1 ORDER BY type,name")),
        "accounts": rows(con.execute("SELECT * FROM accounts WHERE is_active=1 ORDER BY type,name")),
    }
    con.close(); return data


MASTER = {
    "branches": ["name", "type", "address", "phone"],
    "brands": ["name"],
    "models": ["brand_id", "name", "warranty_months"],
    "variants": ["model_id", "color", "ram", "rom", "purchase_price", "dealer_price", "retail_price", "reorder_level"],
    "parties": ["type", "name", "mobile", "address", "area", "credit_limit", "opening_balance"],
    "accounts": ["branch_id", "type", "name", "account_no", "opening_balance"],
}


@app.post("/api/master/{kind}")
async def create_master(kind: str, request: Request, user=Depends(current_user)):
    if kind not in MASTER:
        raise HTTPException(404, "Unknown master")
    data = await request.json()
    fields = [f for f in MASTER[kind] if data.get(f) not in (None, "")]
    if not fields:
        raise HTTPException(400, "কোনো তথ্য দেওয়া হয়নি")
    con = db()
    try:
        cur = con.execute(f"INSERT INTO {kind}({','.join(fields)}) VALUES({','.join('?'*len(fields))})",
                          [data[f] for f in fields])
        if kind == "parties":
            party = one(con.execute("SELECT * FROM parties WHERE id=?", (cur.lastrowid,)))
            ensure_party_ledger(con, party)
        elif kind == "accounts":
            acc = one(con.execute("SELECT * FROM accounts WHERE id=?", (cur.lastrowid,)))
            ensure_account_ledger(con, acc)
        audit(con, user, "create", kind, cur.lastrowid, str(data.get("name", "")))
        con.commit()
        return {"ok": True, "id": cur.lastrowid}
    except sqlite3.IntegrityError as e:
        raise HTTPException(400, f"সংরক্ষণ করা যায়নি: {e}")
    finally:
        con.close()


def account_balances(con):
    return rows(con.execute("""SELECT a.*, a.opening_balance+COALESCE(SUM(m.amount),0) balance
        FROM accounts a LEFT JOIN account_movements m ON m.account_id=a.id
        WHERE a.is_active=1 GROUP BY a.id ORDER BY a.type,a.name"""))


@app.get("/api/dashboard")
def dashboard(user=Depends(current_user)):
    today = date.today().isoformat(); con = db()
    q = lambda sql, p=(): con.execute(sql, p).fetchone()[0] or 0
    data = {
        "today": today,
        "today_sales": money(q("SELECT SUM(total) FROM sales WHERE date=?", (today,))),
        "today_collection": money(q("SELECT SUM(amount) FROM collections WHERE date=?", (today,))),
        "today_expense": money(q("SELECT SUM(amount) FROM payments WHERE date=? AND kind='expense'", (today,))),
        "stock_qty": q("SELECT COUNT(*) FROM imei_units WHERE status='in_stock'")
            + q("SELECT COALESCE(SUM(stock_qty),0) FROM products WHERE is_active=1"),
        "stock_value": money(q("SELECT SUM(cost_price) FROM imei_units WHERE status='in_stock'")
            + q("SELECT COALESCE(SUM(stock_qty*purchase_price),0) FROM products WHERE is_active=1")),
        "dealer_due": money(q("SELECT SUM(due) FROM sales WHERE due>0")
            + q("SELECT COALESCE(SUM(opening_balance),0) FROM parties WHERE type IN ('dealer','customer') AND opening_balance>0")),
        "supplier_due": money(q("SELECT SUM(due) FROM purchases WHERE due>0")
            + q("SELECT COALESCE(SUM(-opening_balance),0) FROM parties WHERE type='supplier' AND opening_balance<0")),
        "accounts": account_balances(con),
        "brand_stock": rows(con.execute("""SELECT b.name brand, COUNT(i.id) qty, COALESCE(SUM(i.cost_price),0) value
            FROM brands b LEFT JOIN models m ON m.brand_id=b.id LEFT JOIN variants v ON v.model_id=m.id
            LEFT JOIN imei_units i ON i.variant_id=v.id AND i.status='in_stock' GROUP BY b.id ORDER BY b.name""")),
        "recent_sales": rows(con.execute("""SELECT s.*,p.name party_name FROM sales s JOIN parties p ON p.id=s.party_id
            ORDER BY s.id DESC LIMIT 8""")),
    }
    con.close(); return data



# ---- Double-entry accounts ----
def ledger_by_code(con, code):
    row = one(con.execute("SELECT * FROM ledgers WHERE code=?", (code,)))
    if not row:
        raise ValueError(f"Ledger {code} পাওয়া যায়নি")
    return row["id"]


def expense_ledger(con, head):
    name = (head or "Other Expense").strip() or "Other Expense"
    row = one(con.execute("SELECT * FROM ledgers WHERE lower(name)=lower(?) AND type='expense'", (name,)))
    if row:
        return row["id"]
    code = "6" + str(100 + con.execute("SELECT COUNT(*) FROM ledgers WHERE type='expense'").fetchone()[0])
    cur = con.execute("INSERT INTO ledgers(code,name,type) VALUES(?,?,'expense')", (code, name))
    return cur.lastrowid


def account_ledger(con, account_id):
    if not account_id:
        return ledger_by_code(con, "101")
    acc = one(con.execute("SELECT * FROM accounts WHERE id=?", (account_id,)))
    if not acc:
        return ledger_by_code(con, "101")
    return ensure_account_ledger(con, acc)



LEDGER_GROUPS={"supplier":"Sundry Creditors","dealer":"Sundry Debtors",
  "customer":"Sundry Debtors","retailer":"Sundry Debtors"}

def ensure_party_ledger(con, party):
    if party.get("ledger_id"):
        return party["ledger_id"]
    # reuse an imported Troyee ledger with the same name when present
    existing=one(con.execute("SELECT id FROM ledgers WHERE name=? AND is_active=1",(party["name"],)))
    if existing:
        con.execute("UPDATE parties SET ledger_id=? WHERE id=?",(existing["id"],party["id"]))
        return existing["id"]
    prefix="SC" if party["type"]=="supplier" else "SD"
    code=f"{prefix}-{party['id']:04d}"
    typ="liability" if party["type"]=="supplier" else "asset"
    cur=con.execute("INSERT OR IGNORE INTO ledgers(code,name,type,opening_balance) VALUES(?,?,?,?)",
                    (code,party["name"],typ,money(party.get("opening_balance"))))
    ledger_id=cur.lastrowid or one(con.execute("SELECT id FROM ledgers WHERE code=?",(code,)))["id"]
    con.execute("UPDATE parties SET ledger_id=? WHERE id=?",(ledger_id,party["id"]))
    return ledger_id

def party_ledger_id(con, party_id, fallback_code="110"):
    if not party_id:
        return ledger_by_code(con,fallback_code)
    party=one(con.execute("SELECT * FROM parties WHERE id=?",(party_id,)))
    if not party:
        return ledger_by_code(con,fallback_code)
    return ensure_party_ledger(con,party)

def ensure_account_ledger(con, acc):
    if acc.get("ledger_id"):
        return acc["ledger_id"]
    code=f"AC-{acc['id']:03d}"
    cur=con.execute("INSERT OR IGNORE INTO ledgers(code,name,type,opening_balance) VALUES(?,?,?,?)",
                    (code,acc["name"],"asset",money(acc.get("opening_balance"))))
    ledger_id=cur.lastrowid or one(con.execute("SELECT id FROM ledgers WHERE code=?",(code,)))["id"]
    con.execute("UPDATE accounts SET ledger_id=? WHERE id=?",(ledger_id,acc["id"]))
    return ledger_id

def mapped_ledger(con, key, default_code):
    row=con.execute("SELECT value FROM settings WHERE key=?",(f"map_{key}",)).fetchone()
    code=row[0] if row and row[0] else default_code
    return ledger_by_code(con,code)

def post_journal(con, user, dt, jtype, ref_type, ref_id, narration, lines):
    """lines: [(ledger_id, debit, credit)]; zero lines dropped; must balance."""
    lines = [(l, money(d), money(c)) for l, d, c in lines if money(d) or money(c)]
    if not lines:
        return None
    if money(sum(d for _, d, _ in lines)) != money(sum(c for _, _, c in lines)):
        raise ValueError("Journal Debit ও Credit সমান নয়")
    if ref_id is not None and con.execute(
            "SELECT id FROM journal_vouchers WHERE ref_type=? AND ref_id=? AND type=?",
            (ref_type, ref_id, jtype)).fetchone():
        return None
    vno = f"JV-{datetime.now():%y%m%d}-{uuid.uuid4().hex[:6].upper()}"
    cur = con.execute("""INSERT INTO journal_vouchers(voucher_no,date,type,ref_type,ref_id,narration,created_by,created_at)
        VALUES(?,?,?,?,?,?,?,?)""", (vno, dt, jtype, ref_type, ref_id, narration, user["id"] if user else None, now()))
    for ledger_id, debit, credit in lines:
        con.execute("INSERT INTO journal_lines(voucher_id,ledger_id,debit,credit,narration) VALUES(?,?,?,?,?)",
                    (cur.lastrowid, ledger_id, debit, credit, narration))
    return cur.lastrowid


_auto_ledger_setup()

# ---- Field validation (Troyee-style) ----
import re as _re
def valid_imei(imei):
    """IMEI must be 15 digits with correct Luhn check digit."""
    if not _re.fullmatch(r"\d{15}", imei or ""): return False
    total=0
    for idx,ch in enumerate(reversed(imei)):
        d=int(ch)
        if idx%2==1:
            d*=2
            if d>9: d-=9
        total+=d
    return total%10==0

def valid_mobile(mobile):
    return bool(_re.fullmatch(r"01[3-9]\d{8}", (mobile or "").strip()))

def check_not_locked(con, dt):
    row=con.execute("SELECT value FROM settings WHERE key='data_lock_until'").fetchone()
    if row and row[0] and dt and dt<=row[0]:
        raise ValueError(f"ডেটা Lock করা আছে {row[0]} পর্যন্ত; এই তারিখে এন্ট্রি দেওয়া যাবে না")


def approval_threshold(con, kind):
    row=con.execute("SELECT value FROM settings WHERE key=?",(f"approval_{kind}_threshold",)).fetchone()
    defaults={"discount":5000,"expense":50000,"return":0}
    try: return float(row[0]) if row and row[0]!="" else defaults.get(kind,0)
    except Exception: return defaults.get(kind,0)

def check_approval(con, user, kind, amount, payload):
    """Non-owner actions above threshold need an approved approval_id."""
    if user and user.get("role")=="owner": return
    threshold=approval_threshold(con,kind)
    needs = (amount>threshold) if kind!="return" else True
    if not needs: return
    approval_id=payload.get("approval_id")
    if approval_id:
        row=one(con.execute("SELECT * FROM approvals WHERE id=? AND type=? AND status='approved'",
                            (approval_id,kind)))
        if row:
            con.execute("UPDATE approvals SET status='used' WHERE id=?",(approval_id,))
            return
    titles={"discount":"বড় ছাড়ের অনুমোদন","expense":"বড় খরচের অনুমোদন","return":"Return-এর অনুমোদন"}
    cur=con.execute("""INSERT INTO approvals(type,title,amount,payload,requested_by,requested_at)
        VALUES(?,?,?,?,?,?)""",(kind,titles.get(kind,kind),money(amount),
        json.dumps(payload,ensure_ascii=False,default=str),user["id"] if user else None,now()))
    con.commit()
    raise ValueError(f"মালিকের অনুমোদন লাগবে (Approval #{cur.lastrowid} তৈরি হয়েছে)। "
                     f"মালিক Approve করলে Approval নম্বর দিয়ে আবার চেষ্টা করুন।")

# ---- Transactions (also used by offline sync) ----
def do_purchase(con, user, d):
    op_uuid = d.get("uuid") or str(uuid.uuid4())
    existing = one(con.execute("SELECT * FROM purchases WHERE uuid=?", (op_uuid,)))
    if existing: return {"ok": True, "id": existing["id"], "duplicate": True}
    items = d.get("items") or []
    if not items: raise ValueError("কমপক্ষে একটি IMEI দিতে হবে")
    check_not_locked(con, d.get("date") or date.today().isoformat())
    seen=set()
    for i in items:
        imei=str(i.get("imei1","")).strip()
        if imei in seen: raise ValueError(f"IMEI {imei} একই এন্ট্রিতে দুইবার আছে")
        seen.add(imei)
        if money(i.get("cost_price"))<=0: raise ValueError(f"IMEI {imei}-এর ক্রয়মূল্য সঠিক নয়")
    total = money(sum(money(i.get("cost_price")) for i in items)); paid = money(d.get("paid"))
    if paid<0 or paid>total: raise ValueError("পরিশোধের পরিমাণ মোট ক্রয়মূল্যের বেশি হতে পারবে না")
    invoice = d.get("invoice_no") or f"PUR-{datetime.now():%y%m%d}-{op_uuid[:6].upper()}"
    cur = con.execute("""INSERT INTO purchases(uuid,invoice_no,supplier_id,branch_id,date,total,paid,due,narration,created_by,created_at,paid_at_purchase)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""", (op_uuid, invoice, d["supplier_id"], d["branch_id"], d.get("date") or date.today().isoformat(),
        total, paid, money(total-paid), d.get("narration", ""), user["id"], now(), paid))
    pid = cur.lastrowid
    for i in items:
        imei = str(i.get("imei1", "")).strip()
        if not imei: raise ValueError("IMEI খালি রাখা যাবে না")
        if con.execute("SELECT id FROM imei_units WHERE imei1=?", (imei,)).fetchone():
            raise ValueError(f"IMEI {imei} আগে থেকেই আছে")
        c = con.execute("""INSERT INTO imei_units(imei1,imei2,variant_id,branch_id,purchase_id,cost_price,status,created_at,updated_at)
            VALUES(?,?,?,?,?,?,'in_stock',?,?)""", (imei, i.get("imei2", ""), i["variant_id"], d["branch_id"], pid, money(i.get("cost_price")), now(), now()))
        con.execute("INSERT INTO stock_movements(imei_unit_id,branch_id,type,ref_type,ref_id,date) VALUES(?,?, 'purchase_in','purchase',?,?)",
                    (c.lastrowid, d["branch_id"], pid, d.get("date") or date.today().isoformat()))
    move_money(con, d.get("account_id"), d["branch_id"], d.get("date") or date.today().isoformat(), -paid, "purchase", pid, invoice)
    post_journal(con, user, d.get("date") or date.today().isoformat(), "purchase", "purchase", pid, invoice, [
        (ledger_by_code(con, "120"), total, 0),
        (account_ledger(con, d.get("account_id")), 0, paid),
        (party_ledger_id(con, d["supplier_id"], "201"), 0, money(total - paid))])
    audit(con, user, "create", "purchase", pid, invoice)
    return {"ok": True, "id": pid, "invoice_no": invoice, "total": total, "due": money(total-paid)}


def do_sale(con, user, d):
    op_uuid = d.get("uuid") or str(uuid.uuid4())
    existing = one(con.execute("SELECT * FROM sales WHERE uuid=?", (op_uuid,)))
    if existing: return {"ok": True, "id": existing["id"], "duplicate": True}
    items = d.get("items") or []
    if not items: raise ValueError("কমপক্ষে একটি IMEI দিতে হবে")
    units = []
    for i in items:
        imei = str(i.get("imei1", "")).strip()
        unit = one(con.execute("SELECT * FROM imei_units WHERE imei1=?", (imei,)))
        if not unit: raise ValueError(f"IMEI {imei} স্টকে পাওয়া যায়নি")
        if unit["status"] not in ("in_stock","sr_issued"): raise ValueError(f"IMEI {imei} বিক্রির জন্য পাওয়া যাচ্ছে না ({unit['status']})")
        units.append((unit, money(i.get("sale_price"))))
    check_not_locked(con, d.get("date") or date.today().isoformat())
    gross = money(sum(p for _, p in units))
    if any(p<=0 for _,p in units): raise ValueError("বিক্রয়মূল্য শূন্য বা ঋণাত্মক হতে পারবে না")
    if money(d.get("discount"))<0 or money(d.get("discount"))>gross:
        raise ValueError("ছাড় মোট বিক্রয়মূল্যের বেশি হতে পারবে না")
    total = money(gross - money(d.get("discount"))); paid = money(d.get("paid"))
    if paid<0 or paid>total: raise ValueError("আদায়ের পরিমাণ মোট বিলের বেশি হতে পারবে না")
    check_approval(con, user, "discount", money(d.get("discount")), d)
    party = one(con.execute("SELECT * FROM parties WHERE id=?", (d["party_id"],)))
    if party and money(party.get("credit_limit"))>0 and money(total-paid)>0:
        current_due = money(con.execute("SELECT COALESCE(SUM(due),0) FROM sales WHERE party_id=? AND due>0",
                                        (d["party_id"],)).fetchone()[0]) + max(money(party.get("opening_balance")),0)
        if current_due + money(total-paid) > money(party["credit_limit"]) and not d.get("override_credit_limit"):
            raise ValueError(f"Credit Limit অতিক্রম হবে: বর্তমান বকেয়া {current_due}, Limit {party['credit_limit']}")
    invoice = d.get("invoice_no") or f"INV-{datetime.now():%y%m%d}-{op_uuid[:6].upper()}"
    cur = con.execute("""INSERT INTO sales(uuid,invoice_no,party_id,branch_id,sr_name,date,total,paid,due,discount,narration,created_by,created_at,paid_at_sale)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (op_uuid, invoice, d["party_id"], d["branch_id"], d.get("sr_name", ""),
        d.get("date") or date.today().isoformat(), total, paid, money(total-paid), money(d.get("discount")), d.get("narration", ""), user["id"], now(), paid))
    sid = cur.lastrowid
    for unit, price in units:
        months = con.execute("""SELECT m.warranty_months FROM variants v JOIN models m ON m.id=v.model_id
            WHERE v.id=?""", (unit["variant_id"],)).fetchone()[0] or 12
        from datetime import timedelta as _td
        wend = (date.fromisoformat(d.get("date") or date.today().isoformat()) + _td(days=30*int(months))).isoformat()
        con.execute("UPDATE imei_units SET status='sold',sale_id=?,sale_price=?,branch_id=?,warranty_end=?,updated_at=? WHERE id=?",
                    (sid, price, d["branch_id"], wend, now(), unit["id"]))
        con.execute("INSERT INTO stock_movements(imei_unit_id,branch_id,type,ref_type,ref_id,date) VALUES(?,?,'sale_out','sale',?,?)",
                    (unit["id"], d["branch_id"], sid, d.get("date") or date.today().isoformat()))
    move_money(con, d.get("account_id"), d["branch_id"], d.get("date") or date.today().isoformat(), paid, "sale", sid, invoice)
    cogs = money(sum(u["cost_price"] or 0 for u, _ in units))
    vat_row=con.execute("SELECT value FROM settings WHERE key='vat_in_sales'").fetchone()
    vat_amt=money(total*vat_rate(con)/(100+vat_rate(con))) if vat_row and vat_row[0]=="1" else 0
    post_journal(con, user, d.get("date") or date.today().isoformat(), "sale", "sale", sid, invoice, [
        (account_ledger(con, d.get("account_id")), paid, 0),
        (party_ledger_id(con, d["party_id"]), money(total - paid), 0),
        (mapped_ledger(con, "discount_allowed", "505"), money(d.get("discount")), 0),
        (mapped_ledger(con, "sales", "401"), 0, money(gross - vat_amt)),
        (mapped_ledger(con, "vat_payable", "203"), 0, vat_amt),
        (ledger_by_code(con, "501"), cogs, 0),
        (ledger_by_code(con, "120"), 0, cogs)])
    audit(con, user, "create", "sale", sid, invoice)
    return {"ok": True, "id": sid, "invoice_no": invoice, "total": total, "due": money(total-paid)}


def do_collection(con, user, d):
    op_uuid = d.get("uuid") or str(uuid.uuid4())
    if con.execute("SELECT id FROM collections WHERE uuid=?", (op_uuid,)).fetchone():
        return {"ok": True, "duplicate": True}
    amount = money(d.get("amount"))
    if amount <= 0: raise ValueError("আদায়ের পরিমাণ সঠিক নয়")
    check_not_locked(con, d.get("date") or date.today().isoformat())
    cur = con.execute("""INSERT INTO collections(uuid,party_id,branch_id,account_id,date,amount,method,reference,narration,created_by,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?)""", (op_uuid, d["party_id"], d["branch_id"], d.get("account_id"),
        d.get("date") or date.today().isoformat(), amount, d.get("method", ""), d.get("reference", ""), d.get("narration", ""), user["id"], now()))
    # bill-wise allocation: oldest due first
    left = amount
    for s in rows(con.execute("SELECT * FROM sales WHERE party_id=? AND due>0 ORDER BY date,id", (d["party_id"],))):
        if left <= 0: break
        pay = min(left, s["due"]); left = money(left-pay)
        con.execute("UPDATE sales SET paid=paid+?,due=due-? WHERE id=?", (pay, pay, s["id"]))
    move_money(con, d.get("account_id"), d["branch_id"], d.get("date") or date.today().isoformat(), amount, "collection", cur.lastrowid)
    applied=money(amount-left)
    post_journal(con, user, d.get("date") or date.today().isoformat(), "collection", "collection", cur.lastrowid, "Collection", [
        (account_ledger(con, d.get("account_id")), amount, 0),
        (party_ledger_id(con, d["party_id"]), 0, applied),
        (mapped_ledger(con, "advance_received", "202"), 0, left)])
    audit(con, user, "create", "collection", cur.lastrowid, str(amount))
    return {"ok": True, "id": cur.lastrowid, "unallocated_advance": left}


def do_payment(con, user, d):
    op_uuid = d.get("uuid") or str(uuid.uuid4())
    if con.execute("SELECT id FROM payments WHERE uuid=?", (op_uuid,)).fetchone():
        return {"ok": True, "duplicate": True}
    amount = money(d.get("amount"))
    if amount <= 0: raise ValueError("পরিমাণ সঠিক নয়")
    check_not_locked(con, d.get("date") or date.today().isoformat())
    if d.get("kind") == "expense":
        check_approval(con, user, "expense", amount, d)
    cur = con.execute("""INSERT INTO payments(uuid,kind,party_id,branch_id,account_id,date,amount,head,reference,narration,created_by,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""", (op_uuid, d.get("kind", "expense"), d.get("party_id") or None, d["branch_id"],
        d.get("account_id"), d.get("date") or date.today().isoformat(), amount, d.get("head", ""), d.get("reference", ""),
        d.get("narration", ""), user["id"], now()))
    if d.get("kind") == "supplier_payment" and d.get("party_id"):
        left = amount
        for p in rows(con.execute("SELECT * FROM purchases WHERE supplier_id=? AND due>0 ORDER BY date,id", (d["party_id"],))):
            if left <= 0: break
            pay = min(left, p["due"]); left = money(left-pay)
            con.execute("UPDATE purchases SET paid=paid+?,due=due-? WHERE id=?", (pay, pay, p["id"]))
    move_money(con, d.get("account_id"), d["branch_id"], d.get("date") or date.today().isoformat(), -amount, "payment", cur.lastrowid, d.get("head", ""))
    if d.get("kind") == "supplier_payment":
        post_journal(con, user, d.get("date") or date.today().isoformat(), "supplier_payment", "payment", cur.lastrowid, "Supplier payment", [
            (party_ledger_id(con, d.get("party_id"), "201"), amount, 0),
            (account_ledger(con, d.get("account_id")), 0, amount)])
    else:
        post_journal(con, user, d.get("date") or date.today().isoformat(), "expense", "payment", cur.lastrowid, d.get("head", "Expense"), [
            (expense_ledger(con, d.get("head")), amount, 0),
            (account_ledger(con, d.get("account_id")), 0, amount)])
    audit(con, user, "create", "payment", cur.lastrowid, str(amount))
    return {"ok": True, "id": cur.lastrowid}


def do_daily_line(con, user, d):
    op_uuid = d.get("uuid") or str(uuid.uuid4())
    if con.execute("SELECT id FROM daily_ledger_lines WHERE uuid=?", (op_uuid,)).fetchone():
        return {"ok": True, "duplicate": True}
    cur = con.execute("""INSERT INTO daily_ledger_lines(uuid,branch_id,date,type,name,amount,narration,created_by,created_at)
        VALUES(?,?,?,?,?,?,?,?,?)""", (op_uuid, d["branch_id"], d.get("date") or date.today().isoformat(), d["type"],
        d["name"], money(d.get("amount")), d.get("narration", ""), user["id"], now()))
    amt=money(d.get("amount"))
    if d.get("post_journal") and d["type"]=="deposit":
        post_journal(con,user,d.get("date") or date.today().isoformat(),"daily_deposit",
            "daily_ledger_line",cur.lastrowid,d["name"],[
            (ledger_by_code(con,"101"),amt,0),(mapped_ledger(con,"other_income","404"),0,amt)])
    elif d.get("post_journal") and d["type"]=="expense":
        post_journal(con,user,d.get("date") or date.today().isoformat(),"daily_expense",
            "daily_ledger_line",cur.lastrowid,d["name"],[
            (expense_ledger(con,d["name"]),amt,0),(ledger_by_code(con,"101"),0,amt)])
    audit(con, user, "create", "daily_ledger_line", cur.lastrowid, d["name"])
    return {"ok": True, "id": cur.lastrowid}


OPS = {"purchase": do_purchase, "sale": do_sale, "collection": do_collection,
       "payment": do_payment, "daily_line": do_daily_line}


async def run_op(kind, request, user):
    data = await request.json(); con = db()
    try:
        result = OPS[kind](con, user, data); con.commit(); return result
    except (ValueError, KeyError) as e:
        con.rollback(); raise HTTPException(400, str(e))
    finally:
        con.close()


@app.post("/api/purchase")
async def purchase(request: Request, user=Depends(current_user)): return await run_op("purchase", request, user)


@app.post("/api/sale")
async def sale(request: Request, user=Depends(current_user)): return await run_op("sale", request, user)


@app.post("/api/collection")
async def collection(request: Request, user=Depends(current_user)): return await run_op("collection", request, user)


@app.post("/api/payment")
async def payment(request: Request, user=Depends(current_user)): return await run_op("payment", request, user)


@app.post("/api/daily-ledger/line")
async def daily_line(request: Request, user=Depends(current_user)): return await run_op("daily_line", request, user)


@app.post("/api/transfer")
async def transfer(request: Request, user=Depends(current_user)):
    d = await request.json(); con = db()
    unit = one(con.execute("SELECT * FROM imei_units WHERE imei1=? AND status='in_stock'", (str(d.get("imei1", "")).strip(),)))
    if not unit: con.close(); raise HTTPException(400, "IMEI স্টকে পাওয়া যায়নি")
    con.execute("UPDATE imei_units SET branch_id=?,updated_at=? WHERE id=?", (d["to_branch_id"], now(), unit["id"]))
    con.execute("INSERT INTO stock_movements(imei_unit_id,branch_id,type,ref_type,date,narration) VALUES(?,?,'transfer','transfer',?,?)",
                (unit["id"], d["to_branch_id"], d.get("date") or date.today().isoformat(), d.get("narration", "")))
    audit(con, user, "transfer", "imei", unit["imei1"], str(d["to_branch_id"]))
    con.commit(); con.close(); return {"ok": True}


@app.post("/api/return")
async def returns(request: Request, user=Depends(current_user)):
    d = await request.json(); con = db()
    unit = one(con.execute("SELECT * FROM imei_units WHERE imei1=?", (str(d.get("imei1", "")).strip(),)))
    if not unit: con.close(); raise HTTPException(400, "IMEI পাওয়া যায়নি")
    if user.get("role") != "owner" and not d.get("approval_id"):
        try:
            check_approval(con, user, "return", money(unit.get("sale_price") or unit.get("cost_price")), d)
        except ValueError as e:
            con.close(); raise HTTPException(403, str(e))
    elif d.get("approval_id"):
        try: check_approval(con, user, "return", 0, d)
        except ValueError as e:
            con.close(); raise HTTPException(403, str(e))
    if d.get("type") == "sales_return":
        if unit["status"] != "sold": con.close(); raise HTTPException(400, "এই IMEI বিক্রিত অবস্থায় নেই")
        con.execute("UPDATE imei_units SET status='in_stock',branch_id=?,sale_id=NULL,updated_at=? WHERE id=?",
                    (d["branch_id"], now(), unit["id"]))
    else:
        if unit["status"] != "in_stock": con.close(); raise HTTPException(400, "এই IMEI স্টকে নেই")
        con.execute("UPDATE imei_units SET status='returned_to_supplier',updated_at=? WHERE id=?", (now(), unit["id"]))
    con.execute("INSERT INTO stock_movements(imei_unit_id,branch_id,type,ref_type,date,narration) VALUES(?,?,?,?,?,?)",
                (unit["id"], d["branch_id"], d.get("type", "return"), "return", d.get("date") or date.today().isoformat(), d.get("narration", "")))
    cost=money(unit.get("cost_price")); price=money(unit.get("sale_price") or cost)
    if d.get("type")=="sales_return":
        post_journal(con,user,d.get("date") or date.today().isoformat(),"sales_return",
            "return",unit["id"],unit["imei1"],[
            (mapped_ledger(con,"sales_return","407"),price,0),
            (ledger_by_code(con,"101"),0,price),
            (ledger_by_code(con,"120"),cost,0),(ledger_by_code(con,"501"),0,cost)])
    else:
        post_journal(con,user,d.get("date") or date.today().isoformat(),"purchase_return",
            "return",unit["id"],unit["imei1"],[
            (ledger_by_code(con,"201"),cost,0),
            (mapped_ledger(con,"purchase_return","503"),0,cost)])
    audit(con, user, "return", "imei", unit["imei1"], d.get("type", ""))
    con.commit(); con.close(); return {"ok": True}


@app.post("/api/contra")
async def contra(request: Request, user=Depends(current_user)):
    d = await request.json(); con = db(); amount = money(d.get("amount"))
    if amount <= 0 or d.get("from_account_id") == d.get("to_account_id"):
        con.close(); raise HTTPException(400, "Contra তথ্য সঠিক নয়")
    dt = d.get("date") or date.today().isoformat()
    move_money(con, d["from_account_id"], d["branch_id"], dt, -amount, "contra", None, d.get("narration", ""))
    move_money(con, d["to_account_id"], d["branch_id"], dt, amount, "contra", None, d.get("narration", ""))
    post_journal(con,user,dt,"contra","contra",None,d.get("narration","Contra"),[
        (account_ledger(con,d["to_account_id"]),amount,0),
        (account_ledger(con,d["from_account_id"]),0,amount)])
    audit(con, user, "create", "contra", "", str(amount)); con.commit(); con.close(); return {"ok": True}


@app.get("/api/daily-ledger")
def daily_ledger(branch_id: int = 1, date_: str = "", user=Depends(current_user)):
    dt = date_ or date.today().isoformat(); con = db()
    head = one(con.execute("SELECT * FROM daily_ledgers WHERE branch_id=? AND date=?", (branch_id, dt)))
    lines = rows(con.execute("SELECT * FROM daily_ledger_lines WHERE branch_id=? AND date=? ORDER BY id", (branch_id, dt)))
    con.close()
    ija = money(head["opening_ija"]) if head else 0
    deposit = money(sum(l["amount"] for l in lines if l["type"] == "deposit"))
    expense = money(sum(l["amount"] for l in lines if l["type"] == "expense"))
    return {"date": dt, "branch_id": branch_id, "opening_ija": ija, "lines": lines,
            "total_deposit": deposit, "total_expense": expense, "closing": money(ija + deposit - expense)}


@app.post("/api/daily-ledger/opening")
async def daily_opening(request: Request, user=Depends(current_user)):
    d = await request.json(); con = db()
    con.execute("""INSERT INTO daily_ledgers(branch_id,date,opening_ija) VALUES(?,?,?)
        ON CONFLICT(branch_id,date) DO UPDATE SET opening_ija=excluded.opening_ija""",
                (d["branch_id"], d.get("date") or date.today().isoformat(), money(d.get("opening_ija"))))
    con.commit(); con.close(); return {"ok": True}


@app.get("/api/reports/{name}")
def report(name: str, user=Depends(current_user)):
    con = db(); today = date.today().isoformat()
    queries = {
        "stock": """SELECT b.name brand,m.name model,v.color,v.ram,v.rom,br.name branch,COUNT(i.id) qty,
            COALESCE(SUM(i.cost_price),0) value FROM imei_units i JOIN variants v ON v.id=i.variant_id
            JOIN models m ON m.id=v.model_id JOIN brands b ON b.id=m.brand_id JOIN branches br ON br.id=i.branch_id
            WHERE i.status='in_stock' GROUP BY b.name,m.name,v.id,v.color,v.ram,v.rom,i.branch_id,br.name ORDER BY b.name,m.name""",
        "imei": """SELECT i.id _imei_id,i.imei1,i.imei2,b.name brand,m.name model,v.color,v.ram,v.rom,br.name branch,i.cost_price,i.sale_price,i.status
            FROM imei_units i JOIN variants v ON v.id=i.variant_id JOIN models m ON m.id=v.model_id
            JOIN brands b ON b.id=m.brand_id JOIN branches br ON br.id=i.branch_id ORDER BY i.id DESC LIMIT 500""",
        "sales": "SELECT s.*,p.name party_name,br.name branch FROM sales s JOIN parties p ON p.id=s.party_id JOIN branches br ON br.id=s.branch_id ORDER BY s.date DESC,s.id DESC LIMIT 500",
        "purchases": "SELECT p.*,s.name supplier_name,br.name branch FROM purchases p JOIN parties s ON s.id=p.supplier_id JOIN branches br ON br.id=p.branch_id ORDER BY p.date DESC,p.id DESC LIMIT 500",
        "due": """SELECT p.id _party_id,p.name party,p.type,p.mobile,p.credit_limit,
            COALESCE(SUM(s.due),0)+CASE WHEN p.opening_balance>0 THEN p.opening_balance ELSE 0 END due,
            MIN(s.date) oldest_due_date
            FROM parties p LEFT JOIN sales s ON s.party_id=p.id AND s.due>0
            WHERE p.type IN ('dealer','customer')
            GROUP BY p.id,p.name,p.type,p.mobile,p.credit_limit,p.opening_balance
            HAVING COALESCE(SUM(s.due),0)+CASE WHEN p.opening_balance>0 THEN p.opening_balance ELSE 0 END>0
            ORDER BY due DESC""",
        "supplier-due": """SELECT p.id _party_id,p.name party,p.mobile,
            COALESCE(SUM(x.due),0)+CASE WHEN p.opening_balance<0 THEN -p.opening_balance ELSE 0 END due
            FROM parties p LEFT JOIN purchases x ON x.supplier_id=p.id AND x.due>0
            WHERE p.type='supplier' GROUP BY p.id,p.name,p.mobile,p.opening_balance
            HAVING COALESCE(SUM(x.due),0)+CASE WHEN p.opening_balance<0 THEN -p.opening_balance ELSE 0 END>0
            ORDER BY due DESC""",
        "cashbook": """SELECT m.date,a.id _account_id,a.name account,m.amount,m.ref_type,m.narration FROM account_movements m
            JOIN accounts a ON a.id=m.account_id ORDER BY m.date DESC,m.id DESC LIMIT 500""",
        "expenses": "SELECT * FROM payments WHERE kind='expense' ORDER BY date DESC,id DESC LIMIT 500",
        "collections": """SELECT c.*,p.name party_name,a.name account_name FROM collections c JOIN parties p ON p.id=c.party_id
            LEFT JOIN accounts a ON a.id=c.account_id ORDER BY c.date DESC,c.id DESC LIMIT 500""",
        "low-stock": """SELECT b.name brand,m.name model,v.color,v.ram,v.rom,COUNT(i.id) qty,v.reorder_level
            FROM variants v JOIN models m ON m.id=v.model_id JOIN brands b ON b.id=m.brand_id
            LEFT JOIN imei_units i ON i.variant_id=v.id AND i.status='in_stock' GROUP BY b.name,m.name,v.id,v.reorder_level HAVING COUNT(i.id)<=v.reorder_level ORDER BY qty""",
        "audit": "SELECT * FROM audit_logs ORDER BY id DESC LIMIT 200",
    }
    if name not in queries:
        con.close(); raise HTTPException(404, "Report not found")
    data = rows(con.execute(queries[name])); con.close()
    return {"report": name, "generated_at": now(), "rows": data}


@app.get("/api/search")
def search(q: str, user=Depends(current_user)):
    con = db(); like = f"%{q}%"
    data = {
        "imei": rows(con.execute("SELECT imei1,imei2,status,cost_price,sale_price FROM imei_units WHERE imei1 LIKE ? OR imei2 LIKE ? LIMIT 20", (like, like))),
        "parties": rows(con.execute("SELECT id,type,name,mobile FROM parties WHERE name LIKE ? OR mobile LIKE ? LIMIT 20", (like, like))),
        "sales": rows(con.execute("SELECT invoice_no,date,total,due FROM sales WHERE invoice_no LIKE ? LIMIT 20", (like,))),
        "purchases": rows(con.execute("SELECT invoice_no,date,total,due FROM purchases WHERE invoice_no LIKE ? LIMIT 20", (like,))),
    }
    con.close(); return data


class SyncIn(BaseModel):
    operations: list[dict] = Field(default_factory=list)


@app.post("/api/sync")
def sync(data: SyncIn, user=Depends(current_user)):
    results = []
    for op in data.operations:
        op_uuid = op.get("uuid") or str(uuid.uuid4()); kind = op.get("type"); payload = dict(op.get("payload") or {})
        payload.setdefault("uuid", op_uuid); con = db()
        seen = one(con.execute("SELECT * FROM sync_events WHERE uuid=?", (op_uuid,)))
        if seen:
            results.append({"uuid": op_uuid, "status": seen["status"], "message": seen["message"], "duplicate": True})
            con.close(); continue
        try:
            if kind not in OPS: raise ValueError("Unknown operation")
            result = OPS[kind](con, user, payload)
            con.execute("INSERT INTO sync_events(uuid,type,status,message,created_at) VALUES(?,?,'synced',?,?)",
                        (op_uuid, kind, str(result.get("invoice_no", "ok")), now()))
            con.commit(); results.append({"uuid": op_uuid, "status": "synced", "result": result})
        except Exception as e:  # conflict / validation failure stays visible to the client
            con.rollback(); con2 = db()
            con2.execute("INSERT OR IGNORE INTO sync_events(uuid,type,status,message,created_at) VALUES(?,?,'conflict',?,?)",
                         (op_uuid, kind, str(e), now())); con2.commit(); con2.close()
            results.append({"uuid": op_uuid, "status": "conflict", "message": str(e)})
        finally:
            con.close()
    return {"results": results}



# ---- Phase 1 extension: users, settings, accessories, PDC, service, target, import, backup ----
def require_owner(user):
    if user["role"] != "owner":
        raise HTTPException(403, "এই কাজ শুধু Owner/Admin করতে পারবেন")


@app.post("/api/users")
async def create_user(request: Request, user=Depends(current_user)):
    require_owner(user); d = await request.json(); con = db()
    try:
        cur = con.execute("INSERT INTO users(username,name,role,password_hash) VALUES(?,?,?,?)",
                          (d["username"].strip(), d["name"], d.get("role", "salesman"), pw_hash(d["password"])))
        audit(con, user, "create", "user", cur.lastrowid, d["username"]); con.commit()
        return {"ok": True, "id": cur.lastrowid}
    except sqlite3.IntegrityError:
        raise HTTPException(400, "এই Username আগে থেকেই আছে")
    finally:
        con.close()


@app.get("/api/users")
def list_users(user=Depends(current_user)):
    require_owner(user); con = db()
    data = rows(con.execute("SELECT id,username,name,role,is_active FROM users ORDER BY id")); con.close(); return data


@app.post("/api/change-password")
async def change_password(request: Request, user=Depends(current_user)):
    d = await request.json(); con = db()
    if user["password_hash"] != pw_hash(d.get("old_password", "")):
        con.close(); raise HTTPException(400, "পুরোনো Password সঠিক নয়")
    if len(d.get("new_password", "")) < 6:
        con.close(); raise HTTPException(400, "নতুন Password কমপক্ষে ৬ অক্ষরের হতে হবে")
    con.execute("UPDATE users SET password_hash=? WHERE id=?", (pw_hash(d["new_password"]), user["id"]))
    con.commit(); con.close(); return {"ok": True}


@app.get("/api/settings")
def get_settings(user=Depends(current_user)):
    con = db(); data = {r["key"]: r["value"] for r in con.execute("SELECT * FROM settings")}; con.close(); return data


@app.post("/api/settings")
async def save_settings(request: Request, user=Depends(current_user)):
    require_owner(user); d = await request.json(); con = db()
    for k, v in d.items():
        con.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, str(v)))
    con.commit(); con.close(); return {"ok": True}


@app.get("/api/products")
def list_products(user=Depends(current_user)):
    con = db(); data = rows(con.execute("SELECT * FROM products WHERE is_active=1 ORDER BY name")); con.close(); return data


@app.post("/api/products")
async def create_product(request: Request, user=Depends(current_user)):
    d = await request.json(); con = db()
    cur = con.execute("""INSERT INTO products(name,category,unit,purchase_price,sale_price,stock_qty,reorder_level)
        VALUES(?,?,?,?,?,?,?)""", (d["name"], d.get("category", "accessories"), d.get("unit", "pcs"),
        money(d.get("purchase_price")), money(d.get("sale_price")), float(d.get("stock_qty") or 0), float(d.get("reorder_level") or 5)))
    audit(con, user, "create", "product", cur.lastrowid, d["name"]); con.commit(); con.close()
    return {"ok": True, "id": cur.lastrowid}


@app.post("/api/product-transaction")
async def product_transaction(request: Request, user=Depends(current_user)):
    d = await request.json(); con = db()
    prod = one(con.execute("SELECT * FROM products WHERE id=?", (d["product_id"],)))
    if not prod: con.close(); raise HTTPException(400, "পণ্য পাওয়া যায়নি")
    qty = float(d.get("qty") or 0); rate = money(d.get("rate")); total = money(qty * rate); paid = money(d.get("paid"))
    if qty <= 0: con.close(); raise HTTPException(400, "পরিমাণ সঠিক নয়")
    if d["type"] == "sale" and prod["stock_qty"] < qty:
        con.close(); raise HTTPException(400, f"স্টকে মাত্র {prod['stock_qty']} আছে")
    delta = qty if d["type"] in ("purchase", "adjust_in") else -qty
    con.execute("UPDATE products SET stock_qty=stock_qty+? WHERE id=?", (delta, prod["id"]))
    cur = con.execute("""INSERT INTO product_transactions(uuid,product_id,branch_id,party_id,account_id,type,date,qty,rate,total,paid,narration,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""", (d.get("uuid") or str(uuid.uuid4()), prod["id"], d.get("branch_id", 1),
        d.get("party_id") or None, d.get("account_id") or None, d["type"], d.get("date") or date.today().isoformat(),
        qty, rate, total, paid, d.get("narration", ""), now()))
    if d["type"] == "sale":
        move_money(con, d.get("account_id"), d.get("branch_id", 1), d.get("date") or date.today().isoformat(), paid, "accessory_sale", cur.lastrowid, prod["name"])
    elif d["type"] == "purchase":
        move_money(con, d.get("account_id"), d.get("branch_id", 1), d.get("date") or date.today().isoformat(), -paid, "accessory_purchase", cur.lastrowid, prod["name"])
    if d["type"] == "sale":
        acc_cogs = money((prod["purchase_price"] or 0) * qty)
        post_journal(con, user, d.get("date") or date.today().isoformat(), "accessory_sale", "product_transaction", cur.lastrowid, prod["name"], [
            (account_ledger(con, d.get("account_id")), paid, 0),
            (party_ledger_id(con, d.get("party_id")), money(total - paid), 0),
            (ledger_by_code(con, "402"), 0, total),
            (ledger_by_code(con, "502"), acc_cogs, 0),
            (ledger_by_code(con, "120"), 0, acc_cogs)])
    elif d["type"] == "purchase":
        post_journal(con, user, d.get("date") or date.today().isoformat(), "accessory_purchase", "product_transaction", cur.lastrowid, prod["name"], [
            (ledger_by_code(con, "120"), total, 0),
            (account_ledger(con, d.get("account_id")), 0, paid),
            (party_ledger_id(con, d.get("supplier_id"), "201"), 0, money(total - paid))])
    audit(con, user, "create", "product_transaction", cur.lastrowid, prod["name"])
    con.commit(); con.close(); return {"ok": True, "total": total, "due": money(total - paid)}


@app.get("/api/party-ledger/{party_id}")
def party_ledger(party_id: int, user=Depends(current_user)):
    con = db(); party = one(con.execute("SELECT * FROM parties WHERE id=?", (party_id,)))
    if not party: con.close(); raise HTTPException(404, "Party পাওয়া যায়নি")
    entries = []
    for s in rows(con.execute("SELECT * FROM sales WHERE party_id=? ORDER BY date,id", (party_id,))):
        entries.append({"date": s["date"], "type": "বিক্রয়", "ref": s["invoice_no"], "debit": s["total"], "credit": s.get("paid_at_sale") or 0})
    for p in rows(con.execute("SELECT * FROM purchases WHERE supplier_id=? ORDER BY date,id", (party_id,))):
        entries.append({"date": p["date"], "type": "ক্রয়", "ref": p["invoice_no"], "debit": p.get("paid_at_purchase") or 0, "credit": p["total"]})
    for c in rows(con.execute("SELECT * FROM collections WHERE party_id=? ORDER BY date,id", (party_id,))):
        entries.append({"date": c["date"], "type": "আদায়", "ref": c["reference"] or "", "debit": 0, "credit": c["amount"]})
    for p in rows(con.execute("SELECT * FROM payments WHERE party_id=? ORDER BY date,id", (party_id,))):
        entries.append({"date": p["date"], "type": "পরিশোধ", "ref": p["reference"] or p["head"] or "", "debit": p["amount"], "credit": 0})
    entries.sort(key=lambda x: x["date"])
    balance = money(party["opening_balance"])
    for e in entries:
        balance = money(balance + e["debit"] - e["credit"]); e["balance"] = balance
    con.close(); return {"party": party, "opening_balance": party["opening_balance"], "entries": entries, "closing_balance": balance}


@app.get("/api/reports-extra/ageing")
def ageing(user=Depends(current_user)):
    con = db(); today = date.today(); out = {}
    for s in rows(con.execute("""SELECT s.*,p.name party_name FROM sales s JOIN parties p ON p.id=s.party_id WHERE s.due>0""")):
        days = (today - date.fromisoformat(s["date"])).days
        bucket = "০-৩০ দিন" if days <= 30 else "৩১-৬০ দিন" if days <= 60 else "৬১-৯০ দিন" if days <= 90 else "৯০+ দিন"
        row = out.setdefault(s["party_id"], {"_party_id": s["party_id"], "party": s["party_name"], "০-৩০ দিন": 0, "৩১-৬০ দিন": 0, "৬১-৯০ দিন": 0, "৯০+ দিন": 0, "মোট": 0})
        row[bucket] = money(row[bucket] + s["due"]); row["মোট"] = money(row["মোট"] + s["due"])
    con.close(); return {"rows": sorted(out.values(), key=lambda x: -x["মোট"])}


@app.get("/api/imei-history/{imei}")
def imei_history(imei: str, user=Depends(current_user)):
    con = db()
    unit = one(con.execute("""SELECT i.*,b.name brand,m.name model,v.color,v.ram,v.rom,br.name branch
        FROM imei_units i JOIN variants v ON v.id=i.variant_id JOIN models m ON m.id=v.model_id
        JOIN brands b ON b.id=m.brand_id JOIN branches br ON br.id=i.branch_id WHERE i.imei1=? OR i.imei2=?""", (imei, imei)))
    if not unit: con.close(); raise HTTPException(404, "IMEI পাওয়া যায়নি")
    moves = rows(con.execute("SELECT * FROM stock_movements WHERE imei_unit_id=? ORDER BY id", (unit["id"],)))
    sale = one(con.execute("SELECT s.*,p.name party_name FROM sales s JOIN parties p ON p.id=s.party_id WHERE s.id=?", (unit["sale_id"],))) if unit["sale_id"] else None
    con.close()
    in_warranty = bool(unit["warranty_end"] and unit["warranty_end"] >= date.today().isoformat())
    return {"unit": unit, "movements": moves, "sale": sale, "in_warranty": in_warranty}


@app.post("/api/cheques")
async def create_cheque(request: Request, user=Depends(current_user)):
    d = await request.json(); con = db()
    cur = con.execute("""INSERT INTO cheques(uuid,party_id,branch_id,type,bank,cheque_no,cheque_date,receive_date,amount,status,reference,narration,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,'in_hand',?,?,?)""", (d.get("uuid") or str(uuid.uuid4()), d["party_id"], d.get("branch_id", 1),
        d.get("type", "received"), d.get("bank", ""), d["cheque_no"], d["cheque_date"],
        d.get("receive_date") or date.today().isoformat(), money(d.get("amount")), d.get("reference", ""), d.get("narration", ""), now()))
    con.execute("INSERT INTO cheque_events(cheque_id,event_type,event_date) VALUES(?,'received',?)",
                (cur.lastrowid, d.get("receive_date") or date.today().isoformat()))
    audit(con, user, "create", "cheque", cur.lastrowid, d["cheque_no"]); con.commit(); con.close()
    return {"ok": True, "id": cur.lastrowid}


@app.get("/api/cheques")
def list_cheques(user=Depends(current_user)):
    con = db()
    data = rows(con.execute("""SELECT c.*,p.name party_name FROM cheques c JOIN parties p ON p.id=c.party_id
        ORDER BY c.cheque_date,c.id""")); con.close(); return data


@app.post("/api/cheques/{cheque_id}/status")
async def cheque_status(cheque_id: int, request: Request, user=Depends(current_user)):
    d = await request.json(); con = db()
    if d["status"] not in ("in_hand", "honoured", "bounced", "returned"):
        con.close(); raise HTTPException(400, "অবস্থা সঠিক নয়")
    con.execute("UPDATE cheques SET status=? WHERE id=?", (d["status"], cheque_id))
    if d.get("cheque_date"):
        con.execute("UPDATE cheques SET cheque_date=? WHERE id=?", (d["cheque_date"], cheque_id))
    con.execute("INSERT INTO cheque_events(cheque_id,event_type,event_date,narration) VALUES(?,?,?,?)",
                (cheque_id, d["status"], d.get("date") or date.today().isoformat(), d.get("narration", "")))
    chq=one(con.execute("SELECT * FROM cheques WHERE id=?",(cheque_id,)))
    if chq:
        amt=money(chq["amount"]); dt=d.get("date") or date.today().isoformat()
        if d["status"]=="honoured" and chq["type"]=="received":
            post_journal(con,user,dt,"cheque_honoured","cheque",cheque_id,chq["cheque_no"],[
                (ledger_by_code(con,"102"),amt,0),(mapped_ledger(con,"cheque_in_hand","115"),0,amt)])
        elif d["status"] in ("bounced","returned") and chq["type"]=="received":
            post_journal(con,user,dt,"cheque_bounced","cheque",cheque_id,chq["cheque_no"],[
                (party_ledger_id(con,chq["party_id"]),amt,0),(mapped_ledger(con,"cheque_in_hand","115"),0,amt)])
        elif d["status"]=="honoured" and chq["type"]=="payment":
            post_journal(con,user,dt,"cheque_paid","cheque",cheque_id,chq["cheque_no"],[
                (party_ledger_id(con,chq["party_id"],"201"),amt,0),(ledger_by_code(con,"102"),0,amt)])
    audit(con, user, "status", "cheque", cheque_id, d["status"]); con.commit(); con.close(); return {"ok": True}


@app.post("/api/service-jobs")
async def create_service_job(request: Request, user=Depends(current_user)):
    d = await request.json(); con = db()
    job_no = "JOB-" + datetime.now().strftime("%y%m%d") + "-" + uuid.uuid4().hex[:5].upper()
    cur = con.execute("""INSERT INTO service_jobs(job_no,imei1,customer_name,mobile,problem,service_centre,status,charge,receive_date,narration,created_at)
        VALUES(?,?,?,?,?,?,'received',?,?,?,?)""", (job_no, d.get("imei1", ""), d.get("customer_name", ""), d.get("mobile", ""),
        d.get("problem", ""), d.get("service_centre", ""), money(d.get("charge")),
        d.get("receive_date") or date.today().isoformat(), d.get("narration", ""), now()))
    audit(con, user, "create", "service_job", cur.lastrowid, job_no); con.commit(); con.close()
    return {"ok": True, "job_no": job_no}


@app.get("/api/service-jobs")
def list_service_jobs(user=Depends(current_user)):
    con = db(); data = rows(con.execute("SELECT * FROM service_jobs ORDER BY id DESC LIMIT 300")); con.close(); return data


@app.post("/api/service-jobs/{job_id}/status")
async def service_status(job_id: int, request: Request, user=Depends(current_user)):
    d = await request.json(); con = db()
    con.execute("UPDATE service_jobs SET status=?,delivery_date=? WHERE id=?",
                (d["status"], d.get("delivery_date") or None, job_id))
    audit(con, user, "status", "service_job", job_id, d["status"]); con.commit(); con.close(); return {"ok": True}


@app.post("/api/targets")
async def save_target(request: Request, user=Depends(current_user)):
    d = await request.json(); con = db()
    con.execute("""INSERT INTO targets(sr_name,month,sales_target,collection_target,commission_percent) VALUES(?,?,?,?,?)
        ON CONFLICT(sr_name,month) DO UPDATE SET sales_target=excluded.sales_target,
        collection_target=excluded.collection_target,commission_percent=excluded.commission_percent""",
        (d["sr_name"], d["month"], money(d.get("sales_target")), money(d.get("collection_target")), float(d.get("commission_percent") or 0)))
    con.commit(); con.close(); return {"ok": True}


@app.get("/api/targets/report")
def target_report(month: str = "", user=Depends(current_user)):
    month = month or date.today().strftime("%Y-%m"); con = db(); out = []
    for t in rows(con.execute("SELECT * FROM targets WHERE month=? ORDER BY sr_name", (month,))):
        sales = con.execute("SELECT COALESCE(SUM(total),0) FROM sales WHERE sr_name=? AND substr(date,1,7)=?",
                            (t["sr_name"], month)).fetchone()[0]
        out.append({**t, "actual_sales": money(sales),
                    "achievement_percent": round(100 * sales / t["sales_target"], 1) if t["sales_target"] else 0,
                    "commission": money(sales * t["commission_percent"] / 100)})
    con.close(); return {"month": month, "rows": out}


@app.get("/api/notifications")
def notifications(user=Depends(current_user)):
    con = db(); items = []
    for r in rows(con.execute("""SELECT b.name brand,m.name model,COUNT(i.id) qty FROM variants v
            JOIN models m ON m.id=v.model_id JOIN brands b ON b.id=m.brand_id
            LEFT JOIN imei_units i ON i.variant_id=v.id AND i.status='in_stock'
            GROUP BY b.name,m.name,v.id,v.reorder_level HAVING COUNT(i.id)<=v.reorder_level""")):
        items.append({"type": "low_stock", "message": f"{r['brand']} {r['model']} স্টক মাত্র {r['qty']}টি"})
    for r in rows(con.execute("SELECT * FROM cheques WHERE status='in_hand' AND cheque_date<=date('now','+7 day') ORDER BY cheque_date")):
        items.append({"type": "pdc_due", "message": f"চেক {r['cheque_no']} মেয়াদ {r['cheque_date']}, পরিমাণ {r['amount']}"})
    for r in rows(con.execute("""SELECT p.name,SUM(s.due) due FROM sales s JOIN parties p ON p.id=s.party_id
            WHERE s.due>0 AND s.date<=date('now','-30 day') GROUP BY p.id,p.name""")):
        items.append({"type": "old_due", "message": f"{r['name']}-এর ৩০ দিনের বেশি পুরোনো বকেয়া {money(r['due'])}"})
    con.close(); return {"items": items}


@app.post("/api/import/{kind}")
async def import_csv(kind: str, request: Request, user=Depends(current_user)):
    require_owner(user); d = await request.json()
    reader = csv.DictReader(io.StringIO(d.get("csv", ""))); con = db(); added = 0; errors = []
    for n, row in enumerate(reader, 2):
        try:
            if kind == "parties":
                con.execute("INSERT INTO parties(type,name,mobile,address,area,credit_limit,opening_balance) VALUES(?,?,?,?,?,?,?)",
                            (row.get("type", "dealer"), row["name"], row.get("mobile", ""), row.get("address", ""),
                             row.get("area", ""), money(row.get("credit_limit")), money(row.get("opening_balance"))))
            elif kind == "imei-stock":
                con.execute("""INSERT INTO imei_units(imei1,imei2,variant_id,branch_id,cost_price,status,created_at,updated_at)
                    VALUES(?,?,?,?,?,'in_stock',?,?)""", (row["imei1"].strip(), row.get("imei2", ""),
                    int(row["variant_id"]), int(row.get("branch_id") or 1), money(row.get("cost_price")), now(), now()))
            else:
                raise HTTPException(404, "Unknown import")
            added += 1
        except Exception as e:
            errors.append(f"লাইন {n}: {e}")
    audit(con, user, "import", kind, "", f"added={added} errors={len(errors)}")
    con.commit(); con.close(); return {"ok": True, "added": added, "errors": errors}


@app.get("/api/backup")
def backup(user=Depends(current_user)):
    require_owner(user)
    if DATABASE_URL:
        raise HTTPException(400, "Online (Supabase) মোডে Backup Supabase Dashboard থেকে নিন")
    return FileResponse(DB_PATH, filename=f"erp-backup-{date.today().isoformat()}.db",
                        media_type="application/octet-stream")



# ---- Accounts reports, manual journal, backfill, payroll ----
@app.get("/api/accounts/chart")
def chart_of_accounts(user=Depends(current_user)):
    con = db(); data = rows(con.execute("SELECT * FROM ledgers WHERE is_active=1 ORDER BY code")); con.close(); return data


@app.post("/api/accounts/ledgers")
async def create_ledger(request: Request, user=Depends(current_user)):
    d = await request.json(); con = db()
    try:
        cur = con.execute("INSERT INTO ledgers(code,name,type,opening_balance) VALUES(?,?,?,?)",
                          (d["code"], d["name"], d["type"], money(d.get("opening_balance"))))
        con.commit(); return {"ok": True, "id": cur.lastrowid}
    except sqlite3.IntegrityError:
        raise HTTPException(400, "এই Ledger Code আগে থেকেই আছে")
    finally:
        con.close()


@app.post("/api/accounts/journal")
async def manual_journal(request: Request, user=Depends(current_user)):
    d = await request.json(); con = db()
    try:
        lines = [(int(l["ledger_id"]), money(l.get("debit")), money(l.get("credit"))) for l in d.get("lines", [])]
        vid = post_journal(con, user, d.get("date") or date.today().isoformat(), "manual", "manual",
                           int(datetime.now().timestamp() * 1000) % 2000000000, d.get("narration", ""), lines)
        audit(con, user, "create", "journal", vid, d.get("narration", ""))
        con.commit(); return {"ok": True, "id": vid}
    except ValueError as e:
        con.rollback(); raise HTTPException(400, str(e))
    finally:
        con.close()


def ledger_balances(con, date_from="", date_to=""):
    where, params = "", []
    if date_from: where += " AND j.date>=?"; params.append(date_from)
    if date_to: where += " AND j.date<=?"; params.append(date_to)
    return rows(con.execute(f"""SELECT l.id,l.code,l.name,l.type,l.opening_balance,
        COALESCE(SUM(CASE WHEN j.id IS NOT NULL THEN jl.debit END),0) debit,
        COALESCE(SUM(CASE WHEN j.id IS NOT NULL THEN jl.credit END),0) credit
        FROM ledgers l LEFT JOIN journal_lines jl ON jl.ledger_id=l.id
        LEFT JOIN journal_vouchers j ON j.id=jl.voucher_id {where}
        WHERE l.is_active=1 GROUP BY l.id ORDER BY l.code""", params))


@app.get("/api/accounts/trial-balance")
def trial_balance(user=Depends(current_user)):
    con = db(); out = []
    for r in ledger_balances(con):
        bal = money(r["opening_balance"] + r["debit"] - r["credit"])
        out.append({**r, "balance": bal, "debit_balance": bal if bal > 0 else 0,
                    "credit_balance": -bal if bal < 0 else 0})
    con.close()
    return {"rows": [r for r in out if r["balance"] or r["debit"] or r["credit"]],
            "total_debit": money(sum(r["debit_balance"] for r in out)),
            "total_credit": money(sum(r["credit_balance"] for r in out))}


@app.get("/api/accounts/profit-loss")
def profit_loss(date_from: str = "", date_to: str = "", user=Depends(current_user)):
    con = db(); income, expense = [], []
    for r in ledger_balances(con, date_from, date_to):
        if r["type"] == "income":
            amt = money(r["credit"] - r["debit"])
            if amt: income.append({"id": r["id"], "code": r["code"], "name": r["name"], "amount": amt})
        elif r["type"] == "expense":
            amt = money(r["debit"] - r["credit"])
            if amt: expense.append({"id": r["id"], "code": r["code"], "name": r["name"], "amount": amt})
    con.close()
    ti, te = money(sum(x["amount"] for x in income)), money(sum(x["amount"] for x in expense))
    return {"income": income, "expense": expense, "total_income": ti, "total_expense": te,
            "net_profit": money(ti - te)}


@app.get("/api/accounts/balance-sheet")
def balance_sheet(user=Depends(current_user)):
    con = db(); assets, liabilities, equity = [], [], []
    profit = 0
    for r in ledger_balances(con):
        bal = money(r["opening_balance"] + r["debit"] - r["credit"])
        if r["type"] == "asset" and bal: assets.append({"id": r["id"], "code": r["code"], "name": r["name"], "amount": bal})
        elif r["type"] == "liability" and bal: liabilities.append({"id": r["id"], "code": r["code"], "name": r["name"], "amount": money(-bal)})
        elif r["type"] == "equity" and bal: equity.append({"id": r["id"], "code": r["code"], "name": r["name"], "amount": money(-bal)})
        elif r["type"] == "income": profit += r["credit"] - r["debit"]
        elif r["type"] == "expense": profit -= r["debit"] - r["credit"]
    con.close()
    ta = money(sum(x["amount"] for x in assets))
    tl = money(sum(x["amount"] for x in liabilities))
    te = money(sum(x["amount"] for x in equity))
    return {"assets": assets, "liabilities": liabilities, "equity": equity,
            "current_profit": money(profit), "total_assets": ta,
            "total_liabilities_equity_profit": money(tl + te + profit),
            "balanced": ta == money(tl + te + profit)}


@app.get("/api/accounts/ledger/{ledger_id}")
def ledger_report(ledger_id: int, user=Depends(current_user)):
    con = db(); led = one(con.execute("SELECT * FROM ledgers WHERE id=?", (ledger_id,)))
    if not led: con.close(); raise HTTPException(404, "Ledger পাওয়া যায়নি")
    entries = rows(con.execute("""SELECT j.id voucher_id,j.date,j.voucher_no,j.type,j.narration,jl.debit,jl.credit
        FROM journal_lines jl JOIN journal_vouchers j ON j.id=jl.voucher_id
        WHERE jl.ledger_id=? ORDER BY j.date,j.id""", (ledger_id,)))
    bal = money(led["opening_balance"])
    for e in entries:
        bal = money(bal + e["debit"] - e["credit"]); e["balance"] = bal
    con.close(); return {"ledger": led, "entries": entries, "closing_balance": bal}


@app.get("/api/accounts/journals")
def journal_list(user=Depends(current_user)):
    con = db()
    data = rows(con.execute("""SELECT j.*,COALESCE(SUM(jl.debit),0) total FROM journal_vouchers j
        LEFT JOIN journal_lines jl ON jl.voucher_id=j.id GROUP BY j.id ORDER BY j.date DESC,j.id DESC LIMIT 300"""))
    con.close(); return data


@app.post("/api/accounts/backfill")
def accounts_backfill(user=Depends(current_user)):
    """Regenerate auto journals for transactions entered before accounts existed."""
    require_owner(user); con = db(); made = 0
    try:
        for p in rows(con.execute("SELECT * FROM purchases")):
            if post_journal(con, user, p["date"], "purchase", "purchase", p["id"], p["invoice_no"], [
                    (ledger_by_code(con, "120"), p["total"], 0),
                    (ledger_by_code(con, "101"), 0, p["paid_at_purchase"] or 0),
                    (ledger_by_code(con, "201"), 0, money(p["total"] - (p["paid_at_purchase"] or 0)))]): made += 1
        for s in rows(con.execute("SELECT * FROM sales")):
            cogs = con.execute("SELECT COALESCE(SUM(cost_price),0) FROM imei_units WHERE sale_id=?", (s["id"],)).fetchone()[0]
            if post_journal(con, user, s["date"], "sale", "sale", s["id"], s["invoice_no"], [
                    (ledger_by_code(con, "101"), s["paid_at_sale"] or 0, 0),
                    (ledger_by_code(con, "110"), money(s["total"] - (s["paid_at_sale"] or 0)), 0),
                    (ledger_by_code(con, "401"), 0, s["total"]),
                    (ledger_by_code(con, "501"), cogs, 0),
                    (ledger_by_code(con, "120"), 0, cogs)]): made += 1
        for c in rows(con.execute("SELECT * FROM collections")):
            if post_journal(con, user, c["date"], "collection", "collection", c["id"], "Collection", [
                    (account_ledger(con, c["account_id"]), c["amount"], 0),
                    (ledger_by_code(con, "110"), 0, c["amount"])]): made += 1
        for p in rows(con.execute("SELECT * FROM payments")):
            if p["kind"] == "supplier_payment":
                lines = [(ledger_by_code(con, "201"), p["amount"], 0),
                         (account_ledger(con, p["account_id"]), 0, p["amount"])]
                jtype = "supplier_payment"
            else:
                lines = [(expense_ledger(con, p["head"]), p["amount"], 0),
                         (account_ledger(con, p["account_id"]), 0, p["amount"])]
                jtype = "expense"
            if post_journal(con, user, p["date"], jtype, "payment", p["id"], p["head"] or jtype, lines): made += 1
        con.commit(); return {"ok": True, "journals_created": made}
    finally:
        con.close()


# ---- Payroll ----
@app.get("/api/employees")
def list_employees(user=Depends(current_user)):
    con = db(); data = rows(con.execute("SELECT * FROM employees WHERE is_active=1 ORDER BY name")); con.close(); return data


@app.post("/api/employees")
async def create_employee(request: Request, user=Depends(current_user)):
    d = await request.json(); con = db()
    cur = con.execute("""INSERT INTO employees(name,designation,branch_id,mobile,join_date,basic_salary,allowance)
        VALUES(?,?,?,?,?,?,?)""", (d["name"], d.get("designation", ""), d.get("branch_id", 1), d.get("mobile", ""),
        d.get("join_date") or date.today().isoformat(), money(d.get("basic_salary")), money(d.get("allowance"))))
    audit(con, user, "create", "employee", cur.lastrowid, d["name"]); con.commit(); con.close()
    return {"ok": True, "id": cur.lastrowid}


@app.post("/api/attendance")
async def save_attendance(request: Request, user=Depends(current_user)):
    d = await request.json(); con = db()
    con.execute("""INSERT INTO attendance(employee_id,month,present_days,absent_days,leave_days) VALUES(?,?,?,?,?)
        ON CONFLICT(employee_id,month) DO UPDATE SET present_days=excluded.present_days,
        absent_days=excluded.absent_days,leave_days=excluded.leave_days""",
        (d["employee_id"], d["month"], float(d.get("present_days") or 0),
         float(d.get("absent_days") or 0), float(d.get("leave_days") or 0)))
    con.commit(); con.close(); return {"ok": True}


@app.post("/api/payroll/generate")
async def generate_payroll(request: Request, user=Depends(current_user)):
    d = await request.json(); month = d.get("month") or date.today().strftime("%Y-%m")
    con = db(); made = []
    for e in rows(con.execute("SELECT * FROM employees WHERE is_active=1")):
        att = one(con.execute("SELECT * FROM attendance WHERE employee_id=? AND month=?", (e["id"], month)))
        absent = att["absent_days"] if att else 0
        per_day = money(e["basic_salary"] / 30)
        deduction = money(per_day * absent + money((d.get("deductions") or {}).get(str(e["id"]), 0)))
        advance = money((d.get("advances") or {}).get(str(e["id"]), 0))
        gross = money(e["basic_salary"] + e["allowance"])
        net = money(gross - deduction - advance)
        con.execute("""INSERT INTO payrolls(employee_id,month,basic_salary,allowance,gross,deduction,advance,net,status)
            VALUES(?,?,?,?,?,?,?,?,'generated')
            ON CONFLICT(employee_id,month) DO UPDATE SET basic_salary=excluded.basic_salary,
            allowance=excluded.allowance,gross=excluded.gross,deduction=excluded.deduction,
            advance=excluded.advance,net=excluded.net WHERE payrolls.status='generated'""",
            (e["id"], month, e["basic_salary"], e["allowance"], gross, deduction, advance, net))
        made.append({"employee": e["name"], "gross": gross, "deduction": deduction, "advance": advance, "net": net})
    audit(con, user, "generate", "payroll", month, f"{len(made)} employees")
    con.commit(); con.close(); return {"ok": True, "month": month, "rows": made}


@app.get("/api/payroll")
def list_payroll(month: str = "", user=Depends(current_user)):
    month = month or date.today().strftime("%Y-%m"); con = db()
    data = rows(con.execute("""SELECT p.*,e.name employee_name,e.designation FROM payrolls p
        JOIN employees e ON e.id=p.employee_id WHERE p.month=? ORDER BY e.name""", (month,)))
    con.close(); return {"month": month, "rows": data,
                         "total_net": money(sum(r["net"] for r in data))}


@app.post("/api/payroll/{payroll_id}/pay")
async def pay_salary(payroll_id: int, request: Request, user=Depends(current_user)):
    d = await request.json(); con = db()
    pr = one(con.execute("""SELECT p.*,e.name employee_name FROM payrolls p JOIN employees e ON e.id=p.employee_id
        WHERE p.id=?""", (payroll_id,)))
    if not pr: con.close(); raise HTTPException(404, "Payroll পাওয়া যায়নি")
    if pr["status"] == "paid": con.close(); raise HTTPException(400, "এই বেতন আগেই পরিশোধ হয়েছে")
    dt = d.get("date") or date.today().isoformat()
    post_journal(con, user, dt, "payroll", "payroll", payroll_id, f"Salary {pr['month']} - {pr['employee_name']}", [
        (ledger_by_code(con, "601"), money(pr["gross"] - pr["deduction"]), 0),
        (ledger_by_code(con, "140"), 0, pr["advance"]),
        (account_ledger(con, d.get("account_id")), 0, pr["net"])])
    move_money(con, d.get("account_id"), 1, dt, -pr["net"], "payroll", payroll_id, pr["employee_name"])
    con.execute("UPDATE payrolls SET status='paid',paid_date=?,account_id=? WHERE id=?",
                (dt, d.get("account_id"), payroll_id))
    audit(con, user, "pay", "payroll", payroll_id, pr["employee_name"])
    con.commit(); con.close(); return {"ok": True, "net": pr["net"]}



@app.get("/api/invoices/{invoice_ref}")
def invoice_details(invoice_ref: str, user=Depends(current_user)):
    con = db()
    sale = one(con.execute("""SELECT s.*,p.name party_name,p.mobile party_mobile,p.address party_address,
        br.name branch_name FROM sales s JOIN parties p ON p.id=s.party_id
        JOIN branches br ON br.id=s.branch_id
        WHERE s.invoice_no=? OR CAST(s.id AS TEXT)=?""", (invoice_ref, invoice_ref)))
    if not sale:
        con.close(); raise HTTPException(404, "Invoice পাওয়া যায়নি")
    items = rows(con.execute("""SELECT i.id _imei_id,i.imei1,i.imei2,i.sale_price,i.warranty_end,b.name brand,
        m.name model,v.color,v.ram,v.rom FROM imei_units i
        JOIN variants v ON v.id=i.variant_id JOIN models m ON m.id=v.model_id
        JOIN brands b ON b.id=m.brand_id WHERE i.sale_id=? ORDER BY i.id""", (sale["id"],)))
    settings = {r["key"]: r["value"] for r in con.execute("SELECT * FROM settings")}
    con.close()
    return {"sale": sale, "items": items, "settings": settings,
            "subtotal": money(sum(i["sale_price"] or 0 for i in items))}



@app.post("/api/accounts/closing-stock")
async def closing_stock_adjustment(request: Request, user=Depends(current_user)):
    """Trading adjustment: Dr Inventory, Cr Purchase/COGS for closing stock value."""
    require_owner(user); d = await request.json(); con = db()
    dt = d.get("date") or date.today().isoformat()
    amount = money(d.get("amount"))
    if not amount:
        amount = money(con.execute(
            "SELECT COALESCE(SUM(cost_price),0) FROM imei_units WHERE status='in_stock'").fetchone()[0]
            + con.execute("SELECT COALESCE(SUM(stock_qty*purchase_price),0) FROM products WHERE is_active=1").fetchone()[0])
    if amount <= 0:
        con.close(); raise HTTPException(400, "Closing Stock-এর মূল্য সঠিক নয়")
    ref_id = int(dt.replace("-", ""))
    existing = one(con.execute(
        "SELECT * FROM journal_vouchers WHERE ref_type='closing_stock' AND ref_id=?", (ref_id,)))
    if existing:
        con.close(); return {"ok": True, "duplicate": True, "date": dt,
                             "message": "এই তারিখের Closing Stock সমন্বয় আগেই দেওয়া হয়েছে"}
    purchase = one(con.execute("SELECT id FROM ledgers WHERE lower(name)='purchase a/c'"))
    credit_ledger = purchase["id"] if purchase else ledger_by_code(con, "501")
    vid = post_journal(con, user, dt, "closing_stock", "closing_stock", ref_id,
                       d.get("narration") or "Closing stock adjustment", [
                           (ledger_by_code(con, "120"), amount, 0),
                           (credit_ledger, 0, amount)])
    audit(con, user, "create", "closing_stock", vid, str(amount))
    con.commit(); con.close()
    return {"ok": True, "id": vid, "date": dt, "amount": amount}



# ---- Advanced features (v0.5, Troyee-style) ----
ADV_SCHEMA = """
CREATE TABLE IF NOT EXISTS price_history(id INTEGER PRIMARY KEY, variant_id INTEGER, dealer_price REAL, retail_price REAL, effective_date TEXT, created_by INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY, order_no TEXT, type TEXT, party_id INTEGER, branch_id INTEGER, date TEXT, valid_until TEXT, items TEXT, qty REAL DEFAULT 0, amount REAL DEFAULT 0, status TEXT DEFAULT 'pending', narration TEXT, created_by INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS stock_adjustments(id INTEGER PRIMARY KEY, date TEXT, branch_id INTEGER, imei1 TEXT, product_id INTEGER, qty_change REAL DEFAULT 0, reason TEXT, status TEXT, narration TEXT, created_by INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS day_closes(id INTEGER PRIMARY KEY, branch_id INTEGER, date TEXT, counted_cash REAL, system_cash REAL, difference REAL, narration TEXT, created_by INTEGER, created_at TEXT, UNIQUE(branch_id,date));
CREATE TABLE IF NOT EXISTS fixed_assets(id INTEGER PRIMARY KEY, name TEXT, branch_id INTEGER, purchase_date TEXT, cost REAL, salvage_value REAL DEFAULT 0, life_years REAL DEFAULT 5, narration TEXT, is_active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS budgets(id INTEGER PRIMARY KEY, month TEXT, head TEXT, amount REAL, UNIQUE(month,head));
CREATE TABLE IF NOT EXISTS scheme_claims(id INTEGER PRIMARY KEY, supplier_id INTEGER, period TEXT, scheme_name TEXT, amount REAL, status TEXT DEFAULT 'claimed', receive_date TEXT, narration TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS emi_plans(id INTEGER PRIMARY KEY, party_id INTEGER, item TEXT, total REAL, down_payment REAL DEFAULT 0, months INTEGER, monthly REAL, start_date TEXT, paid_installments INTEGER DEFAULT 0, status TEXT DEFAULT 'active', created_at TEXT);
CREATE TABLE IF NOT EXISTS bank_reconciliations(id INTEGER PRIMARY KEY, account_id INTEGER, date TEXT, statement_balance REAL, system_balance REAL, difference REAL, narration TEXT, created_by INTEGER, created_at TEXT);
"""
def ensure_adv(con):
    con.executescript(ADV_SCHEMA)

@app.get("/api/advanced/overview")
def adv_overview(user=Depends(current_user)):
    con=db(); ensure_adv(con)
    data={
      "price_history": rows(con.execute("SELECT ph.*,b.name brand,m.name model FROM price_history ph JOIN variants v ON v.id=ph.variant_id JOIN models m ON m.id=v.model_id JOIN brands b ON b.id=m.brand_id ORDER BY ph.id DESC LIMIT 30")),
      "orders": rows(con.execute("SELECT o.*,p.name party_name FROM orders o LEFT JOIN parties p ON p.id=o.party_id ORDER BY o.id DESC LIMIT 50")),
      "adjustments": rows(con.execute("SELECT * FROM stock_adjustments ORDER BY id DESC LIMIT 30")),
      "day_closes": rows(con.execute("SELECT * FROM day_closes ORDER BY date DESC LIMIT 20")),
      "assets": rows(con.execute("SELECT * FROM fixed_assets WHERE is_active=1 ORDER BY id DESC")),
      "budgets": rows(con.execute("SELECT * FROM budgets ORDER BY month DESC,head")),
      "claims": rows(con.execute("SELECT c.*,p.name supplier_name FROM scheme_claims c LEFT JOIN parties p ON p.id=c.supplier_id ORDER BY c.id DESC LIMIT 30")),
      "emi": rows(con.execute("SELECT e.*,p.name party_name FROM emi_plans e LEFT JOIN parties p ON p.id=e.party_id ORDER BY e.id DESC LIMIT 30")),
      "reconciliations": rows(con.execute("SELECT r.*,a.name account_name FROM bank_reconciliations r LEFT JOIN accounts a ON a.id=r.account_id ORDER BY r.id DESC LIMIT 20")),
      "credit_limits": rows(con.execute("""SELECT p.id,p.name,p.type,p.credit_limit,
          COALESCE((SELECT SUM(due) FROM sales WHERE party_id=p.id AND due>0),0)+MAX(p.opening_balance,0) current_due
          FROM parties p WHERE p.credit_limit>0 ORDER BY current_due DESC""")),
      "stock_ageing": rows(con.execute("""SELECT CASE WHEN julianday('now')-julianday(created_at)<=30 THEN '0-30 দিন'
          WHEN julianday('now')-julianday(created_at)<=60 THEN '31-60 দিন'
          WHEN julianday('now')-julianday(created_at)<=90 THEN '61-90 দিন' ELSE '90+ দিন' END bucket,
          COUNT(*) qty, COALESCE(SUM(cost_price),0) value FROM imei_units WHERE status='in_stock' GROUP BY bucket""")),
      "top_dealers": rows(con.execute("""SELECT p.name,COUNT(s.id) invoices,COALESCE(SUM(s.total),0) sales,COALESCE(SUM(s.due),0) due
          FROM sales s JOIN parties p ON p.id=s.party_id GROUP BY p.id,p.name ORDER BY sales DESC LIMIT 10""")),
      "month_wise": rows(con.execute("""SELECT substr(date,1,7) month,COALESCE(SUM(total),0) sales,COUNT(*) invoices
          FROM sales GROUP BY month ORDER BY month DESC LIMIT 12""")),
      "branch_wise": rows(con.execute("""SELECT br.name branch,COALESCE(SUM(s.total),0) sales,COUNT(s.id) invoices
          FROM branches br LEFT JOIN sales s ON s.branch_id=br.id GROUP BY br.id,br.name""")),
      "lock_until": (con.execute("SELECT value FROM settings WHERE key='data_lock_until'").fetchone() or [None])[0],
    }
    # budget variance + asset depreciation
    for b in data["budgets"]:
        b["actual"]=money(con.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE kind='expense' AND head=? AND substr(date,1,7)=?",
                                      (b["head"],b["month"])).fetchone()[0])
        b["variance"]=money(b["amount"]-b["actual"])
    for a in data["assets"]:
        years=max((date.today()-date.fromisoformat(a["purchase_date"])).days/365.25,0) if a["purchase_date"] else 0
        annual=(money(a["cost"])-money(a["salvage_value"]))/max(float(a["life_years"] or 5),0.1)
        a["annual_depreciation"]=money(annual)
        a["book_value"]=money(max(money(a["cost"])-annual*min(years,float(a["life_years"] or 5)),money(a["salvage_value"])))
    con.close(); return data

@app.post("/api/advanced/price-list")
async def adv_price(request: Request, user=Depends(current_user)):
    d=await request.json(); con=db(); ensure_adv(con)
    if money(d.get("dealer_price"))<=0 and money(d.get("retail_price"))<=0:
        con.close(); raise HTTPException(400,"Dealer বা Retail মূল্য দিতে হবে")
    con.execute("UPDATE variants SET dealer_price=?,retail_price=? WHERE id=?",
                (money(d.get("dealer_price")),money(d.get("retail_price")),d["variant_id"]))
    con.execute("INSERT INTO price_history(variant_id,dealer_price,retail_price,effective_date,created_by,created_at) VALUES(?,?,?,?,?,?)",
                (d["variant_id"],money(d.get("dealer_price")),money(d.get("retail_price")),d.get("effective_date") or date.today().isoformat(),user["id"],now()))
    audit(con,user,"update","price_list",d["variant_id"],""); con.commit(); con.close(); return {"ok":True}

@app.post("/api/advanced/orders")
async def adv_order(request: Request, user=Depends(current_user)):
    d=await request.json(); con=db(); ensure_adv(con)
    if d.get("type") not in ("quotation","sales_order","delivery_order","purchase_requisition","purchase_order"):
        con.close(); raise HTTPException(400,"Order-এর ধরন সঠিক নয়")
    if money(d.get("amount"))<0: con.close(); raise HTTPException(400,"পরিমাণ সঠিক নয়")
    no=f"{d['type'][:3].upper()}-{datetime.now():%y%m%d}-{uuid.uuid4().hex[:5].upper()}"
    cur=con.execute("""INSERT INTO orders(order_no,type,party_id,branch_id,date,valid_until,items,qty,amount,status,narration,created_by,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,'pending',?,?,?)""",(no,d["type"],d.get("party_id"),d.get("branch_id"),
        d.get("date") or date.today().isoformat(),d.get("valid_until",""),d.get("items",""),money(d.get("qty")),
        money(d.get("amount")),d.get("narration",""),user["id"],now()))
    audit(con,user,"create","order",cur.lastrowid,no); con.commit(); con.close()
    return {"ok":True,"id":cur.lastrowid,"order_no":no}

@app.post("/api/advanced/orders/{order_id}/status")
async def adv_order_status(order_id:int, request: Request, user=Depends(current_user)):
    d=await request.json(); con=db(); ensure_adv(con)
    if d.get("status") not in ("pending","approved","delivered","cancelled","converted"):
        con.close(); raise HTTPException(400,"Status সঠিক নয়")
    con.execute("UPDATE orders SET status=? WHERE id=?",(d["status"],order_id))
    audit(con,user,"update","order",order_id,d["status"]); con.commit(); con.close(); return {"ok":True}

@app.post("/api/advanced/stock-adjustment")
async def adv_adjust(request: Request, user=Depends(current_user)):
    d=await request.json(); con=db(); ensure_adv(con)
    status=d.get("status") or "adjusted"
    if d.get("imei1"):
        unit=one(con.execute("SELECT * FROM imei_units WHERE imei1=?",(str(d["imei1"]).strip(),)))
        if not unit: con.close(); raise HTTPException(404,"IMEI পাওয়া যায়নি")
        if status in ("damaged","lost","returned_to_supplier") and unit["status"]!="in_stock":
            con.close(); raise HTTPException(400,"শুধু স্টকে থাকা IMEI-এর এই সমন্বয় করা যাবে")
        con.execute("UPDATE imei_units SET status=?,updated_at=? WHERE id=?",(status,now(),unit["id"]))
        con.execute("INSERT INTO stock_movements(imei_unit_id,branch_id,type,ref_type,date,narration) VALUES(?,?,'adjustment','stock_adjustment',?,?)",
                    (unit["id"],unit["branch_id"],d.get("date") or date.today().isoformat(),d.get("reason","")))
    elif d.get("product_id"):
        con.execute("UPDATE products SET stock_qty=stock_qty+? WHERE id=?",(money(d.get("qty_change")),d["product_id"]))
    else:
        con.close(); raise HTTPException(400,"IMEI অথবা Product দিতে হবে")
    cur=con.execute("""INSERT INTO stock_adjustments(date,branch_id,imei1,product_id,qty_change,reason,status,narration,created_by,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,?)""",(d.get("date") or date.today().isoformat(),d.get("branch_id"),d.get("imei1",""),
        d.get("product_id"),money(d.get("qty_change")),d.get("reason",""),status,d.get("narration",""),user["id"],now()))
    if status in ("damaged","lost") and d.get("imei1"):
        unit2=one(con.execute("SELECT * FROM imei_units WHERE imei1=?",(str(d["imei1"]).strip(),)))
        if unit2:
            post_journal(con,user,d.get("date") or date.today().isoformat(),"stock_loss",
                "stock_adjustment",cur.lastrowid,d.get("reason",status),[
                (mapped_ledger(con,"stock_loss","504"),money(unit2["cost_price"]),0),
                (ledger_by_code(con,"120"),0,money(unit2["cost_price"]))])
    audit(con,user,"create","stock_adjustment",cur.lastrowid,status); con.commit(); con.close(); return {"ok":True,"id":cur.lastrowid}

@app.post("/api/advanced/day-close")
async def adv_day_close(request: Request, user=Depends(current_user)):
    d=await request.json(); con=db(); ensure_adv(con)
    dt=d.get("date") or date.today().isoformat()
    system=money(con.execute("""SELECT COALESCE(SUM(opening_balance),0) FROM accounts WHERE branch_id=? AND type='cash'""",
                             (d["branch_id"],)).fetchone()[0]
        + con.execute("""SELECT COALESCE(SUM(m.amount),0) FROM account_movements m JOIN accounts a ON a.id=m.account_id
                         WHERE m.branch_id=? AND a.type='cash' AND m.date<=?""",(d["branch_id"],dt)).fetchone()[0])
    counted=money(d.get("counted_cash"))
    try:
        cur=con.execute("""INSERT INTO day_closes(branch_id,date,counted_cash,system_cash,difference,narration,created_by,created_at)
            VALUES(?,?,?,?,?,?,?,?)""",(d["branch_id"],dt,counted,system,money(counted-system),d.get("narration",""),user["id"],now()))
    except Exception:
        con.close(); raise HTTPException(400,"এই তারিখের Day Close আগেই করা হয়েছে")
    audit(con,user,"create","day_close",cur.lastrowid,dt); con.commit(); con.close()
    return {"ok":True,"system_cash":system,"counted_cash":counted,"difference":money(counted-system)}

@app.post("/api/advanced/data-lock")
async def adv_lock(request: Request, user=Depends(current_user)):
    require_owner(user); d=await request.json(); con=db(); ensure_adv(con)
    con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('data_lock_until',?)",(d.get("lock_until") or "",))
    audit(con,user,"update","data_lock",d.get("lock_until") or "",""); con.commit(); con.close()
    return {"ok":True,"lock_until":d.get("lock_until") or None}

@app.post("/api/advanced/assets")
async def adv_asset(request: Request, user=Depends(current_user)):
    d=await request.json(); con=db(); ensure_adv(con)
    if not d.get("name") or money(d.get("cost"))<=0: con.close(); raise HTTPException(400,"Asset-এর নাম ও মূল্য দিতে হবে")
    cur=con.execute("INSERT INTO fixed_assets(name,branch_id,purchase_date,cost,salvage_value,life_years,narration) VALUES(?,?,?,?,?,?,?)",
        (d["name"],d.get("branch_id"),d.get("purchase_date") or date.today().isoformat(),money(d.get("cost")),
         money(d.get("salvage_value")),float(d.get("life_years") or 5),d.get("narration","")))
    audit(con,user,"create","fixed_asset",cur.lastrowid,d["name"]); con.commit(); con.close(); return {"ok":True,"id":cur.lastrowid}

@app.post("/api/advanced/budgets")
async def adv_budget(request: Request, user=Depends(current_user)):
    d=await request.json(); con=db(); ensure_adv(con)
    if not _re.fullmatch(r"\d{4}-\d{2}", d.get("month") or "") or money(d.get("amount"))<=0:
        con.close(); raise HTTPException(400,"মাস (YYYY-MM) ও Budget পরিমাণ সঠিকভাবে দিন")
    con.execute("INSERT OR REPLACE INTO budgets(month,head,amount) VALUES(?,?,?)",(d["month"],d.get("head",""),money(d.get("amount"))))
    con.commit(); con.close(); return {"ok":True}

@app.post("/api/advanced/claims")
async def adv_claim(request: Request, user=Depends(current_user)):
    d=await request.json(); con=db(); ensure_adv(con)
    if money(d.get("amount"))<=0: con.close(); raise HTTPException(400,"Claim-এর পরিমাণ সঠিক নয়")
    cur=con.execute("INSERT INTO scheme_claims(supplier_id,period,scheme_name,amount,status,narration,created_at) VALUES(?,?,?,?,?,?,?)",
        (d.get("supplier_id"),d.get("period",""),d.get("scheme_name",""),money(d.get("amount")),d.get("status") or "claimed",d.get("narration",""),now()))
    audit(con,user,"create","scheme_claim",cur.lastrowid,str(d.get("amount"))); con.commit(); con.close(); return {"ok":True,"id":cur.lastrowid}

@app.post("/api/advanced/claims/{claim_id}/receive")
async def adv_claim_receive(claim_id:int, user=Depends(current_user)):
    con=db(); ensure_adv(con)
    claim=one(con.execute("SELECT * FROM scheme_claims WHERE id=?",(claim_id,)))
    con.execute("UPDATE scheme_claims SET status='received',receive_date=? WHERE id=?",(date.today().isoformat(),claim_id))
    if claim:
        post_journal(con,user,date.today().isoformat(),"scheme_received","scheme_claim",claim_id,
            claim["scheme_name"],[
            (ledger_by_code(con,"101"),money(claim["amount"]),0),
            (mapped_ledger(con,"scheme_income","405"),0,money(claim["amount"]))])
    audit(con,user,"update","scheme_claim",claim_id,"received"); con.commit(); con.close(); return {"ok":True}

@app.post("/api/advanced/emi")
async def adv_emi(request: Request, user=Depends(current_user)):
    d=await request.json(); con=db(); ensure_adv(con)
    months=int(d.get("months") or 0); total=money(d.get("total")); down=money(d.get("down_payment"))
    if months<=0 or total<=down: con.close(); raise HTTPException(400,"EMI-এর মোট মূল্য, Down Payment ও মাস সঠিকভাবে দিন")
    monthly=money((total-down)/months)
    cur=con.execute("""INSERT INTO emi_plans(party_id,item,total,down_payment,months,monthly,start_date,created_at)
        VALUES(?,?,?,?,?,?,?,?)""",(d.get("party_id"),d.get("item",""),total,down,months,monthly,
        d.get("start_date") or date.today().isoformat(),now()))
    audit(con,user,"create","emi",cur.lastrowid,str(monthly)); con.commit(); con.close()
    return {"ok":True,"id":cur.lastrowid,"monthly":monthly}

@app.post("/api/advanced/emi/{emi_id}/pay")
async def adv_emi_pay(emi_id:int, user=Depends(current_user)):
    con=db(); ensure_adv(con)
    plan=one(con.execute("SELECT * FROM emi_plans WHERE id=?",(emi_id,)))
    if not plan: con.close(); raise HTTPException(404,"EMI Plan পাওয়া যায়নি")
    paid=min(plan["paid_installments"]+1,plan["months"])
    con.execute("UPDATE emi_plans SET paid_installments=?,status=? WHERE id=?",
                (paid,"completed" if paid>=plan["months"] else "active",emi_id))
    post_journal(con,user,date.today().isoformat(),"emi_collection","emi",emi_id,plan["item"],[
        (ledger_by_code(con,"101"),money(plan["monthly"]),0),
        (party_ledger_id(con,plan["party_id"]),0,money(plan["monthly"]))])
    audit(con,user,"update","emi",emi_id,str(paid)); con.commit(); con.close()
    return {"ok":True,"paid_installments":paid,"remaining":plan["months"]-paid}

@app.post("/api/advanced/bank-reconciliation")
async def adv_recon(request: Request, user=Depends(current_user)):
    d=await request.json(); con=db(); ensure_adv(con)
    acc=one(con.execute("SELECT * FROM accounts WHERE id=?",(d["account_id"],)))
    if not acc: con.close(); raise HTTPException(404,"Account পাওয়া যায়নি")
    dt=d.get("date") or date.today().isoformat()
    system=money(acc["opening_balance"]+con.execute(
        "SELECT COALESCE(SUM(amount),0) FROM account_movements WHERE account_id=? AND date<=?",(acc["id"],dt)).fetchone()[0])
    stmt=money(d.get("statement_balance"))
    cur=con.execute("""INSERT INTO bank_reconciliations(account_id,date,statement_balance,system_balance,difference,narration,created_by,created_at)
        VALUES(?,?,?,?,?,?,?,?)""",(acc["id"],dt,stmt,system,money(stmt-system),d.get("narration",""),user["id"],now()))
    audit(con,user,"create","bank_reconciliation",cur.lastrowid,str(money(stmt-system))); con.commit(); con.close()
    return {"ok":True,"system_balance":system,"statement_balance":stmt,"difference":money(stmt-system)}

@app.get("/api/advanced/interest")
def adv_interest(rate: float = 1.0, user=Depends(current_user)):
    """Overdue interest estimate: rate = percent per month on sales due older than 30 days."""
    con=db()
    data=rows(con.execute("""SELECT p.name party,s.invoice_no,s.date,s.due,
        CAST(julianday('now')-julianday(s.date) AS INTEGER) age_days
        FROM sales s JOIN parties p ON p.id=s.party_id
        WHERE s.due>0 AND julianday('now')-julianday(s.date)>30 ORDER BY age_days DESC"""))
    for r in data:
        r["interest"]=money(r["due"]*rate/100*max(r["age_days"]-30,0)/30)
    con.close(); return {"rate_percent_monthly":rate,"rows":data,"total_interest":money(sum(r["interest"] for r in data))}

@app.get("/api/advanced/cash-flow")
def adv_cash_flow(user=Depends(current_user)):
    con=db()
    def q(sql): return money(con.execute(sql).fetchone()[0])
    data={"sales_collection":q("SELECT COALESCE(SUM(paid_at_sale),0) FROM sales"),
          "dealer_collection":q("SELECT COALESCE(SUM(amount),0) FROM collections"),
          "purchase_payment":q("SELECT COALESCE(SUM(paid_at_purchase),0) FROM purchases"),
          "supplier_payment":q("SELECT COALESCE(SUM(amount),0) FROM payments WHERE kind='supplier_payment'"),
          "expenses":q("SELECT COALESCE(SUM(amount),0) FROM payments WHERE kind='expense'")}
    data["net_cash_flow"]=money(data["sales_collection"]+data["dealer_collection"]
        -data["purchase_payment"]-data["supplier_payment"]-data["expenses"])
    con.close(); return data



# ---- Detailed features (v0.6): partial Troyee items made detailed ----
DETAIL_SCHEMA = """
CREATE TABLE IF NOT EXISTS config_items(id INTEGER PRIMARY KEY, kind TEXT, name TEXT, value TEXT, extra TEXT, is_active INTEGER DEFAULT 1, created_at TEXT);
CREATE TABLE IF NOT EXISTS cost_allocations(id INTEGER PRIMARY KEY, date TEXT, cost_centre TEXT, category TEXT, amount REAL, narration TEXT, created_by INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS delete_log(id INTEGER PRIMARY KEY, entity TEXT, entity_id TEXT, action TEXT, details TEXT, user_id INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS revaluations(id INTEGER PRIMARY KEY, date TEXT, target TEXT, old_value REAL, new_value REAL, narration TEXT, created_by INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS landed_costs(id INTEGER PRIMARY KEY, purchase_id INTEGER, head TEXT, amount REAL, date TEXT, narration TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS sr_ledgers(id INTEGER PRIMARY KEY, sr_name TEXT, mobile TEXT, area TEXT, commission_percent REAL DEFAULT 0, opening_balance REAL DEFAULT 0, is_active INTEGER DEFAULT 1);
"""
def ensure_detail(con):
    ensure_adv(con); con.executescript(DETAIL_SCHEMA)
    seeds=[("voucher_type","Payment","PAY"),("voucher_type","Receipt","REC"),("voucher_type","Contra","CON"),
           ("voucher_type","Journal","JV"),("voucher_type","Sales","INV"),("voucher_type","Purchase","PUR"),
           ("payment_term","নগদ","0"),("payment_term","৭ দিন","7"),("payment_term","১৫ দিন","15"),("payment_term","৩০ দিন","30"),
           ("stock_group","Smartphone",""),("stock_group","Feature Phone",""),("stock_group","Accessories",""),
           ("stock_category","itel",""),("stock_category","Tecno",""),("stock_category","OPPO",""),("stock_category","Honor",""),
           ("unit","pcs","1"),("unit","box","10"),("unit","carton","50"),
           ("cost_category","বেতন",""),("cost_category","ভাড়া",""),("cost_category","পরিবহন",""),("cost_category","অন্যান্য",""),
           ("cost_centre","Main Shop",""),("cost_centre","Godown",""),("cost_centre","Service",""),
           ("rack","Rack A",""),("rack","Rack B",""),("batch","সাধারণ",""),
           ("carrier","নিজস্ব পরিবহন",""),("gift_config","কোনো Gift নেই","0")]
    for kind,name,value in seeds:
        if not con.execute("SELECT id FROM config_items WHERE kind=? AND name=?",(kind,name)).fetchone():
            con.execute("INSERT INTO config_items(kind,name,value,created_at) VALUES(?,?,?,?)",(kind,name,value,now()))

@app.get("/api/detail/overview")
def detail_overview(user=Depends(current_user)):
    con=db(); ensure_detail(con)
    def q(sql,args=()): return money(con.execute(sql,args).fetchone()[0])
    income=q("SELECT COALESCE(SUM(credit-debit),0) FROM journal_lines jl JOIN ledgers l ON l.id=jl.ledger_id WHERE l.type='income'")
    expense=q("SELECT COALESCE(SUM(debit-credit),0) FROM journal_lines jl JOIN ledgers l ON l.id=jl.ledger_id WHERE l.type='expense'")
    assets=q("SELECT COALESCE(SUM(opening_balance),0) FROM ledgers WHERE type='asset'")+q("SELECT COALESCE(SUM(debit-credit),0) FROM journal_lines jl JOIN ledgers l ON l.id=jl.ledger_id WHERE l.type='asset'")
    liab=-(q("SELECT COALESCE(SUM(opening_balance),0) FROM ledgers WHERE type='liability'")+q("SELECT COALESCE(SUM(debit-credit),0) FROM journal_lines jl JOIN ledgers l ON l.id=jl.ledger_id WHERE l.type='liability'"))
    equity=-(q("SELECT COALESCE(SUM(opening_balance),0) FROM ledgers WHERE type='equity'")+q("SELECT COALESCE(SUM(debit-credit),0) FROM journal_lines jl JOIN ledgers l ON l.id=jl.ledger_id WHERE l.type='equity'"))
    data={
      "config": rows(con.execute("SELECT * FROM config_items WHERE is_active=1 ORDER BY kind,name")),
      "sr_ledgers": rows(con.execute("SELECT * FROM sr_ledgers WHERE is_active=1 ORDER BY sr_name")),
      "cost_allocations": rows(con.execute("SELECT * FROM cost_allocations ORDER BY id DESC LIMIT 30")),
      "cost_centre_summary": rows(con.execute("SELECT cost_centre,category,COALESCE(SUM(amount),0) total FROM cost_allocations GROUP BY cost_centre,category")),
      "delete_log": rows(con.execute("SELECT * FROM delete_log ORDER BY id DESC LIMIT 30")),
      "revaluations": rows(con.execute("SELECT * FROM revaluations ORDER BY id DESC LIMIT 20")),
      "landed_costs": rows(con.execute("SELECT * FROM landed_costs ORDER BY id DESC LIMIT 20")),
      "group_summary": rows(con.execute("""SELECT l.type,COUNT(*) ledgers,
          COALESCE(SUM(l.opening_balance),0)+COALESCE(SUM(j.debit-j.credit),0) balance
          FROM ledgers l LEFT JOIN (SELECT ledger_id,SUM(debit) debit,SUM(credit) credit FROM journal_lines GROUP BY ledger_id) j
          ON j.ledger_id=l.id WHERE l.is_active=1 GROUP BY l.type""")),
      "general_ledger": rows(con.execute("""SELECT l.id _ledger_id,l.code,l.name,l.type,
          COALESCE(SUM(jl.debit),0) debit,COALESCE(SUM(jl.credit),0) credit
          FROM ledgers l LEFT JOIN journal_lines jl ON jl.ledger_id=l.id
          WHERE l.is_active=1 GROUP BY l.id ORDER BY l.code LIMIT 60""")),
      "income_expenditure": {"income":income,"expenditure":expense,"surplus":money(income-expense)},
      "receipt_payment": {"receipts":q("SELECT COALESCE(SUM(amount),0) FROM collections")+q("SELECT COALESCE(SUM(paid_at_sale),0) FROM sales"),
                          "payments":q("SELECT COALESCE(SUM(amount),0) FROM payments")+q("SELECT COALESCE(SUM(paid_at_purchase),0) FROM purchases")},
      "ratio": {"current_ratio": round(assets/liab,2) if liab else None,
                "debt_equity": round(liab/equity,2) if equity else None,
                "gross_margin_percent": round((income-expense)/income*100,2) if income else None,
                "assets":assets,"liabilities":liab,"equity":equity},
      "comparative_monthly": rows(con.execute("""SELECT m.month,
          (SELECT COALESCE(SUM(total),0) FROM sales WHERE substr(date,1,7)=m.month) sales,
          (SELECT COALESCE(SUM(total),0) FROM purchases WHERE substr(date,1,7)=m.month) purchase,
          (SELECT COALESCE(SUM(amount),0) FROM payments WHERE kind='expense' AND substr(date,1,7)=m.month) expense,
          (SELECT COALESCE(SUM(amount),0) FROM collections WHERE substr(date,1,7)=m.month) collection
          FROM (SELECT DISTINCT substr(date,1,7) month FROM sales UNION SELECT DISTINCT substr(date,1,7) FROM purchases) m
          ORDER BY m.month DESC LIMIT 12""")),
      "profitability": rows(con.execute("""SELECT b.name brand,m.name model,COUNT(*) qty,
          COALESCE(SUM(i.sale_price),0) sales,COALESCE(SUM(i.cost_price),0) cost,
          COALESCE(SUM(i.sale_price-i.cost_price),0) profit
          FROM imei_units i JOIN variants v ON v.id=i.variant_id JOIN models m ON m.id=v.model_id
          JOIN brands b ON b.id=m.brand_id WHERE i.status='sold' GROUP BY b.name,m.name ORDER BY profit DESC LIMIT 20""")),
      "discount_report": rows(con.execute("""SELECT p.name party,COUNT(*) invoices,COALESCE(SUM(s.discount),0) discount,
          COALESCE(SUM(s.total),0) sales FROM sales s JOIN parties p ON p.id=s.party_id
          GROUP BY p.id,p.name ORDER BY discount DESC LIMIT 20""")),
      "customer_balance_monthly": rows(con.execute("""SELECT substr(date,1,7) month,COALESCE(SUM(due),0) due,COUNT(*) invoices
          FROM sales WHERE due>0 GROUP BY month ORDER BY month DESC LIMIT 12""")),
      "supplier_balance_monthly": rows(con.execute("""SELECT substr(date,1,7) month,COALESCE(SUM(due),0) due,COUNT(*) invoices
          FROM purchases WHERE due>0 GROUP BY month ORDER BY month DESC LIMIT 12""")),
      "purchase_by_month": rows(con.execute("""SELECT substr(date,1,7) month,COALESCE(SUM(total),0) purchase,
          COALESCE(SUM(paid),0) paid,COALESCE(SUM(due),0) due FROM purchases GROUP BY month ORDER BY month DESC LIMIT 12""")),
      "item_purchase_monthly": rows(con.execute("""SELECT substr(p.date,1,7) month,b.name brand,m.name model,COUNT(*) qty,
          COALESCE(SUM(i.cost_price),0) amount FROM imei_units i JOIN purchases p ON p.id=i.purchase_id
          JOIN variants v ON v.id=i.variant_id JOIN models m ON m.id=v.model_id JOIN brands b ON b.id=m.brand_id
          GROUP BY month,b.name,m.name ORDER BY month DESC,amount DESC LIMIT 30""")),
      "negative_stock": rows(con.execute("SELECT name,category,stock_qty FROM products WHERE stock_qty<0")),
      "stock_movement": rows(con.execute("""SELECT sm.date,sm.type,i.imei1,br.name branch,sm.narration
          FROM stock_movements sm JOIN imei_units i ON i.id=sm.imei_unit_id
          LEFT JOIN branches br ON br.id=sm.branch_id ORDER BY sm.id DESC LIMIT 40""")),
      "store_ledger": rows(con.execute("""SELECT pt.date,pr.name product,pt.type,pt.qty,pt.rate,pt.total
          FROM product_transactions pt JOIN products pr ON pr.id=pt.product_id ORDER BY pt.id DESC LIMIT 40""")),
      "location_summary": rows(con.execute("""SELECT br.name branch,i.status,COUNT(*) qty,COALESCE(SUM(i.cost_price),0) value
          FROM imei_units i JOIN branches br ON br.id=i.branch_id GROUP BY br.name,i.status""")),
      "category_summary": rows(con.execute("SELECT category,COUNT(*) items,COALESCE(SUM(stock_qty),0) qty,COALESCE(SUM(stock_qty*purchase_price),0) value FROM products WHERE is_active=1 GROUP BY category")),
      "physical_variance": rows(con.execute("SELECT date,imei1,status,reason FROM stock_adjustments ORDER BY id DESC LIMIT 30")),
      "voucher_list": rows(con.execute("SELECT id,voucher_no,date,type,ref_type,narration FROM journal_vouchers ORDER BY id DESC LIMIT 40")),
      "ageing_reminders": rows(con.execute("""SELECT p.id party_id,s.id sale_id,p.name party,p.mobile,s.invoice_no,s.date,s.due,
          CAST(julianday('now')-julianday(s.date) AS INTEGER) age_days
          FROM sales s JOIN parties p ON p.id=s.party_id WHERE s.due>0
          AND julianday('now')-julianday(s.date)>30 ORDER BY age_days DESC LIMIT 30""")),
      "branch_consolidation": rows(con.execute("""SELECT br.name branch,
          (SELECT COALESCE(SUM(total),0) FROM sales WHERE branch_id=br.id) sales,
          (SELECT COALESCE(SUM(total),0) FROM purchases WHERE branch_id=br.id) purchase,
          (SELECT COUNT(*) FROM imei_units WHERE branch_id=br.id AND status='in_stock') stock_qty,
          (SELECT COALESCE(SUM(amount),0) FROM collections WHERE branch_id=br.id) collection
          FROM branches br""")),
      "settings": {r["key"]:r["value"] for r in rows(con.execute("SELECT key,value FROM settings"))},
      "db_info": {"ledgers":con.execute("SELECT COUNT(*) FROM ledgers").fetchone()[0],
                  "journals":con.execute("SELECT COUNT(*) FROM journal_vouchers").fetchone()[0],
                  "parties":con.execute("SELECT COUNT(*) FROM parties").fetchone()[0],
                  "imei_units":con.execute("SELECT COUNT(*) FROM imei_units").fetchone()[0],
                  "users":con.execute("SELECT COUNT(*) FROM users WHERE is_active=1").fetchone()[0]},
    }
    con.close(); return data

@app.post("/api/detail/config")
async def detail_config(request: Request, user=Depends(current_user)):
    d=await request.json(); con=db(); ensure_detail(con)
    kinds={"voucher_type","voucher_print","cost_category","cost_centre","payment_term","billwise_template",
           "vat_mushak","gift_config","bonus_config","invoice_config","purchase_price_config","carrier",
           "stock_group","stock_category","unit","rack","batch","standard_cost","cheque_format",
           "group_company","company_option","backup_path"}
    if d.get("kind") not in kinds: con.close(); raise HTTPException(400,"Config-এর ধরন সঠিক নয়")
    if not (d.get("name") or "").strip(): con.close(); raise HTTPException(400,"নাম দিতে হবে")
    cur=con.execute("INSERT INTO config_items(kind,name,value,extra,created_at) VALUES(?,?,?,?,?)",
        (d["kind"],d["name"].strip(),str(d.get("value","")),str(d.get("extra","")),now()))
    audit(con,user,"create","config",cur.lastrowid,d["kind"]+":"+d["name"]); con.commit(); con.close()
    return {"ok":True,"id":cur.lastrowid}

@app.post("/api/detail/sr-ledger")
async def detail_sr(request: Request, user=Depends(current_user)):
    d=await request.json(); con=db(); ensure_detail(con)
    if not (d.get("sr_name") or "").strip(): con.close(); raise HTTPException(400,"SR-এর নাম দিতে হবে")
    if d.get("mobile") and not valid_mobile(d["mobile"]):
        con.close(); raise HTTPException(400,"মোবাইল নম্বর সঠিক নয়")
    cur=con.execute("INSERT INTO sr_ledgers(sr_name,mobile,area,commission_percent,opening_balance) VALUES(?,?,?,?,?)",
        (d["sr_name"].strip(),d.get("mobile",""),d.get("area",""),money(d.get("commission_percent")),money(d.get("opening_balance"))))
    audit(con,user,"create","sr_ledger",cur.lastrowid,d["sr_name"]); con.commit(); con.close(); return {"ok":True,"id":cur.lastrowid}

@app.post("/api/detail/cost-allocation")
async def detail_cost_alloc(request: Request, user=Depends(current_user)):
    d=await request.json(); con=db(); ensure_detail(con)
    if money(d.get("amount"))<=0: con.close(); raise HTTPException(400,"পরিমাণ সঠিক নয়")
    cur=con.execute("INSERT INTO cost_allocations(date,cost_centre,category,amount,narration,created_by,created_at) VALUES(?,?,?,?,?,?,?)",
        (d.get("date") or date.today().isoformat(),d.get("cost_centre",""),d.get("category",""),money(d.get("amount")),d.get("narration",""),user["id"],now()))
    audit(con,user,"create","cost_allocation",cur.lastrowid,str(d.get("amount"))); con.commit(); con.close(); return {"ok":True,"id":cur.lastrowid}

@app.get("/api/detail/bill-wise/{party_id}")
def detail_billwise(party_id:int, user=Depends(current_user)):
    con=db(); ensure_detail(con)
    bills=rows(con.execute("SELECT invoice_no,date,total,paid,due FROM sales WHERE party_id=? ORDER BY date", (party_id,)))
    purchases=rows(con.execute("SELECT invoice_no,date,total,paid,due FROM purchases WHERE supplier_id=? ORDER BY date", (party_id,)))
    collections=rows(con.execute("SELECT date,amount,method,reference FROM collections WHERE party_id=? ORDER BY date", (party_id,)))
    con.close(); return {"sales_bills":bills,"purchase_bills":purchases,"collections":collections}

@app.post("/api/detail/voucher-reverse/{voucher_id}")
async def detail_reverse(voucher_id:int, request: Request, user=Depends(current_user)):
    require_owner(user); d=await request.json(); con=db(); ensure_detail(con)
    v=one(con.execute("SELECT * FROM journal_vouchers WHERE id=?",(voucher_id,)))
    if not v: con.close(); raise HTTPException(404,"Voucher পাওয়া যায়নি")
    lines=rows(con.execute("SELECT * FROM journal_lines WHERE voucher_id=?",(voucher_id,)))
    vid=post_journal(con,user,date.today().isoformat(),"reversal","voucher_reverse",voucher_id,
        d.get("narration") or f"Reversal of {v['voucher_no']}",
        [(l["ledger_id"],l["credit"],l["debit"]) for l in lines])
    con.execute("INSERT INTO delete_log(entity,entity_id,action,details,user_id,created_at) VALUES(?,?,?,?,?,?)",
        ("journal_voucher",str(voucher_id),"reverse",v["voucher_no"],user["id"],now()))
    audit(con,user,"reverse","journal_voucher",voucher_id,v["voucher_no"]); con.commit(); con.close()
    return {"ok":True,"reversal_id":vid}

@app.post("/api/detail/cheque-cancel/{cheque_id}")
async def detail_cheque_cancel(cheque_id:int, user=Depends(current_user)):
    con=db(); ensure_detail(con)
    ch=one(con.execute("SELECT * FROM cheques WHERE id=?",(cheque_id,)))
    if not ch: con.close(); raise HTTPException(404,"Cheque পাওয়া যায়নি")
    con.execute("UPDATE cheques SET status='cancelled' WHERE id=?",(cheque_id,))
    con.execute("INSERT INTO cheque_events(cheque_id,event_type,event_date) VALUES(?,'cancelled',?)",(cheque_id,date.today().isoformat()))
    con.execute("INSERT INTO delete_log(entity,entity_id,action,details,user_id,created_at) VALUES(?,?,?,?,?,?)",
        ("cheque",str(cheque_id),"cancel",ch.get("cheque_no",""),user["id"],now()))
    audit(con,user,"cancel","cheque",cheque_id,ch.get("cheque_no","")); con.commit(); con.close(); return {"ok":True}

@app.post("/api/detail/stock-revaluation")
async def detail_revalue(request: Request, user=Depends(current_user)):
    require_owner(user); d=await request.json(); con=db(); ensure_detail(con)
    new_value=money(d.get("new_value"))
    if new_value<0: con.close(); raise HTTPException(400,"নতুন মূল্য সঠিক নয়")
    if d.get("product_id"):
        old=one(con.execute("SELECT * FROM products WHERE id=?",(d["product_id"],)))
        if not old: con.close(); raise HTTPException(404,"Product পাওয়া যায়নি")
        con.execute("UPDATE products SET purchase_price=? WHERE id=?",(new_value,d["product_id"]))
        target=old["name"]; old_value=old["purchase_price"]
    elif d.get("variant_id"):
        old=one(con.execute("SELECT * FROM variants WHERE id=?",(d["variant_id"],)))
        if not old: con.close(); raise HTTPException(404,"Variant পাওয়া যায়নি")
        con.execute("UPDATE variants SET purchase_price=? WHERE id=?",(new_value,d["variant_id"]))
        target=f"variant:{d['variant_id']}"; old_value=old["purchase_price"]
    else:
        con.close(); raise HTTPException(400,"Product অথবা Variant দিতে হবে")
    con.execute("INSERT INTO revaluations(date,target,old_value,new_value,narration,created_by,created_at) VALUES(?,?,?,?,?,?,?)",
        (date.today().isoformat(),target,old_value,new_value,d.get("narration",""),user["id"],now()))
    audit(con,user,"revalue","stock",target,str(new_value)); con.commit(); con.close()
    return {"ok":True,"old_value":old_value,"new_value":new_value}

@app.post("/api/detail/landed-cost")
async def detail_landed(request: Request, user=Depends(current_user)):
    """Purchase cost appropriation: distribute transport/other cost over IMEI cost prices."""
    d=await request.json(); con=db(); ensure_detail(con)
    amount=money(d.get("amount"))
    units=rows(con.execute("SELECT id,cost_price FROM imei_units WHERE purchase_id=?",(d["purchase_id"],)))
    if not units: con.close(); raise HTTPException(404,"এই Purchase-এ IMEI পাওয়া যায়নি")
    if amount<=0: con.close(); raise HTTPException(400,"খরচের পরিমাণ সঠিক নয়")
    total_cost=sum(u["cost_price"] or 0 for u in units) or len(units)
    for u in units:
        share=amount*((u["cost_price"] or 0)/total_cost if total_cost else 1/len(units))
        con.execute("UPDATE imei_units SET cost_price=cost_price+? WHERE id=?",(money(share),u["id"]))
    cur=con.execute("INSERT INTO landed_costs(purchase_id,head,amount,date,narration,created_at) VALUES(?,?,?,?,?,?)",
        (d["purchase_id"],d.get("head","পরিবহন"),amount,d.get("date") or date.today().isoformat(),d.get("narration",""),now()))
    audit(con,user,"create","landed_cost",cur.lastrowid,str(amount)); con.commit(); con.close()
    return {"ok":True,"units":len(units),"per_unit_average":money(amount/len(units))}

@app.post("/api/detail/asset-disposal")
async def detail_asset_disposal(request: Request, user=Depends(current_user)):
    d=await request.json(); con=db(); ensure_detail(con)
    a=one(con.execute("SELECT * FROM fixed_assets WHERE id=?",(d["asset_id"],)))
    if not a: con.close(); raise HTTPException(404,"Asset পাওয়া যায়নি")
    con.execute("UPDATE fixed_assets SET is_active=0 WHERE id=?",(d["asset_id"],))
    con.execute("INSERT INTO delete_log(entity,entity_id,action,details,user_id,created_at) VALUES(?,?,?,?,?,?)",
        ("fixed_asset",str(d["asset_id"]),"disposal",f"{a['name']} sale {d.get('sale_amount',0)}",user["id"],now()))
    audit(con,user,"disposal","fixed_asset",d["asset_id"],a["name"]); con.commit(); con.close(); return {"ok":True}

@app.post("/api/detail/rebuild")
async def detail_rebuild(user=Depends(current_user)):
    require_owner(user); con=db(); ensure_detail(con)
    con.execute("ANALYZE"); con.commit()
    integrity=con.execute("PRAGMA integrity_check").fetchone()[0]
    audit(con,user,"rebuild","database","",""); con.commit(); con.close()
    return {"ok":True,"integrity":integrity,"message":"Database Rebuild/Re-index সম্পন্ন"}

@app.get("/api/detail/vat-calc")
def detail_vat(amount: float = 0, rate: float = 15.0, inclusive: int = 0, user=Depends(current_user)):
    if inclusive:
        base=money(amount/(1+rate/100)); vat=money(amount-base)
    else:
        base=money(amount); vat=money(amount*rate/100)
    return {"base":base,"vat_rate":rate,"vat":vat,"total":money(base+vat),
            "mushak_note":"Mushak-6.3 চালানের জন্য VAT আলাদা করে দেখানো হয়েছে"}

@app.get("/api/detail/company-export/{branch_id}")
def detail_company_export(branch_id:int, user=Depends(current_user)):
    """Company split: export one branch's core data as JSON."""
    require_owner(user); con=db(); ensure_detail(con)
    data={"branch":one(con.execute("SELECT * FROM branches WHERE id=?",(branch_id,))),
          "sales":rows(con.execute("SELECT * FROM sales WHERE branch_id=?",(branch_id,))),
          "purchases":rows(con.execute("SELECT * FROM purchases WHERE branch_id=?",(branch_id,))),
          "stock":rows(con.execute("SELECT imei1,imei2,variant_id,cost_price,status FROM imei_units WHERE branch_id=?",(branch_id,))),
          "daily_ledger":rows(con.execute("SELECT * FROM daily_ledger_lines WHERE branch_id=?",(branch_id,)))}
    con.close(); return data



# ---- Final features (v0.7): graphs data, company, registration, options,
# ---- multi-currency and manufacturing ----
FINAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS companies(id INTEGER PRIMARY KEY, name TEXT, address TEXT, phone TEXT, email TEXT, tin TEXT, trade_license TEXT, financial_year_start TEXT, is_active INTEGER DEFAULT 1, created_at TEXT);
CREATE TABLE IF NOT EXISTS currencies(id INTEGER PRIMARY KEY, code TEXT UNIQUE, name TEXT, symbol TEXT, exchange_rate REAL DEFAULT 1, is_base INTEGER DEFAULT 0, updated_at TEXT);
CREATE TABLE IF NOT EXISTS fx_vouchers(id INTEGER PRIMARY KEY, date TEXT, currency_code TEXT, foreign_amount REAL, exchange_rate REAL, bdt_amount REAL, narration TEXT, created_by INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS bom_items(id INTEGER PRIMARY KEY, finished_product_id INTEGER, component_product_id INTEGER, qty REAL, created_at TEXT);
CREATE TABLE IF NOT EXISTS production_orders(id INTEGER PRIMARY KEY, order_no TEXT, date TEXT, finished_product_id INTEGER, qty REAL, component_cost REAL DEFAULT 0, markup_percent REAL DEFAULT 0, unit_cost REAL DEFAULT 0, status TEXT DEFAULT 'completed', narration TEXT, created_by INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS production_lines(id INTEGER PRIMARY KEY, production_id INTEGER, component_product_id INTEGER, qty REAL, rate REAL, amount REAL);
"""
def ensure_final(con):
    ensure_detail(con); con.executescript(FINAL_SCHEMA)
    if not con.execute("SELECT id FROM companies").fetchone():
        name=(con.execute("SELECT value FROM settings WHERE key='company_name'").fetchone() or ["Mobile Dealer ERP"])[0]
        addr=(con.execute("SELECT value FROM settings WHERE key='company_address'").fetchone() or [""])[0]
        con.execute("INSERT INTO companies(name,address,financial_year_start,created_at) VALUES(?,?,?,?)",
                    (name,addr,"2025-07-01",now()))
        con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('active_company_id','1')")
    for code,name,sym,rate,base in [("BDT","Bangladeshi Taka","৳",1,1),("USD","US Dollar","$",122,0),
                                    ("EUR","Euro","€",132,0),("INR","Indian Rupee","₹",1.45,0),
                                    ("CNY","Chinese Yuan","¥",17,0)]:
        con.execute("INSERT OR IGNORE INTO currencies(code,name,symbol,exchange_rate,is_base,updated_at) VALUES(?,?,?,?,?,?)",
                    (code,name,sym,rate,base,now()))

@app.get("/api/final/overview")
def final_overview(user=Depends(current_user)):
    con=db(); ensure_final(con)
    settings={r["key"]:r["value"] for r in rows(con.execute("SELECT key,value FROM settings"))}
    data={
      "companies": rows(con.execute("SELECT * FROM companies WHERE is_active=1 ORDER BY id")),
      "active_company_id": int(settings.get("active_company_id") or 1),
      "registration": {k:settings.get(k,"") for k in
          ["reg_license_no","reg_owner","reg_valid_until","reg_users","reg_branches"]},
      "options": {k:settings.get(k,"") for k in
          ["opt_language","opt_currency_symbol","opt_date_format","opt_invoice_prefix",
           "opt_negative_stock","opt_credit_limit_enforce","opt_auto_backup","opt_theme",
           "opt_vat_rate","opt_warranty_months","opt_low_stock_alert"]},
      "currencies": rows(con.execute("SELECT * FROM currencies ORDER BY is_base DESC,code")),
      "fx_vouchers": rows(con.execute("SELECT * FROM fx_vouchers ORDER BY id DESC LIMIT 20")),
      "bom": rows(con.execute("""SELECT b.id,fp.name finished,cp.name component,b.qty
          FROM bom_items b JOIN products fp ON fp.id=b.finished_product_id
          JOIN products cp ON cp.id=b.component_product_id ORDER BY b.id DESC""")),
      "production": rows(con.execute("""SELECT po.*,pr.name finished_name FROM production_orders po
          JOIN products pr ON pr.id=po.finished_product_id ORDER BY po.id DESC LIMIT 20""")),
      "customer_graph": rows(con.execute("""SELECT m.month,
          COALESCE((SELECT SUM(total) FROM sales WHERE substr(date,1,7)=m.month),0)
          +COALESCE((SELECT SUM(jl.credit-jl.debit) FROM journal_lines jl
              JOIN journal_vouchers jv ON jv.id=jl.voucher_id JOIN ledgers l ON l.id=jl.ledger_id
              WHERE substr(jv.date,1,7)=m.month AND lower(l.name) LIKE 'sales%'),0) sales,
          COALESCE((SELECT SUM(due) FROM sales WHERE substr(date,1,7)=m.month AND due>0),0) due
          FROM (SELECT DISTINCT substr(date,1,7) month FROM sales
                UNION SELECT DISTINCT substr(date,1,7) FROM journal_vouchers) m
          WHERE m.month IS NOT NULL ORDER BY m.month""")),
      "supplier_graph": rows(con.execute("""SELECT m.month,
          COALESCE((SELECT SUM(total) FROM purchases WHERE substr(date,1,7)=m.month),0)
          +COALESCE((SELECT SUM(jl.debit-jl.credit) FROM journal_lines jl
              JOIN journal_vouchers jv ON jv.id=jl.voucher_id JOIN ledgers l ON l.id=jl.ledger_id
              WHERE substr(jv.date,1,7)=m.month AND lower(l.name) LIKE 'purchase%'),0) purchase,
          COALESCE((SELECT SUM(due) FROM purchases WHERE substr(date,1,7)=m.month AND due>0),0) due
          FROM (SELECT DISTINCT substr(date,1,7) month FROM purchases
                UNION SELECT DISTINCT substr(date,1,7) FROM journal_vouchers) m
          WHERE m.month IS NOT NULL ORDER BY m.month""")),
      "wip": rows(con.execute("SELECT * FROM production_orders WHERE status='in_progress' ORDER BY id DESC")),
    }
    con.close(); return data

@app.post("/api/final/companies")
async def final_company(request: Request, user=Depends(current_user)):
    require_owner(user); d=await request.json(); con=db(); ensure_final(con)
    if not (d.get("name") or "").strip(): con.close(); raise HTTPException(400,"Company-এর নাম দিতে হবে")
    if d.get("id"):
        con.execute("""UPDATE companies SET name=?,address=?,phone=?,email=?,tin=?,trade_license=?,financial_year_start=?
            WHERE id=?""",(d["name"],d.get("address",""),d.get("phone",""),d.get("email",""),
            d.get("tin",""),d.get("trade_license",""),d.get("financial_year_start",""),d["id"]))
        cid=d["id"]
    else:
        cur=con.execute("""INSERT INTO companies(name,address,phone,email,tin,trade_license,financial_year_start,created_at)
            VALUES(?,?,?,?,?,?,?,?)""",(d["name"],d.get("address",""),d.get("phone",""),d.get("email",""),
            d.get("tin",""),d.get("trade_license",""),d.get("financial_year_start",""),now()))
        cid=cur.lastrowid
    audit(con,user,"save","company",cid,d["name"]); con.commit(); con.close(); return {"ok":True,"id":cid}

@app.post("/api/final/companies/{company_id}/select")
async def final_company_select(company_id:int, user=Depends(current_user)):
    require_owner(user); con=db(); ensure_final(con)
    comp=one(con.execute("SELECT * FROM companies WHERE id=? AND is_active=1",(company_id,)))
    if not comp: con.close(); raise HTTPException(404,"Company পাওয়া যায়নি")
    con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('active_company_id',?)",(str(company_id),))
    con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('company_name',?)",(comp["name"],))
    con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('company_address',?)",(comp["address"] or "",))
    audit(con,user,"select","company",company_id,comp["name"]); con.commit(); con.close()
    return {"ok":True,"active_company":comp["name"]}

@app.post("/api/final/registration")
async def final_registration(request: Request, user=Depends(current_user)):
    require_owner(user); d=await request.json(); con=db(); ensure_final(con)
    for key in ["reg_license_no","reg_owner","reg_valid_until","reg_users","reg_branches"]:
        if key in d:
            con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",(key,str(d[key])))
    audit(con,user,"update","registration","",""); con.commit(); con.close(); return {"ok":True}

@app.post("/api/final/options")
async def final_options(request: Request, user=Depends(current_user)):
    require_owner(user); d=await request.json(); con=db(); ensure_final(con)
    allowed={"opt_language","opt_currency_symbol","opt_date_format","opt_invoice_prefix",
             "opt_negative_stock","opt_credit_limit_enforce","opt_auto_backup","opt_theme",
             "opt_vat_rate","opt_warranty_months","opt_low_stock_alert"}
    for key,value in d.items():
        if key in allowed:
            con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",(key,str(value)))
    audit(con,user,"update","options","",""); con.commit(); con.close(); return {"ok":True}

@app.post("/api/final/currencies")
async def final_currency(request: Request, user=Depends(current_user)):
    d=await request.json(); con=db(); ensure_final(con)
    code=(d.get("code") or "").strip().upper()
    if len(code)!=3 or money(d.get("exchange_rate"))<=0:
        con.close(); raise HTTPException(400,"Currency Code (3 অক্ষর) ও Exchange Rate সঠিকভাবে দিন")
    con.execute("""INSERT INTO currencies(code,name,symbol,exchange_rate,updated_at) VALUES(?,?,?,?,?)
        ON CONFLICT(code) DO UPDATE SET name=excluded.name,symbol=excluded.symbol,
        exchange_rate=excluded.exchange_rate,updated_at=excluded.updated_at""",
        (code,d.get("name",code),d.get("symbol",""),money(d.get("exchange_rate")),now()))
    audit(con,user,"save","currency",code,str(d.get("exchange_rate"))); con.commit(); con.close(); return {"ok":True}

@app.post("/api/final/fx-voucher")
async def final_fx(request: Request, user=Depends(current_user)):
    d=await request.json(); con=db(); ensure_final(con)
    cur=one(con.execute("SELECT * FROM currencies WHERE code=?",((d.get("currency_code") or "").upper(),)))
    if not cur: con.close(); raise HTTPException(404,"Currency পাওয়া যায়নি")
    rate=money(d.get("exchange_rate")) or cur["exchange_rate"]
    foreign=money(d.get("foreign_amount"))
    if foreign<=0: con.close(); raise HTTPException(400,"বৈদেশিক মুদ্রার পরিমাণ সঠিক নয়")
    bdt=money(foreign*rate)
    c=con.execute("""INSERT INTO fx_vouchers(date,currency_code,foreign_amount,exchange_rate,bdt_amount,narration,created_by,created_at)
        VALUES(?,?,?,?,?,?,?,?)""",(d.get("date") or date.today().isoformat(),cur["code"],foreign,rate,bdt,
        d.get("narration",""),user["id"],now()))
    audit(con,user,"create","fx_voucher",c.lastrowid,f"{foreign} {cur['code']} = {bdt} BDT")
    con.commit(); con.close(); return {"ok":True,"id":c.lastrowid,"bdt_amount":bdt,"rate":rate}

@app.get("/api/final/fx-convert")
def final_fx_convert(amount: float = 0, code: str = "USD", user=Depends(current_user)):
    con=db(); ensure_final(con)
    cur=one(con.execute("SELECT * FROM currencies WHERE code=?",(code.upper(),)))
    con.close()
    if not cur: raise HTTPException(404,"Currency পাওয়া যায়নি")
    return {"code":cur["code"],"amount":amount,"rate":cur["exchange_rate"],
            "bdt":money(amount*cur["exchange_rate"])}

@app.post("/api/final/bom")
async def final_bom(request: Request, user=Depends(current_user)):
    d=await request.json(); con=db(); ensure_final(con)
    if money(d.get("qty"))<=0: con.close(); raise HTTPException(400,"Component-এর পরিমাণ সঠিক নয়")
    cur=con.execute("INSERT INTO bom_items(finished_product_id,component_product_id,qty,created_at) VALUES(?,?,?,?)",
        (d["finished_product_id"],d["component_product_id"],money(d.get("qty")),now()))
    audit(con,user,"create","bom",cur.lastrowid,""); con.commit(); con.close(); return {"ok":True,"id":cur.lastrowid}

@app.post("/api/final/production")
async def final_production(request: Request, user=Depends(current_user)):
    """Manufacturing voucher: consume BOM components, receive finished goods."""
    d=await request.json(); con=db(); ensure_final(con)
    qty=money(d.get("qty"))
    if qty<=0: con.close(); raise HTTPException(400,"উৎপাদনের পরিমাণ সঠিক নয়")
    finished=one(con.execute("SELECT * FROM products WHERE id=?",(d["finished_product_id"],)))
    if not finished: con.close(); raise HTTPException(404,"Finished Product পাওয়া যায়নি")
    bom=rows(con.execute("""SELECT b.*,pr.name,pr.stock_qty,pr.purchase_price FROM bom_items b
        JOIN products pr ON pr.id=b.component_product_id WHERE b.finished_product_id=?""",(d["finished_product_id"],)))
    if not bom: con.close(); raise HTTPException(400,"আগে এই পণ্যের BOM/Formula তৈরি করুন")
    for b in bom:
        need=money(b["qty"]*qty)
        if b["stock_qty"]<need and not d.get("allow_negative"):
            con.close(); raise HTTPException(400,f"Component {b['name']} স্টকে যথেষ্ট নেই (দরকার {need}, আছে {b['stock_qty']})")
    total_cost=0; lines=[]
    for b in bom:
        need=money(b["qty"]*qty); amount=money(need*(b["purchase_price"] or 0)); total_cost+=amount
        lines.append((b,need,amount))
    markup=money(d.get("markup_percent"))
    unit_cost=money(total_cost/qty*(1+markup/100)) if qty else 0
    order_no=f"MFG-{datetime.now():%y%m%d}-{uuid.uuid4().hex[:5].upper()}"
    status=d.get("status") or "completed"
    cur=con.execute("""INSERT INTO production_orders(order_no,date,finished_product_id,qty,component_cost,
        markup_percent,unit_cost,status,narration,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        (order_no,d.get("date") or date.today().isoformat(),d["finished_product_id"],qty,money(total_cost),
         markup,unit_cost,status,d.get("narration",""),user["id"],now()))
    pid=cur.lastrowid
    for b,need,amount in lines:
        con.execute("INSERT INTO production_lines(production_id,component_product_id,qty,rate,amount) VALUES(?,?,?,?,?)",
                    (pid,b["component_product_id"],need,b["purchase_price"],amount))
        if status=="completed":
            con.execute("UPDATE products SET stock_qty=stock_qty-? WHERE id=?",(need,b["component_product_id"]))
    if status=="completed":
        con.execute("UPDATE products SET stock_qty=stock_qty+?,purchase_price=? WHERE id=?",
                    (qty,unit_cost,d["finished_product_id"]))
    audit(con,user,"create","production",pid,order_no); con.commit(); con.close()
    return {"ok":True,"id":pid,"order_no":order_no,"component_cost":money(total_cost),"unit_cost":unit_cost}

@app.get("/api/final/production-report")
def final_production_report(user=Depends(current_user)):
    con=db(); ensure_final(con)
    data={"summary":rows(con.execute("""SELECT pr.name finished,COUNT(*) orders,COALESCE(SUM(po.qty),0) qty,
            COALESCE(SUM(po.component_cost),0) cost FROM production_orders po
            JOIN products pr ON pr.id=po.finished_product_id GROUP BY pr.name""")),
          "consumption":rows(con.execute("""SELECT pr.name component,COALESCE(SUM(pl.qty),0) qty,
            COALESCE(SUM(pl.amount),0) amount FROM production_lines pl
            JOIN products pr ON pr.id=pl.component_product_id GROUP BY pr.name""")),
          "wip":rows(con.execute("SELECT * FROM production_orders WHERE status='in_progress'"))}
    con.close(); return data



# ---- Security: 2FA ----
@app.post("/api/security/2fa/setup")
async def totp_setup(user=Depends(current_user)):
    con=db()
    secret=base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")
    con.execute("UPDATE users SET totp_secret=?,totp_enabled=0 WHERE id=?",(secret,user["id"]))
    con.commit(); con.close()
    return {"secret":secret,
            "otpauth":f"otpauth://totp/MobileDealerERP:{user['username']}?secret={secret}&issuer=MobileDealerERP",
            "note":"Google Authenticator/Authy-তে Secret যোগ করে Code দিয়ে Verify করুন"}

@app.post("/api/security/2fa/verify")
async def totp_enable(request: Request, user=Depends(current_user)):
    d=await request.json(); con=db()
    row=one(con.execute("SELECT totp_secret FROM users WHERE id=?",(user["id"],)))
    if not row or not totp_verify(row["totp_secret"], d.get("code","")):
        con.close(); raise HTTPException(400,"2FA Code সঠিক নয়")
    con.execute("UPDATE users SET totp_enabled=1 WHERE id=?",(user["id"],))
    audit(con,user,"enable","2fa",user["id"],""); con.commit(); con.close()
    return {"ok":True,"message":"2FA চালু হয়েছে"}

@app.post("/api/security/2fa/disable")
async def totp_disable(request: Request, user=Depends(current_user)):
    d=await request.json(); con=db()
    row=one(con.execute("SELECT * FROM users WHERE id=?",(user["id"],)))
    if row["password_hash"]!=pw_hash(d.get("password","")):
        con.close(); raise HTTPException(400,"Password সঠিক নয়")
    con.execute("UPDATE users SET totp_enabled=0,totp_secret=NULL WHERE id=?",(user["id"],))
    audit(con,user,"disable","2fa",user["id"],""); con.commit(); con.close()
    return {"ok":True,"message":"2FA বন্ধ হয়েছে"}

@app.get("/api/security/status")
def security_status(user=Depends(current_user)):
    con=db()
    row=one(con.execute("SELECT totp_enabled,failed_attempts,locked_until FROM users WHERE id=?",(user["id"],)))
    sessions=rows(con.execute("SELECT created_at,expires_at FROM sessions WHERE user_id=? ORDER BY created_at DESC",(user["id"],)))
    con.close()
    return {"totp_enabled":bool(row["totp_enabled"]),"failed_attempts":row["failed_attempts"],
            "locked_until":row["locked_until"],"session_hours":SESSION_HOURS,
            "max_failed":MAX_FAILED,"lock_minutes":LOCK_MINUTES,"sessions":sessions}

# ---- Approvals ----
@app.get("/api/approvals")
def approvals_list(user=Depends(current_user)):
    con=db()
    data=rows(con.execute("""SELECT a.*,u.name requested_name FROM approvals a
        LEFT JOIN users u ON u.id=a.requested_by ORDER BY a.id DESC LIMIT 100"""))
    thresholds={k:approval_threshold(con,k) for k in ("discount","expense","return")}
    con.close(); return {"approvals":data,"thresholds":thresholds}

@app.post("/api/approvals/thresholds")
async def approval_thresholds(request: Request, user=Depends(current_user)):
    require_owner(user); d=await request.json(); con=db()
    for kind in ("discount","expense"):
        if kind in d:
            con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                        (f"approval_{kind}_threshold",str(money(d[kind]))))
    con.commit(); con.close(); return {"ok":True}

@app.post("/api/approvals/{approval_id}/decide")
async def approval_decide(approval_id:int, request: Request, user=Depends(current_user)):
    require_owner(user); d=await request.json(); con=db()
    if d.get("decision") not in ("approved","rejected"):
        con.close(); raise HTTPException(400,"Decision সঠিক নয়")
    con.execute("UPDATE approvals SET status=?,decided_by=?,decided_at=?,decision_note=? WHERE id=? AND status='pending'",
                (d["decision"],user["id"],now(),d.get("note",""),approval_id))
    audit(con,user,d["decision"],"approval",approval_id,""); con.commit(); con.close()
    return {"ok":True,"status":d["decision"]}

# ---- Report Center: 324 Troyee report designs with filters + print ----
REPORT_CATALOG=json.loads((Path(__file__).parent/"reports_catalog.json").read_text(encoding="utf-8"))

def report_query(con, group, title, date_from, date_to, branch_id, party_id, search):
    g=(group+" "+title).lower()
    df=date_from or "1900-01-01"; dt=date_to or "2999-12-31"
    like=f"%{search}%" if search else "%"
    if any(k in g for k in ["balance sheet","trial","profit","trading","ledger","group summary","general"]):
        return rows(con.execute("""SELECT l.id _ledger_id,l.code,l.name,l.type,
            l.opening_balance+COALESCE(SUM(jl.debit-jl.credit),0) balance,
            COALESCE(SUM(jl.debit),0) debit,COALESCE(SUM(jl.credit),0) credit
            FROM ledgers l LEFT JOIN journal_lines jl ON jl.ledger_id=l.id
            LEFT JOIN journal_vouchers jv ON jv.id=jl.voucher_id AND jv.date BETWEEN ? AND ?
            WHERE l.is_active=1 AND l.name LIKE ? GROUP BY l.id ORDER BY l.code""",(df,dt,like)))
    if any(k in g for k in ["cash","bank","day book","voucher","journal","receipt","payment","contra"]):
        return rows(con.execute("""SELECT jv.id _voucher_id,l.id _ledger_id,jv.date,jv.voucher_no,jv.type,l.name ledger,jl.debit,jl.credit,jv.narration
            FROM journal_vouchers jv JOIN journal_lines jl ON jl.voucher_id=jv.id
            JOIN ledgers l ON l.id=jl.ledger_id
            WHERE jv.date BETWEEN ? AND ? AND (l.name LIKE ? OR jv.narration LIKE ?)
            ORDER BY jv.date,jv.id LIMIT 1000""",(df,dt,like,like)))
    if any(k in g for k in ["sales","customer","receivable","collection","dispatch","challan","invoice"]):
        sql="""SELECT s.id _sale_id,p.id _party_id,s.date,s.invoice_no,p.name party,br.name branch,s.sr_name,s.total,s.discount,s.paid,s.due
            FROM sales s JOIN parties p ON p.id=s.party_id JOIN branches br ON br.id=s.branch_id
            WHERE s.date BETWEEN ? AND ? AND p.name LIKE ?"""
        args=[df,dt,like]
        if branch_id: sql+=" AND s.branch_id=?"; args.append(branch_id)
        if party_id: sql+=" AND s.party_id=?"; args.append(party_id)
        return rows(con.execute(sql+" ORDER BY s.date DESC LIMIT 1000",args))
    if any(k in g for k in ["purchase","supplier","payable","carrier"]):
        sql="""SELECT p.id _purchase_id,pt.id _party_id,p.date,p.invoice_no,pt.name supplier,br.name branch,p.total,p.paid,p.due
            FROM purchases p JOIN parties pt ON pt.id=p.supplier_id JOIN branches br ON br.id=p.branch_id
            WHERE p.date BETWEEN ? AND ? AND pt.name LIKE ?"""
        args=[df,dt,like]
        if branch_id: sql+=" AND p.branch_id=?"; args.append(branch_id)
        if party_id: sql+=" AND p.supplier_id=?"; args.append(party_id)
        return rows(con.execute(sql+" ORDER BY p.date DESC LIMIT 1000",args))
    if any(k in g for k in ["stock","inventory","item","batch","serial","imei","store","movement","valuation","reorder","slow","negative","physical"]):
        sql="""SELECT i.id _imei_id,i.imei1,i.imei2,b.name brand,m.name model,v.color,v.ram,v.rom,br.name branch,
            i.cost_price,i.sale_price,i.status,i.warranty_end
            FROM imei_units i JOIN variants v ON v.id=i.variant_id JOIN models m ON m.id=v.model_id
            JOIN brands b ON b.id=m.brand_id JOIN branches br ON br.id=i.branch_id
            WHERE (i.imei1 LIKE ? OR m.name LIKE ? OR b.name LIKE ?)"""
        args=[like,like,like]
        if branch_id: sql+=" AND i.branch_id=?"; args.append(branch_id)
        result=rows(con.execute(sql+" ORDER BY i.id DESC LIMIT 1000",args))
        if result: return result
        return rows(con.execute("""SELECT id _product_id,name,category,unit,purchase_price,sale_price,stock_qty,
            stock_qty*purchase_price value FROM products WHERE is_active=1 AND name LIKE ?
            ORDER BY category,name""",(like,)))
    if any(k in g for k in ["cheque","pdc","post-dated"]):
        return rows(con.execute("""SELECT p.id _party_id,c.receive_date,c.cheque_date,p.name party,c.bank,c.cheque_no,
            c.amount,c.type,c.status FROM cheques c LEFT JOIN parties p ON p.id=c.party_id
            WHERE c.cheque_date BETWEEN ? AND ? ORDER BY c.cheque_date""",(df,dt)))
    if any(k in g for k in ["budget","cost centre","cost center"]):
        return rows(con.execute("SELECT month,head,amount FROM budgets ORDER BY month DESC"))
    if any(k in g for k in ["asset","depreciation"]):
        return rows(con.execute("SELECT name,purchase_date,cost,salvage_value,life_years FROM fixed_assets WHERE is_active=1"))
    if any(k in g for k in ["payroll","salary","employee","attendance"]):
        return rows(con.execute("""SELECT p.month,e.name,e.designation,p.gross,p.deduction,p.advance,p.net,p.status
            FROM payrolls p JOIN employees e ON e.id=p.employee_id ORDER BY p.month DESC"""))
    if any(k in g for k in ["manufacturing","production","consumption","finished","wip"]):
        return rows(con.execute("""SELECT pr.id _product_id,po.order_no,po.date,pr.name finished,po.qty,po.component_cost,po.unit_cost,po.status
            FROM production_orders po JOIN products pr ON pr.id=po.finished_product_id ORDER BY po.date DESC"""))
    if any(k in g for k in ["vat","mushak","tax"]):
        return rows(con.execute("""SELECT id _sale_id,date,invoice_no,total,discount,paid,due FROM sales
            WHERE date BETWEEN ? AND ? ORDER BY date""",(df,dt)))
    if any(k in g for k in ["audit","log","user","system","database"]):
        return rows(con.execute("""SELECT a.created_at,u.name user,a.action,a.entity,a.entity_id,a.details
            FROM audit_logs a LEFT JOIN users u ON u.id=a.user_id ORDER BY a.id DESC LIMIT 500"""))
    if any(k in g for k in ["party","dealer","outstanding","ageing","due"]):
        return rows(con.execute("""SELECT p.id _party_id,p.type,p.name,p.mobile,p.credit_limit,p.opening_balance,
            COALESCE((SELECT SUM(due) FROM sales WHERE party_id=p.id AND due>0),0) sales_due
            FROM parties p WHERE p.is_active=1 AND p.name LIKE ? ORDER BY p.type,p.name""",(like,)))
    return rows(con.execute("""SELECT id _sale_id,date,invoice_no,total,paid,due FROM sales
        WHERE date BETWEEN ? AND ? ORDER BY date DESC LIMIT 500""",(df,dt)))

@app.get("/api/reports-center/catalog")
def reports_catalog(user=Depends(current_user)):
    groups={}
    for r in REPORT_CATALOG: groups.setdefault(r["group"],[]).append(r)
    return {"total":len(REPORT_CATALOG),
            "groups":[{"group":g,"count":len(v),"reports":v} for g,v in groups.items()]}

@app.get("/api/reports-center/run/{report_id}")
def reports_run(report_id:int, date_from:str="", date_to:str="", branch_id:int=0,
                party_id:int=0, search:str="", user=Depends(current_user)):
    rep=next((r for r in REPORT_CATALOG if r["id"]==report_id),None)
    if not rep: raise HTTPException(404,"Report পাওয়া যায়নি")
    con=db()
    data=report_query(con,rep["group"],rep["title"],date_from,date_to,branch_id,party_id,search)
    company={r["key"]:r["value"] for r in rows(con.execute(
        "SELECT key,value FROM settings WHERE key IN ('company_name','company_address')"))}
    con.close()
    totals={}
    if data:
        for col in data[0]:
            vals=[r[col] for r in data if isinstance(r.get(col),(int,float))]
            if vals and col not in ("id",) and not col.startswith("_"): totals[col]=money(sum(vals))
    return {"report":rep,"company":company,"rows":data,"totals":totals,
            "filters":{"date_from":date_from,"date_to":date_to,"branch_id":branch_id,
                       "party_id":party_id,"search":search},
            "generated_at":now()}

@app.post("/api/reports-center/templates")
async def report_template_save(request: Request, user=Depends(current_user)):
    d=await request.json(); con=db()
    cur=con.execute("""INSERT INTO report_templates(name,orientation,paper,show_company,show_totals,footer,created_by,created_at)
        VALUES(?,?,?,?,?,?,?,?)""",(d.get("name","Standard"),d.get("orientation","portrait"),
        d.get("paper","A4"),1 if d.get("show_company",True) else 0,
        1 if d.get("show_totals",True) else 0,d.get("footer",""),user["id"],now()))
    con.commit(); con.close(); return {"ok":True,"id":cur.lastrowid}

@app.get("/api/reports-center/templates")
def report_templates(user=Depends(current_user)):
    con=db(); data=rows(con.execute("SELECT * FROM report_templates ORDER BY id DESC")); con.close()
    return data



# ---- v1.0: Mushak, SMS, payment gateway, exchange, warranty claim, FY close, restore ----
BN_ONES=["","এক","দুই","তিন","চার","পাঁচ","ছয়","সাত","আট","নয়","দশ","এগারো","বারো","তেরো",
"চৌদ্দ","পনেরো","ষোলো","সতেরো","আঠারো","ঊনিশ","বিশ","একুশ","বাইশ","তেইশ","চব্বিশ","পঁচিশ",
"ছাব্বিশ","সাতাশ","আটাশ","ঊনত্রিশ","ত্রিশ","একত্রিশ","বত্রিশ","তেত্রিশ","চৌত্রিশ","পঁয়ত্রিশ",
"ছত্রিশ","সাঁইত্রিশ","আটত্রিশ","ঊনচল্লিশ","চল্লিশ","একচল্লিশ","বিয়াল্লিশ","তেতাল্লিশ","চুয়াল্লিশ",
"পঁয়তাল্লিশ","ছেচল্লিশ","সাতচল্লিশ","আটচল্লিশ","ঊনপঞ্চাশ","পঞ্চাশ","একান্ন","বাহান্ন","তিপ্পান্ন",
"চুয়ান্ন","পঞ্চান্ন","ছাপ্পান্ন","সাতান্ন","আটান্ন","ঊনষাট","ষাট","একষট্টি","বাষট্টি","তেষট্টি",
"চৌষট্টি","পঁয়ষট্টি","ছেষট্টি","সাতষট্টি","আটষট্টি","ঊনসত্তর","সত্তর","একাত্তর","বাহাত্তর",
"তিয়াত্তর","চুয়াত্তর","পঁচাত্তর","ছিয়াত্তর","সাতাত্তর","আটাত্তর","ঊনআশি","আশি","একাশি","বিরাশি",
"তিরাশি","চুরাশি","পঁচাশি","ছিয়াশি","সাতাশি","আটাশি","ঊননব্বই","নব্বই","একানব্বই","বিরানব্বই",
"তিরানব্বই","চুরানব্বই","পঁচানব্বই","ছিয়ানব্বই","সাতানব্বই","আটানব্বই","নিরানব্বই"]

def bangla_words(amount):
    n=int(round(float(amount or 0)))
    if n==0: return "শূন্য টাকা মাত্র"
    parts=[]
    crore,rest=divmod(n,10000000); lakh,rest=divmod(rest,100000)
    thousand,rest=divmod(rest,1000); hundred,rest=divmod(rest,100)
    if crore: parts.append(bangla_words(crore).replace(" টাকা মাত্র","")+" কোটি")
    if lakh: parts.append(BN_ONES[lakh]+" লক্ষ")
    if thousand: parts.append(BN_ONES[thousand]+" হাজার")
    if hundred: parts.append(BN_ONES[hundred]+" শত")
    if rest: parts.append(BN_ONES[rest])
    return " ".join(parts)+" টাকা মাত্র"

@app.get("/api/amount-words")
def amount_words(amount: float = 0, user=Depends(current_user)):
    return {"amount":amount,"bangla":bangla_words(amount)}

def vat_rate(con):
    row=con.execute("SELECT value FROM settings WHERE key='vat_rate'").fetchone()
    try: return float(row[0]) if row and row[0] else 15.0
    except Exception: return 15.0

@app.get("/api/mushak/{form}")
def mushak(form: str, date_from: str = "", date_to: str = "", user=Depends(current_user)):
    con=db(); df=date_from or "1900-01-01"; dt=date_to or "2999-12-31"; rate=vat_rate(con)
    company={r["key"]:r["value"] for r in rows(con.execute(
        "SELECT key,value FROM settings WHERE key LIKE 'company_%' OR key IN ('vat_reg_no','tin')"))}
    if form in ("6.1","6.2"):  # purchase register / sales register
        if form=="6.1":
            data=rows(con.execute("""SELECT p.date,p.invoice_no,pt.name party,pt.mobile,p.total
                FROM purchases p JOIN parties pt ON pt.id=p.supplier_id
                WHERE p.date BETWEEN ? AND ? ORDER BY p.date""",(df,dt)))
            title="মূসক-৬.১ ক্রয় হিসাব পুস্তক"
        else:
            data=rows(con.execute("""SELECT s.date,s.invoice_no,p.name party,p.mobile,s.total
                FROM sales s JOIN parties p ON p.id=s.party_id
                WHERE s.date BETWEEN ? AND ? ORDER BY s.date""",(df,dt)))
            title="মূসক-৬.২ বিক্রয় হিসাব পুস্তক"
        for r in data:
            r["vat_inclusive"]=money(r["total"]*rate/(100+rate))
            r["value_excl_vat"]=money(r["total"]-r["vat_inclusive"])
    elif form=="6.3":  # tax invoice summary
        data=rows(con.execute("""SELECT s.date,s.invoice_no,p.name party,p.mobile,s.total,s.discount,s.paid,s.due
            FROM sales s JOIN parties p ON p.id=s.party_id
            WHERE s.date BETWEEN ? AND ? ORDER BY s.date""",(df,dt)))
        for r in data:
            r["vat"]=money(r["total"]*rate/(100+rate)); r["value_excl_vat"]=money(r["total"]-r["vat"])
            r["amount_words_bn"]=bangla_words(r["total"])
        title="মূসক-৬.৩ কর চালানপত্র (সারসংক্ষেপ)"
    elif form=="9.1":  # monthly return summary
        sales=one(con.execute("SELECT COALESCE(SUM(total),0) t FROM sales WHERE date BETWEEN ? AND ?",(df,dt)))["t"]
        purch=one(con.execute("SELECT COALESCE(SUM(total),0) t FROM purchases WHERE date BETWEEN ? AND ?",(df,dt)))["t"]
        out_vat=money(sales*rate/(100+rate)); in_vat=money(purch*rate/(100+rate))
        data=[{"বিবরণ":"মোট বিক্রয় (VATসহ)","টাকা":money(sales)},
              {"বিবরণ":"প্রদেয় VAT (Output)","টাকা":out_vat},
              {"বিবরণ":"মোট ক্রয় (VATসহ)","টাকা":money(purch)},
              {"বিবরণ":"রেয়াতযোগ্য VAT (Input)","টাকা":in_vat},
              {"বিবরণ":"নিট প্রদেয় VAT","টাকা":money(out_vat-in_vat)}]
        title="মূসক-৯.১ মাসিক রিটার্ন (সারসংক্ষেপ)"
    else:
        con.close(); raise HTTPException(404,"Mushak ফরম পাওয়া যায়নি (6.1, 6.2, 6.3, 9.1)")
    con.close()
    return {"form":form,"title":title,"vat_rate":rate,"company":company,
            "date_from":date_from,"date_to":date_to,"rows":data,
            "note":"সরকারি ফরমের কাঠামো অনুযায়ী সারসংক্ষেপ; জমা দেওয়ার আগে হিসাবরক্ষকের সঙ্গে মিলিয়ে নিন"}

# SMS
def sms_config(con):
    cfg={r["key"]:r["value"] for r in rows(con.execute(
        "SELECT key,value FROM settings WHERE key LIKE 'sms_%'"))}
    return cfg

@app.post("/api/sms/config")
async def sms_config_save(request: Request, user=Depends(current_user)):
    require_owner(user); d=await request.json(); con=db()
    for key in ("sms_api_url","sms_api_key","sms_sender_id"):
        if key in d:
            con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",(key,str(d[key])))
    con.commit(); con.close(); return {"ok":True}

def send_sms(con, user, mobile, message, template=""):
    cfg=sms_config(con); status="queued"; response="Gateway সেট করা নেই, Queue-তে রাখা হয়েছে"
    if cfg.get("sms_api_url") and cfg.get("sms_api_key"):
        try:
            params=urllib.parse.urlencode({"api_key":cfg["sms_api_key"],
                "senderid":cfg.get("sms_sender_id",""),"number":mobile,"message":message})
            url=cfg["sms_api_url"]+("?" if "?" not in cfg["sms_api_url"] else "&")+params
            with urllib.request.urlopen(url,timeout=15) as resp:
                response=resp.read().decode(errors="ignore")[:500]; status="sent"
        except Exception as e:
            status="failed"; response=str(e)[:500]
    cur=con.execute("""INSERT INTO sms_logs(mobile,message,template,status,provider_response,created_by,created_at)
        VALUES(?,?,?,?,?,?,?)""",(mobile,message,template,status,response,user["id"],now()))
    return {"id":cur.lastrowid,"mobile":mobile,"status":status}

@app.post("/api/sms/send")
async def sms_send(request: Request, user=Depends(current_user)):
    d=await request.json(); con=db()
    mobile=str(d.get("mobile","")).strip()
    if not re.fullmatch(r"01[3-9]\d{8}",mobile):
        con.close(); raise HTTPException(400,"সঠিক ১১ সংখ্যার মোবাইল নম্বর দিন")
    result=send_sms(con,user,mobile,str(d.get("message",""))[:1000],d.get("template","custom"))
    audit(con,user,"send","sms",mobile,result["status"]); con.commit(); con.close()
    return result

@app.post("/api/sms/due-reminders")
async def sms_due_reminders(request: Request, user=Depends(current_user)):
    d=await request.json(); con=db(); min_due=money(d.get("min_due",1))
    dues=rows(con.execute("""SELECT p.name,p.mobile,SUM(s.due) due FROM sales s
        JOIN parties p ON p.id=s.party_id WHERE s.due>0 AND p.mobile!=''
        GROUP BY p.id,p.name HAVING COALESCE(SUM(s.due),0)>=?""",(min_due,)))
    company=con.execute("SELECT value FROM settings WHERE key='company_name'").fetchone()
    cname=company[0] if company else "আমাদের প্রতিষ্ঠান"
    results=[]
    for row in dues:
        msg=(f"প্রিয় {row['name']}, {cname}-এ আপনার বকেয়া {money(row['due']):,.0f} টাকা। "
             f"অনুগ্রহ করে পরিশোধ করুন। ধন্যবাদ।")
        results.append(send_sms(con,user,row["mobile"],msg,"due_reminder"))
    con.commit(); con.close()
    return {"count":len(results),"results":results}

@app.get("/api/sms/logs")
def sms_logs(user=Depends(current_user)):
    con=db(); data=rows(con.execute("SELECT * FROM sms_logs ORDER BY id DESC LIMIT 100"))
    cfg=sms_config(con); con.close()
    return {"configured":bool(cfg.get("sms_api_url") and cfg.get("sms_api_key")),
            "sender_id":cfg.get("sms_sender_id",""),"logs":data}

# Payment gateway (bKash/Nagad merchant)
@app.post("/api/payments-gateway/config")
async def gateway_config(request: Request, user=Depends(current_user)):
    require_owner(user); d=await request.json(); con=db()
    for key in ("bkash_merchant","bkash_app_key","nagad_merchant","nagad_merchant_id"):
        if key in d:
            con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",(key,str(d[key])))
    con.commit(); con.close(); return {"ok":True}

@app.post("/api/payments-gateway/request")
async def gateway_request(request: Request, user=Depends(current_user)):
    d=await request.json(); con=db()
    if d.get("provider") not in ("bkash","nagad") or money(d.get("amount"))<=0:
        con.close(); raise HTTPException(400,"Provider (bkash/nagad) ও সঠিক টাকা দিন")
    ref=f"{d['provider'].upper()}-{int(time.time())}-{secrets.token_hex(3).upper()}"
    cur=con.execute("""INSERT INTO payment_requests(provider,party_id,amount,reference,created_by,created_at)
        VALUES(?,?,?,?,?,?)""",(d["provider"],d.get("party_id"),money(d["amount"]),ref,user["id"],now()))
    con.commit(); con.close()
    return {"id":cur.lastrowid,"reference":ref,"provider":d["provider"],"amount":money(d["amount"]),
            "status":"pending",
            "note":"Merchant Account চালু থাকলে এই Reference দিয়ে Payment Link তৈরি হবে; "
                   "টাকা এলে TrxID দিয়ে Verify করুন"}

@app.post("/api/payments-gateway/verify")
async def gateway_verify(request: Request, user=Depends(current_user)):
    d=await request.json(); con=db()
    row=one(con.execute("SELECT * FROM payment_requests WHERE reference=?",(d.get("reference",""),)))
    if not row or row["status"]!="pending":
        con.close(); raise HTTPException(400,"Payment Request পাওয়া যায়নি বা আগেই Verify হয়েছে")
    if not str(d.get("trx_id","")).strip():
        con.close(); raise HTTPException(400,"TrxID দিন")
    con.execute("UPDATE payment_requests SET status='paid',trx_id=?,verified_at=? WHERE id=?",
                (d["trx_id"],now(),row["id"]))
    if row["party_id"]:
        do_collection(con,user,{"party_id":row["party_id"],"branch_id":d.get("branch_id",1),
            "amount":row["amount"],"account_id":d.get("account_id"),
            "narration":f"{row['provider']} {d['trx_id']}"})
    audit(con,user,"verify","payment_gateway",row["reference"],d["trx_id"])
    con.commit(); con.close(); return {"ok":True,"status":"paid"}

@app.get("/api/payments-gateway/requests")
def gateway_requests(user=Depends(current_user)):
    con=db(); data=rows(con.execute("""SELECT pr.*,p.name party FROM payment_requests pr
        LEFT JOIN parties p ON p.id=pr.party_id ORDER BY pr.id DESC LIMIT 100"""))
    con.close(); return data

# Exchange sale (old phone taken)
@app.post("/api/exchange")
async def exchange_create(request: Request, user=Depends(current_user)):
    d=await request.json(); con=db()
    if money(d.get("exchange_value"))<=0 or not str(d.get("old_model","")).strip():
        con.close(); raise HTTPException(400,"পুরনো ফোনের Model ও Exchange মূল্য দিন")
    cur=con.execute("""INSERT INTO exchange_sales(sale_id,party_id,old_imei,old_model,old_condition,
        exchange_value,branch_id,date,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (d.get("sale_id"),d.get("party_id"),d.get("old_imei",""),d["old_model"],
         d.get("old_condition",""),money(d["exchange_value"]),d.get("branch_id",1),
         d.get("date") or date.today().isoformat(),user["id"],now()))
    # used phone enters quantity stock
    prod=one(con.execute("SELECT * FROM products WHERE name=? AND category='Used Phone'",(d["old_model"],)))
    if prod:
        con.execute("UPDATE products SET stock_qty=stock_qty+1,purchase_price=? WHERE id=?",
                    (money(d["exchange_value"]),prod["id"]))
    else:
        con.execute("""INSERT INTO products(name,category,unit,purchase_price,sale_price,stock_qty)
            VALUES(?,'Used Phone','pcs',?,?,1)""",
            (d["old_model"],money(d["exchange_value"]),money(d["exchange_value"])*1.15))
    post_journal(con,user,d.get("date") or date.today().isoformat(),"exchange",
        "exchange",cur.lastrowid,d["old_model"],[
        (ledger_by_code(con,"120"),money(d["exchange_value"]),0),
        (party_ledger_id(con,d.get("party_id")),0,money(d["exchange_value"]))])
    audit(con,user,"create","exchange",cur.lastrowid,d["old_model"])
    con.commit(); con.close(); return {"ok":True,"id":cur.lastrowid}

@app.get("/api/exchange")
def exchange_list(user=Depends(current_user)):
    con=db(); data=rows(con.execute("""SELECT e.*,p.name party FROM exchange_sales e
        LEFT JOIN parties p ON p.id=e.party_id ORDER BY e.id DESC LIMIT 100"""))
    con.close(); return data

# Warranty claim to supplier
@app.post("/api/warranty-claims")
async def warranty_claim_create(request: Request, user=Depends(current_user)):
    d=await request.json(); con=db()
    if not str(d.get("imei","")).strip() or not str(d.get("problem","")).strip():
        con.close(); raise HTTPException(400,"IMEI ও সমস্যার বিবরণ দিন")
    cur=con.execute("""INSERT INTO warranty_claims(imei,party_id,supplier_id,problem,claim_date,
        created_by,created_at) VALUES(?,?,?,?,?,?,?)""",
        (d["imei"],d.get("party_id"),d.get("supplier_id"),d["problem"],
         d.get("date") or date.today().isoformat(),user["id"],now()))
    audit(con,user,"create","warranty_claim",d["imei"],d["problem"])
    con.commit(); con.close(); return {"ok":True,"id":cur.lastrowid,"status":"sent"}

@app.post("/api/warranty-claims/{claim_id}/status")
async def warranty_claim_status(claim_id:int, request: Request, user=Depends(current_user)):
    d=await request.json(); con=db()
    if d.get("status") not in ("sent","in_service","repaired","replaced","rejected","returned"):
        con.close(); raise HTTPException(400,"Status সঠিক নয়")
    returned=date.today().isoformat() if d["status"] in ("returned","replaced","repaired") else None
    con.execute("UPDATE warranty_claims SET status=?,resolution=?,cost=?,returned_date=? WHERE id=?",
                (d["status"],d.get("resolution",""),money(d.get("cost")),returned,claim_id))
    con.commit(); con.close(); return {"ok":True,"status":d["status"]}

@app.get("/api/warranty-claims")
def warranty_claims(user=Depends(current_user)):
    con=db(); data=rows(con.execute("""SELECT w.*,p.name party,s.name supplier FROM warranty_claims w
        LEFT JOIN parties p ON p.id=w.party_id LEFT JOIN parties s ON s.id=w.supplier_id
        ORDER BY w.id DESC LIMIT 100"""))
    con.close(); return data

# Financial year close
@app.post("/api/financial-year/close")
async def fy_close(request: Request, user=Depends(current_user)):
    require_owner(user); d=await request.json(); con=db()
    end_date=d.get("end_date") or date.today().isoformat()
    if one(con.execute("SELECT * FROM financial_years WHERE end_date=? AND status='closed'",(end_date,))):
        con.close(); raise HTTPException(400,"এই তারিখের Financial Year আগেই বন্ধ করা হয়েছে")
    pl=profit_loss_calc(con)
    profit=money(pl["net_profit"])
    cur=con.execute("""INSERT INTO financial_years(name,start_date,end_date,status,closed_by,closed_at,profit)
        VALUES(?,?,?,'closed',?,?,?)""",
        (d.get("name",f"FY {end_date[:4]}"),d.get("start_date",""),end_date,user["id"],now(),profit))
    con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('data_lock_date',?)",(end_date,))
    con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('financial_year_start',?)",
                ((date.fromisoformat(end_date)+timedelta(days=1)).isoformat(),))
    audit(con,user,"close","financial_year",end_date,str(profit))
    con.commit(); con.close()
    return {"ok":True,"id":cur.lastrowid,"end_date":end_date,"net_profit":profit,
            "note":"পুরনো বছরের তারিখ Lock হয়েছে, নতুন Financial Year শুরু হয়েছে"}

@app.get("/api/financial-year")
def fy_list(user=Depends(current_user)):
    con=db(); data=rows(con.execute("SELECT * FROM financial_years ORDER BY id DESC"))
    settings={r["key"]:r["value"] for r in rows(con.execute(
        "SELECT key,value FROM settings WHERE key IN ('financial_year_start','data_lock_date')"))}
    con.close(); return {"years":data,"settings":settings}

def profit_loss_calc(con):
    income=one(con.execute("""SELECT COALESCE(SUM(jl.credit-jl.debit),0) v FROM journal_lines jl
        JOIN ledgers l ON l.id=jl.ledger_id WHERE l.type='income'"""))["v"]
    expense=one(con.execute("""SELECT COALESCE(SUM(jl.debit-jl.credit),0) v FROM journal_lines jl
        JOIN ledgers l ON l.id=jl.ledger_id WHERE l.type='expense'"""))["v"]
    return {"income":money(income),"expense":money(expense),"net_profit":money(income-expense)}

# Backup restore (owner, validated)
@app.post("/api/backup/restore")
async def backup_restore(file: UploadFile = File(...), user=Depends(current_user)):
    require_owner(user)
    content=await file.read()
    if not content.startswith(b"SQLite format 3"):
        raise HTTPException(400,"এটি সঠিক ERP Backup ফাইল নয়")
    tmp=Path(DB_PATH).with_suffix(".restore-tmp.db"); tmp.write_bytes(content)
    try:
        check=sqlite3.connect(tmp)
        tables={r[0] for r in check.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        integrity=check.execute("PRAGMA integrity_check").fetchone()[0]
        check.close()
        if integrity!="ok" or not {"users","sales","parties"} <= tables:
            tmp.unlink(missing_ok=True)
            raise HTTPException(400,"Backup ফাইলটি নষ্ট বা ERP-এর নয়")
    except HTTPException:
        raise
    except Exception as e:
        tmp.unlink(missing_ok=True); raise HTTPException(400,f"Backup যাচাই হয়নি: {e}")
    safety=Path(DB_PATH).with_name(f"erp-before-restore-{int(time.time())}.db")
    shutil.copy(DB_PATH,safety)
    shutil.copy(tmp,DB_PATH); tmp.unlink(missing_ok=True)
    init_db(); _migrate_security(); _indexes()
    return {"ok":True,"message":"Backup Restore সম্পন্ন হয়েছে",
            "safety_backup":safety.name}



# ---- v1.1 Automatic Debit/Credit engine: preview, mapping, party ledgers ----
def preview_lines(con, d):
    kind=d.get("type"); total=money(d.get("total")); paid=money(d.get("paid"))
    discount=money(d.get("discount")); amount=money(d.get("amount")) or total
    party_id=d.get("party_id"); account_id=d.get("account_id")
    def L(ledger_id,debit,credit):
        row=one(con.execute("SELECT code,name FROM ledgers WHERE id=?",(ledger_id,)))
        return {"ledger":row["name"] if row else "","code":row["code"] if row else "",
                "debit":money(debit),"credit":money(credit)}
    lines=[]
    if kind=="sale":
        lines=[L(account_ledger(con,account_id),paid,0),
               L(party_ledger_id(con,party_id),money(total-paid),0),
               L(mapped_ledger(con,"discount_allowed","505"),discount,0),
               L(mapped_ledger(con,"sales","401"),0,money(total+discount))]
    elif kind=="purchase":
        lines=[L(ledger_by_code(con,"120"),total,0),
               L(account_ledger(con,account_id),0,paid),
               L(party_ledger_id(con,party_id,"201"),0,money(total-paid))]
    elif kind=="collection":
        lines=[L(account_ledger(con,account_id),amount,0),
               L(party_ledger_id(con,party_id),0,amount)]
    elif kind=="supplier_payment":
        lines=[L(party_ledger_id(con,party_id,"201"),amount,0),
               L(account_ledger(con,account_id),0,amount)]
    elif kind=="expense":
        lines=[L(expense_ledger(con,d.get("head","")),amount,0),
               L(account_ledger(con,account_id),0,amount)]
    elif kind=="contra":
        lines=[L(account_ledger(con,d.get("to_account_id")),amount,0),
               L(account_ledger(con,d.get("from_account_id")),0,amount)]
    else:
        raise HTTPException(400,"Preview ধরন: sale/purchase/collection/supplier_payment/expense/contra")
    lines=[x for x in lines if x["debit"] or x["credit"]]
    return {"type":kind,"lines":lines,
            "total_debit":money(sum(x["debit"] for x in lines)),
            "total_credit":money(sum(x["credit"] for x in lines)),
            "balanced":money(sum(x["debit"] for x in lines))==money(sum(x["credit"] for x in lines))}

@app.post("/api/journal/preview")
async def journal_preview(request: Request, user=Depends(current_user)):
    d=await request.json(); con=db()
    result=preview_lines(con,d); con.commit(); con.close(); return result

@app.get("/api/journal/mapping")
def journal_mapping(user=Depends(current_user)):
    con=db()
    defaults={"sales":"401","discount_allowed":"505","vat_payable":"203",
      "advance_received":"202","cheque_in_hand":"115","stock_loss":"504",
      "scheme_income":"405","other_income":"404","sales_return":"407","purchase_return":"503"}
    result={}
    for key,code in defaults.items():
        row=con.execute("SELECT value FROM settings WHERE key=?",(f"map_{key}",)).fetchone()
        result[key]=row[0] if row and row[0] else code
    vat=con.execute("SELECT value FROM settings WHERE key='vat_in_sales'").fetchone()
    ledgers=rows(con.execute("SELECT code,name,type FROM ledgers WHERE is_active=1 ORDER BY code"))
    con.close()
    return {"mapping":result,"vat_in_sales":bool(vat and vat[0]=="1"),"ledgers":ledgers}

@app.post("/api/journal/mapping")
async def journal_mapping_save(request: Request, user=Depends(current_user)):
    require_owner(user); d=await request.json(); con=db()
    for key,value in (d.get("mapping") or {}).items():
        if not one(con.execute("SELECT id FROM ledgers WHERE code=?",(str(value),))):
            con.close(); raise HTTPException(400,f"Ledger code {value} পাওয়া যায়নি")
        con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                    (f"map_{key}",str(value)))
    if "vat_in_sales" in d:
        con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('vat_in_sales',?)",
                    ("1" if d["vat_in_sales"] else "0",))
    con.commit(); con.close(); return {"ok":True}

@app.get("/api/journal/party-ledgers")
def party_ledgers(user=Depends(current_user)):
    con=db()
    data=rows(con.execute("""SELECT p.id party_id,p.type,p.name party,p.mobile,
        l.code,l.name ledger,l.opening_balance,
        COALESCE(SUM(jl.debit),0) total_debit,COALESCE(SUM(jl.credit),0) total_credit,
        l.opening_balance+COALESCE(SUM(jl.debit-jl.credit),0) balance
        FROM parties p JOIN ledgers l ON l.id=p.ledger_id
        LEFT JOIN journal_lines jl ON jl.ledger_id=l.id
        WHERE p.is_active=1 GROUP BY p.id,p.type,p.name,p.mobile,l.code,l.name,l.opening_balance ORDER BY p.type,p.name"""))
    con.close(); return data

@app.post("/api/accounts/depreciation-run")
async def depreciation_run(request: Request, user=Depends(current_user)):
    require_owner(user); d=await request.json(); con=db()
    month=d.get("month") or date.today().strftime("%Y-%m")
    assets=rows(con.execute("SELECT * FROM fixed_assets WHERE is_active=1"))
    total=0
    for a in assets:
        yearly=money((money(a["cost"])-money(a.get("salvage_value")))/max(int(a.get("life_years") or 5),1))
        total=money(total+yearly/12)
    if total<=0:
        con.close(); raise HTTPException(400,"Depreciation দেওয়ার মতো সম্পদ নেই")
    vid=post_journal(con,user,f"{month}-28","depreciation","depreciation",month,
        f"Depreciation {month}",[
        (mapped_ledger(con,"depreciation","506"),total,0),
        (ledger_by_code(con,"131"),0,total)])
    con.commit(); con.close()
    return {"ok":True,"month":month,"amount":total,"voucher_id":vid,
            "note":"একই মাসে আবার চালালে দুবার হবে না" if vid is None else "Journal তৈরি হয়েছে"}


@app.get("/api/health")
def health():
    return {"ok": True, "app": "Mobile Dealer ERP", "version": app.version, "time": now(), "desktop": os.environ.get("ERP_DESKTOP") == "1"}


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.post("/api/shutdown")
def shutdown(user=Depends(current_user)):
    """Desktop EXE only: cleanly stop the software from inside the UI."""
    if os.environ.get("ERP_DESKTOP") != "1":
        raise HTTPException(403, "শুধু Desktop Software-এ প্রযোজ্য")
    if user["role"] not in ("owner", "admin"):
        raise HTTPException(403, "শুধু মালিক বন্ধ করতে পারবেন")
    import threading, time as _t
    def _stop():
        _t.sleep(0.6); os._exit(0)
    threading.Thread(target=_stop, daemon=True).start()
    return {"ok": True, "message": "Software বন্ধ হচ্ছে"}


# ---------- Drilldown (360 view) ----------
@app.get("/api/drill/ledger/{ledger_id}")
def drill_ledger(ledger_id: int, user=Depends(current_user)):
    con = db()
    led = one(con.execute("SELECT * FROM ledgers WHERE id=?", (ledger_id,)))
    if not led:
        con.close(); raise HTTPException(404, "Ledger পাওয়া যায়নি")
    entries = rows(con.execute(
        """SELECT jv.id voucher_id,jv.voucher_no,jv.date,jv.type,jv.narration,jl.debit,jl.credit
           FROM journal_lines jl JOIN journal_vouchers jv ON jv.id=jl.voucher_id
           WHERE jl.ledger_id=? ORDER BY jv.date,jv.id""", (ledger_id,)))
    bal = money(led["opening_balance"])
    for e in entries:
        bal = money(bal + money(e["debit"]) - money(e["credit"])); e["balance"] = bal
    party = one(con.execute("SELECT id,name,type,mobile FROM parties WHERE ledger_id=?", (ledger_id,)))
    con.close()
    return {"ledger": led, "party": party, "entries": entries, "closing_balance": bal}


@app.get("/api/drill/voucher/{voucher_id}")
def drill_voucher(voucher_id: int, user=Depends(current_user)):
    con = db()
    v = one(con.execute("SELECT * FROM journal_vouchers WHERE id=?", (voucher_id,)))
    if not v:
        con.close(); raise HTTPException(404, "Voucher পাওয়া যায়নি")
    lines = rows(con.execute(
        """SELECT jl.ledger_id,l.code,l.name ledger,jl.debit,jl.credit
           FROM journal_lines jl JOIN ledgers l ON l.id=jl.ledger_id
           WHERE jl.voucher_id=? ORDER BY jl.debit DESC""", (voucher_id,)))
    # মূল Document (Invoice/আদায়/পরিশোধ) যেখান থেকে এই Voucher তৈরি
    source = None
    rt, rid = v.get("ref_type"), v.get("ref_id")
    if rid:
        if rt == "sale":
            r = one(con.execute("SELECT id,invoice_no FROM sales WHERE id=?", (rid,)))
            if r: source = {"kind": "sale", "id": r["id"], "label": "🧾 Sales Invoice " + str(r["invoice_no"])}
        elif rt == "purchase":
            r = one(con.execute("SELECT id,invoice_no FROM purchases WHERE id=?", (rid,)))
            if r: source = {"kind": "purchase", "id": r["id"], "label": "🛒 Purchase Invoice " + str(r["invoice_no"])}
        elif rt == "collection":
            r = one(con.execute("SELECT id FROM collections WHERE id=?", (rid,)))
            if r: source = {"kind": "collection", "id": r["id"], "label": "💵 আদায়ের রসিদ (Money Receipt)"}
        elif rt == "payment":
            r = one(con.execute("SELECT id FROM payments WHERE id=?", (rid,)))
            if r: source = {"kind": "payment", "id": r["id"], "label": "🧾 পরিশোধ/খরচ Voucher"}
    prev_v = one(con.execute("SELECT id,voucher_no FROM journal_vouchers WHERE id<? ORDER BY id DESC LIMIT 1", (voucher_id,)))
    next_v = one(con.execute("SELECT id,voucher_no FROM journal_vouchers WHERE id>? ORDER BY id LIMIT 1", (voucher_id,)))
    con.close()
    return {"voucher": v, "lines": lines, "source": source, "prev": prev_v, "next": next_v,
            "total_debit": money(sum(money(x["debit"]) for x in lines)),
            "total_credit": money(sum(money(x["credit"]) for x in lines))}


@app.get("/api/drill/product/{product_id}")
def drill_product(product_id: int, user=Depends(current_user)):
    con = db()
    p = one(con.execute("SELECT * FROM products WHERE id=?", (product_id,)))
    if not p:
        con.close(); raise HTTPException(404, "প্রোডাক্ট পাওয়া যায়নি")
    txns = []
    try:
        txns = rows(con.execute(
            "SELECT * FROM product_transactions WHERE product_id=? ORDER BY date DESC,id DESC LIMIT 200",
            (product_id,)))
    except Exception:
        txns = []
    con.close()
    return {"product": p, "transactions": txns,
            "stock_value": money(money(p["stock_qty"]) * money(p["purchase_price"]))}


@app.get("/api/drill/party/{party_id}")
def drill_party(party_id: int, user=Depends(current_user)):
    con = db()
    p = one(con.execute("SELECT * FROM parties WHERE id=?", (party_id,)))
    if not p:
        con.close(); raise HTTPException(404, "Party পাওয়া যায়নি")
    sales = rows(con.execute(
        "SELECT id,invoice_no,date,total,paid,due FROM sales WHERE party_id=? ORDER BY date DESC LIMIT 100",
        (party_id,))) if _has_col(con, "sales", "party_id") else []
    cols = rows(con.execute(
        "SELECT id,date,amount,reference FROM collections WHERE party_id=? ORDER BY date DESC LIMIT 100",
        (party_id,))) if _has_col(con, "collections", "party_id") else []
    purchases = rows(con.execute(
        "SELECT id,invoice_no,date,total,paid,due FROM purchases WHERE supplier_id=? ORDER BY date DESC LIMIT 100",
        (party_id,)))
    payments = rows(con.execute(
        "SELECT id,date,amount,head,reference FROM payments WHERE party_id=? ORDER BY date DESC LIMIT 100",
        (party_id,)))
    ledger_id = p.get("ledger_id")
    con.close()
    return {"party": p, "sales": sales, "collections": cols, "purchases": purchases,
            "payments": payments, "ledger_id": ledger_id,
            "sales_due": money(sum(money(x["due"]) for x in sales)),
            "purchase_due": money(sum(money(x["due"]) for x in purchases))}


@app.get("/api/drill/sale/{sale_id}")
def drill_sale(sale_id: int, user=Depends(current_user)):
    con = db()
    sale = one(con.execute("""SELECT s.*,p.name party_name,p.mobile party_mobile,br.name branch
        FROM sales s JOIN parties p ON p.id=s.party_id JOIN branches br ON br.id=s.branch_id
        WHERE s.id=?""", (sale_id,)))
    if not sale:
        con.close(); raise HTTPException(404, "বিক্রয় পাওয়া যায়নি")
    items = rows(con.execute("""SELECT i.id,i.imei1,i.imei2,i.sale_price,i.cost_price,i.status,i.warranty_end,
        b.name brand,m.name model,v.color,v.ram,v.rom FROM imei_units i
        JOIN variants v ON v.id=i.variant_id JOIN models m ON m.id=v.model_id
        JOIN brands b ON b.id=m.brand_id WHERE i.sale_id=?""", (sale_id,)))
    voucher = one(con.execute("SELECT id,voucher_no FROM journal_vouchers WHERE ref_type='sale' AND ref_id=? ORDER BY id LIMIT 1", (sale_id,)))
    prev_s = one(con.execute("SELECT id,invoice_no FROM sales WHERE id<? ORDER BY id DESC LIMIT 1", (sale_id,)))
    next_s = one(con.execute("SELECT id,invoice_no FROM sales WHERE id>? ORDER BY id LIMIT 1", (sale_id,)))
    con.close(); return {"sale": sale, "items": items, "voucher": voucher, "prev": prev_s, "next": next_s}


@app.get("/api/drill/purchase/{purchase_id}")
def drill_purchase(purchase_id: int, user=Depends(current_user)):
    con = db()
    pur = one(con.execute("""SELECT p.*,pt.name supplier_name,pt.mobile supplier_mobile,br.name branch
        FROM purchases p JOIN parties pt ON pt.id=p.supplier_id JOIN branches br ON br.id=p.branch_id
        WHERE p.id=?""", (purchase_id,)))
    if not pur:
        con.close(); raise HTTPException(404, "ক্রয় পাওয়া যায়নি")
    items = rows(con.execute("""SELECT i.id,i.imei1,i.imei2,i.cost_price,i.sale_price,i.status,
        b.name brand,m.name model,v.color,v.ram,v.rom FROM imei_units i
        JOIN variants v ON v.id=i.variant_id JOIN models m ON m.id=v.model_id
        JOIN brands b ON b.id=m.brand_id WHERE i.purchase_id=?""", (purchase_id,)))
    voucher = one(con.execute("SELECT id,voucher_no FROM journal_vouchers WHERE ref_type='purchase' AND ref_id=? ORDER BY id LIMIT 1", (purchase_id,)))
    prev_p = one(con.execute("SELECT id,invoice_no FROM purchases WHERE id<? ORDER BY id DESC LIMIT 1", (purchase_id,)))
    next_p = one(con.execute("SELECT id,invoice_no FROM purchases WHERE id>? ORDER BY id LIMIT 1", (purchase_id,)))
    con.close(); return {"purchase": pur, "items": items, "voucher": voucher, "prev": prev_p, "next": next_p}


@app.get("/api/drill/collection/{collection_id}")
def drill_collection(collection_id: int, user=Depends(current_user)):
    con = db()
    c = one(con.execute("""SELECT c.*,p.name party_name,p.mobile party_mobile,br.name branch,
        a.name account_name FROM collections c
        LEFT JOIN parties p ON p.id=c.party_id LEFT JOIN branches br ON br.id=c.branch_id
        LEFT JOIN accounts a ON a.id=c.account_id WHERE c.id=?""", (collection_id,)))
    if not c:
        con.close(); raise HTTPException(404, "আদায় পাওয়া যায়নি")
    voucher = one(con.execute("SELECT id,voucher_no FROM journal_vouchers WHERE ref_type='collection' AND ref_id=? ORDER BY id LIMIT 1", (collection_id,)))
    prev_c = one(con.execute("SELECT id FROM collections WHERE id<? ORDER BY id DESC LIMIT 1", (collection_id,)))
    next_c = one(con.execute("SELECT id FROM collections WHERE id>? ORDER BY id LIMIT 1", (collection_id,)))
    con.close(); return {"collection": c, "voucher": voucher, "prev": prev_c, "next": next_c}


@app.get("/api/drill/payment/{payment_id}")
def drill_payment(payment_id: int, user=Depends(current_user)):
    con = db()
    p = one(con.execute("""SELECT p.*,pt.name party_name,pt.mobile party_mobile,br.name branch,
        a.name account_name FROM payments p
        LEFT JOIN parties pt ON pt.id=p.party_id LEFT JOIN branches br ON br.id=p.branch_id
        LEFT JOIN accounts a ON a.id=p.account_id WHERE p.id=?""", (payment_id,)))
    if not p:
        con.close(); raise HTTPException(404, "পরিশোধ পাওয়া যায়নি")
    voucher = one(con.execute("SELECT id,voucher_no FROM journal_vouchers WHERE ref_type='payment' AND ref_id=? ORDER BY id LIMIT 1", (payment_id,)))
    prev_p = one(con.execute("SELECT id FROM payments WHERE id<? ORDER BY id DESC LIMIT 1", (payment_id,)))
    next_p = one(con.execute("SELECT id FROM payments WHERE id>? ORDER BY id LIMIT 1", (payment_id,)))
    con.close(); return {"payment": p, "voucher": voucher, "prev": prev_p, "next": next_p}

@app.get("/api/drill/imei/{imei}")
def drill_imei(imei: str, user=Depends(current_user)):
    con = db()
    unit = one(con.execute("""SELECT i.*,b.name brand,m.name model,v.id variant_id,v.color,v.ram,v.rom,br.name branch
        FROM imei_units i JOIN variants v ON v.id=i.variant_id JOIN models m ON m.id=v.model_id
        JOIN brands b ON b.id=m.brand_id JOIN branches br ON br.id=i.branch_id
        WHERE i.imei1=? OR i.imei2=? OR CAST(i.id AS TEXT)=?""", (imei, imei, imei)))
    if not unit:
        con.close(); raise HTTPException(404, "IMEI পাওয়া যায়নি")
    moves = rows(con.execute("SELECT * FROM stock_movements WHERE imei_unit_id=? ORDER BY id", (unit["id"],)))
    sale = one(con.execute("SELECT id,invoice_no,date,total,due FROM sales WHERE id=?", (unit["sale_id"],))) if unit["sale_id"] else None
    pur = one(con.execute("SELECT id,invoice_no,date,total,due FROM purchases WHERE id=?", (unit["purchase_id"],))) if unit["purchase_id"] else None
    con.close(); return {"unit": unit, "movements": moves, "sale": sale, "purchase": pur}


@app.get("/api/drill/account/{account_id}")
def drill_account(account_id: int, user=Depends(current_user)):
    con = db()
    acc = one(con.execute("SELECT * FROM accounts WHERE id=?", (account_id,)))
    if not acc:
        con.close(); raise HTTPException(404, "হিসাব পাওয়া যায়নি")
    moves = rows(con.execute("SELECT * FROM account_movements WHERE account_id=? ORDER BY date DESC,id DESC LIMIT 300", (account_id,)))
    balance = money(money(acc["opening_balance"]) + sum(money(m["amount"]) for m in moves))
    con.close(); return {"account": acc, "movements": moves, "balance": balance,
                         "ledger_id": acc.get("ledger_id")}


@app.get("/api/drill/variant/{variant_id}")
def drill_variant(variant_id: int, user=Depends(current_user)):
    con = db()
    var = one(con.execute("""SELECT v.*,b.name brand,m.name model FROM variants v
        JOIN models m ON m.id=v.model_id JOIN brands b ON b.id=m.brand_id WHERE v.id=?""", (variant_id,)))
    if not var:
        con.close(); raise HTTPException(404, "Variant পাওয়া যায়নি")
    units = rows(con.execute("""SELECT i.id,i.imei1,i.imei2,i.status,i.cost_price,i.sale_price,br.name branch
        FROM imei_units i JOIN branches br ON br.id=i.branch_id WHERE i.variant_id=?
        ORDER BY i.status,i.id DESC LIMIT 300""", (variant_id,)))
    con.close(); return {"variant": var, "units": units,
                         "in_stock": sum(1 for u in units if u["status"] == "in_stock")}



def _has_col(con, table, col):
    try:
        return col in [r["name"] for r in rows(con.execute(f"PRAGMA table_info({table})"))]
    except Exception:
        return False


# ---------- CRUD (edit / delete) ----------
CRUD_TABLES = {
    "products": ["name", "category", "unit", "purchase_price", "sale_price", "stock_qty", "reorder_level"],
    "parties": ["type", "name", "mobile", "address", "area", "credit_limit"],
    "branches": ["name", "type", "address", "phone"],
    "brands": ["name"],
    "models": ["name", "warranty_months"],
    "variants": ["color", "ram", "rom", "purchase_price", "dealer_price", "retail_price"],
    "accounts": ["type", "name", "account_no", "opening_balance"],
    "ledgers": ["name", "type", "opening_balance"],
    "employees": ["name", "designation", "mobile", "basic_salary", "allowance"],
}


@app.patch("/api/crud/{table}/{row_id}")
async def crud_update(table: str, row_id: int, request: Request, user=Depends(current_user)):
    if table not in CRUD_TABLES:
        raise HTTPException(404, "এই তালিকায় Edit নেই")
    d = await request.json(); con = db()
    fields = {k: d[k] for k in CRUD_TABLES[table] if k in d and d[k] is not None}
    if not fields:
        con.close(); raise HTTPException(400, "বদলানোর মতো তথ্য নেই")
    if "name" in fields and not str(fields["name"]).strip():
        con.close(); raise HTTPException(400, "নাম খালি রাখা যাবে না")
    sets = ",".join(f"{k}=?" for k in fields)
    con.execute(f"UPDATE {table} SET {sets} WHERE id=?", (*fields.values(), row_id))
    if table == "variants" and ("dealer_price" in fields or "retail_price" in fields):
        try:
            ensure_adv(con)
            v = one(con.execute("SELECT dealer_price,retail_price FROM variants WHERE id=?", (row_id,)))
            con.execute("INSERT INTO price_history(variant_id,dealer_price,retail_price,effective_date,created_by,created_at) VALUES(?,?,?,?,?,?)",
                        (row_id, v["dealer_price"], v["retail_price"], date.today().isoformat(), user["id"], now()))
        except Exception:
            pass
    audit(con, user, "update", table, row_id, str(fields)[:200]); con.commit(); con.close()
    return {"ok": True}


@app.delete("/api/crud/{table}/{row_id}")
def crud_delete(table: str, row_id: int, user=Depends(current_user)):
    if table not in CRUD_TABLES:
        raise HTTPException(404, "এই তালিকায় Delete নেই")
    require_owner(user); con = db()
    cols = [r["name"] for r in rows(con.execute(f"PRAGMA table_info({table})"))]
    if "is_active" in cols:
        con.execute(f"UPDATE {table} SET is_active=0 WHERE id=?", (row_id,))
    else:
        try:
            con.execute(f"DELETE FROM {table} WHERE id=?", (row_id,))
        except Exception:
            con.close(); raise HTTPException(400, "এই তথ্যের সঙ্গে লেনদেন জড়িত, Delete করা যাবে না")
    audit(con, user, "delete", table, row_id, ""); con.commit(); con.close()
    return {"ok": True}


# ---------- Bulk retailer transactions + IMEI stock + SR issue ----------
def _ensure_sr_col(con):
    cols = [r["name"] for r in rows(con.execute("PRAGMA table_info(imei_units)"))]
    if "sr_name" not in cols:
        try:
            con.execute("ALTER TABLE imei_units ADD COLUMN sr_name TEXT DEFAULT ''")
        except Exception:
            pass


@app.post("/api/bulk/transactions")
async def bulk_transactions(request: Request, user=Depends(current_user)):
    """Rows: retailer_name,date,type(sale|collection|payment|return),amount,reference,narration"""
    d = await request.json(); con = db()
    done, errors = 0, []
    cash = one(con.execute("SELECT id FROM ledgers WHERE code='101'"))
    sales_led = one(con.execute("SELECT id FROM ledgers WHERE code='401'")) or cash
    for i, r in enumerate(d.get("rows", []), 1):
        try:
            name = str(r.get("retailer_name") or "").strip()
            amt = money(r.get("amount")); typ = str(r.get("type") or "").strip().lower()
            dt = str(r.get("date") or date.today().isoformat())[:10]
            if not name or amt <= 0 or typ not in ("sale", "collection", "payment", "return"):
                raise ValueError("নাম/পরিমাণ/ধরন ঠিক নেই")
            party = one(con.execute(
                "SELECT * FROM parties WHERE lower(name)=lower(?) AND is_active=1 ORDER BY id LIMIT 1", (name,)))
            if not party:
                cur = con.execute(
                    "INSERT INTO parties(type,name,mobile,address,credit_limit,opening_balance) VALUES('dealer',?,?,?,?,0)",
                    (name, r.get("phone", ""), r.get("address", ""), money(r.get("credit_limit"))))
                party = one(con.execute("SELECT * FROM parties WHERE id=?", (cur.lastrowid,)))
                ensure_party_ledger(con, party)
                party = one(con.execute("SELECT * FROM parties WHERE id=?", (party["id"],)))
            pled = party.get("ledger_id")
            if not pled:
                ensure_party_ledger(con, party)
                pled = one(con.execute("SELECT ledger_id FROM parties WHERE id=?", (party["id"],)))["ledger_id"]
            ref = str(r.get("reference") or f"BULK-{i}")
            narr = str(r.get("narration") or f"Bulk {typ} {ref}")
            if typ == "sale":
                lines = [(pled, amt, 0), (sales_led["id"], 0, amt)]
            elif typ == "collection":
                lines = [(cash["id"], amt, 0), (pled, 0, amt)]
            elif typ == "payment":
                lines = [(pled, amt, 0), (cash["id"], 0, amt)]
            else:  # return
                lines = [(sales_led["id"], amt, 0), (pled, 0, amt)]
            post_journal(con, user, dt, f"bulk_{typ}", "bulk_transaction", ref, narr, lines)
            done += 1
        except Exception as e:
            errors.append({"row": i, "error": str(e)})
    con.commit(); con.close()
    return {"ok": True, "imported": done, "errors": errors}


@app.post("/api/bulk/imei-stock")
async def bulk_imei_stock(request: Request, user=Depends(current_user)):
    """{product_name, model, brand, cost_price, selling_price, branch_id, imeis:[...]}"""
    d = await request.json(); con = db(); _ensure_sr_col(con)
    imeis = [str(x).strip() for x in d.get("imeis", []) if str(x).strip()]
    errors, added = [], 0
    seen = set()
    brand_name = str(d.get("brand") or "General").strip()
    model_name = str(d.get("model") or d.get("product_name") or "").strip()
    if not model_name:
        con.close(); raise HTTPException(400, "Model/Product নাম দিতে হবে")
    con.execute("INSERT OR IGNORE INTO brands(name) VALUES(?)", (brand_name,))
    brand = one(con.execute("SELECT * FROM brands WHERE name=?", (brand_name,)))
    model = one(con.execute("SELECT * FROM models WHERE brand_id=? AND lower(name)=lower(?)",
                            (brand["id"], model_name)))
    if not model:
        cur = con.execute("INSERT INTO models(brand_id,name,warranty_months) VALUES(?,?,12)",
                          (brand["id"], model_name))
        model = one(con.execute("SELECT * FROM models WHERE id=?", (cur.lastrowid,)))
    variant = one(con.execute("SELECT * FROM variants WHERE model_id=? ORDER BY id LIMIT 1", (model["id"],)))
    if not variant:
        cur = con.execute(
            "INSERT INTO variants(model_id,color,ram,rom,purchase_price,dealer_price,retail_price) VALUES(?,'','','',?,?,?)",
            (model["id"], money(d.get("cost_price")), money(d.get("selling_price")), money(d.get("selling_price"))))
        variant = one(con.execute("SELECT * FROM variants WHERE id=?", (cur.lastrowid,)))
    branch_id = int(d.get("branch_id") or 1)
    for imei in imeis:
        if not re.fullmatch(r"\d{15}", imei):
            errors.append({"imei": imei, "error": "IMEI ১৫ ডিজিটের হতে হবে"}); continue
        if imei in seen:
            errors.append({"imei": imei, "error": "একই IMEI দুইবার দেওয়া হয়েছে"}); continue
        seen.add(imei)
        if one(con.execute("SELECT id FROM imei_units WHERE imei1=?", (imei,))):
            errors.append({"imei": imei, "error": "IMEI আগেই Stock-এ আছে"}); continue
        cur = con.execute(
            """INSERT INTO imei_units(imei1,variant_id,branch_id,cost_price,sale_price,status,created_at,updated_at)
               VALUES(?,?,?,?,?,'in_stock',?,?)""",
            (imei, variant["id"], branch_id, money(d.get("cost_price")), money(d.get("selling_price")), now(), now()))
        con.execute("INSERT INTO stock_movements(imei_unit_id,branch_id,type,ref_type,date,narration) VALUES(?,?,'in','bulk_imei',?,?)",
                    (cur.lastrowid, branch_id, date.today().isoformat(), "Bulk IMEI stock"))
        added += 1
    con.commit()
    available = con.execute(
        "SELECT COUNT(*) c FROM imei_units WHERE variant_id=? AND status='in_stock'", (variant["id"],)).fetchone()
    con.close()
    return {"ok": True, "added": added, "errors": errors,
            "available_stock": available["c"] if isinstance(available, dict) else available[0]}


@app.post("/api/sr-issue")
async def sr_issue(request: Request, user=Depends(current_user)):
    """{sr_name, imeis:[...], action: issue|return}"""
    d = await request.json(); con = db(); _ensure_sr_col(con)
    sr = str(d.get("sr_name") or "").strip()
    action = str(d.get("action") or "issue")
    if not sr:
        con.close(); raise HTTPException(400, "SR-এর নাম দিতে হবে")
    done, errors = 0, []
    for imei in [str(x).strip() for x in d.get("imeis", []) if str(x).strip()]:
        unit = one(con.execute("SELECT * FROM imei_units WHERE imei1=?", (imei,)))
        if not unit:
            errors.append({"imei": imei, "error": "IMEI Stock-এ নেই"}); continue
        if action == "issue":
            if unit["status"] != "in_stock":
                errors.append({"imei": imei, "error": f"অবস্থা {unit['status']}, SR-কে দেওয়া যাবে না"}); continue
            con.execute("UPDATE imei_units SET status='sr_issued',sr_name=?,updated_at=? WHERE id=?",
                        (sr, now(), unit["id"]))
        else:
            if unit["status"] != "sr_issued":
                errors.append({"imei": imei, "error": "এই IMEI SR-এর কাছে নেই"}); continue
            con.execute("UPDATE imei_units SET status='in_stock',sr_name='',updated_at=? WHERE id=?",
                        (now(), unit["id"]))
        con.execute("INSERT INTO stock_movements(imei_unit_id,branch_id,type,ref_type,date,narration) VALUES(?,?,?,?,?,?)",
                    (unit["id"], unit["branch_id"], f"sr_{action}", "sr", date.today().isoformat(), sr))
        done += 1
    con.commit(); con.close()
    return {"ok": True, "done": done, "errors": errors}
