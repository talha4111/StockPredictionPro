"""
StockPredictionPro — Merkezi Sistem Sağlığı, Kara Kutu & Self-Healing Katmanı
=============================================================================
1. Sessiz hata yutmayı bitirir: kritik her hata / yedek geçişi bellek içi halka tampona
   ve rotasyonlu `web/data/system_health_events.jsonl` kara kutusuna kaydedilir.
2. `resilient_call()`: Geçici ağ/429/401 hatalarında üstel beklemeli retry + otomatik
   yedek kaynak (fallback) geçişi uygular (`OK` / `DEGRADED` / `ERROR`).
3. `assess_scan_freshness()`: İş günü bazlı bayat veri tespiti (`FRESH` / `STALE` / `MISSING`).
4. `send_ops_alert()`: Telegram üzerinden anlık arıza / ölü adam şalteri bildirimi gönderir.
5. Streamlit yardımcıları: `render_stale_data_banner()` ve `render_sidebar_health_widget()`.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import traceback
from collections import deque
from datetime import date, datetime, timezone
from typing import Any, Callable, Sequence

import numpy as np
import requests

_logger = logging.getLogger("stockpredictionpro.health")

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_DATA_DIR = os.path.join(_PROJECT_ROOT, "web", "data")
HEALTH_LOG_PATH = os.path.join(_DATA_DIR, "system_health_events.jsonl")
_DIP_CFG_PATH = os.path.join(_DATA_DIR, "dip_hunter_config.json")

_MAX_IN_MEMORY_EVENTS = 120
_MAX_LOG_LINES = 500
_LOCK = threading.Lock()
_COMPONENT_STATE: dict[str, dict[str, Any]] = {}
_RECENT_EVENTS: deque[dict[str, Any]] = deque(maxlen=_MAX_IN_MEMORY_EVENTS)
_VALID_STATUSES = {"OK", "DEGRADED", "UNVERIFIED", "ERROR"}


def _persist_event_jsonl(event: dict[str, Any]) -> None:
    """Kara kutuya JSONL satırı yazar; dosya büyürse son `_MAX_LOG_LINES` satırı tutar."""
    try:
        os.makedirs(_DATA_DIR, exist_ok=True)
        with open(HEALTH_LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")
        if os.path.getsize(HEALTH_LOG_PATH) > 180_000:
            with open(HEALTH_LOG_PATH, "r", encoding="utf-8") as f:
                lines = f.readlines()[-_MAX_LOG_LINES:]
            with open(HEALTH_LOG_PATH, "w", encoding="utf-8") as f:
                f.writelines(lines)
    except Exception:
        pass


def record_health_event(
    component: str,
    status: str,
    message: str = "",
    source: str = "",
    error: Exception | str | None = None,
    symbol: str = "",
    persist: bool = True,
) -> dict[str, Any]:
    """Bileşen sağlık olayını kara kutuya ve bileşen durum tablosuna işler."""
    st_norm = (status or "ERROR").strip().upper()
    if st_norm not in _VALID_STATUSES:
        st_norm = "ERROR"

    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    err_type = type(error).__name__ if isinstance(error, Exception) else ("" if error is None else "Error")
    err_detail = str(error)[:240] if error is not None else ""
    msg = (message or err_detail or st_norm).strip()[:280]

    event: dict[str, Any] = {
        "ts": now_iso,
        "component": str(component or "unknown"),
        "status": st_norm,
        "source": str(source or ""),
        "symbol": str(symbol or "").upper(),
        "message": msg,
        "error_type": err_type,
    }
    if isinstance(error, Exception):
        tb_str = traceback.format_exc()
        if tb_str and "NoneType: None" not in tb_str:
            event["traceback_tail"] = tb_str[-450:]

    with _LOCK:
        prev = _COMPONENT_STATE.get(event["component"], {})
        consec = 0 if st_norm == "OK" else (int(prev.get("consecutive_failures", 0)) + 1)
        _COMPONENT_STATE[event["component"]] = {
            "component": event["component"],
            "last_status": st_norm,
            "last_source": event["source"] or prev.get("last_source", ""),
            "last_message": msg,
            "last_symbol": event["symbol"],
            "last_ok_at": now_iso if st_norm == "OK" else prev.get("last_ok_at"),
            "last_error_at": now_iso if st_norm in {"UNVERIFIED", "ERROR"} else prev.get("last_error_at"),
            "consecutive_failures": consec,
            "updated_at": now_iso,
        }
        # Başarılı OK olaylarını kara kutu dosyasına boğmamak için yalnızca geçişlerde veya sorunlarda yaz
        should_persist = persist and (st_norm != "OK" or prev.get("last_status") not in (None, "OK"))
        if should_persist:
            _RECENT_EVENTS.appendleft(event)

    if st_norm == "ERROR":
        _logger.error("[%s] %s (%s) %s", event["component"], msg, event["source"], event["symbol"])
    elif st_norm in {"DEGRADED", "UNVERIFIED"}:
        _logger.warning("[%s] %s (%s) %s", event["component"], msg, event["source"], event["symbol"])

    if should_persist:
        _persist_event_jsonl(event)
    return event


def resilient_call(
    component: str,
    primary_fn: Callable[[], Any],
    fallbacks: Sequence[tuple[str, Callable[[], Any]]] = (),
    retries: int = 2,
    base_delay: float = 0.6,
    symbol: str = "",
    primary_source: str = "primary",
) -> tuple[Any, str, str]:
    """
    Birincil çağrıyı üstel beklemeli retry ile dener; başarısız olursa yedek kaynaklara geçer.
    Dönüş: (sonuc, kullanilan_kaynak, durum: 'OK' | 'DEGRADED' | 'ERROR')
    """
    last_exc: Exception | None = None
    attempts = max(1, int(retries))
    for attempt in range(attempts):
        try:
            result = primary_fn()
            if result is not None:
                record_health_event(component, "OK", "Birincil kaynak başarılı", source=primary_source, symbol=symbol)
                return result, primary_source, "OK"
            last_exc = RuntimeError(f"{primary_source} boş yanıt döndürdü")
        except Exception as exc:
            last_exc = exc
        if attempt + 1 < attempts and base_delay > 0:
            time.sleep(base_delay * (2 ** attempt))

    for fb_name, fb_fn in fallbacks:
        try:
            fb_res = fb_fn()
            if fb_res is not None:
                record_health_event(
                    component,
                    "DEGRADED",
                    f"{primary_source} başarısız ({type(last_exc).__name__ if last_exc else 'empty'}); {fb_name} yedeği kullanıldı",
                    source=fb_name,
                    symbol=symbol,
                )
                return fb_res, fb_name, "DEGRADED"
        except Exception as fb_exc:
            last_exc = fb_exc

    record_health_event(
        component,
        "ERROR",
        f"Birincil ve tüm yedek kaynaklar başarısız: {last_exc}",
        source="all_failed",
        error=last_exc,
        symbol=symbol,
    )
    return None, "failed", "ERROR"


def assess_scan_freshness(
    as_of_date: str | None,
    max_business_days: int = 3,
    today: date | None = None,
) -> dict[str, Any]:
    """Son piyasa taramasının iş günü bazlı tazeliğini değerlendirir."""
    if not as_of_date:
        return {
            "status": "MISSING",
            "as_of_date": None,
            "business_days_old": None,
            "calendar_days_old": None,
            "message": "Piyasa tarama tarihi bulunamadı (veri eksik).",
        }
    try:
        scan_d = datetime.strptime(str(as_of_date)[:10], "%Y-%m-%d").date()
    except Exception:
        return {
            "status": "MISSING",
            "as_of_date": str(as_of_date),
            "business_days_old": None,
            "calendar_days_old": None,
            "message": f"Geçersiz tarama tarihi biçimi: {as_of_date}",
        }

    ref_d = today or datetime.now(timezone.utc).date()
    cal_days = (ref_d - scan_d).days
    if cal_days < 0:
        return {
            "status": "FRESH",
            "as_of_date": scan_d.isoformat(),
            "business_days_old": 0,
            "calendar_days_old": cal_days,
            "message": f"Son tarama: {scan_d.isoformat()}",
        }
    bus_days = int(np.busday_count(scan_d.isoformat(), ref_d.isoformat()))
    if bus_days > int(max_business_days):
        return {
            "status": "STALE",
            "as_of_date": scan_d.isoformat(),
            "business_days_old": bus_days,
            "calendar_days_old": cal_days,
            "message": (
                f"Son otomatik piyasa taraması {scan_d.isoformat()} tarihli "
                f"({bus_days} iş günü / {cal_days} takvim günü eski)!"
            ),
        }
    return {
        "status": "FRESH",
        "as_of_date": scan_d.isoformat(),
        "business_days_old": bus_days,
        "calendar_days_old": cal_days,
        "message": f"Tarama güncel ({scan_d.isoformat()}, {bus_days} iş günü önce).",
    }


def _resolve_telegram_creds() -> tuple[str, str]:
    tok = (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
    cid = (os.getenv("TELEGRAM_CHAT_ID") or "").strip()
    if tok and cid:
        return tok, cid
    try:
        import streamlit as st
        sec = getattr(st, "secrets", None)
        if sec is not None:
            tok = tok or str(sec.get("TELEGRAM_BOT_TOKEN", "") or "").strip()
            cid = cid or str(sec.get("TELEGRAM_CHAT_ID", "") or "").strip()
            if tok and cid:
                return tok, cid
    except Exception:
        pass
    if os.path.exists(_DIP_CFG_PATH):
        try:
            with open(_DIP_CFG_PATH, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            tok = tok or str(cfg.get("telegram_bot_token", "") or "").strip()
            cid = cid or str(cfg.get("telegram_chat_id", "") or "").strip()
        except Exception:
            pass
    return tok, cid


def send_ops_alert(title: str, body: str, severity: str = "ERROR") -> tuple[bool, str]:
    """Operasyon / arıza bildirimini Telegram üzerinden gönderir."""
    tok, cid = _resolve_telegram_creds()
    if not tok or not cid:
        return False, "Telegram kimlik bilgileri tanımlı değil"
    icon = "🚨" if severity.upper() == "ERROR" else ("⚠️" if severity.upper() in {"WARN", "WARNING", "STALE", "UNVERIFIED"} else "ℹ️")
    text = f"{icon} *[StockPredictionPro — {severity.upper()}]*\n*{title}*\n\n{body}"[:3900]
    try:
        resp = requests.post(
            f"https://api.telegram.org/bot{tok}/sendMessage",
            json={"chat_id": cid, "text": text, "parse_mode": "Markdown", "disable_web_page_preview": True},
            timeout=10,
        )
        if resp.status_code == 200:
            return True, "OK"
        # Markdown parse hatasında düz metin tekrar dene
        resp2 = requests.post(
            f"https://api.telegram.org/bot{tok}/sendMessage",
            json={"chat_id": cid, "text": text.replace("*", ""), "disable_web_page_preview": True},
            timeout=10,
        )
        if resp2.status_code == 200:
            return True, "OK"
        return False, f"HTTP {resp2.status_code}"
    except Exception as exc:
        return False, f"{type(exc).__name__}: {str(exc)[:120]}"


def get_health_summary() -> dict[str, Any]:
    """Tüm bileşenlerin güncel sağlık özetini ve son kara kutu kayıtlarını döndürür."""
    with _LOCK:
        components = dict(_COMPONENT_STATE)
        events = list(_RECENT_EVENTS)

    statuses = [c.get("last_status", "OK") for c in components.values()]
    if "ERROR" in statuses or "UNVERIFIED" in statuses:
        overall = "ERROR"
    elif "DEGRADED" in statuses:
        overall = "DEGRADED"
    else:
        overall = "OK"

    return {
        "overall": overall,
        "component_count": len(components),
        "components": components,
        "recent_events": events[:20],
    }


def clear_health_state() -> None:
    """Testler için bellek içi sağlık durumunu temizler."""
    with _LOCK:
        _COMPONENT_STATE.clear()
        _RECENT_EVENTS.clear()


def render_stale_data_banner(max_business_days: int = 3) -> None:
    """Uzak/yerel piyasa tarama verisi bayatsa Streamlit sayfasının tepesinde uyarı şeridi gösterir."""
    try:
        import streamlit as st
        from web.components.scan_data import load_latest_scan, load_remote_metadata

        as_of = None
        meta = load_remote_metadata()
        if isinstance(meta, dict) and meta.get("as_of_date"):
            as_of = meta.get("as_of_date")
        else:
            df_scan, _ = load_latest_scan()
            if df_scan is not None and not df_scan.empty and "Tarama Tarihi" in df_scan.columns:
                as_of = str(df_scan["Tarama Tarihi"].iloc[0])

        freshness = assess_scan_freshness(as_of, max_business_days=max_business_days)
        if freshness["status"] == "STALE":
            st.warning(
                f"🚨 **Bayat Tarama Verisi Uyarısı:** {freshness['message']} "
                f"GitHub Actions `Otomatik Piyasa Taramasi` akışını ve Telegram arıza kayıtlarını kontrol edin."
            )
            record_health_event(
                "market_scan_data",
                "UNVERIFIED",
                freshness["message"],
                source="scan_data",
            )
    except Exception:
        pass


def render_sidebar_health_widget(is_admin: bool = False) -> None:
    """Kenar çubuğunda kompakt canlı sistem sağlığı rozeti (admin için detaylı kara kutu)."""
    try:
        import streamlit as st

        summary = get_health_summary()
        overall = summary["overall"]
        badge_txt = {
            "OK": "🟢 Sistem Sağlığı: Normal",
            "DEGRADED": "🟡 Sistem Sağlığı: Yedek Kaynak",
            "ERROR": "🔴 Sistem Sağlığı: Uyarı Var",
        }.get(overall, "⚪ Sistem Sağlığı")

        if not is_admin:
            st.caption(badge_txt)
            return

        with st.expander(badge_txt, expanded=(overall == "ERROR")):
            comps = summary.get("components") or {}
            if not comps:
                st.caption("Henüz kritik olay/yedek geçişi kaydedilmedi.")
            else:
                for name, info in sorted(comps.items()):
                    st_icon = {"OK": "🟢", "DEGRADED": "🟡", "UNVERIFIED": "🟠", "ERROR": "🔴"}.get(info["last_status"], "⚪")
                    st.caption(f"{st_icon} **{name}** · `{info['last_status']}` ({info.get('last_source') or '-'})")
            events = summary.get("recent_events") or []
            if events:
                st.divider()
                st.caption("**Son Kara Kutu Kayıtları:**")
                for ev in events[:5]:
                    st.caption(f"• `{ev['ts'][11:19]}` **{ev['component']}**: {ev['message'][:90]}")
    except Exception:
        pass
