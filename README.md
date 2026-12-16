# Mobile Dealer ERP — Phase 1 MVP

Python (FastAPI) backend + installable PWA frontend (mobile + computer),
SQLite for the local MVP, offline entry queue with UUID-based sync.

## Run locally

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Open `http://localhost:8000`

Demo login: `admin` / `admin123` — change this password before real use.

## Included in Phase 1 MVP (first working build)

- Login and dashboard
- Master data: branch/shop, brand, model, variant, supplier/dealer/customer,
  cash/bank/mobile-banking accounts
- Purchase entry with IMEI1/IMEI2 (bulk paste, one IMEI per line)
- IMEI-level stock, stock list, low-stock, transfer, sales/purchase return
- Sales/POS invoice by IMEI, discount, paid amount and due
- Dealer/customer collection with oldest-bill-first allocation
- Expense, supplier payment and contra between accounts
- Daily ledger with ইজা (opening), জমা, খরচ and closing balance
- Reports: sales, purchase, stock, IMEI, dealer due, supplier due,
  collection, expense, cash/bank book, low stock, audit log
- Global search (IMEI, party, invoice)
- CSV/Excel export and print/PDF from the browser
- Offline queue: purchase, sale, collection, payment and daily-ledger
  entries are stored on the device when offline and synced later;
  the server deduplicates by UUID and reports conflicts
- Audit log of created/changed records

## Not yet in this build (later Phase 1 iterations / Phase 2)

- PostgreSQL online deployment, domain and HTTPS
- Full double-entry accounts (trial balance, P&L, balance sheet)
- PDC/cheque, commission/target, warranty/service, payroll
- Camera barcode scanning, thermal-printer layout, SMS
- Multi-user role enforcement beyond the owner login

## Data

- Local database: `data/erp.db` (created automatically with demo master data)
- Back up `data/erp.db` regularly until online deployment with managed backups.

## Added in v0.2 (Phase 1 extension)

- Party ledger (dealer/customer/supplier) with running balance; due ageing
  buckets (0-30 / 31-60 / 61-90 / 90+ days)
- IMEI history and warranty check (warranty end is set automatically on sale)
- Accessories / other products with quantity stock, purchase and sale
- Cheque / PDC register with honoured, bounced and returned status
- Warranty/service job entry and status tracking
- SR monthly sales/collection target, achievement and commission report
- Notifications: low stock, PDC due within 7 days, dues older than 30 days
- Multi-user creation with roles (owner, salesman, cashier, store keeper,
  accountant, viewer); owner-only backup and import; password change
- Company settings (name/address for invoices)
- CSV import for parties and IMEI opening stock
- One-click database backup download (owner only)

## Added in v0.3 (Accounts & Payroll)

- Chart of Accounts (asset/liability/equity/income/expense) with opening balances
- Automatic double-entry journal posting for purchase, sale (with COGS),
  collection, supplier payment, expense and accessory purchase/sale
- Manual journal voucher with debit=credit validation
- Trial Balance, Profit & Loss, Balance Sheet, ledger report, journal list
- Backfill: generate journals for transactions entered before v0.3
- Employees, monthly attendance, payroll generation (absent-day deduction,
  advance), salary payment with automatic journal, pay-slip list

## Added in v0.4 (IMEI scan & thermal invoice)

- Camera IMEI/barcode scanning (BarcodeDetector API, Android Chrome) on
  purchase, sales, stock transfer and IMEI history screens; continuous
  scanning with duplicate detection, beep and vibration
- USB/Bluetooth hardware barcode scanners work directly in the IMEI fields
- Thermal invoice printing for 80mm and 58mm printers, plus A4 invoice:
  company name/address from Settings, item model + IMEI, warranty end date,
  subtotal, discount, total, paid, due and amount in words
- Reprint any previous invoice by invoice number
- Note: camera scanning needs HTTPS (or localhost) and a supporting
  browser; on unsupported browsers manual IMEI entry remains available.

## Troyee data import (itel)

`tools/import_troyee_itel.py` imports a Troyee CSV table export: company
settings, parties, all ledgers, full voucher history as journals and
stock items with closing quantities. Login/password tables are excluded.
Verified on the itel export: 217 ledgers, 193 parties, 6,547 journals,
63 stock items / 7,763 units, trial balance balanced with zero ledger
closing mismatches.
- Closing stock trading adjustment (Dr Inventory, Cr Purchase/COGS) from
  Accounts page; amount can be entered or auto-calculated from stock value;
  duplicate adjustment for the same date is blocked.
- v0.5 Advanced page: price list with history, quotation/sales/delivery/
  purchase orders, stock damage/lost/adjustment, day close with cash
  difference, data lock, fixed assets with depreciation, budget variance,
  scheme/back-margin claims, EMI plans, bank reconciliation, credit-limit
  status, IMEI stock ageing, cash flow, overdue-interest estimate,
  top-dealer/month/branch analysis.
- Field validation: IMEI 15-digit + Luhn check digit warning, duplicate IMEI
  in one entry, BD mobile number, discount/paid limits, credit-limit block.
- Keyboard: F1 help, F2-F9 page shortcuts, Ctrl+S save, Enter to next field,
  Alt+1-9 menu, auto-select field text on focus.
- v0.6 Detailed Features page (F10): configuration masters (voucher types/
  print, cost category/centre, payment terms, bill-wise template, VAT/Mushak,
  gift/bonus, invoice/purchase-price config, carrier, stock group/category/
  unit/rack/batch, standard cost, cheque format, group company, company
  options, backup path), SR ledger, cost allocation, VAT calculator,
  calculator, bill-wise view, ageing reminders, stock revaluation, landed-cost
  appropriation, voucher list/reverse, delete log, cheque cancel, asset
  disposal, income & expenditure, receipt & payment, ratio analysis, group
  summary, general ledger, comparative monthly, profitability, discount and
  balance-monthly reports, stock movement/store ledger/location/category/
  negative-stock/variance reports, branch consolidation, company split export,
  database rebuild, Bangla-digit invoice printing.
- v0.7 final items: customer/supplier balance bar graphs (monthly sales/
  purchase and due, including imported journal history), company install/
  edit/select with active company, registration (license/owner/expiry/user
  and branch limits), full options (language, currency symbol, date format,
  invoice prefix, negative stock, credit-limit enforcement, auto backup,
  theme, VAT rate, warranty months, low-stock alert), multi-currency with
  exchange rates and FX vouchers/conversion, manufacturing with BOM/formula,
  production voucher (component consumption, finished-goods receipt, markup
  unit costing, WIP) and production/consumption reports.
- v0.8 responsive UI: auto-hide sidebar (desktop collapses to icons after
  5s idle, hover expands, Pin to keep open, Ctrl+B toggle; mobile/tablet
  drawer with overlay, auto-close after choosing a menu), grouped menu with
  icons and sub-menus jumping to sections (Party Ledger, PDC, Price List,
  EMI, Balance Graph, Company, Options, Multi-Currency, Manufacturing,
  Trial Balance, Closing Stock, Payroll), fully responsive layout verified
  with no horizontal overflow on desktop/tablet/mobile across all 13 pages.

## v0.9 — Report Center, Approval, PostgreSQL, Security, Load Test
- Report Center page: all 324 Troyee report designs by group, search, date/branch/party/data filters, totals, A4 portrait/landscape print design with company header, signatures and footer, CSV export, saved print templates.
- Approval workflow: non-owner discount above threshold (default 5,000), expense above threshold (default 50,000) and all returns need owner approval; owner approves/rejects in Report Center page; approved number is used once. Thresholds editable by owner.
- PostgreSQL: `tools/migrate_sqlite_to_postgres.py` creates a PostgreSQL dump (53 tables tested on itel data) or applies directly with DATABASE_URL + psycopg; docker-compose has optional `postgres` profile (postgres:16). App runtime still SQLite until online server cutover test.
- Security: TOTP 2FA (Google Authenticator/Authy) setup/verify/disable, 12-hour session expiry, account lock 15 minutes after 5 wrong passwords.
- Load test: `tools/load_test.py`. Local VM (1.5 CPU) with itel data: 50 concurrent users, 500 requests, 100% success; after indexes + 4 workers throughput 49.7 -> 106.8 req/s, p95 2179ms -> 884ms.

## v1.0 — Remaining features
- New "আরও Feature" page: Mushak 6.1/6.2/6.3/9.1 summaries with VAT split and print; SMS gateway config, single SMS, bulk due reminders and log (queued until a real gateway account is configured); bKash/Nagad payment requests with reference and TrxID verification posting collection (real payment links need merchant accounts); exchange sales taking old phones into Used Phone stock; warranty claims to supplier with repaired/replaced/returned lifecycle; Bangla amount-in-words; dark/light theme; PWA install prompt; financial year close with profit, data lock and new year start; backup download and validated restore with automatic safety backup.

## v1.1 — Automatic Debit/Credit Engine (Troyee-style)
- Every dealer/supplier/customer gets their own ledger automatically (SD-/SC- codes, Sundry Debtors/Creditors), reusing imported Troyee ledgers by name; every cash/bank/mobile-banking account gets its own ledger too. Existing parties/accounts backfilled (196 party ledgers on itel data, trial balance unchanged).
- Sale journal: Dr Cash/Bank, Dr Party, Dr Discount Allowed, Cr Sales (gross), optional VAT split to VAT Payable, Dr COGS / Cr Inventory. Collection: advance part goes to Advance Received. Purchase/payment use supplier's own ledger.
- Auto journals added: sales/purchase return, contra, cheque honoured/bounced/paid, EMI collection, exchange, scheme claim received, stock damage/loss, monthly depreciation run; daily-ledger lines can optionally post journal (opt-in to avoid double counting).
- Voucher Preview before saving (sale/purchase/collection/payment/expense/contra) showing each ledger's debit/credit and balance check; owner-editable Ledger Mapping; Party Ledger list with debit/credit/balance.
