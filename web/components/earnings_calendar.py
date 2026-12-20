"""
Çok Kaynaklı & Crumb-Dayanıklı Bilanço Takvimi Motoru
=====================================================
Kaynak şelalesi (Waterfall):
  Yaklaşan bilanço tarihi:
    1) yfinance `tk.calendar`
    2) yfinance `tk.earnings_dates` (lxml kuruluysa)
    3) Nasdaq Resmi Earnings Calendar API (`api.nasdaq.com/api/calendar/earnings`, 15 gün önbellekli)
    4) Hiçbir kaynak erişilemediyse `verified=False, status="UNVERIFIED"` (asla sessizce "tehlike yok" dönmez)

  Geçmiş bilanço sürprizleri (Sell-the-News analizi):
    1) yfinance `tk.earnings_dates`
    2) Nasdaq Resmi Earnings Surprise API (`api.nasdaq.com/api/company/{sym}/earnings-surprise`)
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd
import requests
import yfinance as yf

_NASDAQ_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://www.nasdaq.com",
    "Referer": "https://www.nasdaq.com/",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
}

_CACHE_LOCK = threading.Lock()
_UPCOMING_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_SURPRISE_CACHE: dict[str, tuple[float, tuple[list[dict[str, Any]], str]]] = {}
_NASDAQ_MAP_CACHE: tuple[float, dict[str, str], int] = (0.0, {}, 0)

_UPCOMING_TTL_SEC = 4 * 3600       # 4 saat
_SURPRISE_TTL_SEC = 6 * 3600       # 6 saat
_NASDAQ_MAP_TTL_SEC = 6 * 3600     # 6 saat


def _is_us_ticker(symbol: str) -> bool:
    """Basit kontrol: .IS, .HK, .DE gibi yabancı borsa uzantıları Nasdaq API'de yer almaz."""
    s = (symbol or "").strip().upper()
    if not s or "." in s or s.startswith("^") or "=" in s:
        return False
    return True


def _http_get_json(url: str, timeout: float = 6.0) -> dict[str, Any] | None:
    """curl_cffi varsa Chrome parmak iziyle, yoksa standart requests ile 1 retry yaparak JSON çeker."""
    for attempt in range(2):
        try:
            from curl_cffi import requests as cf_requests
            r = cf_requests.get(url, headers=_NASDAQ_HEADERS, impersonate="chrome124", timeout=timeout)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
        try:
            r = requests.get(url, headers=_NASDAQ_HEADERS, timeout=timeout)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
        if attempt == 0:
            time.sleep(0.5)
    return None


def _safe_float(val: Any) -> float | None:
    if val is None:
        return None
    if isinstance(val, (int, float, np.number)):
        f = float(val)
        return f if np.isfinite(f) else None
    s = str(val).strip().replace("$", "").replace(",", "").replace("%", "")
    if not s or s.upper() in {"N/A", "NA", "NONE", "NULL", "-", "--"}:
        return None
    try:
        f = float(s)
        return f if np.isfinite(f) else None
    except ValueError:
        return None


def _extract_from_yf_calendar(tk: Any, today_d, max_days: int) -> tuple[bool, Any]:
    """(source_ok, target_date | None) döndürür."""
    try:
        cal = tk.calendar
        if not cal:
            return False, None
        edates = None
        if isinstance(cal, dict):
            edates = cal.get("Earnings Date")
        elif isinstance(cal, pd.DataFrame) and "Earnings Date" in cal.index:
            edates = list(cal.loc["Earnings Date"].values)
        if edates is None:
            return True, None
        if not isinstance(edates, (list, tuple, np.ndarray)):
            edates = [edates]
        candidates = []
        for item in edates:
            if item is None:
                continue
            try:
                td = item.date() if hasattr(item, "date") else pd.to_datetime(str(item)).date()
                diff = (td - today_d).days
                if -1 <= diff <= max_days:
                    candidates.append(td)
            except Exception:
                continue
        if candidates:
            return True, min(candidates, key=lambda d: (d - today_d).days)
        return True, None
    except Exception:
        return False, None


def _extract_from_yf_earnings_dates(tk: Any, today_d, max_days: int) -> tuple[bool, Any, pd.DataFrame | None]:
    """(source_ok, next_date | None, cleaned_df | None) döndürür."""
    try:
        ed_df = getattr(tk, "earnings_dates", None)
        if ed_df is None or ed_df.empty:
            return False, None, None
        idx_raw = pd.to_datetime(ed_df.index)
        if getattr(idx_raw, "tz", None) is not None:
            idx_dates = idx_raw.tz_convert("America/New_York").tz_localize(None).normalize()
        else:
            idx_dates = idx_raw.normalize()
        cleaned = ed_df.copy()
        cleaned.index = idx_dates
        fut_dates = [ts.date() for ts in cleaned.index if -1 <= (ts.date() - today_d).days <= max_days]
        next_d = min(fut_dates, key=lambda d: (d - today_d).days) if fut_dates else None
        return True, next_d, cleaned
    except Exception:
        return False, None, None


def _fetch_nasdaq_day_symbols(iso_date: str) -> tuple[bool, list[str]]:
    url = f"https://api.nasdaq.com/api/calendar/earnings?date={iso_date}"
    payload = _http_get_json(url, timeout=6.0)
    if not isinstance(payload, dict) or "data" not in payload:
        return False, []
    data = payload.get("data") or {}
    rows = data.get("rows") or []
    syms = [str(r.get("symbol", "")).strip().upper() for r in rows if r.get("symbol")]
    return True, syms


def _get_nasdaq_upcoming_map(horizon_days: int = 15) -> tuple[dict[str, str], int]:
    """
    Bugünden itibaren `horizon_days` takvim günü içindeki iş günlerini Nasdaq'tan paralel tarar.
    Dönüş: ({SYMBOL: 'YYYY-MM-DD'}, ok_day_count)
    """
    global _NASDAQ_MAP_CACHE
    now_ts = time.time()
    with _CACHE_LOCK:
        cached_ts, cached_map, cached_ok = _NASDAQ_MAP_CACHE
        if cached_ts > 0 and (now_ts - cached_ts) < _NASDAQ_MAP_TTL_SEC and cached_ok >= 5:
            return cached_map, cached_ok

    today_d = datetime.now().date()
    weekdays: list[str] = []
    for offset in range(0, horizon_days + 1):
        d = today_d + timedelta(days=offset)
        if d.weekday() < 5:  # Pzt-Cuma
            weekdays.append(d.isoformat())

    sym_to_date: dict[str, str] = {}
    ok_days = 0
    try:
        with ThreadPoolExecutor(max_workers=5) as ex:
            results = list(ex.map(_fetch_nasdaq_day_symbols, weekdays))
        for iso_date, (ok, syms) in zip(weekdays, results):
            if ok:
                ok_days += 1
                for s in syms:
                    # En yakın bilanço tarihini koru
                    if s not in sym_to_date:
                        sym_to_date[s] = iso_date
    except Exception:
        pass

    if ok_days >= 5:
        with _CACHE_LOCK:
            _NASDAQ_MAP_CACHE = (now_ts, sym_to_date, ok_days)
    return sym_to_date, ok_days


def get_upcoming_earnings(symbol: str, tk: Any = None, max_days: int = 120) -> dict[str, Any]:
    """
    Hissenin yaklaşan bilanço tarihini çok kaynaklı olarak doğrular.
    Kaynakların tamamı erişilemezse verified=False, status='UNVERIFIED' döner.
    """
    sym = (symbol or "").strip().upper()
    now_ts = time.time()
    with _CACHE_LOCK:
        cached = _UPCOMING_CACHE.get(sym)
        if cached and (now_ts - cached[0]) < _UPCOMING_TTL_SEC:
            return dict(cached[1])

    today_d = datetime.now().date()
    if tk is None and sym:
        try:
            tk = yf.Ticker(sym)
        except Exception:
            tk = None

    any_verified = False

    # 1. yfinance calendar
    if tk is not None:
        cal_ok, cal_date = _extract_from_yf_calendar(tk, today_d, max_days)
        if cal_date is not None:
            res = {
                "symbol": sym,
                "days_to_earnings": int((cal_date - today_d).days),
                "next_earnings_date": cal_date.strftime("%d.%m.%Y"),
                "next_earnings_iso": cal_date.isoformat(),
                "verified": True,
                "source": "yfinance_calendar",
                "status": "FOUND",
            }
            with _CACHE_LOCK:
                _UPCOMING_CACHE[sym] = (now_ts, res)
            return dict(res)
        if cal_ok:
            any_verified = True

    # 2. yfinance earnings_dates
    if tk is not None:
        ed_ok, ed_date, _ = _extract_from_yf_earnings_dates(tk, today_d, max_days)
        if ed_date is not None:
            res = {
                "symbol": sym,
                "days_to_earnings": int((ed_date - today_d).days),
                "next_earnings_date": ed_date.strftime("%d.%m.%Y"),
                "next_earnings_iso": ed_date.isoformat(),
                "verified": True,
                "source": "yfinance_earnings_dates",
                "status": "FOUND",
            }
            with _CACHE_LOCK:
                _UPCOMING_CACHE[sym] = (now_ts, res)
            return dict(res)
        if ed_ok:
            any_verified = True

    # 3. Nasdaq Resmi Calendar API (ABD hisseleri için 15 günlük pencere)
    if _is_us_ticker(sym):
        nq_map, ok_days = _get_nasdaq_upcoming_map(horizon_days=15)
        if sym in nq_map:
            nq_d = datetime.strptime(nq_map[sym], "%Y-%m-%d").date()
            try:
                from web.components.system_health import record_health_event
                record_health_event("earnings_calendar", "DEGRADED", "yfinance yerine Nasdaq yedeği kullanıldı", source="nasdaq_calendar", symbol=sym)
            except Exception:
                pass
            res = {
                "symbol": sym,
                "days_to_earnings": int((nq_d - today_d).days),
                "next_earnings_date": nq_d.strftime("%d.%m.%Y"),
                "next_earnings_iso": nq_d.isoformat(),
                "verified": True,
                "source": "nasdaq_calendar",
                "status": "FOUND",
            }
            with _CACHE_LOCK:
                _UPCOMING_CACHE[sym] = (now_ts, res)
            return dict(res)
        if ok_days >= 5:
            res = {
                "symbol": sym,
                "days_to_earnings": None,
                "next_earnings_date": None,
                "next_earnings_iso": None,
                "verified": True,
                "source": "nasdaq_calendar",
                "status": "NO_NEAR_EARNINGS",
            }
            with _CACHE_LOCK:
                _UPCOMING_CACHE[sym] = (now_ts, res)
            return dict(res)

    if any_verified:
        res = {
            "symbol": sym,
            "days_to_earnings": None,
            "next_earnings_date": None,
            "next_earnings_iso": None,
            "verified": True,
            "source": "yfinance_calendar",
            "status": "NO_NEAR_EARNINGS",
        }
        with _CACHE_LOCK:
            _UPCOMING_CACHE[sym] = (now_ts, res)
        return dict(res)

    # 4. Hiçbir kaynak doğrulanamadı — dürüst UNVERIFIED bayrağı + kara kutu kaydı
    try:
        from web.components.system_health import record_health_event
        record_health_event(
            "earnings_calendar",
            "UNVERIFIED",
            "Hiçbir bilanço kaynağı (yfinance / Nasdaq) yanıt vermedi",
            source="all_failed",
            symbol=sym,
        )
    except Exception:
        pass
    res = {
        "symbol": sym,
        "days_to_earnings": None,
        "next_earnings_date": None,
        "next_earnings_iso": None,
        "verified": False,
        "source": "unverified",
        "status": "UNVERIFIED",
    }
    return dict(res)


def _fetch_nasdaq_surprises(symbol: str, limit: int = 8) -> list[dict[str, Any]]:
    url = f"https://api.nasdaq.com/api/company/{symbol}/earnings-surprise"
    payload = _http_get_json(url, timeout=6.0)
    if not isinstance(payload, dict):
        return []
    rows = (((payload.get("data") or {}).get("earningsSurpriseTable") or {}).get("rows")) or []
    today_ts = pd.Timestamp(datetime.now().date())
    parsed: list[dict[str, Any]] = []
    for r in rows:
        dt_str = r.get("dateReported")
        if not dt_str:
            continue
        try:
            dt_ts = pd.to_datetime(str(dt_str)).normalize()
        except Exception:
            continue
        if dt_ts >= today_ts + pd.Timedelta(days=1):
            continue
        parsed.append({
            "date": dt_ts,
            "eps_estimate": _safe_float(r.get("consensusForecast")),
            "reported_eps": _safe_float(r.get("eps")),
            "surprise_pct": _safe_float(r.get("percentageSurprise")),
        })
    parsed.sort(key=lambda x: x["date"], reverse=True)
    return parsed[:limit]


def get_historical_earnings_surprises(
    symbol: str,
    tk: Any = None,
    limit: int = 8,
) -> tuple[list[dict[str, Any]], str]:
    """
    Hissenin geçmiş bilanço tarihlerini ve EPS sürprizlerini döndürür.
    Dönüş: (records, source) — source: 'yfinance_earnings_dates' | 'nasdaq_surprise' | 'none'
    """
    sym = (symbol or "").strip().upper()
    now_ts = time.time()
    with _CACHE_LOCK:
        cached = _SURPRISE_CACHE.get(sym)
        if cached and (now_ts - cached[0]) < _SURPRISE_TTL_SEC:
            return list(cached[1][0])[:limit], cached[1][1]

    today_d = datetime.now().date()
    today_ts = pd.Timestamp(today_d)
    if tk is None and sym:
        try:
            tk = yf.Ticker(sym)
        except Exception:
            tk = None

    # 1. yfinance earnings_dates
    if tk is not None:
        _, _, cleaned = _extract_from_yf_earnings_dates(tk, today_d, max_days=120)
        if cleaned is not None and not cleaned.empty:
            past_ed = cleaned[cleaned.index < today_ts].sort_index(ascending=False).head(limit)
            records: list[dict[str, Any]] = []
            for dt_idx, erow in past_ed.iterrows():
                records.append({
                    "date": pd.Timestamp(dt_idx).normalize(),
                    "eps_estimate": _safe_float(erow.get("EPS Estimate")),
                    "reported_eps": _safe_float(erow.get("Reported EPS")),
                    "surprise_pct": _safe_float(erow.get("Surprise(%)")),
                })
            if records:
                with _CACHE_LOCK:
                    _SURPRISE_CACHE[sym] = (now_ts, (records, "yfinance_earnings_dates"))
                return list(records), "yfinance_earnings_dates"

    # 2. Nasdaq Earnings Surprise API (ABD hisseleri)
    if _is_us_ticker(sym):
        nq_records = _fetch_nasdaq_surprises(sym, limit=limit)
        if nq_records:
            with _CACHE_LOCK:
                _SURPRISE_CACHE[sym] = (now_ts, (nq_records, "nasdaq_surprise"))
            return list(nq_records), "nasdaq_surprise"

    return [], "none"


def clear_earnings_caches() -> None:
    """Testler veya manuel yenileme için tüm bilanço önbelleklerini temizler."""
    global _NASDAQ_MAP_CACHE
    with _CACHE_LOCK:
        _UPCOMING_CACHE.clear()
        _SURPRISE_CACHE.clear()
        _NASDAQ_MAP_CACHE = (0.0, {}, 0)
