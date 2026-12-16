"""Import Troyee CSV table export (itel company) into the Mobile Dealer ERP.

Imports company/branch settings, parties (Sundry Debtors/Creditors),
all ledgers, full voucher history as double-entry journals, and stock
items with closing quantities. Login/password tables are NOT imported.
Usage: ERP_DB=/path/erp.db python tools/import_troyee_itel.py <csv-folder>
"""
import csv, os, sys, collections
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app.main import db, init_db, money, now

folder = sys.argv[1]
def load(name):
    with open(os.path.join(folder, name), newline='', encoding='utf-8-sig', errors='replace') as f:
        return list(csv.DictReader(f))
def num(x):
    try: return float(str(x).replace(',', ''))
    except Exception: return 0.0

init_db(); con = db()
company = load('ACC_COMPANY.csv')[0]
con.execute("INSERT INTO settings(key,value) VALUES('company_name',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (company['COMPANY_NAME'],))
con.execute("INSERT INTO settings(key,value) VALUES('company_address',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (company['COMPANY_ADD1'],))

type_map = {'Current Assets': 'asset', 'Branch/Divisions': 'asset',
            'Current Liabilities': 'liability', 'Loan Accounts': 'liability',
            'Paid up Capital': 'equity', 'Profit & Loss Accounts': 'equity',
            'Sales Accounts': 'income', 'Indirect Income': 'income',
            'Purchase Accounts': 'expense', 'Indirect Expenses': 'expense'}
ledgers = load('ACC_LEDGER.csv')
ledger_ids = {}
for r in ledgers:
    code = 'T' + r['LEDGER_SERIAL'].zfill(4)
    con.execute("INSERT OR IGNORE INTO ledgers(code,name,type,opening_balance) VALUES(?,?,?,0)",
                (code, r['LEDGER_NAME'], type_map.get(r['LEDGER_PRIMARY_GROUP'], 'asset')))
    ledger_ids[r['LEDGER_NAME']] = con.execute(
        "SELECT id FROM ledgers WHERE code=?", (code,)).fetchone()[0]

parties = 0
for r in ledgers:
    closing = num(r['LEDGER_CLOSING_BALANCE'])  # Troyee: negative = debit balance
    if r['LEDGER_PARENT_GROUP'] == 'Sundry Debtors':
        con.execute("INSERT INTO parties(type,name,mobile,address,area,credit_limit,opening_balance) VALUES('dealer',?,?,?,?,?,?)",
                    (r['LEDGER_NAME'], r['LEDGER_MOBILE'], r['LEDGER_ADDRESS1'], r['LEDGER_CITY'],
                     num(r['LEDGER_CREDIT_LIMIT']), money(-closing)))
        parties += 1
    elif r['LEDGER_PARENT_GROUP'] == 'Sundry Creditors':
        con.execute("INSERT INTO parties(type,name,mobile,address,area,credit_limit,opening_balance) VALUES('supplier',?,?,?,?,?,?)",
                    (r['LEDGER_NAME'], r['LEDGER_MOBILE'], r['LEDGER_ADDRESS1'], r['LEDGER_CITY'],
                     num(r['LEDGER_CREDIT_LIMIT']), money(-closing)))
        parties += 1

vouchers = load('ACC_VOUCHER.csv')
groups = collections.OrderedDict()
for r in vouchers:
    groups.setdefault((r['COMP_REF_NO'], r['COMP_VOUCHER_TYPE'], r['COMP_VOUCHER_DATE'][:10]), []).append(r)
journals = 0
for (ref, vtype, dt), lines in groups.items():
    cur = con.execute("""INSERT INTO journal_vouchers(voucher_no,date,type,ref_type,ref_id,narration,created_at)
        VALUES(?,?,?,'troyee_import',NULL,?,?)""",
        (f"TROYEE-{ref}", dt, f"troyee_{vtype}", lines[0]['VOUCHER_NARRATION'] or '', now()))
    for r in lines:
        lid = ledger_ids.get(r['LEDGER_NAME'])
        if lid is None:
            con.execute("INSERT OR IGNORE INTO ledgers(code,name,type) VALUES(?,?, 'asset')",
                        ('TX' + str(abs(hash(r['LEDGER_NAME'])) % 100000), r['LEDGER_NAME']))
            lid = con.execute("SELECT id FROM ledgers WHERE name=?", (r['LEDGER_NAME'],)).fetchone()[0]
            ledger_ids[r['LEDGER_NAME']] = lid
        con.execute("INSERT INTO journal_lines(voucher_id,ledger_id,debit,credit,narration) VALUES(?,?,?,?,?)",
                    (cur.lastrowid, lid, money(num(r['VOUCHER_DEBIT_AMOUNT'])),
                     money(num(r['VOUCHER_CREDIT_AMOUNT'])), r['VOUCHER_NARRATION'] or ''))
    journals += 1

closing_qty = {r['STOCKITEM_NAME']: num(r['STOCKITEM_CLOSING_BALANCE'])
               for r in load('INV_STOCKITEM_CLOSING.csv')}
rates = collections.defaultdict(list)
for r in load('INV_TRAN.csv'):
    if num(r['INWARD_QUANTITY']) > 0 and num(r['INV_TRAN_RATE']) > 0:
        rates[r['STOCKITEM_NAME']].append(num(r['INV_TRAN_RATE']))
products = 0
for r in load('INV_STOCKITEM.csv'):
    avg = sum(rates[r['STOCKITEM_NAME']]) / len(rates[r['STOCKITEM_NAME']]) if rates.get(r['STOCKITEM_NAME']) else 0
    con.execute("""INSERT INTO products(name,category,unit,purchase_price,sale_price,stock_qty,reorder_level)
        VALUES(?,?,'pcs',?,0,?,?)""",
        (r['STOCKITEM_NAME'], r['STOCKGROUP_NAME'], money(avg),
         closing_qty.get(r['STOCKITEM_NAME'], 0), num(r['STOCKITEM_REORDER_LEVEL']) or 5))
    products += 1
con.commit()

# verification
tb_debit = tb_credit = 0.0; mismatches = 0
for r in ledgers:
    bal = con.execute("""SELECT COALESCE(SUM(jl.debit-jl.credit),0) FROM journal_lines jl
        WHERE jl.ledger_id=?""", (ledger_ids[r['LEDGER_NAME']],)).fetchone()[0]
    if abs(bal - (-num(r['LEDGER_CLOSING_BALANCE']))) > 0.01:
        mismatches += 1
    if bal > 0: tb_debit += bal
    else: tb_credit += -bal
stock_qty = con.execute("SELECT COALESCE(SUM(stock_qty),0) FROM products").fetchone()[0]
print(f"company={company['COMPANY_NAME']} ledgers={len(ledgers)} parties={parties} "
      f"journals={journals} journal_lines={len(vouchers)} products={products} stock_qty={stock_qty}")
print(f"trial_balance_debit={money(tb_debit)} credit={money(tb_credit)} "
      f"balanced={abs(tb_debit-tb_credit)<0.01} ledger_mismatches={mismatches}")
con.close()
