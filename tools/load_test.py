"""Load test for Mobile Dealer ERP local/online server.

Usage: python tools/load_test.py --url http://127.0.0.1:8000 --users 50 --requests 500
"""
import argparse, concurrent.futures, json, statistics, time, urllib.request

def call(url, token, path):
    start = time.time()
    req = urllib.request.Request(url + path, headers={"Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read()
            return path, resp.status, (time.time() - start) * 1000, len(body)
    except Exception as e:
        return path, str(e), (time.time() - start) * 1000, 0

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--users", type=int, default=50)
    ap.add_argument("--requests", type=int, default=500)
    ap.add_argument("--username", default="admin")
    ap.add_argument("--password", default="admin123")
    args = ap.parse_args()
    req = urllib.request.Request(args.url + "/api/login",
        data=json.dumps({"username": args.username, "password": args.password}).encode(),
        headers={"Content-Type": "application/json"})
    token = json.load(urllib.request.urlopen(req))["token"]
    paths = ["/api/dashboard", "/api/bootstrap", "/api/accounts/trial-balance",
             "/api/accounts/profit-loss", "/api/advanced/overview", "/api/detail/overview",
             "/api/reports-center/catalog", "/api/search?q=itel"]
    jobs = [paths[i % len(paths)] for i in range(args.requests)]
    start = time.time()
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.users) as pool:
        results = list(pool.map(lambda p: call(args.url, token, p), jobs))
    elapsed = time.time() - start
    ok = [r for r in results if r[1] == 200]
    times = sorted(r[2] for r in results)
    def pct(p): return times[min(int(len(times) * p / 100), len(times) - 1)]
    print(f"Requests: {len(results)}  Success: {len(ok)}  Failed: {len(results)-len(ok)}")
    print(f"Concurrent users: {args.users}  Total time: {elapsed:.2f}s  Throughput: {len(results)/elapsed:.1f} req/s")
    print(f"Response ms: avg {statistics.mean(times):.1f}  p50 {pct(50):.1f}  p95 {pct(95):.1f}  p99 {pct(99):.1f}  max {times[-1]:.1f}")
    by_path = {}
    for path, status, ms, size in results:
        by_path.setdefault(path, []).append(ms)
    for path, vals in sorted(by_path.items()):
        print(f"  {path:36} n={len(vals):4} avg={statistics.mean(vals):7.1f}ms max={max(vals):7.1f}ms")

if __name__ == "__main__":
    main()
