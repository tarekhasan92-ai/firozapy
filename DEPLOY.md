# Mobile Dealer ERP — Online Deployment নির্দেশিকা

## যা লাগবে
1. একটি VPS Server (কমপক্ষে 2 GB RAM; 4 GB হলে ভালো)
2. একটি Domain বা Subdomain, যেমন `erp.yourshop.com`
3. Server কেনার জন্য আন্তর্জাতিক কার্ড/PayPal (Provider অনুযায়ী)

## ধাপ ১: Domain-এর DNS
Domain-এর DNS-এ একটি **A Record** দিন:
- Name: `erp` (অথবা পুরো Domain ব্যবহার করলে `@`)
- Value: Server-এর IPv4 ঠিকানা
- TTL: Auto / 3600

## ধাপ ২: Server-এ Docker বসানো (Ubuntu)
```bash
curl -fsSL https://get.docker.com | sh
```

## ধাপ ৩: ERP আপলোড ও সেটিং
Deployment ZIP Server-এ তুলে খুলুন, তারপর:
```bash
cp .env.example .env
nano .env
```
`.env`-এ নিজের Domain ও শক্তিশালী Admin Password বসান।

## ধাপ ৪: চালু করা
```bash
bash deploy/deploy.sh
```
Caddy নিজে নিজে HTTPS Certificate নেবে। তারপর ব্রাউজারে
`https://আপনার-domain` খুলে Login করুন। ফোনে "Add to Home Screen"
করলে App-এর মতো চলবে এবং ক্যামেরা IMEI Scan-ও কাজ করবে।

## ধাপ ৫: itel-এর আসল ডেটা তোলা
Troyee CSV ফোল্ডার Server-এ তুলে:
```bash
docker compose cp itel-troyee app:/tmp/itel-troyee
docker compose exec app python tools/import_troyee_itel.py /tmp/itel-troyee
```

## Backup
প্রতিদিন Backup নিতে Server-এ Cron বসান:
```bash
crontab -e
# নিচের লাইন যোগ করুন (প্রতিদিন রাত ২টায়):
0 2 * * * cd /path/to/mobile-dealer-erp && bash deploy/backup.sh >> backups/backup.log 2>&1
```
Backup ফাইল মাঝে মাঝে নিজের কম্পিউটার/Drive-এ নামিয়ে রাখুন।
শুধু Server-এ Backup থাকলে Server নষ্ট হলে Backup-ও যাবে।

## আপডেট
নতুন সংস্করণের ফাইল বসিয়ে আবার `bash deploy/deploy.sh` চালান।
ডেটাবেস Docker Volume-এ থাকে, আপডেটে মুছবে না।

## নিরাপত্তা
- Admin Password শক্তিশালী রাখুন, কারো সঙ্গে ভাগ করবেন না।
- প্রতিটি কর্মচারীর আলাদা User তৈরি করুন।
- Server-এর SSH Password-এর বদলে SSH Key ব্যবহার করুন।
- Provider-এর Firewall-এ শুধু 22, 80 ও 443 Port খোলা রাখুন।
