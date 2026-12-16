#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [ ! -f .env ]; then echo ".env ফাইল নেই। .env.example থেকে তৈরি করুন।"; exit 1; fi
docker compose up -d --build
echo "চালু হচ্ছে…"
for i in $(seq 1 30); do
  if docker compose exec -T app python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health')" 2>/dev/null; then
    echo "ERP চালু হয়েছে। ব্রাউজারে https://$(grep '^DOMAIN=' .env | cut -d= -f2) খুলুন।"
    exit 0
  fi
  sleep 2
done
echo "Health check ব্যর্থ। লগ দেখুন: docker compose logs"
exit 1
