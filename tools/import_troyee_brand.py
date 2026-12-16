"""Import a Troyee CSV export as an additional brand/company into the ERP.
Usage: ERP_DB=/path/erp.db python tools/import_troyee_brand.py <csv-folder> <PREFIX> <Brand>
Ledgers get PREFIX-T#### codes, a branch named after the company is created,
parties are linked to their ledgers, products are categorised by brand.
Login/password tables are NOT imported. Safe to re-run: skips if prefix exists.
"""
import csv, os, sys, collections
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app.main import db, init_db, money, now

folder, prefix, brand = sys.argv[1], sys.argv[2].upper(), sys.argv[3]
def load(name):
    p = os.path.join(folder, name)
    if not os.path.exists(p): return []
    with open(p, newline='', encoding='utf-8-sig', errors='replace') as f:
        return list(csv.DictReader(f))
def num(x):
    try: return float(str(x).replace(',', ''))
    except Exception: return 0.0

init_db(); con = db()
if con.execute("SELECT id FROM ledgers WHERE code LIKE ?", (prefix + '-T%',)).fetchone():
    print(f"{prefix} already imported, skipping"); sys.exit(0)
company = load('ACC_COMPANY.csv')[0]
cname = company['COMPANY_NAME'].strip()
# branch for this company
cur = con.execute("INSERT INTO branches(name,type,address) VALUES(?,'shop',?)",
                  (cname, company.get('COMPANY_ADD1','')))
branch_id = cur.lastrowid
try:
    con.execute("INSERT INTO companies(name,address,is_active) VALUES(?,?,1)",
                (cname, company.get('COMPANY_ADD1','')))
except Exception:
    pass

type_map = {'Current Assets':'asset','Branch/Divisions':'asset','Cash in Hand':'asset',
            'Bank Accounts':'asset','Fixed Assets':'asset','Stock-in-Hand':'asset',
            'Current Liabilities':'liability','Loan Accounts':'liability',
            'Paid up Capital':'equity','Profit & Loss Accounts':'equity',
            'Sales Accounts':'income','Indirect Income':'income','Direct Income':'income',
            'Purchase Accounts':'expense','Indirect Expenses':'expense','Direct Expenses':'expense'}
ledgers = load('ACC_LEDGER.csv')
ledger_ids = {}
for r in ledgers:
    code = f"{prefix}-T" + str(r['LEDGER_SERIAL']).zfill(4)
    con.execute("INSERT OR IGNORE INTO ledgers(code,name,type,opening_balance) VALUES(?,?,?,0)",
                (code, r['LEDGER_NAME'], type_map.get(r['LEDGER_PRIMARY_GROUP'],'asset')))
    ledger_ids[r['LEDGER_NAME']] = con.execute(
        "SELECT id FROM ledgers WHERE code=?", (code,)).fetchone()[0]

parties = 0
for r in ledgers:
    closing = num(r['LEDGER_CLOSING_BALANCE'])
    ptype = {'Sundry Debtors':'dealer','Sundry Creditors':'supplier'}.get(r['LEDGER_PARENT_GROUP'])
    if not ptype: continue
    cur = con.execute("""INSERT INTO parties(type,name,mobile,address,area,credit_limit,opening_balance,ledger_id)
        VALUES(?,?,?,?,?,?,?,?)""",
        (ptype, r['LEDGER_NAME'], r.get('LEDGER_MOBILE',''), r.get('LEDGER_ADDRESS1',''),
         r.get('LEDGER_CITY',''), num(r.get('LEDGER_CREDIT_LIMIT')), money(-closing),
         ledger_ids[r['LEDGER_NAME']]))
    parties += 1

# opening balances (Troyee sign: positive = credit, negative = debit),
# balanced against a brand opening-equity ledger
openings = [(r['LEDGER_NAME'], num(r.get('LEDGER_OPENING_BALANCE'))) for r in ledgers
            if num(r.get('LEDGER_OPENING_BALANCE')) != 0]
if openings:
    code = f"{prefix}-OPEN"
    con.execute("INSERT OR IGNORE INTO ledgers(code,name,type,opening_balance) VALUES(?,?, 'equity',0)",
                (code, f"{brand} Opening Balance Equity"))
    equity_id = con.execute("SELECT id FROM ledgers WHERE code=?", (code,)).fetchone()[0]
    cur = con.execute("""INSERT INTO journal_vouchers(voucher_no,date,type,ref_type,ref_id,narration,created_at)
        VALUES(?,?,'opening','troyee_import',NULL,?,?)""",
        (f"{prefix}-OPENING", '2025-07-01', f"{brand} Troyee opening balances", now()))
    total = 0.0
    for name, amt in openings:
        debit, credit = (0, amt) if amt > 0 else (-amt, 0)
        con.execute("INSERT INTO journal_lines(voucher_id,ledger_id,debit,credit,narration) VALUES(?,?,?,?,?)",
                    (cur.lastrowid, ledger_ids[name], money(debit), money(credit), 'Opening balance'))
        total += amt
    debit, credit = (total, 0) if total > 0 else (0, -total)
    con.execute("INSERT INTO journal_lines(voucher_id,ledger_id,debit,credit,narration) VALUES(?,?,?,?,?)",
                (cur.lastrowid, equity_id, money(debit), money(credit), 'Opening balance equity'))

vouchers = load('ACC_VOUCHER.csv')
groups = collections.OrderedDict()
for r in vouchers:
    groups.setdefault((r['COMP_REF_NO'], r['COMP_VOUCHER_TYPE'], r['COMP_VOUCHER_DATE'][:10]), []).append(r)
journals = 0
for (ref, vtype, dt), lines in groups.items():
    cur = con.execute("""INSERT INTO journal_vouchers(voucher_no,date,type,ref_type,ref_id,narration,created_at)
        VALUES(?,?,?,'troyee_import',NULL,?,?)""",
        (f"{prefix}-TROYEE-{ref}", dt, f"troyee_{vtype}", lines[0].get('VOUCHER_NARRATION') or '', now()))
    for r in lines:
        lid = ledger_ids.get(r['LEDGER_NAME'])
        if lid is None:
            code = f"{prefix}-TX" + str(abs(hash(r['LEDGER_NAME'])) % 100000)
            con.execute("INSERT OR IGNORE INTO ledgers(code,name,type) VALUES(?,?,'asset')",
                        (code, r['LEDGER_NAME']))
            lid = con.execute("SELECT id FROM ledgers WHERE code=?", (code,)).fetchone()[0]
            ledger_ids[r['LEDGER_NAME']] = lid
        con.execute("INSERT INTO journal_lines(voucher_id,ledger_id,debit,credit,narration) VALUES(?,?,?,?,?)",
                    (cur.lastrowid, lid, money(num(r['VOUCHER_DEBIT_AMOUNT'])),
                     money(num(r['VOUCHER_CREDIT_AMOUNT'])), r.get('VOUCHER_NARRATION') or ''))
    journals += 1

closing_qty = {r['STOCKITEM_NAME']: num(r['STOCKITEM_CLOSING_BALANCE'])
               for r in load('INV_STOCKITEM_CLOSING.csv')}
rates = collections.defaultdict(list)
for r in load('INV_TRAN.csv'):
    if num(r.get('INWARD_QUANTITY')) > 0 and num(r.get('INV_TRAN_RATE')) > 0:
        rates[r['STOCKITEM_NAME']].append(num(r['INV_TRAN_RATE']))
products = 0; stock_qty = 0
for r in load('INV_STOCKITEM.csv'):
    qty = closing_qty.get(r['STOCKITEM_NAME'], 0)
    avg = sum(rates[r['STOCKITEM_NAME']]) / len(rates[r['STOCKITEM_NAME']]) if rates.get(r['STOCKITEM_NAME']) else 0
    con.execute("""INSERT INTO products(name,category,unit,purchase_price,sale_price,stock_qty,reorder_level)
        VALUES(?,?,'pcs',?,0,?,?)""",
        (r['STOCKITEM_NAME'], f"{brand} - {r.get('STOCKGROUP_NAME','')}", money(avg),
         qty, num(r.get('STOCKITEM_REORDER_LEVEL')) or 5))
    products += 1; stock_qty += qty
con.commit()

tb_debit = tb_credit = 0.0; mismatches = 0
for r in ledgers:
    bal = con.execute("SELECT COALESCE(SUM(jl.debit-jl.credit),0) FROM journal_lines jl WHERE jl.ledger_id=?",
                      (ledger_ids[r['LEDGER_NAME']],)).fetchone()[0]
    if abs(bal - (-num(r['LEDGER_CLOSING_BALANCE']))) > 0.01: mismatches += 1
    if bal > 0: tb_debit += bal
    else: tb_credit += -bal
print(f"brand={brand} company={cname} branch_id={branch_id} ledgers={len(ledgers)} parties={parties} "
      f"journals={journals} lines={len(vouchers)} products={products} stock_qty={stock_qty}")
print(f"trial_balance_debit={money(tb_debit)} credit={money(tb_credit)} "
      f"balanced={abs(tb_debit-tb_credit)<0.01} ledger_mismatches={mismatches}")
con.close()
