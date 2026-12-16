# Mobile Dealer ERP — Supabase দিয়ে Online

## কাঠামো
- **Supabase** = PostgreSQL Database (আসল ডেটা এখানে থাকবে)
- **ERP App Server** = FastAPI প্রোগ্রাম, আলাদা Hosting লাগবে (Render/Railway/VPS)
- **Windows EXE / ফোনের PWA** = Offline চলবে, Online হলে Sync হবে

Supabase একা Website চালায় না; এটি Database। তাই দুটি অংশই লাগবে।

## ধাপ ১ — Supabase Project (মালিকের কাজ, ৫ মিনিট)
1. https://supabase.com → Start your project → GitHub/Google দিয়ে Sign up
2. New project → Name: `mobile-dealer-erp`
3. Database Password: শক্তিশালী Password দিন ও নিজের কাছে লিখে রাখুন (চ্যাটে পাঠাবেন না)
4. Region: **South Asia (Mumbai) ap-south-1**
5. Plan: Free দিয়ে শুরু (পরে Pro $25/মাস)
6. Create new project → ২ মিনিট অপেক্ষা

## ধাপ ২ — Connection তথ্য Atlas-কে দেওয়া
Project তৈরি হলে Settings → Database → Connection string (URI) দেখা যাবে।
Passwordসহ পুরো Connection String চ্যাটে নয়, Atlas-এর দেওয়া Secure Vault লিংকে দিন।

## ধাপ ৩ — Atlas যা করবে
1. বর্তমান Database-এর PostgreSQL Dump তৈরি (হয়ে গেছে: ৬০ Table, ২০,৪২৪ লাইন)
2. Supabase-এ Import ও Trial Balance মিলিয়ে যাচাই
3. ERP-কে PostgreSQL Runtime-এ চালু করে পরীক্ষা
4. App Hosting-এ Deploy, HTTPS ও Domain/Subdomain
5. ফোন ও PC থেকে Login পরীক্ষা, Backup ব্যবস্থা

## সতর্কতা
- Free Plan: ৫০০ MB, ১ সপ্তাহ নিষ্ক্রিয় থাকলে Pause, Backup নেই
- আসল ব্যবসা চালু হলে Pro ($25/মাস) বা নিজের VPS-এ যাওয়া উচিত
- Database Password কখনো চ্যাট/GitHub-এ রাখবেন না
