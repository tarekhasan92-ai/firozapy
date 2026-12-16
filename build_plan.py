import pathlib
from collections import Counter
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

# screen: (name, type, phase, offline, purpose)
S=[]
def add(module,items):
    for x in items: S.append((module,*x))

add('০১. Login, Dashboard ও Company',[
('Splash / App Start','System',1,'হ্যাঁ','অ্যাপ শুরু ও স্থানীয় ডেটা প্রস্তুত করা'),
('Login','System',1,'আংশিক','ব্যবহারকারী প্রবেশ; একবার Online Login-এর পর Offline PIN সুবিধা'),
('PIN / Biometric Unlock','System',2,'হ্যাঁ','ফোনে দ্রুত ও নিরাপদ প্রবেশ'),
('Company Select','Config',1,'হ্যাঁ','কাজের কোম্পানি নির্বাচন'),
('Branch / Shop Select','Config',1,'হ্যাঁ','কাজের শাখা বা দোকান নির্বাচন'),
('Main Dashboard','Report',1,'হ্যাঁ','আজকের বিক্রয়, আদায়, বকেয়া, স্টক ও নগদ এক নজরে'),
('Owner Dashboard','Report',2,'আংশিক','সব শাখার লাভ, বকেয়া ও স্টকের সারসংক্ষেপ'),
('Notifications','System',2,'আংশিক','বকেয়া, PDC মেয়াদ, কম স্টক ও Sync সমস্যার সতর্কতা'),
('Global Search','System',1,'হ্যাঁ','IMEI, Invoice, Customer, Dealer ও Ledger খোঁজা'),
('Sync Status','System',1,'হ্যাঁ','Pending, Synced ও Conflict এন্ট্রির অবস্থা'),
('Profile ও Password','Config',1,'আংশিক','নিজের তথ্য ও Password পরিবর্তন'),
('Help / User Guide','System',3,'হ্যাঁ','বাংলা ব্যবহার নির্দেশিকা'),
])
add('০২. Master Data',[
('Company Profile','Master',1,'আংশিক','কোম্পানির নাম, ঠিকানা, TIN, VAT ও লোগো'),
('Branch / Shop','Master',1,'আংশিক','শাখা, দোকান ও গুদাম তৈরি'),
('Users','Master',1,'না','ব্যবহারকারী তৈরি ও বন্ধ করা'),
('Roles ও Permissions','Master',1,'না','কে কোন মেনু ও কাজ করতে পারবে'),
('Brands','Master',1,'হ্যাঁ','Tecno, OPPO, itel, Honorসহ Brand'),
('Models','Master',1,'হ্যাঁ','Brand অনুযায়ী মোবাইল Model'),
('Variants','Master',1,'হ্যাঁ','Color, RAM, ROM ও Variant'),
('Accessories / Other Products','Master',1,'হ্যাঁ','চার্জার, কভার, গ্লাস ও অন্যান্য পণ্য'),
('Suppliers / Distributors','Master',1,'হ্যাঁ','সরবরাহকারী ও পরিবেশকের তথ্য'),
('Dealers / Retailers','Master',1,'হ্যাঁ','ডিলার ও খুচরা বিক্রেতার তথ্য, এলাকা ও Credit Limit'),
('Customers','Master',1,'হ্যাঁ','সাধারণ ক্রেতার তথ্য'),
('Sales Representatives','Master',1,'হ্যাঁ','SR-এর তথ্য, এলাকা ও Branch'),
('Employees','Master',2,'হ্যাঁ','কর্মচারীর তথ্য'),
('Cash / Bank / Mobile Banking Accounts','Master',1,'হ্যাঁ','Cash, Bank, bKash, Nagad, Rocket হিসাব'),
('Price Levels','Master',1,'হ্যাঁ','Purchase, Dealer ও Retail মূল্যস্তর'),
('Model Price List','Master',1,'হ্যাঁ','Model/Variant অনুযায়ী দাম নির্ধারণ'),
('Expense Heads','Master',1,'হ্যাঁ','ভাড়া, বেতন, পরিবহনসহ খরচের খাত'),
('Payment Terms','Master',2,'হ্যাঁ','বাকি ও পরিশোধের শর্ত'),
('Warranty Policy','Master',2,'হ্যাঁ','Brand/Model অনুযায়ী Warranty নিয়ম'),
('Service Centres','Master',2,'হ্যাঁ','সার্ভিস সেন্টারের তথ্য'),
])
add('০৩. Purchase',[
('Purchase Order','Transaction',2,'হ্যাঁ','Supplier-কে ক্রয় আদেশ'),
('Purchase Entry','Transaction',1,'হ্যাঁ','ফোন ও Accessories কেনা'),
('IMEI Entry / Scan','Transaction',1,'হ্যাঁ','কেনা ফোনের IMEI1/IMEI2 Scan বা লেখা'),
('Purchase List','Transaction',1,'হ্যাঁ','ক্রয়ের তালিকা, খোঁজা ও বিস্তারিত'),
('Purchase Return','Transaction',1,'হ্যাঁ','Supplier-কে মাল ফেরত'),
('Purchase Payment','Transaction',1,'হ্যাঁ','Supplier-কে টাকা পরিশোধ'),
('Supplier Due','Report',1,'হ্যাঁ','Supplier অনুযায়ী বকেয়া'),
('Purchase Price History','Report',2,'হ্যাঁ','Model অনুযায়ী আগের ক্রয়মূল্য'),
('Pending Purchase Order','Report',2,'হ্যাঁ','অসম্পূর্ণ ক্রয় আদেশ'),
('Purchase Register','Report',1,'হ্যাঁ','তারিখ ও Supplier অনুযায়ী ক্রয় নিবন্ধন'),
('Purchase Analysis','Report',2,'আংশিক','Brand/Model/Supplier অনুযায়ী ক্রয় বিশ্লেষণ'),
])
add('০৪. Inventory ও IMEI Stock',[
('Current Stock','Report',1,'হ্যাঁ','Brand, Model, Variant ও Branch অনুযায়ী বর্তমান স্টক'),
('IMEI Stock List','Report',1,'হ্যাঁ','প্রতিটি IMEI-এর বর্তমান অবস্থা ও স্থান'),
('IMEI History','Report',1,'হ্যাঁ','একটি IMEI-এর কেনা, স্থানান্তর, বিক্রি ও সার্ভিস ইতিহাস'),
('Opening Stock','Transaction',1,'হ্যাঁ','শুরুর IMEI ও Accessories স্টক তোলা'),
('Stock Transfer','Transaction',1,'হ্যাঁ','এক Branch/Shop থেকে অন্য জায়গায় মাল পাঠানো'),
('Transfer Receive','Transaction',1,'হ্যাঁ','পাঠানো মাল গ্রহণ নিশ্চিত করা'),
('Stock Adjustment','Transaction',1,'হ্যাঁ','ক্ষতি, হারানো বা গণনার পার্থক্য সমন্বয়'),
('Physical Stock Count','Transaction',2,'হ্যাঁ','IMEI Scan করে বাস্তব স্টক গণনা'),
('Stock Variance','Report',2,'হ্যাঁ','বইয়ের ও বাস্তব স্টকের পার্থক্য'),
('Low Stock Alert','Report',1,'হ্যাঁ','কম স্টকের Model তালিকা'),
('Slow Moving Stock','Report',2,'আংশিক','দীর্ঘদিন পড়ে থাকা ফোন'),
('Stock Valuation','Report',1,'হ্যাঁ','ক্রয়মূল্য অনুযায়ী মজুদের মোট মূল্য'),
('Stock Movement','Report',1,'হ্যাঁ','পণ্য আসা-যাওয়ার ইতিহাস'),
('Barcode / IMEI Label Print','Transaction',2,'হ্যাঁ','IMEI ও দামের Label ছাপানো'),
])
add('০৫. Sales ও POS',[
('POS Sales','Transaction',1,'হ্যাঁ','দোকানে দ্রুত খুচরা বিক্রয়'),
('Dealer Sales Invoice','Transaction',1,'হ্যাঁ','Dealer/Retailer-এর কাছে বাকি বা নগদ বিক্রয়'),
('Sales Order','Transaction',2,'হ্যাঁ','Dealer-এর অর্ডার গ্রহণ'),
('Delivery Challan','Transaction',1,'হ্যাঁ','মাল সরবরাহের চালান'),
('Sales Invoice List','Transaction',1,'হ্যাঁ','বিক্রয় বিলের তালিকা ও পুনঃপ্রিন্ট'),
('Sales Return','Transaction',1,'হ্যাঁ','বিক্রিত ফোন/পণ্য ফেরত'),
('Exchange Sale','Transaction',2,'হ্যাঁ','পুরোনো ফোন নিয়ে নতুন ফোন বিক্রয়'),
('Discount Approval','Transaction',2,'আংশিক','নির্ধারিত সীমার বেশি ছাড়ে অনুমোদন'),
('Invoice Print / Share','Transaction',1,'হ্যাঁ','A4/Thermal Invoice প্রিন্ট ও PDF Share'),
('Daily Sales','Report',1,'হ্যাঁ','দিনের বিক্রয় সারসংক্ষেপ'),
('Brand/Model Sales','Report',1,'হ্যাঁ','Brand ও Model অনুযায়ী বিক্রয়'),
('SR-wise Sales','Report',1,'হ্যাঁ','Sales Representative অনুযায়ী বিক্রয়'),
('Branch-wise Sales','Report',1,'আংশিক','শাখা অনুযায়ী বিক্রয়'),
('Sales Profit','Report',2,'আংশিক','Invoice, Model ও Branch অনুযায়ী লাভ'),
])
add('০৬. Dealer/Customer Due ও Collection',[
('Dealer Ledger','Report',1,'হ্যাঁ','Dealer-এর বিক্রয়, আদায় ও বকেয়া'),
('Customer Ledger','Report',1,'হ্যাঁ','ক্রেতার হিসাব ও বকেয়া'),
('Collection Entry','Transaction',1,'হ্যাঁ','Dealer/Customer-এর কাছ থেকে টাকা আদায়'),
('Bill-wise Collection','Transaction',1,'হ্যাঁ','নির্দিষ্ট বিলের বিপরীতে আদায় বসানো'),
('Advance Collection','Transaction',1,'হ্যাঁ','অগ্রিম টাকা গ্রহণ'),
('Due List','Report',1,'হ্যাঁ','সব বকেয়াদারের তালিকা'),
('Ageing Report','Report',1,'হ্যাঁ','বকেয়া কতদিনের পুরোনো'),
('Credit Limit Alert','Report',1,'হ্যাঁ','Credit Limit ছাড়ানো Dealer-এর সতর্কতা'),
('Collection Schedule','Transaction',2,'হ্যাঁ','কবে কার কাছ থেকে টাকা আদায় হবে'),
('Reminder / SMS','Transaction',3,'না','বকেয়ার SMS বা বার্তা পাঠানো'),
])
add('০৭. Accounts, Cash ও Bank',[
('Chart of Accounts','Master',2,'হ্যাঁ','হিসাবের Group ও Ledger কাঠামো'),
('Ledgers','Master',1,'হ্যাঁ','সব Ledger তৈরি ও পরিচালনা'),
('Opening Balance','Master',1,'আংশিক','Ledger-এর প্রারম্ভিক জের'),
('Payment Voucher','Transaction',1,'হ্যাঁ','টাকা পরিশোধের ভাউচার'),
('Receipt Voucher','Transaction',1,'হ্যাঁ','টাকা গ্রহণের ভাউচার'),
('Contra Voucher','Transaction',1,'হ্যাঁ','Cash/Bank/Mobile Banking-এর মধ্যে স্থানান্তর'),
('Journal Voucher','Transaction',2,'হ্যাঁ','সমন্বয় Journal'),
('Expense Entry','Transaction',1,'হ্যাঁ','দৈনিক খরচ এন্ট্রি'),
('Cash Book','Report',1,'হ্যাঁ','নগদ গ্রহণ ও পরিশোধ'),
('Bank Book','Report',1,'হ্যাঁ','ব্যাংক লেনদেন'),
('Mobile Banking Book','Report',1,'হ্যাঁ','bKash/Nagad/Rocket লেনদেন'),
('Day Book','Report',1,'হ্যাঁ','তারিখ অনুযায়ী সব ভাউচার'),
('Ledger Report','Report',1,'হ্যাঁ','Ledger-এর বিস্তারিত ও Running Balance'),
('Trial Balance','Report',2,'আংশিক','সব Ledger-এর জের'),
('Profit & Loss','Report',2,'আংশিক','আয়, ব্যয় ও লাভ-ক্ষতি'),
('Balance Sheet','Report',2,'আংশিক','সম্পদ, দায় ও মূলধন'),
('Cash Flow','Report',3,'আংশিক','নগদ প্রবাহ বিবরণী'),
('Bank Reconciliation','Transaction',3,'আংশিক','ব্যাংক Statement মেলানো'),
])
add('০৮. Daily Ledger',[
('Daily Ledger Entry','Transaction',1,'হ্যাঁ','তারিখ ও বার অনুযায়ী জমা ও খরচ এন্ট্রি'),
('Daily Ledger View','Report',1,'হ্যাঁ','ইজা, মোট জমা, মোট খরচ ও অবশিষ্টসহ দিনের হিসাব'),
('Daily Ledger List','Report',1,'হ্যাঁ','তারিখ অনুযায়ী আগের দিনের লেজার'),
('Daily Ledger Excel/PDF','Report',1,'হ্যাঁ','আপনার বর্তমান ফরম্যাটে Excel/PDF তৈরি'),
('Day Close','Transaction',2,'আংশিক','দিনের হিসাব বন্ধ ও পরের দিনের ইজা তৈরি'),
('Ledger Correction','Transaction',2,'আংশিক','অনুমোদনসহ ভুল সংশোধন ও ইতিহাস'),
])
add('০৯. Cheque ও PDC',[
('Cheque Received','Transaction',2,'হ্যাঁ','মেয়াদি চেক গ্রহণ'),
('Cheque Payment','Transaction',2,'হ্যাঁ','মেয়াদি চেক প্রদান'),
('PDC List / In Hand','Report',2,'হ্যাঁ','হাতে থাকা মেয়াদি চেক'),
('Cheque Honoured','Transaction',2,'হ্যাঁ','চেকের টাকা পাওয়া/পরিশোধ সম্পন্ন'),
('Cheque Bounced','Transaction',2,'হ্যাঁ','চেক ফেরত আসা'),
('Cheque Returned','Transaction',2,'হ্যাঁ','চেক পক্ষকে ফেরত'),
('Cheque Date Change','Transaction',2,'হ্যাঁ','চেকের মেয়াদ বদলানো'),
('PDC Register','Report',2,'হ্যাঁ','সব PDC-র নিবন্ধন'),
('PDC Due Alert','Report',2,'হ্যাঁ','আসন্ন মেয়াদের চেকের সতর্কতা'),
('Money Receipt / Cheque Print','Report',2,'হ্যাঁ','রসিদ ও চেক প্রিন্ট'),
])
add('১০. Commission ও Target',[
('Commission Rules','Master',2,'হ্যাঁ','Brand/Model/SR অনুযায়ী কমিশনের নিয়ম'),
('SR Target','Master',2,'হ্যাঁ','মাসিক বিক্রয় ও আদায়ের Target'),
('Brand Target','Master',2,'হ্যাঁ','Brand অনুযায়ী Target'),
('Target Achievement','Report',2,'আংশিক','Target বনাম প্রকৃত বিক্রয়/আদায়'),
('Commission Calculation','Transaction',2,'আংশিক','কমিশন হিসাব করা'),
('Commission Payment','Transaction',2,'হ্যাঁ','কমিশন পরিশোধ'),
('SR Performance','Report',2,'আংশিক','SR-এর বিক্রয়, আদায় ও বকেয়া কর্মদক্ষতা'),
('Dealer Incentive','Report',3,'আংশিক','Dealer-এর প্রণোদনা হিসাব'),
])
add('১১. Warranty, Service ও Exchange',[
('Warranty Check','Report',2,'হ্যাঁ','IMEI দিয়ে Warranty অবস্থা যাচাই'),
('Service Job Entry','Transaction',2,'হ্যাঁ','মেরামতের জন্য ফোন গ্রহণ'),
('Service Job List','Transaction',2,'হ্যাঁ','চলমান ও সম্পন্ন Service Job'),
('Service Centre Send/Receive','Transaction',2,'হ্যাঁ','সার্ভিস সেন্টারে পাঠানো ও ফেরত পাওয়া'),
('Replacement Entry','Transaction',2,'হ্যাঁ','Warranty-তে ফোন বদলি'),
('Service Charge Collection','Transaction',2,'হ্যাঁ','সার্ভিস চার্জ গ্রহণ'),
('Used Phone Purchase','Transaction',2,'হ্যাঁ','পুরোনো ফোন কেনা'),
('Used Phone Stock','Report',2,'হ্যাঁ','পুরোনো ফোনের IMEI ও অবস্থা'),
('Exchange History','Report',2,'হ্যাঁ','Exchange লেনদেনের ইতিহাস'),
])
add('১২. HR, Payroll ও খরচ',[
('Employee List','Master',2,'হ্যাঁ','কর্মচারীর তথ্য'),
('Attendance','Transaction',3,'হ্যাঁ','উপস্থিতি এন্ট্রি'),
('Leave','Transaction',3,'হ্যাঁ','ছুটির আবেদন ও অনুমোদন'),
('Salary Structure','Master',3,'হ্যাঁ','বেতন, ভাতা ও কর্তন'),
('Payroll Generation','Transaction',3,'আংশিক','মাসিক বেতন তৈরি'),
('Salary Payment','Transaction',2,'হ্যাঁ','বেতন পরিশোধ'),
('Advance / Loan','Transaction',2,'হ্যাঁ','কর্মচারীর অগ্রিম ও ঋণ'),
('Expense List','Report',1,'হ্যাঁ','খরচের তালিকা ও বিশ্লেষণ'),
('Branch Expense','Report',1,'আংশিক','শাখা অনুযায়ী খরচ'),
])
add('১৩. Reports ও Analytics',[
('Report Centre','Report',1,'হ্যাঁ','সব রিপোর্ট এক জায়গা থেকে খোঁজা'),
('Sales Reports','Report',1,'হ্যাঁ','বিক্রয়ের সব রিপোর্ট'),
('Purchase Reports','Report',1,'হ্যাঁ','ক্রয়ের সব রিপোর্ট'),
('Stock Reports','Report',1,'হ্যাঁ','স্টক ও IMEI রিপোর্ট'),
('Due Reports','Report',1,'হ্যাঁ','বকেয়া ও Ageing রিপোর্ট'),
('Accounts Reports','Report',2,'আংশিক','Ledger, Trial Balance, P&L ও Balance Sheet'),
('Branch Comparison','Report',2,'আংশিক','শাখাগুলোর তুলনা'),
('Brand Comparison','Report',2,'আংশিক','Brand অনুযায়ী বিক্রয় ও লাভ তুলনা'),
('Model Profitability','Report',2,'আংশিক','Model অনুযায়ী লাভ'),
('Dealer Profitability','Report',2,'আংশিক','Dealer অনুযায়ী বিক্রয় ও লাভ'),
('Monthly Summary','Report',1,'আংশিক','মাসের বিক্রয়, আদায়, খরচ ও লাভ'),
('Yearly Summary','Report',2,'আংশিক','বছরের সারসংক্ষেপ'),
('Custom Date Report','Report',1,'হ্যাঁ','যেকোনো তারিখের সীমায় রিপোর্ট'),
('Excel Export','Report',1,'হ্যাঁ','রিপোর্ট Excel-এ পাঠানো'),
('PDF Export / Print','Report',1,'হ্যাঁ','রিপোর্ট PDF ও প্রিন্ট'),
])
add('১৪. Admin, Sync ও Settings',[
('App Settings','Config',1,'আংশিক','ভাষা, তারিখ, মুদ্রা ও প্রিন্ট নিয়ম'),
('Invoice Settings','Config',1,'হ্যাঁ','Invoice-এর শিরোনাম, লোগো ও শর্ত'),
('Voucher Number Settings','Config',1,'আংশিক','Branch/Device অনুযায়ী নম্বরের নিয়ম'),
('Sync Queue','System',1,'হ্যাঁ','পাঠানোর অপেক্ষায় থাকা Offline এন্ট্রি'),
('Conflict Inbox','System',1,'আংশিক','Sync সংঘাত দেখা ও সমাধান'),
('Device Management','Config',2,'না','কোন ফোন/কম্পিউটার অনুমোদিত তা নিয়ন্ত্রণ'),
('Audit Log','Report',1,'আংশিক','কে, কখন, কী পরিবর্তন করেছে'),
('Delete / Reversal Log','Report',2,'আংশিক','মোছা ও সংশোধনের ইতিহাস'),
('Data Import','System',1,'না','Excel থেকে Master, Stock ও Opening Balance তোলা'),
('Data Export','System',1,'আংশিক','ডেটা Excel/CSV-তে বের করা'),
('Backup','System',1,'আংশিক','ডেটাবেস Backup তৈরি'),
('Restore','System',2,'না','Backup থেকে ডেটা ফিরিয়ে আনা'),
('Financial Year','Config',2,'না','আর্থিক বছর খোলা ও বন্ধ করা'),
('Data Lock','Config',2,'না','পুরোনো তারিখের এন্ট্রি বন্ধ করা'),
('System Health','System',2,'না','Server, Database ও Sync অবস্থা'),
])

tables=[
('companies','কোম্পানি','id, name, address, tin, vat_no, logo, currency, financial_year_start'),
('branches','শাখা/দোকান/গুদাম','id, company_id, name, type, address, phone, is_active'),
('users','ব্যবহারকারী','id, name, mobile, email, password_hash, pin_hash, is_active'),
('roles / permissions / user_roles','অনুমতি','role, module, action, branch_scope'),
('devices','অনুমোদিত ডিভাইস','id, user_id, device_name, device_key, last_sync_at, is_active'),
('brands','Brand','id, name, logo, is_active'),
('models','Model','id, brand_id, name, launch_date, warranty_months'),
('variants','Variant','id, model_id, color, ram, rom, barcode, purchase_price, dealer_price, retail_price'),
('products','Accessories/অন্য পণ্য','id, name, category, unit, purchase_price, sale_price, reorder_level'),
('parties','Supplier/Dealer/Customer','id, type, name, mobile, address, area, credit_limit, opening_balance'),
('sales_representatives','SR','id, user_id, name, mobile, branch_id, area'),
('employees','কর্মচারী','id, name, designation, branch_id, join_date, salary, status'),
('accounts','Cash/Bank/Mobile Banking','id, branch_id, type, name, account_no, opening_balance'),
('ledgers','হিসাব Ledger','id, company_id, group_id, name, type, opening_balance'),
('ledger_groups','Ledger Group','id, parent_id, name, nature'),
('purchase_orders / purchase_order_items','ক্রয় আদেশ','supplier_id, branch_id, date, status, variant_id, qty, rate'),
('purchases / purchase_items','ক্রয়','supplier_id, branch_id, invoice_no, date, total, paid, due'),
('imei_units','প্রতিটি ফোন','id, imei1, imei2, variant_id, branch_id, purchase_id, cost_price, status, warranty_end'),
('stock_movements','স্টক চলাচল','id, branch_id, imei_unit_id/product_id, type, qty, ref_type, ref_id, date'),
('stock_transfers / transfer_items','স্টক স্থানান্তর','from_branch_id, to_branch_id, date, status, imei_unit_id, qty'),
('sales_orders / sales_order_items','বিক্রয় অর্ডার','party_id, branch_id, sr_id, date, status, total'),
('sales_invoices / sales_invoice_items','বিক্রয় বিল','party_id, branch_id, sr_id, invoice_no, date, total, paid, due, imei_unit_id'),
('sales_returns / purchase_returns','ফেরত','original_invoice_id, date, reason, total, imei_unit_id'),
('collections','আদায়','party_id, branch_id, account_id, date, amount, method, reference'),
('collection_allocations','বিল অনুযায়ী আদায়','collection_id, invoice_id, amount, allocation_type'),
('payments','পরিশোধ','party_id, account_id, date, amount, method, reference'),
('vouchers / voucher_lines','হিসাব ভাউচার','type, branch_id, date, narration, ledger_id, debit, credit'),
('expenses','খরচ','branch_id, expense_head_id, account_id, date, amount, narration'),
('daily_ledgers / daily_ledger_lines','দৈনিক লেজার','branch_id, date, opening_ija, type, name, amount, closing_balance'),
('cheques','চেক/PDC','party_id, branch_id, type, bank, cheque_no, cheque_date, receive_date, amount, status'),
('cheque_events','চেকের ইতিহাস','cheque_id, event_type, event_date, narration'),
('commission_rules','কমিশনের নিয়ম','brand_id/model_id, sr_id, type, rate, effective_from'),
('targets','Target','sr_id/brand_id, branch_id, month, sales_target, collection_target'),
('warranty_claims / service_jobs','Warranty/Service','imei_unit_id, customer_id, problem, service_centre_id, status, charge'),
('used_phones','পুরোনো ফোন','imei, model, condition, purchase_price, sale_price, status'),
('attendance / leaves / payrolls','HR/Payroll','employee_id, date/month, present, leave, gross, deduction, net'),
('sync_outbox','Offline Sync Queue','id, device_id, entity, entity_uuid, operation, payload, status, retry_count'),
('sync_conflicts','Sync সংঘাত','entity, entity_uuid, local_payload, server_payload, resolution, resolved_by'),
('audit_logs','নিরীক্ষা ইতিহাস','user_id, device_id, action, entity, entity_id, old_value, new_value, created_at'),
('attachments','ছবি/নথি','entity, entity_id, file_name, file_path, mime_type, size'),
]

sync_rules=[
('Local-first এন্ট্রি','ইন্টারনেট না থাকলেও ফোনের স্থানীয় ডেটাবেসে এন্ট্রি সংরক্ষিত হবে'),
('UUID','প্রতিটি এন্ট্রির বিশ্বব্যাপী আলাদা UUID থাকবে, যাতে Sync দুইবার না যায়'),
('Outbox Queue','Offline এন্ট্রি সারিতে থাকবে; সংযোগ ফিরলে একে একে Server-এ যাবে'),
('Server Validation','Server প্রতিটি এন্ট্রি আবার যাচাই করে গ্রহণ বা বাতিল করবে'),
('IMEI Lock','একটি IMEI একবার বিক্রি/স্থানান্তর হলে অন্য ডিভাইস থেকে একই কাজ আটকানো হবে'),
('Stock Reservation','Offline বিক্রির IMEI স্থানীয়ভাবে Reserved দেখাবে'),
('Voucher Number','Branch + Device + ক্রমিক নম্বর ব্যবহার হবে, যাতে Offline নম্বর না মেলে'),
('Append-only Accounts','হিসাবের ভাউচার মুছে না ফেলে Reversal Entry দিয়ে সংশোধন হবে'),
('Conflict Inbox','দুই জায়গায় একই তথ্য বদলালে সংঘাত আলাদা তালিকায় দেখানো হবে'),
('Master Data Sync','Brand, Model, দাম ও Party তথ্য Server থেকে ডিভাইসে নামবে'),
('Incremental Sync','শুধু বদলানো ডেটা পাঠানো হবে, পুরো ডেটাবেস নয়'),
('Retry ও Resume','Sync মাঝপথে বন্ধ হলে যেখানে থেমেছে সেখান থেকে আবার শুরু হবে'),
('Device Authorization','অনুমোদিত ফোন/কম্পিউটার ছাড়া Sync করা যাবে না'),
('Audit Trail','কে, কখন, কোন ডিভাইস থেকে এন্ট্রি করেছে তা থাকবে'),
('Backup','Server Database-এর নিয়মিত Backup ও Restore পরীক্ষা থাকবে'),
]

roles=[
('Owner/Admin','সব মডিউল, সব Branch, Report, Settings, User ও Permission'),
('Manager','নিজ Branch-এর Sales, Purchase, Stock, Due ও Report; সীমিত অনুমোদন'),
('Salesman/SR','নিজের Sales, Collection, Dealer Due ও Target; অন্যের হিসাব নয়'),
('Cashier','POS, Collection, Payment, Daily Ledger ও Cash Report'),
('Store Keeper','Purchase Receive, IMEI Stock, Transfer ও Physical Count'),
('Accountant','Voucher, Ledger, Bank, PDC ও Financial Report'),
('Service Staff','Warranty Check ও Service Job'),
('Viewer/Auditor','শুধু Report দেখা, কোনো এন্ট্রি বা পরিবর্তন নয়'),
]

phases=[
('ধাপ ০: পরিকল্পনা ও নকশা','Module, Screen, Database, Sync, Role ও Report-এর চূড়ান্ত নকশা','এই পরিকল্পনা আপনার অনুমোদন'),
('ধাপ ১: MVP Core','Login, Company/Branch, Master, IMEI Stock, Purchase, Sales, Due/Collection, Cash/Bank, Daily Ledger, Dashboard, মৌলিক Report, Offline Sync','আসল ডেটা দিয়ে দৈনন্দিন কাজ চালানো যায়'),
('ধাপ ২: পূর্ণ হিসাব ও ডিলার সুবিধা','Double-entry Accounts, Trial Balance, P&L, Balance Sheet, PDC, Commission/Target, Warranty/Service, Exchange, Branch Report','মাস শেষের পূর্ণ হিসাব ও ডিলার ব্যবস্থাপনা'),
('ধাপ ৩: উন্নত সুবিধা','Payroll, Budget, Fixed Asset, Interest, SMS, Advanced Analytics, Data Lock, Financial Year','বড় প্রতিষ্ঠানের মতো নিয়ন্ত্রণ ও বিশ্লেষণ'),
('ধাপ ৪: প্রকাশ ও রক্ষণাবেক্ষণ','Server Deployment, Backup, Security Review, User Training, Android App প্রকাশের প্রস্তুতি','নিরাপদভাবে Online ব্যবহার ও নিয়মিত আপডেট'),
]

decisions=[
('ব্যবসার কাঠামো','কয়টি Company, Branch/Shop ও Godown আছে?'),
('Brand ও Model','কোন কোন Brand নিয়ে কাজ করেন এবং দামের ধরন কী?'),
('IMEI নিয়ম','প্রতিটি ফোনে IMEI1/IMEI2 দুটোই বাধ্যতামূলক কি না?'),
('বিক্রয়ের ধরন','শুধু Dealer, শুধু Retail, নাকি দুটোই?'),
('বাকি ও Credit Limit','Dealer-কে কতদিন ও কত টাকা পর্যন্ত বাকি দেওয়া হয়?'),
('Collection','Cash, Bank, bKash, Nagad—কোন মাধ্যমে আদায় হয়?'),
('Commission/Target','SR ও Brand অনুযায়ী কমিশন/Target-এর নিয়ম কী?'),
('Warranty/Service','Warranty ও Service নিজেরা করেন নাকি Service Centre-এ পাঠান?'),
('Exchange/Used Phone','পুরোনো ফোন কেনা-বেচা হয় কি না?'),
('Daily Ledger','বর্তমান খাতার জমা-খরচের ধরন হুবহু রাখা হবে কি না?'),
('Printer/Scanner','Thermal/A4 Printer ও Barcode Scanner আছে কি না?'),
('Server','Online Server ও Domain নিজের নামে নেওয়া হবে কি না?'),
('পুরোনো ডেটা','বর্তমান Stock, IMEI, বকেয়া ও Opening Balance কোন ফরম্যাটে আছে?'),
('ভাষা','Interface বাংলা, English, নাকি দুটোই থাকবে?'),
]

wb=Workbook()
fill=PatternFill('solid',fgColor='14532D'); font=Font(name='Calibri',bold=True,color='FFFFFF',size=11)
title=Font(name='Calibri',bold=True,color='14532D',size=16); sub=Font(name='Calibri',color='444444',size=11)
thin=Side(style='thin',color='D9D9D9'); border=Border(left=thin,right=thin,top=thin,bottom=thin)
def make_sheet(name,headers,widths):
    ws=wb.create_sheet(name)
    for c,h in enumerate(headers,1):
        cell=ws.cell(row=1,column=c,value=h); cell.fill=fill; cell.font=font; cell.alignment=Alignment(horizontal='center',vertical='center',wrap_text=True); cell.border=border
    ws.row_dimensions[1].height=32; ws.freeze_panes='A2'; ws.auto_filter.ref=f"A1:{get_column_letter(len(headers))}1"
    for i,w in enumerate(widths,1): ws.column_dimensions[get_column_letter(i)].width=w
    return ws
def add_row(ws,row,height=32):
    ws.append(row); r=ws.max_row
    for c in range(1,len(row)+1):
        cell=ws.cell(row=r,column=c); cell.font=Font(name='Calibri',size=10); cell.alignment=Alignment(vertical='center',wrap_text=True); cell.border=border
    ws.row_dimensions[r].height=height

ws=wb.active; ws.title='পরিকল্পনা সারসংক্ষেপ'
for col,w in zip('ABCD',[46,18,46,18]): ws.column_dimensions[col].width=w
ws.merge_cells('A1:D1'); ws['A1']='Mobile Dealer ERP — পূর্ণ পরিকল্পনা'; ws['A1'].font=title
ws.merge_cells('A2:D2'); ws['A2']='Python (FastAPI) Backend, PostgreSQL Online Database, Installable PWA (Mobile + Computer), Offline Local Database ও নিরাপদ Sync। Troyee-ধাঁচের নিজস্ব ERP; Troyee-এর হুবহু কপি নয়।'; ws['A2'].font=sub; ws['A2'].alignment=Alignment(wrap_text=True); ws.row_dimensions[2].height=48
arch=[('Backend','Python + FastAPI'),('Online Database','PostgreSQL'),('Mobile/Computer App','Installable PWA'),('Offline Storage','SQLite / IndexedDB'),('Sync','Outbox Queue + UUID + Server Validation + Conflict Inbox'),('Report','PDF, Excel, A4 ও Thermal Print'),('Scan','Camera / Barcode Scanner দিয়ে IMEI'),('Security','Role Permission, Device Authorization, Audit Log, Backup')]
r=4; ws.cell(row=r,column=1,value='প্রযুক্তি ও কাঠামো').font=font; ws.cell(row=r,column=1).fill=fill; ws.merge_cells(f'A{r}:B{r}')
ws.cell(row=r,column=3,value='মডিউল অনুযায়ী স্ক্রিন').font=font; ws.cell(row=r,column=3).fill=fill; ws.merge_cells(f'C{r}:D{r}')
counts=Counter(x[0] for x in S)
for i in range(max(len(arch),len(counts))):
    r+=1
    if i<len(arch): ws.cell(row=r,column=1,value=arch[i][0]); ws.merge_cells(f'A{r}:A{r}'); ws.cell(row=r,column=2,value=arch[i][1])
    if i<len(counts):
        k=list(counts)[i]; ws.cell(row=r,column=3,value=k); ws.cell(row=r,column=4,value=counts[k])
r+=2; ws.cell(row=r,column=1,value='মোট পরিকল্পিত স্ক্রিন').font=Font(bold=True); ws.cell(row=r,column=2,value=len(S)).font=Font(bold=True)
ws.cell(row=r,column=3,value='ধাপ ১ (MVP) স্ক্রিন').font=Font(bold=True); ws.cell(row=r,column=4,value=sum(1 for x in S if x[3]==1)).font=Font(bold=True)

ws=make_sheet('স্ক্রিনের তালিকা',['ক্রম','মডিউল','স্ক্রিনের নাম','ধরন','ধাপ','Offline চলবে?','কাজ'],[8,38,42,16,10,16,78])
for i,x in enumerate(S,1): add_row(ws,[i,x[0],x[1],x[2],f'ধাপ {x[3]}',x[4],x[5]])

ws=make_sheet('ডেটাবেস কাঠামো',['ক্রম','Table','বিষয়','প্রধান Field'],[8,48,34,96])
for i,x in enumerate(tables,1): add_row(ws,[i,*x])

ws=make_sheet('Offline Sync পরিকল্পনা',['ক্রম','নিয়ম','ব্যাখ্যা'],[8,42,110])
for i,x in enumerate(sync_rules,1): add_row(ws,[i,*x])

ws=make_sheet('User Role ও Permission',['ক্রম','Role','অনুমতির সীমা'],[8,36,110])
for i,x in enumerate(roles,1): add_row(ws,[i,*x])

ws=make_sheet('Roadmap',['ধাপ','যা তৈরি হবে','সমাপ্তির মানদণ্ড'],[34,92,72])
for x in phases: add_row(ws,list(x),46)

ws=make_sheet('সিদ্ধান্ত প্রয়োজন',['ক্রম','বিষয়','যা জানতে হবে'],[8,42,100])
for i,x in enumerate(decisions,1): add_row(ws,[i,*x])

for ws in wb.worksheets:
    ws.sheet_properties.pageSetUpPr.fitToPage=True; ws.page_setup.orientation='landscape'; ws.page_setup.fitToWidth=1; ws.page_setup.fitToHeight=0; ws.print_title_rows='1:1'

out=pathlib.Path.home()/'workspace/your_files/mobile-dealer-erp-plan/Mobile_Dealer_ERP_Plan.xlsx'
wb.save(out)
plan=pathlib.Path.home()/'workspace/mobile-dealer-erp/PLAN.md'
plan.write_text('# Mobile Dealer ERP Plan\n\nPython/FastAPI + PostgreSQL + PWA + Offline Sync. Detailed plan is in the Excel workbook.\n\nScreens: %d (Phase 1: %d)\n' % (len(S),sum(1 for x in S if x[3]==1)),encoding='utf-8')
print(out); print('screens',len(S),'phase1',sum(1 for x in S if x[3]==1),'tables',len(tables))
print(counts)
