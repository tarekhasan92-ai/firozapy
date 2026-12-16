"""Import Helal's corrected daily-ledger Excel into the ERP and verify closings.

Usage: ERP_DB=/path/erp.db python tools/import_daily_ledger.py ledger.xlsx
Sheet format: deposits in B:C, expenses in E:F, first deposit row is ইজা.
"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from openpyxl import load_workbook
from app.main import db, init_db

init_db()
wb = load_workbook(sys.argv[1], data_only=True)
con = db()
results = []
for ws in wb.worksheets:
    d, m, y = ws.title.split("-")
    iso = f"{y}-{m}-{d}"
    deposits, expenses, sheet_closing = [], [], None
    for row in ws.iter_rows(min_row=4, values_only=True):
        if row[0] and str(row[0]).startswith("অবশিষ্ট"):
            sheet_closing = row[5]
        if isinstance(row[0], int) and row[1] and isinstance(row[2], (int, float)):
            deposits.append((str(row[1]).strip(), float(row[2])))
        if isinstance(row[3], int) and row[4] and isinstance(row[5], (int, float)):
            expenses.append((str(row[4]).strip(), float(row[5])))
    ija = deposits[0][1] if deposits and deposits[0][0] == "ইজা" else 0
    if ija:
        deposits = deposits[1:]
    con.execute("INSERT INTO daily_ledgers(branch_id,date,opening_ija) VALUES(1,?,?) "
                "ON CONFLICT(branch_id,date) DO UPDATE SET opening_ija=excluded.opening_ija", (iso, ija))
    con.execute("DELETE FROM daily_ledger_lines WHERE branch_id=1 AND date=?", (iso,))
    for name, amount in deposits:
        con.execute("INSERT INTO daily_ledger_lines(branch_id,date,type,name,amount,created_at) "
                    "VALUES(1,?,'deposit',?,?,datetime('now'))", (iso, name, amount))
    for name, amount in expenses:
        con.execute("INSERT INTO daily_ledger_lines(branch_id,date,type,name,amount,created_at) "
                    "VALUES(1,?,'expense',?,?,datetime('now'))", (iso, name, amount))
    dep_total = sum(a for _, a in deposits)
    exp_total = sum(a for _, a in expenses)
    closing = ija + dep_total - exp_total
    results.append({"date": iso, "ija": ija, "deposit_lines": len(deposits), "deposit_total": dep_total,
                    "expense_lines": len(expenses), "expense_total": exp_total,
                    "erp_closing": closing, "sheet_closing": sheet_closing,
                    "match": sheet_closing is not None and abs(closing - sheet_closing) < 0.01})
con.commit(); con.close()
for r in results:
    print(r)
chain_ok = all(results[i + 1]["ija"] == results[i]["erp_closing"] for i in range(len(results) - 1))
print("ALL_DAYS_MATCH", all(r["match"] for r in results), "CARRY_FORWARD_CHAIN_OK", chain_ok)
assert all(r["match"] for r in results) and chain_ok
