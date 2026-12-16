import os, sys, tempfile, uuid
os.environ["ERP_DB"] = os.path.join(tempfile.mkdtemp(), "test.db")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from fastapi.testclient import TestClient
from app.main import app

c = TestClient(app)
assert c.get("/api/health").json()["ok"]
r = c.post("/api/login", json={"username": "admin", "password": "admin123"})
assert r.status_code == 200, r.text
H = {"Authorization": "Bearer " + r.json()["token"]}
boot = c.get("/api/bootstrap", headers=H).json()
assert len(boot["brands"]) == 4 and boot["variants"], boot

imei = "356789012345678"
pur = {"uuid": str(uuid.uuid4()), "supplier_id": 1, "branch_id": 1, "date": "2026-12-15",
       "items": [{"variant_id": 1, "imei1": imei, "imei2": "356789012345679", "cost_price": 13500}],
       "paid": 5000, "account_id": 1}
r = c.post("/api/purchase", json=pur, headers=H); assert r.status_code == 200, r.text
assert r.json()["due"] == 8500
# duplicate purchase (same UUID) must not double-enter
r = c.post("/api/purchase", json=pur, headers=H); assert r.json().get("duplicate")

sale = {"uuid": str(uuid.uuid4()), "party_id": 2, "branch_id": 1, "date": "2026-12-15",
        "items": [{"imei1": imei, "sale_price": 14500}], "paid": 4500, "account_id": 1}
r = c.post("/api/sale", json=sale, headers=H); assert r.status_code == 200, r.text
assert r.json()["due"] == 10000
# selling the same IMEI again must fail
r = c.post("/api/sale", json={**sale, "uuid": str(uuid.uuid4())}, headers=H)
assert r.status_code == 400, r.text

r = c.post("/api/collection", json={"party_id": 2, "branch_id": 1, "date": "2026-12-15",
                                    "amount": 4000, "account_id": 2}, headers=H)
assert r.status_code == 200, r.text
due = c.get("/api/reports/due", headers=H).json()["rows"]
assert due and due[0]["due"] == 6000, due

c.post("/api/daily-ledger/opening", json={"branch_id": 1, "date": "2026-12-15", "opening_ija": 1000}, headers=H)
c.post("/api/daily-ledger/line", json={"branch_id": 1, "date": "2026-12-15", "type": "deposit", "name": "Tecno ক্যাশ", "amount": 5000}, headers=H)
c.post("/api/daily-ledger/line", json={"branch_id": 1, "date": "2026-12-15", "type": "expense", "name": "ভাড়া", "amount": 1500}, headers=H)
led = c.get("/api/daily-ledger?branch_id=1&date_=2026-12-15", headers=H).json()
assert led["closing"] == 4500, led

# offline sync: queued expense + replay must be idempotent
op = {"uuid": str(uuid.uuid4()), "type": "payment",
      "payload": {"kind": "expense", "branch_id": 1, "date": "2026-12-15", "head": "পরিবহন", "amount": 300, "account_id": 1}}
r = c.post("/api/sync", json={"operations": [op]}, headers=H).json()
assert r["results"][0]["status"] == "synced", r
r = c.post("/api/sync", json={"operations": [op]}, headers=H).json()
assert r["results"][0].get("duplicate"), r

dash = c.get("/api/dashboard", headers=H).json()
assert dash["dealer_due"] == 6000 and dash["supplier_due"] == 8500, dash
print("ALL TESTS PASSED", {"dealer_due": dash["dealer_due"], "supplier_due": dash["supplier_due"],
                           "ledger_closing": led["closing"]})

# ---- Phase 1 extension tests ----
# party ledger + ageing
pl = c.get("/api/party-ledger/2", headers=H).json()
assert pl["closing_balance"] == 6000, pl
ag = c.get("/api/reports-extra/ageing", headers=H).json()["rows"]
assert ag and ag[0]["মোট"] == 6000, ag
# IMEI history + warranty
hist = c.get(f"/api/imei-history/{imei}", headers=H).json()
assert hist["unit"]["status"] == "sold" and hist["in_warranty"], hist
# accessories
r = c.post("/api/products", json={"name": "Fast Charger", "purchase_price": 300, "sale_price": 500, "stock_qty": 10}, headers=H)
pid = r.json()["id"]
r = c.post("/api/product-transaction", json={"product_id": pid, "type": "sale", "qty": 3, "rate": 500, "paid": 1500, "account_id": 1, "branch_id": 1}, headers=H)
assert r.status_code == 200 and r.json()["total"] == 1500, r.text
prods = c.get("/api/products", headers=H).json()
assert prods[0]["stock_qty"] == 7, prods
# PDC cheque lifecycle
r = c.post("/api/cheques", json={"party_id": 2, "type": "received", "bank": "Demo Bank", "cheque_no": "CHQ-1001",
                                 "cheque_date": "2026-12-20", "amount": 6000}, headers=H)
chq = r.json()["id"]
c.post(f"/api/cheques/{chq}/status", json={"status": "honoured", "date": "2026-12-20"}, headers=H)
assert c.get("/api/cheques", headers=H).json()[0]["status"] == "honoured"
# service job
r = c.post("/api/service-jobs", json={"imei1": imei, "customer_name": "Demo", "problem": "Display"}, headers=H)
assert r.json()["job_no"].startswith("JOB-"), r.text
# target + commission (sale had no SR, so set target for blank-SR check separately)
c.post("/api/targets", json={"sr_name": "Rahim", "month": "2026-12", "sales_target": 100000,
                             "collection_target": 80000, "commission_percent": 1}, headers=H)
tr = c.get("/api/targets/report?month=2026-12", headers=H).json()["rows"]
assert tr and tr[0]["sr_name"] == "Rahim", tr
# import parties CSV
r = c.post("/api/import/parties", json={"csv": "type,name,mobile,credit_limit\ndealer,New Dealer,01700000000,100000\n"}, headers=H)
assert r.json()["added"] == 1, r.text
# user creation + login as salesman; owner-only backup blocked for salesman
c.post("/api/users", json={"username": "rahim", "name": "Rahim SR", "role": "salesman", "password": "rahim123"}, headers=H)
r2 = c.post("/api/login", json={"username": "rahim", "password": "rahim123"})
H2 = {"Authorization": "Bearer " + r2.json()["token"]}
assert c.get("/api/backup", headers=H2).status_code == 403
assert c.get("/api/backup", headers=H).status_code == 200
# notifications endpoint works
assert "items" in c.get("/api/notifications", headers=H).json()
print("EXTENSION TESTS PASSED")

# ---- Accounts & payroll tests ----
tb = c.get("/api/accounts/trial-balance", headers=H).json()
assert tb["total_debit"] == tb["total_credit"], tb
pl2 = c.get("/api/accounts/profit-loss", headers=H).json()
assert pl2["total_income"] == 16000 and pl2["net_profit"] == 1300, pl2
bs = c.get("/api/accounts/balance-sheet", headers=H).json()
assert bs["balanced"] and bs["total_assets"] == 9800, bs
# unbalanced manual journal rejected; balanced capital journal accepted
chart = c.get("/api/accounts/chart", headers=H).json()
cash_id = next(x["id"] for x in chart if x["code"] == "101")
capital_id = next(x["id"] for x in chart if x["code"] == "301")
r = c.post("/api/accounts/journal", json={"narration": "bad", "lines": [
    {"ledger_id": cash_id, "debit": 100, "credit": 0}]}, headers=H)
assert r.status_code == 400, r.text
r = c.post("/api/accounts/journal", json={"narration": "Capital introduced", "lines": [
    {"ledger_id": cash_id, "debit": 50000, "credit": 0},
    {"ledger_id": capital_id, "debit": 0, "credit": 50000}]}, headers=H)
assert r.status_code == 200, r.text
assert c.get("/api/accounts/balance-sheet", headers=H).json()["balanced"]
assert c.post("/api/accounts/backfill", json={}, headers=H).json()["journals_created"] == 0
# payroll
r = c.post("/api/employees", json={"name": "Demo Employee", "designation": "Salesman",
                                   "basic_salary": 20000, "allowance": 2000}, headers=H)
emp = r.json()["id"]
c.post("/api/attendance", json={"employee_id": emp, "month": "2026-12", "present_days": 29,
                                "absent_days": 1, "leave_days": 0}, headers=H)
gen = c.post("/api/payroll/generate", json={"month": "2026-12"}, headers=H).json()
assert gen["rows"][0]["gross"] == 22000 and gen["rows"][0]["net"] == 21333.33, gen
pay = c.get("/api/payroll?month=2026-12", headers=H).json()
pr_id = pay["rows"][0]["id"]
r = c.post(f"/api/payroll/{pr_id}/pay", json={"account_id": 1, "date": "2026-12-31"}, headers=H)
assert r.status_code == 200 and r.json()["net"] == 21333.33, r.text
r = c.post(f"/api/payroll/{pr_id}/pay", json={"account_id": 1}, headers=H)
assert r.status_code == 400  # cannot pay twice
tb = c.get("/api/accounts/trial-balance", headers=H).json()
assert tb["total_debit"] == tb["total_credit"], tb
print("ACCOUNTS & PAYROLL TESTS PASSED", {"profit_before_payroll": pl2["net_profit"],
                                          "assets": bs["total_assets"], "net_salary": gen["rows"][0]["net"]})

# ---- Invoice details for thermal/A4 print ----
sales_rows = c.get("/api/reports/sales", headers=H).json()["rows"]
inv_no = sales_rows[0]["invoice_no"]
inv = c.get(f"/api/invoices/{inv_no}", headers=H).json()
assert inv["sale"]["invoice_no"] == inv_no and inv["items"][0]["imei1"] == imei, inv
assert inv["subtotal"] == 14500 and inv["items"][0]["warranty_end"], inv
assert c.get("/api/invoices/NOPE-404", headers=H).status_code == 404
print("INVOICE TESTS PASSED", inv_no)

# ---- Closing stock adjustment ----
before = c.get("/api/accounts/profit-loss", headers=H).json()["net_profit"]
r = c.post("/api/accounts/closing-stock", json={"date": "2026-12-31", "amount": 5000}, headers=H)
assert r.status_code == 200 and r.json()["amount"] == 5000, r.text
after = c.get("/api/accounts/profit-loss", headers=H).json()["net_profit"]
assert round(after - before, 2) == 5000, (before, after)
r = c.post("/api/accounts/closing-stock", json={"date": "2026-12-31", "amount": 5000}, headers=H)
assert r.json().get("duplicate"), r.text
assert c.get("/api/accounts/balance-sheet", headers=H).json()["balanced"]
print("CLOSING STOCK TESTS PASSED", {"profit_increase": round(after - before, 2)})

# ---- Advanced features + validation (v0.5) ----
# duplicate IMEI in one purchase must fail
r = c.post("/api/purchase", json={"supplier_id": 1, "branch_id": 1, "paid": 0, "account_id": 1,
    "items": [{"variant_id": 1, "imei1": "111111111111111", "cost_price": 100},
              {"variant_id": 1, "imei1": "111111111111111", "cost_price": 100}]}, headers=H)
assert r.status_code == 400, r.text
# discount larger than total must fail
r = c.post("/api/sale", json={"party_id": 2, "branch_id": 1, "discount": 999999, "paid": 0,
    "account_id": 1, "items": [{"imei1": imei, "sale_price": 100}]}, headers=H)
assert r.status_code == 400, r.text
# price list
r = c.post("/api/advanced/price-list", json={"variant_id": 1, "dealer_price": 14000, "retail_price": 15000}, headers=H)
assert r.status_code == 200, r.text
# order lifecycle
r = c.post("/api/advanced/orders", json={"type": "sales_order", "party_id": 2, "branch_id": 1,
    "items": "itel A50 x 10", "qty": 10, "amount": 140000}, headers=H)
assert r.status_code == 200 and r.json()["order_no"], r.text
oid = r.json()["id"]
r = c.post(f"/api/advanced/orders/{oid}/status", json={"status": "approved"}, headers=H)
assert r.status_code == 200, r.text
# stock adjustment on sold IMEI must fail, on in-stock product works via IMEI damage
r = c.post("/api/advanced/stock-adjustment", json={"imei1": imei, "status": "damaged", "reason": "test"}, headers=H)
assert r.status_code == 400, r.text
# day close + duplicate blocked
r = c.post("/api/advanced/day-close", json={"branch_id": 1, "counted_cash": 1000}, headers=H)
assert r.status_code == 200 and "difference" in r.json(), r.text
r = c.post("/api/advanced/day-close", json={"branch_id": 1, "counted_cash": 1000}, headers=H)
assert r.status_code == 400, r.text
# fixed asset + budget + claim + emi + reconciliation
assert c.post("/api/advanced/assets", json={"name": "Computer", "cost": 60000, "life_years": 5}, headers=H).status_code == 200
assert c.post("/api/advanced/budgets", json={"month": "2026-12", "head": "ভাড়া", "amount": 20000}, headers=H).status_code == 200
r = c.post("/api/advanced/claims", json={"supplier_id": 1, "scheme_name": "Back Margin", "period": "Dec 2026", "amount": 5000}, headers=H)
assert r.status_code == 200, r.text
assert c.post(f"/api/advanced/claims/{r.json()['id']}/receive", headers=H).status_code == 200
r = c.post("/api/advanced/emi", json={"party_id": 2, "item": "itel A50", "total": 15000, "down_payment": 3000, "months": 6}, headers=H)
assert r.status_code == 200 and r.json()["monthly"] == 2000, r.text
assert c.post(f"/api/advanced/emi/{r.json()['id']}/pay", headers=H).json()["remaining"] == 5
r = c.post("/api/advanced/bank-reconciliation", json={"account_id": 1, "statement_balance": 12345}, headers=H)
assert r.status_code == 200 and "difference" in r.json(), r.text
# overview + cash flow + interest
ov = c.get("/api/advanced/overview", headers=H).json()
assert ov["orders"] and ov["assets"] and ov["budgets"] and ov["emi"], ov.keys()
assert "net_cash_flow" in c.get("/api/advanced/cash-flow", headers=H).json()
assert c.get("/api/advanced/interest?rate=1", headers=H).status_code == 200
# data lock blocks old-date collection, unlock restores
assert c.post("/api/advanced/data-lock", json={"lock_until": "2026-12-31"}, headers=H).status_code == 200
r = c.post("/api/collection", json={"party_id": 2, "branch_id": 1, "date": "2026-12-15",
    "amount": 100, "account_id": 1}, headers=H)
assert r.status_code == 400, r.text
assert c.post("/api/advanced/data-lock", json={"lock_until": ""}, headers=H).status_code == 200
print("ADVANCED + VALIDATION TESTS PASSED")

# ---- Detailed features (v0.6) ----
ov = c.get("/api/detail/overview", headers=H).json()
assert ov["config"] and "group_summary" in ov and "ratio" in ov and "comparative_monthly" in ov, ov.keys()
assert c.post("/api/detail/config", json={"kind": "carrier", "name": "Test Carrier", "value": "01700000000"}, headers=H).status_code == 200
assert c.post("/api/detail/config", json={"kind": "bad_kind", "name": "x"}, headers=H).status_code == 400
assert c.post("/api/detail/sr-ledger", json={"sr_name": "Test SR", "mobile": "01712345678", "commission_percent": 1}, headers=H).status_code == 200
assert c.post("/api/detail/sr-ledger", json={"sr_name": "Bad SR", "mobile": "123"}, headers=H).status_code == 400
assert c.post("/api/detail/cost-allocation", json={"cost_centre": "Main Shop", "category": "ভাড়া", "amount": 5000}, headers=H).status_code == 200
bw = c.get("/api/detail/bill-wise/2", headers=H).json()
assert "sales_bills" in bw and "collections" in bw
vat = c.get("/api/detail/vat-calc?amount=11500&rate=15&inclusive=1", headers=H).json()
assert vat["base"] == 10000 and vat["vat"] == 1500, vat
# voucher reverse creates opposite entry + delete log
jv = c.get("/api/accounts/journals", headers=H).json()
vid = jv[0]["id"] if isinstance(jv, list) and jv else ov["voucher_list"][0]["id"]
r = c.post(f"/api/detail/voucher-reverse/{vid}", json={}, headers=H)
assert r.status_code == 200 and r.json()["reversal_id"], r.text
# revaluation + landed cost + asset disposal + rebuild + export
r = c.post("/api/detail/stock-revaluation", json={"variant_id": 1, "new_value": 13000}, headers=H)
assert r.status_code == 200 and r.json()["new_value"] == 13000, r.text
r = c.post("/api/detail/landed-cost", json={"purchase_id": 1, "head": "পরিবহন", "amount": 100}, headers=H)
assert r.status_code in (200, 404), r.text
assets = c.get("/api/advanced/overview", headers=H).json()["assets"]
if assets:
    assert c.post("/api/detail/asset-disposal", json={"asset_id": assets[0]["id"], "sale_amount": 1000}, headers=H).status_code == 200
r = c.post("/api/detail/rebuild", headers=H)
assert r.status_code == 200 and r.json()["integrity"] == "ok", r.text
exp = c.get("/api/detail/company-export/1", headers=H).json()
assert "branch" in exp and "sales" in exp
print("DETAILED FEATURES TESTS PASSED")

# ---- Final features (v0.7): company, registration, options, FX, manufacturing ----
ov = c.get("/api/final/overview", headers=H).json()
assert ov["companies"] and ov["currencies"] and "customer_graph" in ov, ov.keys()
r = c.post("/api/final/companies", json={"name": "Test Company 2", "address": "Gazipur"}, headers=H)
assert r.status_code == 200, r.text
cid = r.json()["id"]
r = c.post(f"/api/final/companies/{cid}/select", headers=H)
assert r.status_code == 200 and r.json()["active_company"] == "Test Company 2", r.text
assert c.post("/api/final/companies/1/select", headers=H).status_code == 200
assert c.post("/api/final/registration", json={"reg_license_no": "LIC-001", "reg_owner": "Helal",
    "reg_valid_until": "2027-12-31", "reg_users": "10", "reg_branches": "5"}, headers=H).status_code == 200
assert c.post("/api/final/options", json={"opt_language": "bn", "opt_vat_rate": "15",
    "opt_credit_limit_enforce": "yes"}, headers=H).status_code == 200
assert c.post("/api/final/currencies", json={"code": "USD", "name": "US Dollar",
    "symbol": "$", "exchange_rate": 122.5}, headers=H).status_code == 200
r = c.post("/api/final/fx-voucher", json={"currency_code": "USD", "foreign_amount": 100}, headers=H)
assert r.status_code == 200 and r.json()["bdt_amount"] == 12250, r.text
conv = c.get("/api/final/fx-convert?amount=10&code=USD", headers=H).json()
assert conv["bdt"] == 1225, conv
# manufacturing: finished + component products, BOM, production
fin = c.post("/api/products", json={"name": "Assembled Pack", "category": "Finished",
    "purchase_price": 0, "sale_price": 500, "stock_qty": 0}, headers=H).json()
comp = c.post("/api/products", json={"name": "Pack Component", "category": "Raw",
    "purchase_price": 100, "sale_price": 0, "stock_qty": 100}, headers=H).json()
fin_id = fin.get("id") or fin.get("product_id")
comp_id = comp.get("id") or comp.get("product_id")
if not fin_id:
    prods = c.get("/api/products", headers=H).json()
    fin_id = [p["id"] for p in prods if p["name"] == "Assembled Pack"][0]
    comp_id = [p["id"] for p in prods if p["name"] == "Pack Component"][0]
assert c.post("/api/final/bom", json={"finished_product_id": fin_id,
    "component_product_id": comp_id, "qty": 2}, headers=H).status_code == 200
r = c.post("/api/final/production", json={"finished_product_id": fin_id, "qty": 10,
    "markup_percent": 10}, headers=H)
assert r.status_code == 200 and r.json()["component_cost"] == 2000 and r.json()["unit_cost"] == 220, r.text
rep = c.get("/api/final/production-report", headers=H).json()
assert rep["summary"] and rep["consumption"], rep
print("FINAL FEATURES TESTS PASSED")

# ---- v0.9: report center, approval, 2FA/session/lock ----
cat = c.get("/api/reports-center/catalog", headers=H).json()
assert cat["total"] == 324, cat["total"]
run = c.get("/api/reports-center/run/1", headers=H).json()
assert run["report"]["id"] == 1 and "rows" in run and "totals" in run, run.keys()
run2 = c.get("/api/reports-center/run/100?search=itel", headers=H)
assert run2.status_code == 200, run2.text
assert c.post("/api/reports-center/templates", json={"name": "A4 Landscape",
    "orientation": "landscape", "footer": "Test"}, headers=H).status_code == 200
# approval: salesman big discount blocked, owner approves, retry with approval_id
assert c.post("/api/approvals/thresholds", json={"discount": 100, "expense": 1000},
              headers=H).status_code == 200
# need an in-stock IMEI for salesman sale attempt
c.post("/api/purchase", json={"supplier_id": 1, "branch_id": 1, "paid": 0, "account_id": 1,
    "items": [{"variant_id": 1, "imei1": "359876543210987", "cost_price": 10000}]}, headers=H)
r = c.post("/api/sale", json={"party_id": 2, "branch_id": 1, "discount": 500, "paid": 0,
    "account_id": 1, "items": [{"imei1": "359876543210987", "sale_price": 12000}]}, headers=H2)
assert r.status_code == 400 and "অনুমোদন" in r.text, r.text
apps = c.get("/api/approvals", headers=H).json()["approvals"]
pending = [a for a in apps if a["status"] == "pending" and a["type"] == "discount"]
assert pending, apps
aid = pending[0]["id"]
assert c.post(f"/api/approvals/{aid}/decide", json={"decision": "approved"},
              headers=H2).status_code == 403
assert c.post(f"/api/approvals/{aid}/decide", json={"decision": "approved"},
              headers=H).status_code == 200
r = c.post("/api/sale", json={"party_id": 2, "branch_id": 1, "discount": 500, "paid": 0,
    "account_id": 1, "approval_id": aid,
    "items": [{"imei1": "359876543210987", "sale_price": 12000}]}, headers=H2)
assert r.status_code == 200, r.text
# expense approval for salesman
r = c.post("/api/payment", json={"kind": "expense", "branch_id": 1, "amount": 5000,
    "account_id": 1, "head": "বড় খরচ"}, headers=H2)
assert r.status_code == 400 and "অনুমোদন" in r.text, r.text
# 2FA setup/verify/login for admin, then disable
setup = c.post("/api/security/2fa/setup", headers=H).json()
assert setup["secret"], setup
import sys as _sys
_sys.path.insert(0, "app")
from main import totp_code as _totp
code = _totp(setup["secret"])
assert c.post("/api/security/2fa/verify", json={"code": code}, headers=H).status_code == 200
assert c.post("/api/login", json={"username": "admin", "password": "admin123"}).status_code == 401
r = c.post("/api/login", json={"username": "admin", "password": "admin123", "totp_code": code})
assert r.status_code == 200 and r.json()["expires_at"], r.text
H = {"Authorization": "Bearer " + r.json()["token"]}
assert c.post("/api/security/2fa/disable", json={"password": "admin123"},
              headers=H).status_code == 200
# lock after 5 wrong passwords (rahim), correct password then blocked
for _ in range(5):
    c.post("/api/login", json={"username": "rahim", "password": "wrong"})
r = c.post("/api/login", json={"username": "rahim", "password": "rahim123"})
assert r.status_code == 423, r.text
sec = c.get("/api/security/status", headers=H).json()
assert sec["session_hours"] == 12 and sec["max_failed"] == 5, sec
print("V0.9 REPORT/APPROVAL/SECURITY TESTS PASSED")

# ---- v1.0 features ----
w = c.get("/api/amount-words?amount=123456", headers=H).json()
assert w["bangla"] == "এক লক্ষ তেইশ হাজার চার শত ছাপ্পান্ন টাকা মাত্র", w
for form in ("6.1", "6.2", "6.3", "9.1"):
    r = c.get(f"/api/mushak/{form}", headers=H)
    assert r.status_code == 200 and r.json()["rows"] is not None, (form, r.text)
r = c.post("/api/sms/send", json={"mobile": "01712345678", "message": "Test SMS"}, headers=H)
assert r.status_code == 200 and r.json()["status"] == "queued", r.text
assert c.post("/api/sms/send", json={"mobile": "123", "message": "x"},
              headers=H).status_code == 400
r = c.post("/api/sms/due-reminders", json={}, headers=H)
assert r.status_code == 200, r.text
r = c.post("/api/payments-gateway/request", json={"provider": "bkash", "party_id": 2,
           "amount": 1000}, headers=H)
assert r.status_code == 200, r.text
ref = r.json()["reference"]
r = c.post("/api/payments-gateway/verify", json={"reference": ref, "trx_id": "BKASH123",
           "branch_id": 1}, headers=H)
assert r.status_code == 200 and r.json()["status"] == "paid", r.text
r = c.post("/api/exchange", json={"party_id": 2, "old_model": "Old Tecno Spark",
           "old_imei": "351234567890123", "old_condition": "ভালো",
           "exchange_value": 3000, "branch_id": 1}, headers=H)
assert r.status_code == 200, r.text
r = c.post("/api/warranty-claims", json={"imei": "359876543210987", "party_id": 2,
           "supplier_id": 1, "problem": "Display সমস্যা"}, headers=H)
assert r.status_code == 200, r.text
cid = r.json()["id"]
r = c.post(f"/api/warranty-claims/{cid}/status", json={"status": "repaired",
           "resolution": "Display বদল"}, headers=H)
assert r.status_code == 200, r.text
# backup restore: download then restore same file; bad file rejected
bk = c.get("/api/backup", headers=H)
assert bk.status_code == 200 and bk.content.startswith(b"SQLite format 3")
r = c.post("/api/backup/restore", files={"file": ("bad.db", b"not a database")}, headers=H)
assert r.status_code == 400, r.text
r = c.post("/api/backup/restore", files={"file": ("erp.db", bk.content)}, headers=H)
assert r.status_code == 200, r.text
# re-login after restore, then financial year close
r = c.post("/api/login", json={"username": "admin", "password": "admin123"})
assert r.status_code == 200, r.text
H = {"Authorization": "Bearer " + r.json()["token"]}
r = c.post("/api/financial-year/close", json={"name": "FY Test", "end_date": "2020-06-30"},
           headers=H)
assert r.status_code == 200, r.text
r = c.post("/api/financial-year/close", json={"name": "FY Test", "end_date": "2020-06-30"},
           headers=H)
assert r.status_code == 400, r.text
# unlock data again for cleanliness
c.post("/api/advanced/data-lock", json={"lock_date": ""}, headers=H)
print("V1.0 FEATURES TESTS PASSED")

# ---- v1.1 automatic debit/credit engine ----
pls = c.get("/api/journal/party-ledgers", headers=H).json()
assert len(pls) >= 3 and all(x["code"] for x in pls), pls[:2]
pv = c.post("/api/journal/preview", json={"type": "sale", "party_id": 2, "account_id": 1,
            "total": 14500, "paid": 5000, "discount": 500}, headers=H).json()
assert pv["balanced"] and pv["total_debit"] == 15000, pv
names = [x["ledger"] for x in pv["lines"]]
assert any("Discount Allowed" in n for n in names), names
# new party gets own ledger automatically
r = c.post("/api/master/parties", json={"type": "dealer", "name": "Auto Ledger Dealer",
           "mobile": "01812345678"}, headers=H)
assert r.status_code == 200, r.text
pls = c.get("/api/journal/party-ledgers", headers=H).json()
assert any(x["party"] == "Auto Ledger Dealer" and x["code"].startswith("SD-") for x in pls), pls
# sale with discount posts party ledger + discount allowed; journal balanced
c.post("/api/purchase", json={"supplier_id": 1, "branch_id": 1, "paid": 0, "account_id": 1,
    "items": [{"variant_id": 1, "imei1": "359876543210988", "cost_price": 10000}]}, headers=H)
r = c.post("/api/sale", json={"party_id": 2, "branch_id": 1, "discount": 500, "paid": 5000,
    "account_id": 1, "items": [{"imei1": "359876543210988", "sale_price": 15000}]}, headers=H)
assert r.status_code == 200, r.text
tb = c.get("/api/accounts/trial-balance", headers=H).json()
assert abs(tb["total_debit"] - tb["total_credit"]) < 0.01, tb
# contra journal
r = c.post("/api/contra", json={"from_account_id": 1, "to_account_id": 3,
           "branch_id": 1, "amount": 2000}, headers=H)
assert r.status_code == 200, r.text
# mapping save + vat toggle
r = c.post("/api/journal/mapping", json={"mapping": {"sales": "401"},
           "vat_in_sales": False}, headers=H)
assert r.status_code == 200, r.text
assert c.post("/api/journal/mapping", json={"mapping": {"sales": "9999"}},
              headers=H).status_code == 400
# depreciation (asset exists from advanced tests)
r = c.post("/api/accounts/depreciation-run", json={"month": "2026-12"}, headers=H)
assert r.status_code in (200, 400), r.text
tb = c.get("/api/accounts/trial-balance", headers=H).json()
assert abs(tb["total_debit"] - tb["total_credit"]) < 0.01, tb
print("V1.1 AUTO DEBIT/CREDIT TESTS PASSED")
