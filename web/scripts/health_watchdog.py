"""
Ölü Adam Şalteri (Dead-Man's Switch) & Canlı Veri Kaynağı Sağlık Nöbetçisi
=========================================================================
Hafta içi her sabah çalışır:
  1. Uzak `scan-data` piyasa taramasının yaşını kontrol eder (> 3 iş günü = STALE alarmı!)
  2. CBOE Resmi VIX CSV ucunu test eder
  3. Crumb'sız Yahoo v8 Chart (SPY) ucunu test eder
  4. Nasdaq Resmi Earnings Surprise API (MU) ucunu test eder
  5. Google News RSS (NVDA) ucunu test eder

Herhangi bir kritik kontrol FAIL veya STALE ise Telegram'a anında acil durum raporu gönderir
ve non-zero çıkış kodu (1) döndürür.
"""
from __future__ import annotations

import argparse
import os
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any

import requests

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from web.components.system_health import assess_scan_freshness, send_ops_alert

REMOTE_SCAN_URL = (
    "https://raw.githubusercontent.com/talha4111/StockPredictionPro/scan-data/web/data/piyasa_tarama_son.json"
)


def _check_scan_data(max_business_days: int = 3) -> dict[str, Any]:
    try:
        r = requests.get(REMOTE_SCAN_URL, timeout=10)
        if r.status_code != 200:
            return {"name": "scan-data tazeliği", "status": "FAIL", "detail": f"HTTP {r.status_code}"}
        payload = r.json()
        as_of = payload.get("as_of_date")
        count = int(payload.get("count") or 0)
        fresh = assess_scan_freshness(as_of, max_business_days=max_business_days)
        if fresh["status"] != "FRESH":
            return {"name": "scan-data tazeliği", "status": "STALE", "detail": fresh["message"]}
        if count < 50:
            return {"name": "scan-data tazeliği", "status": "FAIL", "detail": f"Eksik hisse sayısı: {count}"}
        return {"name": "scan-data tazeliği", "status": "OK", "detail": f"{as_of} ({count} hisse, {fresh['business_days_old']} iş günü)"}
    except Exception as exc:
        return {"name": "scan-data tazeliği", "status": "FAIL", "detail": f"{type(exc).__name__}: {str(exc)[:100]}"}


def _check_cboe_vix() -> dict[str, Any]:
    try:
        r = requests.get(
            "https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv",
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=10,
        )
        lines = [ln for ln in r.text.strip().splitlines() if ln]
        if r.status_code != 200 or len(lines) < 10:
            return {"name": "CBOE VIX CSV", "status": "FAIL", "detail": f"HTTP {r.status_code}, lines={len(lines)}"}
        last_date_raw = lines[-1].split(",")[0].strip()
        return {"name": "CBOE VIX CSV", "status": "OK", "detail": f"HTTP 200, son kayıt {last_date_raw}"}
    except Exception as exc:
        return {"name": "CBOE VIX CSV", "status": "FAIL", "detail": f"{type(exc).__name__}: {str(exc)[:100]}"}


def _check_yahoo_v8() -> dict[str, Any]:
    try:
        url = "https://query1.finance.yahoo.com/v8/finance/chart/SPY?range=5d&interval=1d"
        hdr = {"User-Agent": "Mozilla/5.0"}
        try:
            from curl_cffi import requests as cf_req
            r = cf_req.get(url, headers=hdr, impersonate="chrome124", timeout=10)
        except Exception:
            r = requests.get(url, headers=hdr, timeout=10)
        if r.status_code != 200:
            return {"name": "Yahoo v8 Chart (SPY)", "status": "FAIL", "detail": f"HTTP {r.status_code}"}
        results = (r.json().get("chart") or {}).get("result") or []
        ts = results[0].get("timestamp") if results else []
        if not ts:
            return {"name": "Yahoo v8 Chart (SPY)", "status": "FAIL", "detail": "timestamp boş"}
        return {"name": "Yahoo v8 Chart (SPY)", "status": "OK", "detail": f"HTTP 200, {len(ts)} bar"}
    except Exception as exc:
        return {"name": "Yahoo v8 Chart (SPY)", "status": "FAIL", "detail": f"{type(exc).__name__}: {str(exc)[:100]}"}


def _check_nasdaq_earnings() -> dict[str, Any]:
    try:
        url = "https://api.nasdaq.com/api/company/MU/earnings-surprise"
        hdr = {
            "Accept": "application/json",
            "Origin": "https://www.nasdaq.com",
            "Referer": "https://www.nasdaq.com/",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0 Safari/537.36",
        }
        try:
            from curl_cffi import requests as cf_req
            r = cf_req.get(url, headers=hdr, impersonate="chrome124", timeout=10)
        except Exception:
            r = requests.get(url, headers=hdr, timeout=10)
        if r.status_code != 200:
            return {"name": "Nasdaq Earnings API", "status": "FAIL", "detail": f"HTTP {r.status_code}"}
        rows = (((r.json().get("data") or {}).get("earningsSurpriseTable") or {}).get("rows")) or []
        if not rows:
            return {"name": "Nasdaq Earnings API", "status": "FAIL", "detail": "surprise satırı boş"}
        return {"name": "Nasdaq Earnings API", "status": "OK", "detail": f"HTTP 200, {len(rows)} çeyrek"}
    except Exception as exc:
        return {"name": "Nasdaq Earnings API", "status": "FAIL", "detail": f"{type(exc).__name__}: {str(exc)[:100]}"}


def _check_google_news_rss() -> dict[str, Any]:
    try:
        r = requests.get(
            "https://news.google.com/rss/search",
            params={"q": '"nvidia" stock when:7d', "hl": "en-US", "gl": "US", "ceid": "US:en"},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=10,
        )
        if r.status_code != 200:
            return {"name": "Google News RSS", "status": "FAIL", "detail": f"HTTP {r.status_code}"}
        root = ET.fromstring(r.content)
        count = len(root.findall(".//item"))
        return {"name": "Google News RSS", "status": "OK", "detail": f"HTTP 200, {count} başlık"}
    except Exception as exc:
        return {"name": "Google News RSS", "status": "FAIL", "detail": f"{type(exc).__name__}: {str(exc)[:100]}"}


def run_health_checks(max_business_days: int = 3) -> dict[str, Any]:
    checks = [
        _check_scan_data(max_business_days=max_business_days),
        _check_cboe_vix(),
        _check_yahoo_v8(),
        _check_nasdaq_earnings(),
        _check_google_news_rss(),
    ]
    failed = [c for c in checks if c["status"] != "OK"]
    return {
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "ok": len(failed) == 0,
        "checks": checks,
        "failed": failed,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="StockPredictionPro Health Watchdog")
    parser.add_argument("--no-telegram", action="store_true", help="Telegram bildirimi gönderme")
    parser.add_argument("--max-bdays", type=int, default=3, help="İzin verilen maksimum tarama yaşı (iş günü)")
    args = parser.parse_args()

    report = run_health_checks(max_business_days=args.max_bdays)
    print(f"=== StockPredictionPro Sağlık Nöbetçisi ({report['checked_at']}) ===")
    for c in report["checks"]:
        icon = "🟢" if c["status"] == "OK" else ("🟠" if c["status"] == "STALE" else "🔴")
        print(f"  {icon} {c['name']:<24} | {c['status']:<5} | {c['detail']}")

    if not report["ok"]:
        lines = [f"• {c['name']}: {c['status']} — {c['detail']}" for c in report["failed"]]
        body = "\n".join(lines)
        if not args.no_telegram:
            ok_tg, tg_msg = send_ops_alert("Veri Tazeliği / Kaynak Arızası Tespit Edildi", body, severity="ERROR")
            print(f"Telegram alarm durumu: {ok_tg} ({tg_msg})")
        return 1
    print("Tüm kritik sağlık kontrolleri BAŞARILI.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
