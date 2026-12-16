"""Mobile Dealer ERP - Windows desktop launcher.
Double-click the EXE: starts the ERP on this PC and opens it in the browser.
Data is stored in %APPDATA%\\MobileDealerERP\\erp.db (Windows) so updates
never overwrite business data.
"""
import os, sys, threading, time, webbrowser
from pathlib import Path

def data_dir():
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA", Path.home())) / "MobileDealerERP"
    else:
        base = Path.home() / ".mobile-dealer-erp"
    base.mkdir(parents=True, exist_ok=True)
    return base

os.environ.setdefault("ERP_DB", str(data_dir() / "erp.db"))
os.environ["ERP_DESKTOP"] = "1"
PORT = int(os.environ.get("ERP_PORT", "8765"))

def main():
    import uvicorn
    from app.main import app
    url = f"http://127.0.0.1:{PORT}"
    print("=" * 56)
    print("  Mobile Dealer ERP চলছে:", url)
    print("  Login: admin / admin123  (প্রথমবার ঢুকে Password বদলে নিন)")
    print("  বন্ধ করতে এই Window বন্ধ করুন।")
    print("=" * 56)
    threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")

if __name__ == "__main__":
    main()
