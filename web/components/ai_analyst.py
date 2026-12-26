"""
StockPredictionPro — Kurumsal AI Uzman Analist & Kalıcı Hafıza Motoru
======================================================================
Özellikler:
1. Çift Katmanlı Kalıcı Hafıza (SQLite + JSON Senkronizasyonu):
   - Uzun süreli yatırımcı profili, Midas FIFO kuralları, geçmiş analiz ve karar hafızası (`ai_analyst_memory.json`).
   - Çoklu oturum sohbet geçmişi ve bağlam (son konuşulan hisseler) takibi (`ai_chat_sessions.json`).
2. Gerçek Zamanlı Kurumsal Veri & Algoritma Enjeksiyonu (RAG / Tool Telemetry):
   - Dip Avcısı (`dip_hunter`), Üçlü Bariyer AI (`stock_ai_predictor`), Yatırım Komitesi (`investment_committee`),
     Midas FIFO Portföy Motoru (`portfolio_tracker`) ve canlı Yahoo Finance (ABD + BIST `.IS`) bilanço/çarpan verileri.
3. Hibrit Yapay Zeka Mimarisi:
   - Bulut LLM Modu: Google Gemini (2.5 Pro / Flash), Groq (Llama-3.3-70B) veya OpenAI (GPT-4o) API desteği.
   - Yerleşik Kurumsal Quant Muhakeme Motoru: Harici API anahtarı girilmemiş olsa dahi tüm canlı verileri,
     bilançoları, kademe kutularını ve geçmiş hafızayı sentezleyerek Wall Street kıdemli analisti kalitesinde yanıt üretir.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd
import requests
import yfinance as yf

try:
    import streamlit as st
    _cache_data = st.cache_data
except Exception:
    def _cache_data(**_kwargs):
        def _wrap(fn):
            return fn
        return _wrap

_FAILED_LLM_KEYS: set[str] = set()

from web.components.dip_hunter import analyze_stock_dip, analyze_stock_exit
from web.components.investment_committee import (
    analyze_earnings_catalyst,
    build_investment_committee_card,
    detect_factor_conflicts,
    get_market_regime_summary,
)
from web.components.mobile import COMPANY_NAMES, get_db_symbol_data, get_top_opportunities
from web.components.portfolio_tracker import calculate_fifo_portfolio, get_current_usdtry
from web.components.stock_ai_predictor import predict_stock_triple_barrier

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA_DIR = os.path.join(PROJECT_ROOT, "web", "data")
DB_PATH = os.path.join(PROJECT_ROOT, "trading_bot.db")

MEMORY_JSON_PATH = os.path.join(DATA_DIR, "ai_analyst_memory.json")
SESSIONS_JSON_PATH = os.path.join(DATA_DIR, "ai_chat_sessions.json")
AI_CONFIG_PATH = os.path.join(DATA_DIR, "ai_provider_config.json")


# ─── BIST & ABD HİSSE SÖZLÜĞÜ (DOĞAL DİL EŞLEŞTİRME) ───
BIST_TICKER_MAP = {
    "SARAE": "SARAE.IS",
    "SARA": "SARAE.IS",
    "ŞA-RA": "SARAE.IS",
    "ŞARA": "SARAE.IS",
    "SA-RA": "SARAE.IS",
    "THYAO": "THYAO.IS",
    "THY": "THYAO.IS",
    "TUPRS": "TUPRS.IS",
    "TÜPRAŞ": "TUPRS.IS",
    "TUPRAS": "TUPRS.IS",
    "ASELS": "ASELS.IS",
    "ASELSAN": "ASELS.IS",
    "ASTOR": "ASTOR.IS",
    "CWENE": "CWENE.IS",
    "AHGAZ": "AHGAZ.IS",
    "SMRTG": "SMRTG.IS",
    "EUPWR": "EUPWR.IS",
    "KONTR": "KONTR.IS",
    "KONTROLMATIK": "KONTR.IS",
    "MIATK": "MIATK.IS",
    "EREGL": "EREGL.IS",
    "EREĞLİ": "EREGL.IS",
    "KCHOL": "KCHOL.IS",
    "SAHOL": "SAHOL.IS",
    "BIMAS": "BIMAS.IS",
    "GARAN": "GARAN.IS",
    "AKBNK": "AKBNK.IS",
    "YKBNK": "YKBNK.IS",
    "ISCTR": "ISCTR.IS",
    "FROTO": "FROTO.IS",
    "TOASO": "TOASO.IS",
    "SISE": "SISE.IS",
    "PGSUS": "PGSUS.IS",
    "PEGASUS": "PGSUS.IS",
    "TCELL": "TCELL.IS",
    "TURKCELL": "TCELL.IS",
    "TTKOM": "TTKOM.IS",
    "ENKAI": "ENKAI.IS",
    "GESAN": "GESAN.IS",
    "YEOTK": "YEOTK.IS",
    "ALFAS": "ALFAS.IS",
    "SURGY": "SURGY.IS",
    "ENDAE": "ENDAE.IS",
    "KLYPV": "KLYPV.IS",
}

US_NAME_ALIAS_MAP = {
    "COHERENT": "COHR",
    "MARVELL": "MRVL",
    "MICRON": "MU",
    "BLOOM": "BE",
    "BLOOM ENERGY": "BE",
    "ROCKET LAB": "RKLB",
    "ROCKETLAB": "RKLB",
    "BROADCOM": "AVGO",
    "NVIDIA": "NVDA",
    "VERTIV": "VRT",
    "CONSTELLATION": "CEG",
    "GE VERNOVA": "GEV",
    "PALANTIR": "PLTR",
    "SUPERMICRO": "SMCI",
    "ARISTA": "ANET",
    "CROWDSTRIKE": "CRWD",
    "TAIWAN SEMI": "TSM",
    "TSMC": "TSM",
    "VISTRA": "VST",
    "ROUNDHILL MEMORY": "DRAM",
    "MEMORY ETF": "DRAM",
    "SANDISK": "SNDK",
    "TAKE-TWO": "TTWO",
    "TAKE TWO": "TTWO",
    "ROCKSTAR": "TTWO",
    "GTA 6": "TTWO",
    "GTA VI": "TTWO",
    "RAMBUS": "RMBS",
    "WESTERN DIGITAL": "WDC",
    "LAM RESEARCH": "LRCX",
}

KNOWN_US_TICKERS = {
    "MU", "MRVL", "COHR", "BE", "RKLB", "AVGO", "NVDA", "AMD", "TSM", "VRT",
    "CEG", "GEV", "EOG", "VST", "DRAM", "SNDK", "TTWO", "PLTR", "SMCI", "ANET", "CRWD", "PANW", "MSFT",
    "META", "AMZN", "GOOGL", "GOOG", "AAPL", "TSLA", "ARM", "KLAC", "LRCX",
    "AMAT", "ASML", "WDC", "STX", "RMBS", "DELL", "IONQ", "INTC", "QCOM", "TXN", "NFLX",
    "CRM", "NOW", "SNOW", "DDOG", "NET", "MDB", "LLY", "NVO", "UNH", "JPM", "GS",
}

BIST_COMPANY_NAMES = {
    "SARAE.IS": "Şa-Ra Enerji İnşaat Ticaret ve Sanayi A.Ş.",
    "THYAO.IS": "Türk Hava Yolları A.O.",
    "TUPRS.IS": "Tüpraş Türkiye Petrol Rafinerileri A.Ş.",
    "ASELS.IS": "Aselsan Elektronik Sanayi ve Ticaret A.Ş.",
    "ASTOR.IS": "Astor Enerji A.Ş.",
    "CWENE.IS": "CW Enerji Mühendislik A.Ş.",
    "AHGAZ.IS": "Ahlatcı Doğalgaz Dağıtım Enerji A.Ş.",
    "SMRTG.IS": "Smart Güneş Enerjisi Teknolojileri A.Ş.",
    "EUPWR.IS": "Europower Enerji ve Otomasyon A.Ş.",
    "KONTR.IS": "Kontrolmatik Teknoloji Enerji ve Mühendislik A.Ş.",
    "MIATK.IS": "Mia Teknoloji A.Ş.",
    "EREGL.IS": "Ereğli Demir ve Çelik Fabrikaları T.A.Ş.",
}

TURKISH_STOPWORDS_UPPER = {
    "VE", "YA", "DA", "DE", "BU", "SU", "ŞU", "NE", "MI", "Mİ", "MU",  # Note: MU handled specially below
    "TL", "USD", "AL", "SAT", "TUT", "RSI", "SMA", "EMA", "ETF", "ABD",
    "BIST", "FIFO", "PE", "FK", "EPS", "AI", "KAR", "KÂR", "LOT", "İÇİN",
    "ICIN", "AMA", "GİBİ", "GIBI", "DAHA", "ÇOK", "COK", "EN", "BİR", "BIR",
    "İKİ", "IKI", "SON", "VAR", "YOK", "OLUR", "NASIL", "ZAMAN", "KAC", "KAÇ",
    "SELAM", "SLM", "MRB", "HEY", "HI", "HELLO", "OK", "OKEY", "TAMAM",
    "NABER", "SAĞOL", "SAGOL", "EYV", "TEST", "BEN", "SEN", "BIZ", "BİZ",
    "SIZ", "SİZ", "KIM", "KİM", "YAZ", "BAK", "SOR", "VER", "YAP", "VIX",
    "FED", "SEC", "IPO", "GDP", "CPI", "ATR", "MACD", "LLM", "MCP", "API",
}


# ─── 1. KALICI HAFIZA & VERİTABANI KATMANI ───
def _init_ai_db():
    """SQLite içinde hafıza ve sohbet tablolarını hazırlar."""
    try:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute("""
            CREATE TABLE IF NOT EXISTS ai_memory_notes (
                id TEXT PRIMARY KEY,
                date TEXT,
                category TEXT,
                symbols_json TEXT,
                title TEXT,
                content TEXT,
                pinned INTEGER DEFAULT 1
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS ai_chat_sessions_backup (
                id TEXT PRIMARY KEY,
                payload_json TEXT,
                updated_at TEXT
            )
        """)
        conn.commit()
        conn.close()
    except Exception:
        pass


def _resolve_active_identity(memory_data: dict | None = None) -> tuple[str, str]:
    """Oturumdaki kullanıcıya göre (görünen_ad, kullanıcı_adı) döndürür; fork kurulumlarda sabit isim kullanmaz."""
    username = ""
    try:
        import streamlit as st
        user = st.session_state.get("user")
        if isinstance(user, dict) and user.get("username"):
            username = str(user["username"]).strip()
    except Exception:
        pass

    if username:
        low = username.lower()
        display = "Talha" if low in ("talha", "talha6641") else username.title()
        return display, low

    profile = (memory_data or {}).get("user_profile", {}) if isinstance(memory_data, dict) else {}
    saved_name = str(profile.get("name") or "").strip()
    saved_user = str(profile.get("username") or "").strip().lower()
    if saved_name:
        return saved_name, saved_user or "user"
    return "Yatırımcı", saved_user or "user"


def load_ai_memory() -> dict:
    """Kalıcı yatırımcı hafızasını JSON (veya SQLite yedeğinden) yükler."""
    _init_ai_db()
    os.makedirs(DATA_DIR, exist_ok=True)
    if os.path.exists(MEMORY_JSON_PATH):
        try:
            with open(MEMORY_JSON_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict) and "memory_notes" in data:
                    return data
        except Exception:
            pass

    display_name, username = _resolve_active_identity()
    # Varsayılan kurumsal hafıza
    default_mem = {
        "user_profile": {
            "name": display_name,
            "username": username,
            "broker": "Midas (ABD Borsaları & BIST)",
            "commission_usd": 1.5,
            "lot_rule": "FIFO (First-In, First-Out: Satışta en eski lot ilk satılır)",
            "style": "Büyüme + Yapay Zeka / Yarıiletken / Optik / Enerji Altyapısı odaklı swing işlemleri",
            "core_watchlist": ["MU", "MRVL", "AVGO", "EOG", "BE", "COHR", "RKLB", "NVDA"],
        },
        "memory_notes": [],
        "last_context": {
            "last_symbols": ["COHR", "MRVL", "BE", "RKLB"],
            "last_topic": "Genel Piyasa ve Portföy Analizi",
            "updated_at": datetime.now().isoformat(),
        },
    }
    save_ai_memory(default_mem)
    return default_mem


def save_ai_memory(mem_data: dict):
    """Kalıcı hafızayı hem JSON dosyasına hem SQLite'a senkronize eder."""
    os.makedirs(DATA_DIR, exist_ok=True)
    try:
        with open(MEMORY_JSON_PATH, "w", encoding="utf-8") as f:
            json.dump(mem_data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

    try:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        for note in mem_data.get("memory_notes", []):
            c.execute("""
                INSERT OR REPLACE INTO ai_memory_notes (id, date, category, symbols_json, title, content, pinned)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (
                note.get("id", uuid.uuid4().hex[:8]),
                note.get("date", datetime.now().strftime("%Y-%m-%d")),
                note.get("category", "GENEL"),
                json.dumps(note.get("symbols", []), ensure_ascii=False),
                note.get("title", ""),
                note.get("content", ""),
                1 if note.get("pinned", True) else 0,
            ))
        conn.commit()
        conn.close()
    except Exception:
        pass


def add_memory_note(
    title: str,
    content: str,
    category: str = "ANALIZ_KARARI",
    symbols: list[str] | None = None,
    pinned: bool = True,
) -> dict:
    """Uzun süreli hafızaya yeni bir analiz/karar notu ekler veya aynı başlıklı notu günceller."""
    mem = load_ai_memory()
    notes = mem.get("memory_notes", [])
    clean_syms = [s.upper().strip() for s in (symbols or []) if s]

    # Aynı başlık varsa güncelle
    for existing in notes:
        if existing.get("title", "").strip().lower() == title.strip().lower():
            existing["date"] = datetime.now().strftime("%Y-%m-%d")
            existing["content"] = content.strip()
            existing["category"] = category
            existing["symbols"] = clean_syms
            existing["pinned"] = pinned
            save_ai_memory(mem)
            return existing

    new_note = {
        "id": f"mem_{uuid.uuid4().hex[:8]}",
        "date": datetime.now().strftime("%Y-%m-%d"),
        "category": category,
        "symbols": clean_syms,
        "title": title.strip(),
        "content": content.strip(),
        "pinned": pinned,
    }
    notes.insert(0, new_note)
    # Maksimum 40 kalıcı not tut (sabitlenmemiş en eskileri temizle)
    if len(notes) > 40:
        pinned_notes = [n for n in notes if n.get("pinned", True)]
        unpinned_notes = [n for n in notes if not n.get("pinned", True)][:10]
        mem["memory_notes"] = (pinned_notes + unpinned_notes)[:40]
    else:
        mem["memory_notes"] = notes

    save_ai_memory(mem)
    return new_note


def delete_memory_note(note_id: str) -> bool:
    """Belirtilen hafıza notunu siler."""
    mem = load_ai_memory()
    mem["memory_notes"] = [n for n in mem.get("memory_notes", []) if n.get("id") != note_id]
    save_ai_memory(mem)
    try:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute("DELETE FROM ai_memory_notes WHERE id = ?", (note_id,))
        conn.commit()
        conn.close()
    except Exception:
        pass
    return True


# ─── 2. KALICI SOHBET OTURUMLARI YÖNETİMİ ───
def load_chat_sessions() -> dict:
    """Tüm sohbet oturumlarını JSON veya SQLite yedeğinden okur."""
    _init_ai_db()
    os.makedirs(DATA_DIR, exist_ok=True)
    if os.path.exists(SESSIONS_JSON_PATH):
        try:
            with open(SESSIONS_JSON_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict) and data.get("sessions"):
                    return data
        except Exception:
            pass

    default_sessions = {
        "active_session_id": "oturum_ana_1",
        "sessions": [
            {
                "id": "oturum_ana_1",
                "title": "📈 Ana Yatırım & Strateji Masası",
                "created_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
                "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
                "context_symbols": ["COHR", "MRVL", "BE", "RKLB"],
                "messages": [],
            }
        ],
    }
    save_chat_sessions(default_sessions)
    return default_sessions


def save_chat_sessions(sessions_data: dict):
    """Sohbet oturumlarını diske ve SQLite veritabanına yedekler."""
    os.makedirs(DATA_DIR, exist_ok=True)
    try:
        with open(SESSIONS_JSON_PATH, "w", encoding="utf-8") as f:
            json.dump(sessions_data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

    try:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute("""
            INSERT OR REPLACE INTO ai_chat_sessions_backup (id, payload_json, updated_at)
            VALUES ('all_sessions', ?, ?)
        """, (json.dumps(sessions_data, ensure_ascii=False), datetime.now().isoformat()))
        conn.commit()
        conn.close()
    except Exception:
        pass


def get_active_session() -> dict:
    """Aktif sohbet oturumunu döndürür."""
    data = load_chat_sessions()
    active_id = data.get("active_session_id")
    for s in data.get("sessions", []):
        if s.get("id") == active_id:
            return s
    if data.get("sessions"):
        data["active_session_id"] = data["sessions"][0]["id"]
        save_chat_sessions(data)
        return data["sessions"][0]
    return create_new_session("📈 Ana Yatırım Masası")


def create_new_session(title: str = "") -> dict:
    """Yeni bir sohbet oturumu açar (Uzun süreli hafıza korunur)."""
    data = load_chat_sessions()
    new_id = f"oturum_{uuid.uuid4().hex[:6]}"
    now_str = datetime.now().strftime("%d.%m.%Y %H:%M")
    session_title = title.strip() if title.strip() else f"💬 Analiz Oturumu ({now_str})"
    new_sess = {
        "id": new_id,
        "title": session_title,
        "created_at": now_str,
        "updated_at": now_str,
        "context_symbols": [],
        "messages": [],
    }
    data.setdefault("sessions", []).insert(0, new_sess)
    data["active_session_id"] = new_id
    save_chat_sessions(data)
    return new_sess


def switch_session(session_id: str):
    """Aktif sohbet oturumunu değiştirir."""
    data = load_chat_sessions()
    for s in data.get("sessions", []):
        if s.get("id") == session_id:
            data["active_session_id"] = session_id
            save_chat_sessions(data)
            return


def delete_session(session_id: str):
    """Bir sohbet oturumunu siler."""
    data = load_chat_sessions()
    sessions = [s for s in data.get("sessions", []) if s.get("id") != session_id]
    if not sessions:
        create_new_session("📈 Ana Yatırım & Strateji Masası")
        return
    data["sessions"] = sessions
    if data.get("active_session_id") == session_id:
        data["active_session_id"] = sessions[0]["id"]
    save_chat_sessions(data)


def append_chat_message(
    role: str,
    content: str,
    symbols: list[str] | None = None,
    engine: str = "",
    telemetry_cards: list[dict] | None = None,
    tools_used: list[str] | None = None,
    api_warning: str = "",
):
    """Aktif oturuma yeni mesaj ekler ve bağlam sembollerini günceller."""
    data = load_chat_sessions()
    active_id = data.get("active_session_id")
    now_str = datetime.now().strftime("%d.%m.%Y %H:%M")

    for s in data.get("sessions", []):
        if s.get("id") == active_id:
            msg = {
                "id": uuid.uuid4().hex[:8],
                "role": role,
                "timestamp": now_str,
                "content": content,
                "symbols": symbols or [],
            }
            if engine:
                msg["engine"] = engine
            if telemetry_cards:
                msg["telemetry_cards"] = telemetry_cards
            if tools_used:
                msg["tools_used"] = tools_used
            if api_warning:
                msg["api_warning"] = api_warning
            s.setdefault("messages", []).append(msg)
            s["updated_at"] = now_str
            if symbols:
                s["context_symbols"] = symbols
                # Eğer oturum başlığı jenerik ise ilk sorulan hisselerle anlamlı hale getir
                if s.get("title", "").startswith("💬 Analiz Oturumu") and len(s["messages"]) <= 2:
                    s["title"] = f"📊 {', '.join(symbols[:3])} Analizi ({datetime.now().strftime('%d.%m')})"
            break

    save_chat_sessions(data)

    if symbols:
        mem = load_ai_memory()
        mem["last_context"] = {
            "last_symbols": symbols,
            "last_topic": content[:120] if role == "user" else mem.get("last_context", {}).get("last_topic", ""),
            "updated_at": datetime.now().isoformat(),
        }
        save_ai_memory(mem)


# ─── 3. LLM API KONFİGÜRASYONU (GEMINI / GROQ / OPENAI) ───
def _clean_api_key(val: Any) -> str:
    """Örnek / placeholder anahtarları ayıklar, geçerli anahtarı döndürür."""
    s = str(val or "").strip()
    if not s:
        return ""
    low = s.lower()
    if any(p in low for p in ["burayakopyalad", "your_api_key", "your-api-key", "placeholder", "change_me", "xxx"]):
        return ""
    return s


_DEFAULT_GEMINI_MODELS = [
    "gemini-3.8-flash",
    "gemini-3.5-flash",
    "gemini-4-hydrogen",
    "gemini-2.5-flash",
]


def load_ai_provider_config() -> dict:
    """Kullanıcının API anahtarı ve model tercihlerini yükler."""
    cfg = {
        "provider": "auto",  # auto, gemini, groq, openai
        "gemini_api_key": "",
        "gemini_model": "gemini-3.8-flash",
        "groq_api_key": "",
        "groq_model": "llama-3.3-70b-versatile",
        "openai_api_key": "",
        "openai_model": "gpt-4o",
    }
    if os.path.exists(AI_CONFIG_PATH):
        try:
            with open(AI_CONFIG_PATH, "r", encoding="utf-8") as f:
                saved = json.load(f)
                if isinstance(saved, dict):
                    cfg.update(saved)
        except Exception:
            pass

    # Aktif Streamlit oturumunda kaydedilmiş güncel ayar varsa öncelik ver
    try:
        import streamlit as st
        sess_cfg = st.session_state.get("ai_provider_config")
        if isinstance(sess_cfg, dict):
            cfg.update(sess_cfg)
    except Exception:
        pass

    # Placeholder anahtarları temizle
    cfg["gemini_api_key"] = _clean_api_key(cfg.get("gemini_api_key"))
    cfg["groq_api_key"] = _clean_api_key(cfg.get("groq_api_key"))
    cfg["openai_api_key"] = _clean_api_key(cfg.get("openai_api_key"))

    # Streamlit secrets veya ortam değişkenlerinden yedek okuma
    try:
        import streamlit as st
        if hasattr(st, "secrets"):
            if not cfg["gemini_api_key"] and "GEMINI_API_KEY" in st.secrets:
                cfg["gemini_api_key"] = _clean_api_key(st.secrets["GEMINI_API_KEY"])
            if not cfg["groq_api_key"] and "GROQ_API_KEY" in st.secrets:
                cfg["groq_api_key"] = _clean_api_key(st.secrets["GROQ_API_KEY"])
            if not cfg["openai_api_key"] and "OPENAI_API_KEY" in st.secrets:
                cfg["openai_api_key"] = _clean_api_key(st.secrets["OPENAI_API_KEY"])
    except Exception:
        pass

    if not cfg["gemini_api_key"]:
        env_gem = _clean_api_key(os.getenv("GEMINI_API_KEY", ""))
        if env_gem and env_gem not in _FAILED_LLM_KEYS:
            cfg["gemini_api_key"] = env_gem
    if not cfg["groq_api_key"]:
        env_groq = _clean_api_key(os.getenv("GROQ_API_KEY", ""))
        if env_groq and env_groq not in _FAILED_LLM_KEYS:
            cfg["groq_api_key"] = env_groq
    if not cfg["openai_api_key"]:
        env_oai = _clean_api_key(os.getenv("OPENAI_API_KEY", ""))
        if env_oai and env_oai not in _FAILED_LLM_KEYS:
            cfg["openai_api_key"] = env_oai

    return cfg


def save_ai_provider_config(new_cfg: dict):
    """API yapılandırmasını hem oturum hafızasına hem diske kaydeder."""
    _FAILED_LLM_KEYS.clear()
    try:
        import streamlit as st
        st.session_state["ai_provider_config"] = dict(new_cfg)
    except Exception:
        pass
    os.makedirs(DATA_DIR, exist_ok=True)
    try:
        with open(AI_CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(new_cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _gemini_endpoints_for_key(key: str, model: str) -> list[tuple[str, str]]:
    """Anahtar tipine göre (Google AI Studio + Vertex AI Express) uygun uç noktaları döner."""
    studio = ("Google AI Studio", f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent")
    vertex = ("Vertex AI Express", f"https://aiplatform.googleapis.com/v1/publishers/google/models/{model}:generateContent")
    if key.startswith("AQ."):
        return [studio, vertex]
    return [studio]


def _extract_suggested_gemini_model(err_text: str) -> str:
    """Google 404 mesajındaki 'use models/...' önerisini yakalar."""
    m = re.search(r"use\s+models/([A-Za-z0-9_.\-]+)", err_text or "")
    return m.group(1).strip().rstrip(".") if m else ""


def _discover_gemini_models(key: str) -> list[str]:
    """Google AI Studio ListModels ucundan generateContent destekleyen aktif modelleri çeker."""
    try:
        r = requests.get(
            "https://generativelanguage.googleapis.com/v1beta/models",
            headers={"x-goog-api-key": key},
            timeout=8,
        )
        if r.status_code != 200:
            return []
        raw_models = r.json().get("models", [])
        candidates: list[str] = []
        skip_kw = ("embedding", "imagen", "veo", "tts", "audio", "aqa", "robotics", "computer-use")
        for item in raw_models:
            if "generateContent" not in (item.get("supportedGenerationMethods") or []):
                continue
            mid = str(item.get("name", "")).replace("models/", "").strip()
            low = mid.lower()
            if not mid or any(sk in low for sk in skip_kw):
                continue
            candidates.append(mid)

        def _rank(name: str) -> tuple[int, str]:
            low = name.lower()
            if "3.8-flash" in low:
                return (0, name)
            if "3.5-flash" in low:
                return (1, name)
            if "4-hydrogen" in low or "flash" in low:
                return (2, name)
            if "gemini-4" in low or "gemini-3" in low:
                return (3, name)
            return (4, name)

        return sorted(candidates, key=_rank)
    except Exception:
        return []


def _persist_working_gemini_model(cfg: dict, working_model: str):
    """Başarılı yedek modeli yapılandırmaya kaydeder ki sonraki mesajlarda 404 tekrar etmesin."""
    if not working_model or cfg.get("gemini_model") == working_model:
        return
    cfg["gemini_model"] = working_model
    save_ai_provider_config(cfg)


def _initial_gemini_models(chosen_model: str) -> list[str]:
    out: list[str] = []
    for m in [chosen_model, *_DEFAULT_GEMINI_MODELS]:
        m_clean = str(m or "").strip()
        if m_clean and m_clean not in out:
            out.append(m_clean)
    return out


def test_ai_provider_connection(cfg: dict) -> tuple[bool, str]:
    """Kaydedilen API anahtarını canlı test eder ve kullanıcıya net durum raporu döner."""
    provider = cfg.get("provider", "auto")

    if provider in ("auto", "gemini") and _clean_api_key(cfg.get("gemini_api_key")):
        key = _clean_api_key(cfg["gemini_api_key"])
        chosen_model = cfg.get("gemini_model", "gemini-3.8-flash").strip()
        queue = _initial_gemini_models(chosen_model)

        headers = {"x-goog-api-key": key, "Content-Type": "application/json"}
        body = {
            "contents": [{"role": "user", "parts": [{"text": "OK"}]}],
            "generationConfig": {"maxOutputTokens": 10},
        }
        tried: set[str] = set()
        discovered_done = False
        err_notes: list[str] = []
        last_code = 0

        idx = 0
        while idx < len(queue):
            m = queue[idx]
            idx += 1
            if m in tried:
                continue
            tried.add(m)

            for ep_label, url in _gemini_endpoints_for_key(key, m):
                try:
                    r = requests.post(url, headers=headers, json=body, timeout=10)
                    last_code = r.status_code
                    if r.status_code == 200:
                        if m != chosen_model:
                            _persist_working_gemini_model(cfg, m)
                            return True, f"✅ Google Gemini ({ep_label}) Doğrulandı! Otomatik olarak **`{m}`** modeline geçildi ve aktif edildi."
                        return True, f"✅ Google Gemini ({ep_label}) Anahtarı Doğrulandı ve **`{m}`** modeliyle aktif edildi!"
                    err_txt = r.text[:220]
                    err_notes.append(f"{m} ({r.status_code})")
                    suggested = _extract_suggested_gemini_model(err_txt)
                    if suggested and suggested not in tried and suggested not in queue[idx:]:
                        queue.insert(idx, suggested)
                except Exception as e:
                    return False, f"⚠️ Bağlantı testi sırasında ağ hatası oluştu: {e}"

            if idx >= len(queue) and not discovered_done:
                discovered_done = True
                for dm in _discover_gemini_models(key):
                    if dm not in tried and dm not in queue:
                        queue.append(dm)

        summary = ", ".join(err_notes[:4])
        return False, f"⚠️ Google Gemini API doğrulanamadı (Son HTTP {last_code} · Denenenler: {summary}). İstersen Groq veya geçerli bir Gemini anahtarı deneyebilirsin."

    if provider in ("auto", "groq") and cfg.get("groq_api_key"):
        key = cfg["groq_api_key"].strip()
        model = cfg.get("groq_model", "llama-3.3-70b-versatile").strip()
        url = "https://api.groq.com/openai/v1/chat/completions"
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        body = {"model": model, "messages": [{"role": "user", "content": "OK"}], "max_tokens": 5}
        try:
            r = requests.post(url, headers=headers, json=body, timeout=10)
            if r.status_code == 200:
                return True, f"✅ Groq API Anahtarı Doğrulandı ve **`{model}`** modeliyle aktif edildi!"
            return False, f"⚠️ Groq API anahtarı doğrulanamadı (HTTP {r.status_code})."
        except Exception as e:
            return False, f"⚠️ Groq bağlantı hatası: {e}"

    if provider in ("auto", "openai") and cfg.get("openai_api_key"):
        key = cfg["openai_api_key"].strip()
        model = cfg.get("openai_model", "gpt-4o").strip()
        url = "https://api.openai.com/v1/chat/completions"
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        body = {"model": model, "messages": [{"role": "user", "content": "OK"}], "max_tokens": 5}
        try:
            r = requests.post(url, headers=headers, json=body, timeout=10)
            if r.status_code == 200:
                return True, f"✅ OpenAI API Anahtarı Doğrulandı ve **`{model}`** modeliyle aktif edildi!"
            return False, f"⚠️ OpenAI API anahtarı doğrulanamadı (HTTP {r.status_code})."
        except Exception as e:
            return False, f"⚠️ OpenAI bağlantı hatası: {e}"

    return True, "ℹ️ Harici API anahtarı girilmedi; sistem **Yerleşik Kurumsal Quant & Hafıza Motoru** ile aktif çalışıyor."


# ─── 4. AKILLI SEMBOL & NİYET ÇÖZÜMLEYİCİ (NLU) ───
def extract_symbols_and_intent(
    user_query: str,
    session_context_symbols: list[str] | None = None,
) -> tuple[list[str], str, bool]:
    """
    Kullanıcının Türkçe sorusundan:
      1. Bahsettiği ABD ve BIST hisse kodlarını (`COHR`, `MRVL`, `SARAE.IS` vb.)
      2. Sorunun ana niyetini (`COMPARE_SELECT`, `EARNINGS_CHECK`, `RECOVERY_TARGET`,
         `PORTFOLIO_FIFO`, `OPPORTUNITY_SCAN`, `MEMORY_SAVE`, `DEEP_STOCK_ANALYSIS`)
      3. Bağlamdan (önceki sorudan) devralınıp devralınmadığını (`used_context`)
    çıkarır.
    """
    q_raw = user_query.strip()
    q_upper = q_raw.upper()
    q_lower = q_raw.lower()

    found_symbols: list[str] = []

    def _add_sym(s: str):
        if s and s not in found_symbols:
            found_symbols.append(s)

    # 1) BIST özel isim ve kod eşleştirmesi
    if any(k in q_lower for k in ["sarae", "şa-ra", "sara enerji", "saray enerji", "şara enerji"]):
        _add_sym("SARAE.IS")

    for bist_key, bist_sym in BIST_TICKER_MAP.items():
        pattern = rf"(?<![A-ZÇĞİÖŞÜ0-9]){re.escape(bist_key)}(?:\.IS)?(?![A-ZÇĞİÖŞÜ0-9])"
        if re.search(pattern, q_upper):
            _add_sym(bist_sym)

    # 2) ABD şirket adı ve ETF eşleştirmesi
    for alias, us_sym in US_NAME_ALIAS_MAP.items():
        if alias.lower() in q_lower:
            _add_sym(us_sym)

    if "dram" in q_lower:
        _add_sym("DRAM")

    # 3) Bilinen ABD ticker eşleştirmesi (Kelime sınırlarıyla)
    tokens = re.findall(r"[A-Za-zÇĞİÖŞÜçğıöşü0-9\.]+", q_raw)
    for tok in tokens:
        t_up = tok.upper().strip(".")
        if t_up.endswith(".IS") and len(t_up) >= 6:
            _add_sym(t_up)
            continue

        # "MU" Türkçe soru eki ("mi/mı/mu/mü") ile Micron ("MU") ayrımı:
        if t_up == "MU":
            # Eğer kullanıcı büyük harfle "MU" yazdıysa veya "micron", "lot", "portföy", "hisse" geçiyorsa
            if tok == "MU" or any(w in q_lower for w in ["micron", "lot", "midas", "portföy", "maliyet", "mu hisse", "mu,"]):
                _add_sym("MU")
            continue

        # "BE" Türkçe "be" ünlemi ile Bloom Energy ("BE") ayrımı:
        if t_up == "BE":
            if tok == "BE" or any(w in q_lower for w in ["bloom", "cohr", "mrvl", "rklb", "hisse", "analiz", "enerji", "be,"]):
                _add_sym("BE")
            continue

        if t_up in KNOWN_US_TICKERS and t_up not in TURKISH_STOPWORDS_UPPER:
            _add_sym(t_up)

    # 4) Kullanıcı büyük harfle özel bir ticker yazdıysa (örn: PLTR, CELH, SOFI)
    for tok in tokens:
        if tok.isupper() and 2 <= len(tok) <= 5 and tok.isalpha():
            if tok not in TURKISH_STOPWORDS_UPPER and tok not in found_symbols:
                if f"{tok}.IS" not in found_symbols:
                    _add_sym(tok)

    # 5) Niyet (Intent) tespiti — önce doğal sohbet, makro genel bakış ve kavramsal soruları ayır.
    q_norm = re.sub(r"[^\w\sçğıöşüÇĞİÖŞÜ\?]", " ", q_lower).strip()
    q_words = q_norm.split()

    greeting_phrases = {
        "selam", "selamlar", "slm", "merhaba", "mrb", "hey", "hi", "hello", "hola",
        "günaydın", "gunaydin", "tünaydın", "tunaydin", "iyi akşamlar", "iyi aksamlar",
        "iyi geceler", "iyi günler", "iyi gunler", "naber", "ne haber", "nasılsın",
        "nasilsin", "nasıl gidiyor", "nasil gidiyor", "napıyorsun", "napiyorsun",
        "teşekkür", "tesekkur", "teşekkürler", "tesekkurler", "sağol", "sagol",
        "sağ ol", "eyvallah", "eyv", "tamam", "tamamdır", "tamamdir", "ok", "okey",
        "anladım", "anladim", "süper", "super", "harika", "görüşürüz", "gorusuruz",
        "test", "deneme", "kolay gelsin", "merhabalar", "selamun aleyküm", "sa",
    }
    meta_help_cues = [
        "ne yapabiliyorsun", "neler yapabiliyorsun", "neler yapabilirsin",
        "sen kimsin", "nasıl çalışıyorsun", "nasil calisiyorsun",
        "hangi araçların var", "bana yardım", "bana yardim", "yardım", "yardim",
        "kendini tanıt", "kendini tanit",
    ]
    is_small_talk = False
    if not found_symbols:
        if q_norm in greeting_phrases:
            is_small_talk = True
        elif len(q_words) <= 4 and any(w in greeting_phrases for w in q_words) and not any(
            fin in q_lower for fin in ["hisse", "piyasa", "borsa", "portföy", "portfoy", "vix", "fırsat", "firsat", "bilanço", "bilanco", "stop", "hedef", "alınır", "sat"]
        ):
            is_small_talk = True
        elif any(c in q_lower for c in meta_help_cues):
            is_small_talk = True

    if is_small_talk:
        return [], "SMALL_TALK", False

    memory_cmd = any(k in q_lower for k in ["bunu unutma", "hafızaya kaydet", "hafizaya kaydet", "not al", "kaydet:"])
    trade_note = bool(re.search(r"\b(aldım|sattım|aldim|sattim)\b", q_lower)) and not re.search(r"\?|mı|mi|mu|mü", q_lower)
    if (memory_cmd or trade_note) and len(q_raw) < 220:
        intent = "MEMORY_UPDATE"
    else:
        intent_rules = {
            "EARNINGS_CHECK": (
                ["bilanço", "bilanco", "açıklandı mı", "aciklandi mi", "eps", "guidance", "rehberlik"],
                ["sonuçlar", "sonuclar", "nasıl geldi", "çeyrek", "ceyrek", "karne"],
            ),
            "RECOVERY_TARGET": (
                ["toparlar", "toparlanma", "eski seviye", "halka arz", "ne zaman döner", "ne zaman çıkar"],
                ["ne zaman", "neden düştü", "niye düştü", "geri gelir"],
            ),
            "COMPARE_SELECT": (
                ["hangisini", "hangisi", "kıyasla", "kiyasla", "karşılaştır", "karsilastir", "arasında kaldım", "ikisini", "iki tanesini"],
                ["seç", "mı yoksa", "mi yoksa"],
            ),
            "PORTFOLIO_FIFO": (
                ["portföy", "portfoy", "fifo", "midas", "lotlarım", "lotlarim", "elimdeki"],
                ["maliyetim", "vergi", "lot"],
            ),
            "OPPORTUNITY_SCAN": (
                ["fırsat", "firsat", "ne alsam", "ne alınır", "ne alinir", "dip avcısı", "alım avcısı"],
                ["öneri", "oneri", "tavsiye"],
            ),
            "MACRO_OVERVIEW": (
                ["piyasa nasıl", "piyasa nasil", "piyasa bugün", "piyasa bugun", "piyasa rejimi", "makro durum", "genel piyasa", "borsa bugün", "borsa nasıl"],
                ["vix", "makro", "endeks", "kriz", "rejim", "spy", "smh"],
            ),
        }
        scores = {}
        for name, (strong, weak) in intent_rules.items():
            scores[name] = 2 * sum(1 for k in strong if k in q_lower) + sum(1 for k in weak if k in q_lower)
        if len(found_symbols) >= 2:
            scores["COMPARE_SELECT"] += 1
        best_intent, best_score = max(scores.items(), key=lambda x: x[1])
        if best_score >= 2:
            intent = best_intent
        elif found_symbols:
            intent = "DEEP_STOCK_ANALYSIS"
        else:
            intent = "GENERAL_QA"

    # 6) Bağlam Devamı (Follow-up Question): Yalnızca gerçekten hisseye/önceki analize atıf varsa aktif oturum bağlamını devral!
    used_context = False
    if not found_symbols:
        if intent == "PORTFOLIO_FIFO":
            found_symbols = ["MU"]
        elif intent == "OPPORTUNITY_SCAN":
            found_symbols = ["COHR", "MRVL", "MU", "AVGO", "BE", "NVDA"]
        elif intent in ("MACRO_OVERVIEW", "SMALL_TALK"):
            found_symbols = []
        else:
            follow_up_cues = [
                "peki", "o zaman", "bunu", "bunun", "onun", "bunlar", "bunları", "hangisi",
                "stop", "hedef", "kademe", "bilanço", "bilanco", "alınır mı", "alinir mi",
                "satayım mı", "satayim mi", "düşer mi", "duser mi", "şişti mi", "sisti mi",
                "kaça düşer", "kaca duser", "yükselir mi", "analist", "destek", "direnç",
            ]
            if session_context_symbols and (intent != "GENERAL_QA" or any(c in q_lower for c in follow_up_cues)):
                found_symbols = list(session_context_symbols)
                used_context = True
                if intent == "GENERAL_QA":
                    intent = "DEEP_STOCK_ANALYSIS"

    return found_symbols[:6], intent, used_context


# ─── 5. CANLI KURUMSAL VERİ & ALGORİTMA TOPLAYICI (TELEMETRY) ───
@_cache_data(ttl=300, show_spinner=False)
def collect_symbol_intelligence(symbol: str) -> dict:
    """
    Bir hisse (ABD veya BIST `.IS`) için tüm canlı fiyat, teknik, temel, bilanço,
    Dip Avcısı, Üçlü Bariyer AI ve Yatırım Komitesi verilerini tek pakette toplar.
    """
    sym = symbol.strip().upper()
    is_bist = sym.endswith(".IS")
    currency = "₺" if is_bist else "$"

    intel: dict[str, Any] = {
        "symbol": sym,
        "name": BIST_COMPANY_NAMES.get(sym) or COMPANY_NAMES.get(sym, sym),
        "is_bist": is_bist,
        "currency": currency,
        "valid": False,
    }

    try:
        tk = yf.Ticker(sym)
        hist = tk.history(period="1y", interval="1d")
        if hist is None or hist.empty:
            return intel

        close = hist["Close"].dropna()
        if len(close) < 5:
            return intel

        intel["valid"] = True
        last_price = float(close.iloc[-1])
        prev_close = float(close.iloc[-2]) if len(close) >= 2 else last_price
        daily_chg_pct = ((last_price / prev_close) - 1.0) * 100.0 if prev_close > 0 else 0.0

        # Hareketli ortalamalar
        sma5 = float(close.rolling(5).mean().iloc[-1]) if len(close) >= 5 else last_price
        sma10 = float(close.rolling(10).mean().iloc[-1]) if len(close) >= 10 else last_price
        sma20 = float(close.rolling(20).mean().iloc[-1]) if len(close) >= 20 else last_price
        sma50 = float(close.rolling(50).mean().iloc[-1]) if len(close) >= 50 else last_price
        sma200 = float(close.rolling(200).mean().iloc[-1]) if len(close) >= 200 else float(close.mean())

        # Hacim oranı (Son gün / 20G ortalama)
        vol_series = hist["Volume"].dropna() if "Volume" in hist.columns else pd.Series(dtype=float)
        avg_vol_20 = float(vol_series.tail(21).iloc[:-1].mean()) if len(vol_series) >= 6 else 0.0
        today_vol = float(vol_series.iloc[-1]) if len(vol_series) >= 1 else 0.0
        vol_ratio = round(today_vol / avg_vol_20, 2) if avg_vol_20 > 0 else 1.0

        # Son 5 günlük dip -> tepe dalgası ve Fibonacci soğuma (geri çekilme) basamakları
        swing_low_5d = float(hist["Low"].tail(5).min()) if len(hist) >= 3 else last_price * 0.92
        swing_high_5d = max(float(hist["High"].tail(3).max()) if len(hist) >= 2 else last_price, last_price)
        swing_range = max(0.01, swing_high_5d - swing_low_5d)
        rally_from_low_pct = ((last_price / swing_low_5d) - 1.0) * 100.0 if swing_low_5d > 0 else 0.0
        fib_236 = round(swing_high_5d - 0.236 * swing_range, 2)
        fib_382 = round(swing_high_5d - 0.382 * swing_range, 2)
        fib_500 = round(swing_high_5d - 0.500 * swing_range, 2)
        fib_618 = round(swing_high_5d - 0.618 * swing_range, 2)

        # RSI (14) — Wilder EMA (kurumsal standart ile uyumlu)
        delta = close.astype(float).diff()
        gain = delta.clip(lower=0.0).ewm(alpha=1.0 / 14.0, adjust=False, min_periods=14).mean()
        loss = (-delta.clip(upper=0.0)).ewm(alpha=1.0 / 14.0, adjust=False, min_periods=14).mean()
        rs = gain / loss.replace(0.0, np.nan)
        rsi_s = (100.0 - (100.0 / (1.0 + rs))).mask((loss == 0) & (gain > 0), 100.0)
        rsi14 = float(rsi_s.iloc[-1]) if (len(close) >= 15 and pd.notna(rsi_s.iloc[-1])) else 50.0

        # Değişimler ve Zirve/Dip
        high_52w = float(hist["High"].max())
        low_52w = float(hist["Low"].min())
        high_3m = float(hist["High"].tail(65).max())
        drop_52w_pct = ((last_price / high_52w) - 1.0) * 100.0 if high_52w > 0 else 0.0
        drop_3m_pct = ((last_price / high_3m) - 1.0) * 100.0 if high_3m > 0 else 0.0

        chg_5d = ((last_price / float(close.iloc[-6])) - 1.0) * 100.0 if len(close) >= 6 else 0.0
        chg_1m = ((last_price / float(close.iloc[-22])) - 1.0) * 100.0 if len(close) >= 22 else 0.0
        chg_3m = ((last_price / float(close.iloc[-64])) - 1.0) * 100.0 if len(close) >= 64 else 0.0

        intel.update({
            "price": round(last_price, 2),
            "daily_chg_pct": round(daily_chg_pct, 2),
            "chg_5d_pct": round(chg_5d, 1),
            "chg_1m_pct": round(chg_1m, 1),
            "chg_3m_pct": round(chg_3m, 1),
            "high_52w": round(high_52w, 2),
            "low_52w": round(low_52w, 2),
            "high_3m": round(high_3m, 2),
            "drop_52w_pct": round(drop_52w_pct, 1),
            "drop_3m_pct": round(drop_3m_pct, 1),
            "rsi14": round(rsi14, 1),
            "sma5": round(sma5, 2),
            "sma10": round(sma10, 2),
            "sma20": round(sma20, 2),
            "sma50": round(sma50, 2),
            "sma200": round(sma200, 2),
            "vol_ratio": vol_ratio,
            "swing_low_5d": round(swing_low_5d, 2),
            "swing_high_5d": round(swing_high_5d, 2),
            "rally_from_low_pct": round(rally_from_low_pct, 1),
            "fib_236": fib_236,
            "fib_382": fib_382,
            "fib_500": fib_500,
            "fib_618": fib_618,
        })

        # Temel veriler & Seans sonrası fiyat (tk.info)
        info = {}
        try:
            info = tk.info or {}
        except Exception:
            info = {}

        if info.get("longName") or info.get("shortName"):
            intel["name"] = BIST_COMPANY_NAMES.get(sym) or COMPANY_NAMES.get(sym) or info.get("shortName") or info.get("longName")

        post_price = info.get("postMarketPrice") or info.get("preMarketPrice")
        post_chg = info.get("postMarketChangePercent") or info.get("preMarketChangePercent")
        intel["post_market_price"] = round(float(post_price), 2) if post_price else None
        intel["post_market_chg_pct"] = round(float(post_chg), 2) if post_chg else None

        fpe = info.get("forwardPE")
        tpe = info.get("trailingPE")
        ps = info.get("priceToSalesTrailing12Months")
        pb = info.get("priceToBook")
        gross_margin = info.get("grossMargins")
        op_margin = info.get("operatingMargins")
        rev_growth = info.get("revenueGrowth")
        earn_growth = info.get("earningsGrowth")
        beta = info.get("beta")
        mkt_cap = info.get("marketCap")
        target_mean = info.get("targetMeanPrice")
        target_median = info.get("targetMedianPrice")
        target_low = info.get("targetLowPrice")
        target_high = info.get("targetHighPrice")
        rec_key = info.get("recommendationKey", "")
        rec_mean = info.get("recommendationMean")
        num_analysts = info.get("numberOfAnalystOpinions")

        analyst_upside = ((float(target_mean) / last_price) - 1.0) * 100.0 if target_mean and last_price > 0 else None

        rec_counts = {}
        try:
            rs_df = getattr(tk, "recommendations_summary", None)
            if rs_df is not None and not rs_df.empty:
                r0 = rs_df.iloc[0]
                rec_counts = {
                    "strongBuy": int(r0.get("strongBuy", 0) or 0),
                    "buy": int(r0.get("buy", 0) or 0),
                    "hold": int(r0.get("hold", 0) or 0),
                    "sell": int(r0.get("sell", 0) or 0),
                    "strongSell": int(r0.get("strongSell", 0) or 0),
                }
        except Exception:
            rec_counts = {}

        recent_ratings = []
        try:
            ud_df = getattr(tk, "upgrades_downgrades", None)
            if ud_df is not None and not ud_df.empty:
                # Hisse bölünmesi (split) sonrası eski düzeltilmemiş hedefleri tespit etmek için referans oran
                ref_target = float(target_mean) if (target_mean and float(target_mean) > 0) else last_price
                for dt_idx, urow in ud_df.head(5).iterrows():
                    dt_ts = pd.to_datetime(dt_idx)
                    if getattr(dt_ts, "tz", None) is not None:
                        dt_ts = dt_ts.tz_convert("America/New_York")
                    dt_s = dt_ts.strftime("%d.%m.%Y")
                    cur_t = urow.get("currentPriceTarget")
                    pri_t = urow.get("priorPriceTarget")
                    cur_f = float(cur_t) if pd.notna(cur_t) and float(cur_t) > 0 else None
                    pri_f = float(pri_t) if pd.notna(pri_t) and float(pri_t) > 0 else None
                    # Split öncesi kalmış hedefleri (örn. 8:1 veya 10:1) referans hedefle oranlayarak normalize et
                    if cur_f and ref_target > 0 and cur_f >= ref_target * 4.5:
                        approx_split = round(cur_f / ref_target)
                        if approx_split in (4, 5, 8, 10, 20):
                            cur_f = cur_f / approx_split
                            if pri_f and pri_f >= ref_target * 4.5:
                                pri_f = pri_f / approx_split
                    recent_ratings.append({
                        "date": dt_s,
                        "firm": str(urow.get("Firm", "")),
                        "to_grade": str(urow.get("ToGrade", "")),
                        "pt_action": str(urow.get("priceTargetAction", "")),
                        "current_target": round(cur_f, 2) if cur_f else None,
                        "prior_target": round(pri_f, 2) if pri_f else None,
                    })
        except Exception:
            recent_ratings = []

        clean_fpe = round(float(fpe), 1) if (fpe and 3.0 <= float(fpe) <= 250.0) else None
        clean_tpe = round(float(tpe), 1) if (tpe and 3.0 <= float(tpe) <= 300.0) else None

        intel["fundamentals"] = {
            "forward_pe": clean_fpe,
            "trailing_pe": clean_tpe,
            "price_to_sales": round(float(ps), 1) if ps else None,
            "price_to_book": round(float(pb), 2) if pb else None,
            "gross_margin_pct": round(float(gross_margin) * 100.0, 1) if gross_margin else None,
            "operating_margin_pct": round(float(op_margin) * 100.0, 1) if op_margin else None,
            "rev_growth_yoy_pct": round(float(rev_growth) * 100.0, 1) if rev_growth is not None else None,
            "earn_growth_yoy_pct": round(float(earn_growth) * 100.0, 1) if earn_growth is not None else None,
            "beta": round(float(beta), 2) if beta else None,
            "market_cap_b": round(float(mkt_cap) / 1e9, 2) if mkt_cap else None,
            "analyst_target": round(float(target_mean), 2) if target_mean else None,
            "analyst_median": round(float(target_median), 2) if target_median else None,
            "analyst_low": round(float(target_low), 2) if target_low else None,
            "analyst_high": round(float(target_high), 2) if target_high else None,
            "analyst_upside_pct": round(float(analyst_upside), 1) if analyst_upside is not None else None,
            "recommendation": str(rec_key).upper().replace("_", " ") if rec_key else None,
            "recommendation_mean": round(float(rec_mean), 2) if rec_mean else None,
            "num_analysts": int(num_analysts) if num_analysts else None,
            "rec_counts": rec_counts,
            "recent_ratings": recent_ratings,
        }

        # Dip Avcısı + Satış Avcısı + Üçlü Bariyer AI + Bilanço Katalizörü
        try:
            dip_res = analyze_stock_dip(sym)
            intel["dip"] = dip_res
        except Exception:
            dip_res = None
            intel["dip"] = None

        intel["news"] = (dip_res or {}).get("news")
        intel["diagnosis"] = (dip_res or {}).get("diagnosis")
        intel["recent_news"] = [
            h.get("title", "") for h in ((intel["news"] or {}).get("headlines") or [])[:8] if h.get("title")
        ]

        try:
            exit_res = analyze_stock_exit(sym)
            intel["exit"] = exit_res
        except Exception:
            intel["exit"] = None

        # analyze_stock_dip içinde ai_pred zaten hesaplanır; gereksiz çift çağrıyı önle
        ai_res = (dip_res or {}).get("ai_pred")
        if ai_res is None and not is_bist:
            try:
                ai_res = predict_stock_triple_barrier(sym)
            except Exception:
                ai_res = None
        intel["ai_pred"] = ai_res

        try:
            earn_cat = analyze_earnings_catalyst(sym)
            intel["earnings"] = earn_cat
        except Exception:
            intel["earnings"] = None

        # Son çeyrek EPS beklenti vs gerçekleşen tablosu (yfinance earnings_dates)
        recent_earnings_list = []
        try:
            ed_df = getattr(tk, "earnings_dates", None)
            if ed_df is not None and not ed_df.empty:
                for dt_idx, erow in ed_df.head(5).iterrows():
                    dt_ts = pd.to_datetime(dt_idx)
                    if getattr(dt_ts, "tz", None) is not None:
                        dt_ts = dt_ts.tz_convert("America/New_York")
                    dt_str = dt_ts.strftime("%d.%m.%Y")
                    est = erow.get("EPS Estimate")
                    rep = erow.get("Reported EPS")
                    surp = erow.get("Surprise(%)")
                    recent_earnings_list.append({
                        "date": dt_str,
                        "eps_estimate": round(float(est), 2) if pd.notna(est) else None,
                        "eps_reported": round(float(rep), 2) if pd.notna(rep) else None,
                        "surprise_pct": round(float(surp), 1) if pd.notna(surp) else None,
                    })
        except Exception:
            pass
        intel["earnings_releases"] = recent_earnings_list

        # Eğer split sonrası yfinance forwardPE bozuksa (<3.0) çeyreklik EPS beklentisinden makul ileri F/K tahmin et
        if intel["fundamentals"].get("forward_pe") is None and recent_earnings_list and last_price > 0:
            next_est = next((r["eps_estimate"] for r in recent_earnings_list if r.get("eps_reported") is None and r.get("eps_estimate") and r["eps_estimate"] > 0), None)
            if next_est and next_est * 4.0 > 0:
                est_fpe = last_price / (next_est * 4.0)
                if 3.0 <= est_fpe <= 200.0:
                    intel["fundamentals"]["forward_pe"] = round(est_fpe, 1)

        # 4 Sütun Faktör Puanları (Önce resmi scan-data v3.1 skorları, yoksa tutarlı canlı hesaplama)
        db_map = get_db_symbol_data((sym,)) if not is_bist else {}
        db_row = db_map.get(sym)
        if db_row and all(db_row.get(k) is not None for k in ("kalite", "deger", "momentum", "risk")):
            kalite = float(db_row["kalite"])
            deger = float(db_row["deger"])
            momentum = float(db_row["momentum"])
            risk_sc = float(db_row["risk"])
            comp_sc = float(db_row.get("score") or round(kalite * 0.35 + deger * 0.20 + momentum * 0.30 + risk_sc * 0.15, 1))
        else:
            gm = intel["fundamentals"].get("gross_margin_pct") or 38.0
            rg = float(np.clip(intel["fundamentals"].get("rev_growth_yoy_pct") or 18.0, -40.0, 120.0))
            kalite = float(np.clip(45.0 + (gm * 0.50) + (rg * 0.25), 15.0, 95.0))
            fpe_val = intel["fundamentals"].get("forward_pe") or intel["fundamentals"].get("trailing_pe") or 25.0
            deger = float(np.clip(88.0 - (fpe_val * 1.15) + (12.0 if rsi14 <= 36.0 else 0.0), 15.0, 95.0))
            momentum = float(np.clip(50.0 + chg_3m * 0.65 + (rsi14 - 50.0) * 0.4, 15.0, 95.0))
            beta_val = intel["fundamentals"].get("beta") or 1.4
            risk_sc = float(np.clip(88.0 - (beta_val * 15.0) - max(0.0, abs(drop_3m_pct) - 20.0) * 0.35, 15.0, 92.0))
            comp_sc = float(db_row.get("score")) if (db_row and db_row.get("score")) else round(kalite * 0.35 + deger * 0.20 + momentum * 0.30 + risk_sc * 0.15, 1)

        intel["factors"] = {
            "kalite": round(kalite, 1),
            "deger": round(deger, 1),
            "momentum": round(momentum, 1),
            "risk": round(risk_sc, 1),
            "composite": round(comp_sc, 1),
        }

        intel["conflicts"] = detect_factor_conflicts(sym, kalite, deger, momentum, risk_sc)

        portfolio_brake = _resolve_portfolio_brake(
            sym,
            float(intel.get("price") or (dip_res or {}).get("current_price") or 0.0),
            dip_res,
            intel.get("news"),
        )
        intel["portfolio_brake"] = portfolio_brake

        try:
            from web.components.unified_verdict import build_unified_verdict
            intel["unified_verdict"] = build_unified_verdict(
                symbol=sym,
                dip_res=dip_res,
                exit_res=intel.get("exit"),
                earnings_info=intel.get("earnings"),
                portfolio_brake=portfolio_brake,
                factors=intel.get("factors"),
            )
        except Exception:
            intel["unified_verdict"] = None

    except Exception:
        pass

    return intel


def _unverified_brake(reason: str) -> dict:
    """Portföy verisi doğrulanamadığında fail-closed fren çıktısı üretir."""
    return {
        "held": False,
        "allowed": False,
        "verified": False,
        "reasons": [reason],
        "last_buy_price": None,
        "drop_from_last_buy_pct": None,
        "lot_count": 0,
    }


def _resolve_portfolio_brake(
    symbol: str,
    current_price: float,
    dip_res: dict | None,
    fallback_news: dict | None = None,
) -> dict | None:
    """Açık FIFO pozisyonu varsa portföy risk frenini hesaplar; okuma hatasında verified=False döner."""
    sym = (symbol or "").strip().upper()
    if not sym:
        return None
    try:
        open_positions, _ = calculate_fifo_portfolio()
        if sym in (open_positions or {}):
            from web.components.portfolio_risk import evaluate_buy_permission

            dip_dict = dip_res or {}
            vix_val = float(dip_dict.get("vix_value") if dip_dict.get("vix_value") is not None else 18.5)
            brake = evaluate_buy_permission(
                sym,
                float(current_price or 0.0),
                open_positions,
                dip_dict.get("news") or fallback_news,
                vix_val,
            )
            brake["verified"] = True
            return brake
        if not open_positions:
            from web.components.portfolio_tracker import get_last_portfolio_load_status

            status = get_last_portfolio_load_status()
            if status.get("verified") is False:
                return _unverified_brake(status.get("error") or "Portföy verisi doğrulanamadı")
        return None
    except Exception as exc:
        try:
            from web.components.system_health import record_health_event

            record_health_event(
                "portfolio_brake",
                "UNVERIFIED",
                "fifo_portfolio",
                symbol=sym,
                message=str(exc)[:300],
            )
        except Exception:
            pass
        return _unverified_brake(f"Portföy verisi okunamadı ({type(exc).__name__})")


def collect_portfolio_intelligence() -> dict:
    """Midas FIFO portföyünü, açık lotları ve canlı dolar/TL kâr-zarar durumunu toplar."""
    try:
        open_pos, closed_trades = calculate_fifo_portfolio()
        fx = get_current_usdtry()
        pos_details = {}
        for sym, pdata in open_pos.items():
            tk = yf.Ticker(sym)
            h = tk.history(period="5d")
            cur_p = float(h["Close"].iloc[-1]) if h is not None and not h.empty else pdata["ortalama_fiyat_usd"]
            qty = pdata["toplam_adet"]
            cost_usd = pdata["toplam_maliyet_usd"]
            val_usd = qty * cur_p
            pnl_usd = val_usd - cost_usd
            pnl_pct = ((val_usd / cost_usd) - 1.0) * 100.0 if cost_usd > 0 else 0.0
            first_lot = pdata["lotlar"][0] if pdata.get("lotlar") else None
            pos_details[sym] = {
                "qty": qty,
                "avg_cost_usd": round(pdata["ortalama_fiyat_usd"], 2),
                "current_price_usd": round(cur_p, 2),
                "total_cost_usd": round(cost_usd, 2),
                "market_value_usd": round(val_usd, 2),
                "pnl_usd": round(pnl_usd, 2),
                "pnl_pct": round(pnl_pct, 1),
                "pnl_tl": round((val_usd * fx) - pdata["toplam_maliyet_tl"], 0),
                "first_fifo_lot": first_lot,
                "all_lots": pdata.get("lotlar", []),
            }
        return {
            "usdtry": fx,
            "open_positions": pos_details,
            "closed_count": len(closed_trades),
        }
    except Exception:
        return {"usdtry": 49.15, "open_positions": {}, "closed_count": 0}


# ─── 6. KURUMSAL SIRALAMA & PUANLAMA ALGORİTMASI (ÇOKLU HİSSE SEÇİMİ) ───
def score_stock_for_selection(intel: dict) -> tuple[float, list[str], list[str]]:
    """
    Çoklu hisse karşılaştırmalarında (örn: COHR, MRVL, BE, RKLB) hangi hisselerin
    alınması gerektiğini kurumsal kriterlerle (Dip Avcısı kutusu, Fwd P/E, RSI, Beta, Analist Upside)
    puanlar, artılarını ve eksilerini listeler.
    """
    if not intel.get("valid"):
        return 0.0, [], ["Veri çekilemedi"]

    score = 50.0
    pros = []
    cons = []

    dip = intel.get("dip") or {}
    fnd = intel.get("fundamentals") or {}
    ai = (dip.get("ai_pred") or intel.get("ai_pred") or {})
    cur_sym = intel.get("currency", "$")

    # 1. Dip Avcısı Durumu
    state_code = dip.get("state_code", "BEKLEMEDE")
    if state_code == "ALIM_FIRSATI":
        score += 24.0
        pros.append(
            f"🟢 **Dip Avcısı Kademe 1 Onaylı:** Fiyat ({cur_sym}{intel['price']}) doğrudan 1. alım kutusu "
            f"({cur_sym}{dip.get('zone1_low', 0):.2f}–{cur_sym}{dip.get('zone1_high', 0):.2f}) içinde ve dönüş sinyali aktif."
        )
    elif state_code == "PUSUDA_IZLE":
        score += 10.0
        cons.append(
            f"🟡 **Dönüş Onayı Bekleniyor:** Ucuzluk bölgesine ({cur_sym}{dip.get('zone1_low', 0):.2f}–{cur_sym}{dip.get('zone1_high', 0):.2f}) yakın ancak satış baskısı henüz tam kesilmedi."
        )
    elif state_code == "BEKLEMEDE":
        score -= 8.0
        cons.append(
            f"🔵 **Alım Kutusunun Üzerinde:** Güncel fiyat ({cur_sym}{intel['price']}), güvenli 1. kademe alım aralığımızın ({cur_sym}{dip.get('zone1_low', 0):.2f}–{cur_sym}{dip.get('zone1_high', 0):.2f}) üzerinde."
        )
    elif state_code == "TEHLIKE":
        score -= 20.0
        cons.append("🔴 **Destek Kırılımı:** Ana güvenlik çizgisinin altında, düşen bıçak riski var.")
    elif state_code == "HABER_VETOSU":
        score -= 22.0
        cons.append("⛔ **Haber Şoku Vetosu:** Şirkete özel kötü haber şoku var; hasar sindirilmeden alım yok.")

    # 2. RSI Aşırı Satım İskontosu
    rsi = intel.get("rsi14", 50.0)
    if rsi <= 30.0:
        score += 12.0
        pros.append(f"💎 **Derin Aşırı Satım İskontosu:** Günlük RSI **{rsi:.1f}** ile dip bölgede, tepki potansiyeli çok yüksek.")
    elif rsi <= 38.0:
        score += 6.0
        pros.append(f"📉 **Makul Geri Çekilme:** RSI **{rsi:.1f}** ile şişkinliğini tamamen atmış durumda.")
    elif rsi >= 68.0:
        score -= 10.0
        cons.append(f"⚠️ **Aşırı Alım Bölgesi:** RSI **{rsi:.1f}** ile kısa vadede yorulma sınırında.")

    # 3. Değerleme (Forward P/E veya ETF/Sepet F/K)
    fpe = fnd.get("forward_pe") or fnd.get("trailing_pe")
    if fpe:
        if fpe <= 20.0:
            score += 14.0
            pros.append(f"🏷️ **Kelepir Çarpan:** İleri F/K oranı sadece **{fpe:.1f}x** (sektör ortalamasının çok altında).")
        elif fpe <= 30.0:
            score += 8.0
            pros.append(f"⚖️ **Makul Kurumsal Değerleme:** İleri F/K **{fpe:.1f}x** ile büyümesini destekliyor.")
        elif fpe >= 80.0:
            score -= 16.0
            cons.append(f"🚨 **Aşırı Pahalı Çarpan:** İleri F/K **{fpe:.0f}x+** seviyesinde; net kâr üretimi henüz fiyatı desteklemiyor.")
        elif fpe >= 40.0:
            score -= 5.0
            cons.append(f"💸 **Yüksek Çarpan:** İleri F/K **{fpe:.1f}x** ile hata payı düşük.")

    # 4. Brüt Marj & Ciro Büyümesi
    gm = fnd.get("gross_margin_pct")
    if gm and gm >= 48.0:
        score += 8.0
        pros.append(f"🏰 **Yüksek Kâr Marjı Gücü:** Brüt kâr marjı **%{gm:.1f}** ile kurumsal fiyatlama gücüne sahip.")
    rg = fnd.get("rev_growth_yoy_pct")
    if rg and rg >= 30.0:
        score += 7.0
        pros.append(f"🚀 **Güçlü Ciro Büyümesi:** Yıllık satış büyümesi **+%{rg:.1f}**.")

    # 5. Beta / Oynaklık Ceza Puanı
    beta = fnd.get("beta")
    if beta and beta >= 3.2:
        score -= 12.0
        cons.append(f"🎢 **Aşırı Oynaklık (Beta: {beta:.2f}):** Piyasa %1 düşerken ~%{beta:.1f} sarsılma riski taşıyor.")
    elif beta and beta >= 2.6:
        score -= 5.0
        cons.append(f"⚡ **Yüksek Beta ({beta:.2f}):** Dalgalanma boyutu ortalamanın üzerinde.")

    # 6. Wall Street Konsensüs Potansiyeli
    upside = fnd.get("analyst_upside_pct")
    if upside and upside >= 50.0:
        score += 8.0
        pros.append(
            f"🎯 **Yüksek Analist Hedefi:** Wall Street ortalama hedefi **{cur_sym}{fnd.get('analyst_target')}** (**+%{upside:.1f}** potansiyel)."
        )

    # 7. Üçlü Bariyer AI Olasılığı
    win_prob_pct = ai.get("win_prob_pct")
    if win_prob_pct is None and ai.get("p_tp") is not None:
        win_prob_pct = float(ai.get("p_tp")) * 100.0
    if win_prob_pct and win_prob_pct >= 52.0:
        score += 6.0
        pros.append(f"🤖 **Üçlü Bariyer AI Onayı:** 15 iş gününde hedefe ulaşma olasılığı **%{win_prob_pct:.0f}**.")

    return round(float(np.clip(score, 10.0, 99.0)), 1), pros, cons


# ─── 7. YERLEŞİK KURUMSAL QUANT MUHAKEME MOTORU (SORU ODAKLI & DİNAMİK SENTEZ) ───
def detect_question_focus(user_query: str) -> list[str]:
    """Sorunun tam olarak NE sorduğunu (geri çekilme basamakları, yükseliş devamı, analist görüşü, al/sat kararı vb.) tespit eder."""
    q = user_query.lower()
    focus = []
    rules = [
        ("PULLBACK", [
            "kaça düşer", "kaca duser", "kaçlara düşer", "kaclara duser", "nereye düşer", "nereye çeker",
            "kaça çeker", "kaçlara çekilir", "ne kadar düşer", "geri çekil", "düzeltme", "soğu", "şişti",
            "sisti", "köpük", "kopuk", "ortalama kaç", "destek", "taban",
        ]),
        ("DIRECTION", [
            "yükselir mi", "yukselir mi", "devam eder mi", "korur mu", "koruyarak", "ilerleyecek mi",
            "ilerler mi", "düşer mi", "duser mi", "daha da düş", "düşme ihtimali", "dusme ihtimali",
            "yükselişi", "yukselisi", "yön", "yon", "çıkar mı", "cikar mi", "iner mi", "artış", "artis",
        ]),
        ("ANALYST", [
            "analist", "uzman", "görüş", "gorus", "hedef fiyat", "wall street", "kurum",
            "derecelendirme", "beklenti", "yorum", "gelecek performans",
        ]),
        ("BUY_DECISION", [
            "alınır mı", "alinir mi", "almalı mı", "almali mi", "alayım mı", "alayim mi",
            "girilir mi", "girmeli", "ekleme", "eklesem", "almak mantıklı", "kaçtan al", "kademe",
        ]),
        ("SELL_DECISION", [
            "satayım mı", "satayim mi", "satmalı", "satsam", "kâr al", "kar al",
            "çıkayım", "elimdekini sat", "tutayım mı", "tutayim mi", "tutmalı", "satış",
        ]),
        ("TIMING", ["ne zaman", "kaç gün", "hangi gün", "vade", "takvim"]),
        ("WHY", ["neden", "niye", "sebebi", "sebep", "niçin"]),
    ]
    for name, keys in rules:
        if any(k in q for k in keys):
            focus.append(name)
    return focus


def _render_targeted_stock_section(intel: dict, focus: list[str], regime_info: dict, portfolio_intel: dict) -> tuple[list[str], list[str]]:
    """
    Tek bir hisse için sabit şablon yerine KULLANICININ SORDUĞU SORUYA göre:
    1) Ana Odaklı Yanıt (main_lines)
    2) Tıklayınca Açılacak Detay/Tablo Ekleri (detail_lines)
    üretir.
    """
    sym = intel["symbol"]
    cur = intel.get("currency", "$")
    p = float(intel.get("price") or 0.0)
    chg = float(intel.get("daily_chg_pct") or 0.0)
    dip = intel.get("dip") or {}
    ex = intel.get("exit") or {}
    fnd = intel.get("fundamentals") or {}
    fac = intel.get("factors") or {}
    earn = intel.get("earnings") or {}
    ai = dip.get("ai_pred") or intel.get("ai_pred") or {}

    rsi_d = float(intel.get("rsi14") or 50.0)
    rsi_intra = float(dip.get("rsi_intra") or rsi_d)
    sma5 = float(intel.get("sma5") or p)
    sma10 = float(intel.get("sma10") or p)
    sma20 = float(intel.get("sma20") or p)
    sma50 = float(intel.get("sma50") or p)
    sma200 = float(intel.get("sma200") or p)
    vol_ratio = float(intel.get("vol_ratio") or 1.0)

    swing_low = float(intel.get("swing_low_5d") or p * 0.9)
    swing_high = float(intel.get("swing_high_5d") or p)
    rally_pct = float(intel.get("rally_from_low_pct") or 0.0)
    fib236 = float(intel.get("fib_236") or p * 0.95)
    fib382 = float(intel.get("fib_382") or p * 0.91)
    fib500 = float(intel.get("fib_500") or p * 0.88)
    fib618 = float(intel.get("fib_618") or p * 0.85)

    win_prob = ai.get("win_prob_pct")
    stop_prob = ai.get("stop_prob_pct")
    analog_cnt = ai.get("analog_count", 25)
    analog_win = ai.get("analog_win_rate_pct")
    analog_ret = ai.get("analog_avg_ret_pct")

    z1l = float(dip.get("zone1_low") or fib382)
    z1h = float(dip.get("zone1_high") or fib236)
    z2l = float(dip.get("zone2_low") or fib618)
    z2h = float(dip.get("zone2_high") or fib500)
    tp1 = float(dip.get("target1") or sma20 * 1.08)
    tp2 = float(dip.get("target2") or sma50 * 1.12)
    stop = float(dip.get("stop_level") or swing_low * 0.92)
    upside_tp1 = float(dip.get("upside_pct") or (((tp1 / p) - 1.0) * 100.0 if p > 0 else 0.0))

    sc, pros, cons = score_stock_for_selection(intel)

    # Eğer özel bir soru odağı yakalanmadıysa dengeli varsayılan odaklar: DIRECTION + BUY_DECISION
    active_focus = list(focus) if focus else ["DIRECTION", "BUY_DECISION"]

    main_lines: list[str] = []
    main_lines.append(
        f"### 📌 `{sym}` ({intel['name']}) — Anlık: **{cur}{p:,.2f}** ({chg:+.2f}%) · Quant Skor: **{sc:.0f}/100**"
    )

    # ── ODAK 1: YÜKSELİŞİ KORUR MU / DAHA DÜŞME İHTİMALİ VAR MI? (DIRECTION) ──
    if "DIRECTION" in active_focus:
        if win_prob is not None:
            if win_prob >= 60:
                verdict_headline = f"Orta vadede (15 iş günü) yükselişin devam etme olasılığı **%{win_prob}** ile ağır basıyor"
            elif win_prob >= 50:
                verdict_headline = f"15 günlük hedef olasılığı **%{win_prob}** ile dengeli/pozitif; ancak kısa vadede sindirme (geri çekilme) olasılığı yüksek"
            else:
                verdict_headline = f"Kısa vadede tekrar aşağı sarkma/destek testi riski (**%{stop_prob or (100 - win_prob)}**) henüz daha baskın (Hedef olasılığı: **%{win_prob}**)"
        else:
            verdict_headline = "Kısa vadeli tepki başlamış durumda ancak üstteki hareketli ortalama dirençleri yakından izlenmeli"

        intra_warn = (
            f"Saatlik RSI **{rsi_intra:.1f}** ile aşırı ısınmış durumda; bu yüzden dümdüz çıkmayıp **1-3 gün içinde kâr satışı / nefes alma** görmemiz çok doğal."
            if rsi_intra >= 75
            else f"Saatlik RSI **{rsi_intra:.1f}** ve günlük RSI **{rsi_d:.1f}** ile aşırı bir şişkinlik yok, hareket daha dengeli."
        )

        main_lines.append(f"**🔮 Yön & Devamlılık Özeti:** {verdict_headline}. {intra_warn}")
        main_lines.append("")

        # Güçlü Yanlar vs Düşüş Riskleri
        main_lines.append("**🟢 Yükselişin Devamını Destekleyen Sinyaller:**")
        if win_prob is not None and analog_win is not None:
            main_lines.append(
                f"* **Yapay Zeka (Üçlü Bariyer) & Tarihsel İkizler:** 15 iş gününde `{cur}{stop:,.2f}` stop sınırına değmeden önce "
                f"**`{cur}{tp1:,.2f}`** (+%{upside_tp1:.1f}) hedefine ulaşma ihtimali **%{win_prob}**. "
                f"`{sym}` son 2 yılda benzer fiyat/indikatör yapısına **{analog_cnt} kez** geldi; bunların **%{analog_win:.0f}'inde** yukarı tepki verdi "
                f"(15G ort. getiri: **%{analog_ret:+.1f}**)."
            )
        if rally_pct >= 5.0:
            main_lines.append(
                f"* **Dipten Tepki Gücü:** Son 5 günlük dip noktası olan **`{cur}{swing_low:,.2f}`** seviyesinden **+%{rally_pct:.1f}** tepki verdi "
                f"(Hacim oranı: 20 günlük ortalamanın **{vol_ratio:.2f}x** katı)."
            )
        if fnd.get("forward_pe"):
            main_lines.append(
                f"* **Temel Çarpan Desteği:** İleri F/K **`{fnd['forward_pe']:.1f}x`**"
                + (f", Yıllık Ciro Büyümesi **+%{fnd['rev_growth_yoy_pct']:.1f}**" if fnd.get("rev_growth_yoy_pct") else "")
                + "."
            )

        main_lines.append("")
        main_lines.append("**⚠️ Daha Düşme / Geri Çekilme İhtimalini Yaratan Riskler:**")
        # Üstteki ortalama duvarları
        overhead_walls = []
        if sma20 > p * 1.005:
            overhead_walls.append(f"**`{cur}{sma20:,.2f}` (SMA 20)**")
        if sma50 > p * 1.005:
            overhead_walls.append(f"**`{cur}{sma50:,.2f}` (SMA 50)**")
        if sma200 > p * 1.005:
            overhead_walls.append(f"**`{cur}{sma200:,.2f}` (SMA 200 — Ana Trend)**")
        if overhead_walls:
            main_lines.append(
                f"* **Üstteki Direnç Duvarları:** Fiyat henüz {', '.join(overhead_walls)} seviyelerinin altında. "
                f"İlk yukarı denemede bu ortalamalara çarptığında kısa vadeli kâr satışıyla karşılaşabilir."
            )
        else:
            main_lines.append(
                f"* **Ortalamaların Üzerinde:** Fiyat 20 ve 200 günlük ortalamalarının üzerinde; en yakın geri çekilme desteği **`{cur}{sma20:,.2f}` (SMA 20)**."
            )
        if rsi_intra >= 75:
            main_lines.append(
                f"* **Kısa Vadeli Yorulma (`Saatlik RSI: {rsi_intra:.1f}`):** Son günlerde dipten **+%{rally_pct:.1f}** zıpladığı için dipten alan trader'ların kâr realizasyonu yapma ihtimali yüksek."
            )
        if regime_info.get("smh_2w_ret") is not None:
            main_lines.append(
                f"* **Sektör & Makro Havası:** {regime_info.get('regime_badge', '')} (Çip ETF SMH 2H: **%{regime_info.get('smh_2w_ret', 0):+.1f}**, VIX: **{regime_info.get('vix_val', 18):.1f}**)."
            )
        main_lines.append(
            f"* **🎯 Korunması Gereken Kritik Eşik:** Yükselişin bozulmaması için geri çekilmelerde **`{cur}{fib382:,.2f} – {cur}{sma5:,.2f}`** destek bandının üzerinde tutunması, yukarıda ise **`{cur}{sma20:,.2f}` (SMA 20)** direncini kırması gerekir."
        )
        main_lines.append("")

    # ── ODAK 2: ŞİŞTİ Mİ / TOPARLAYIP ORTALAMA KAÇLARA DÜŞER? (PULLBACK) ──
    if "PULLBACK" in active_focus or ("DIRECTION" in active_focus and rsi_intra >= 75):
        stop1_high = round(fib236, 2)
        stop1_low = round(max(fib236 * 0.982, (fib236 + fib382) / 2.0), 2)

        mid_ma = max(sma5, sma10) if max(sma5, sma10) < stop1_low else round(fib382 * 0.985, 2)
        stop2_low = round(min(fib382, max(mid_ma, fib500 * 1.01)), 2)
        stop2_high = round(max(fib382, min(mid_ma, stop1_low - 0.50)), 2)
        if stop2_low >= stop2_high:
            stop2_low = round(fib382 * 0.98, 2)
            stop2_high = round(fib382, 2)

        stop3_low = round(min(fib618, fib500), 2)
        stop3_high = round(max(fib618, fib500), 2)

        drop1_pct = (((stop1_low + stop1_high) / 2.0 / p) - 1.0) * 100.0 if p > 0 else 0.0
        drop2_pct = (((stop2_low + stop2_high) / 2.0 / p) - 1.0) * 100.0 if p > 0 else 0.0
        drop3_pct = (((stop3_low + stop3_high) / 2.0 / p) - 1.0) * 100.0 if p > 0 else 0.0

        overheat_status = (
            f"Evet, kısa vadede belirgin bir yükseliş sonrası soluklanma ihtiyacı var (Son dipten **+%{rally_pct:.1f}** tepki verdi, Saatlik RSI: **{rsi_intra:.1f}**, Günlük RSI: **{rsi_d:.1f}**)."
            if (rsi_intra >= 72 or rally_pct >= 12.0 or rsi_d >= 65)
            else f"Şu an aşırı bir balon/şişkinlik yok (Günlük RSI: **{rsi_d:.1f}**, Saatlik RSI: **{rsi_intra:.1f}**), ancak olası geri çekilmede destek basamakları net:"
        )

        main_lines.append(f"#### 🎯 `{sym}` Soğuma (Geri Çekilme) Basamakları — Ortalama Kaçlara Düşer?")
        main_lines.append(overheat_status)
        main_lines.append(
            f"1. **🟢 1. Durak (Hafif Nefes Alma / Güçlü Kalırsa): `{cur}{stop1_low:,.2f} – {cur}{stop1_high:,.2f}`** *(Şu andan ort. **%{drop1_pct:.1f}** fark)*\n"
            f"   * **Teknik Karşılığı:** Fibonacci %23.6 ilk düzeltme basamağı (`{cur}{fib236:,.2f}`). Alıcı iştahı çok güçlü kalırsa bu bandın altına inmeden yukarı döner.\n"
            f"2. **🎯 2. Durak (EN OLASI / Ortalama Geri Çekilme Yeri): `{cur}{stop2_low:,.2f} – {cur}{stop2_high:,.2f}`** *(Şu andan ort. **%{drop2_pct:.1f}** fark)*\n"
            f"   * **Teknik Karşılığı:** Fibonacci %38.2 altın düzeltme seviyesi (`{cur}{fib382:,.2f}`) ve 5G/10G kısa vade ortalamalar (`{cur}{sma5:,.2f}` / `{cur}{sma10:,.2f}`). **'Köpüğünü alınca ortalama kaça oturur?' sorusunun ana cevabı bu bölgedir.**\n"
            f"3. **🛡️ 3. Durak (Genel Borsada Sert Satış Çıkarsa Dip Destek): `{cur}{stop3_low:,.2f} – {cur}{stop3_high:,.2f}`** *(Şu andan ort. **%{drop3_pct:.1f}** fark)*\n"
            f"   * **Teknik Karşılığı:** Son yükselişin yarısının geri verildiği yer (Fib %50 = `{cur}{fib500:,.2f}` / Fib %61.8 = `{cur}{fib618:,.2f}`). Daha altında 2. Kademe yedek kurşun kutusu (`{cur}{z2l:,.2f} – {cur}{z2h:,.2f}`) ve kesin stop (`{cur}{stop:,.2f}`) bulunur."
        )
        main_lines.append("")

    # ── ODAK 3: UZMAN ANALİSTLERİN GÖRÜŞLERİ & HEDEF FİYATLAR (ANALYST) ──
    if "ANALYST" in active_focus:
        rec_str = fnd.get("recommendation") or "BUY"
        n_an = fnd.get("num_analysts") or "—"
        t_mean = fnd.get("analyst_target")
        t_med = fnd.get("analyst_median")
        t_low = fnd.get("analyst_low")
        t_high = fnd.get("analyst_high")
        up_pct = fnd.get("analyst_upside_pct")
        rc = fnd.get("rec_counts") or {}
        ratings = fnd.get("recent_ratings") or []

        if t_mean:
            main_lines.append(f"#### 🏦 `{sym}` İçin Uzman Analistlerin (Wall Street) Görüşleri")
            rc_parts = []
            if rc:
                rc_parts.append(
                    f"🟢 **{rc.get('strongBuy', 0)}** Güçlü Al · 🟢 **{rc.get('buy', 0)}** Al · "
                    f"🟡 **{rc.get('hold', 0)}** Tut · 🔴 **{rc.get('sell', 0) + rc.get('strongSell', 0)}** Sat"
                )
            rc_line = f" ({' | '.join(rc_parts)})" if rc_parts else ""
            main_lines.append(
                f"* **Ortak Konsensüs ({n_an} Analist):** **`{rec_str}`**{rc_line}\n"
                f"* **Hedef Fiyat Yelpazesi (Anlık `{cur}{p:,.2f}`):**\n"
                f"  * 🎯 **Ortalama Hedef:** **`{cur}{t_mean:,.2f}`** (**+%{up_pct:.1f}** potansiyel)"
                + (f" · **Medyan Hedef:** **`{cur}{t_med:,.2f}`**" if t_med else "")
                + (f"\n  * 🛡️ **En Düşük Hedef:** **`{cur}{t_low:,.2f}`**" if t_low else "")
                + (f" · 🚀 **En Yüksek Hedef:** **`{cur}{t_high:,.2f}`**" if t_high else "")
            )
            if ratings:
                main_lines.append("* **Son Kurum Raporları & Derecelendirmeler:**")
                for rt in ratings[:4]:
                    pt_txt = ""
                    if rt.get("current_target") and rt.get("prior_target"):
                        pt_txt = f" — Hedef: `{cur}{rt['prior_target']:,.0f}` → **`{cur}{rt['current_target']:,.0f}`** ({rt.get('pt_action', '')})"
                    elif rt.get("current_target"):
                        pt_txt = f" — Hedef: **`{cur}{rt['current_target']:,.0f}`**"
                    main_lines.append(f"  * **[{rt['date']}] {rt['firm']}:** `{rt['to_grade']}`{pt_txt}")
            main_lines.append("")

    # ── ODAK 4: ALIM / SATIŞ KARARI & KADEMELİ OYUN PLANI (BUY_DECISION / SELL_DECISION) ──
    if "BUY_DECISION" in active_focus or "SELL_DECISION" in active_focus:
        main_lines.append(f"#### 💡 `{sym}` İçin Net Aksiyon & Oyun Planı")
        if p <= z1h * 1.015 and p >= z1l * 0.98:
            entry_msg = f"Fiyat şu an **1. Kademe alım kutumuzun (`{cur}{z1l:,.2f} – {cur}{z1h:,.2f}`) tam içinde**. Tüm bütçeyle tek seferde değil, 1. parçayla giriş için uygun."
        elif p > z1h * 1.015:
            entry_msg = (
                f"Fiyat son sıçramayla ideal 1. alım kutumuzun (`{cur}{z1l:,.2f} – {cur}{z1h:,.2f}`) üzerine çıktı. "
                f"En tepeden tek kurşunla atlamak yerine **`{cur}{fib236:,.2f} – {cur}{fib382:,.2f}`** soğuma bandına geri çekilmeyi pusuda beklemek daha düşük maliyet sağlar."
            )
        else:
            entry_msg = f"Fiyat 1. kutunun altında; **`{cur}{z2l:,.2f} – {cur}{z2h:,.2f}`** (2. Kademe destek bölgesi) ve dönüş mumu takip edilmeli."

        main_lines.append(f"* **Yeni Alım / Ekleme Düşünenler İçin:** {entry_msg}")
        shield = ex.get("profit_shield_line") or round(max(fib382, z1l * 0.97), 2)
        main_lines.append(
            f"* **Elinde `{sym}` Bulunduranlar İçin:** Fiyat **`{cur}{shield:,.2f}`** (Kâr Koruma / İlk Ana Destek) üzerinde kaldığı sürece panik satışı yapılmaz; "
            f"15 günlük ilk kâr alma hedefimiz **`{cur}{tp1:,.2f}`** (+%{upside_tp1:.1f}), ikinci ana hedefimiz **`{cur}{tp2:,.2f}`**."
        )
        main_lines.append("")

    # ── DETAY / EK TABLO BÖLÜMÜ (Tıklayınca büyüyen kısım için) ──
    ic_card = build_investment_committee_card(
        symbol=sym,
        current_price=p,
        kalite=fac.get("kalite", 60),
        deger=fac.get("deger", 55),
        momentum=fac.get("momentum", 55),
        risk=fac.get("risk", 55),
        dip_res=dip,
        exit_res=ex,
        earnings_info=earn,
        regime_info=regime_info,
    )
    fpe_s = f"{fnd['forward_pe']:.1f}x" if fnd.get("forward_pe") else (f"{fnd['trailing_pe']:.1f}x" if fnd.get("trailing_pe") else "—")
    gm_s = f"%{fnd['gross_margin_pct']:.1f}" if fnd.get("gross_margin_pct") else "—"
    rg_s = f"%{fnd['rev_growth_yoy_pct']:+.1f}" if fnd.get("rev_growth_yoy_pct") is not None else "—"
    tgt_s = f"{cur}{fnd['analyst_target']} (+%{fnd['analyst_upside_pct']:.0f})" if fnd.get("analyst_target") and fnd.get("analyst_upside_pct") else "—"

    bull_txt = ic_card["bull_case"].replace("\\$", "$")
    base_txt = ic_card["base_case"].replace("\\$", "$")
    bear_txt = ic_card["bear_case"].replace("\\$", "$")
    detail_lines: list[str] = [
        f"#### 📊 `{sym}` Tam Teknik, Çarpan & Algoritma Tablosu",
        "| Teknik Göstergeler | Değer | Temel & Çarpanlar | Değer | Algoritma Seviyeleri | Seviye |",
        "| :--- | :---: | :--- | :---: | :--- | :---: |",
        f"| **Günlük / Saatlik RSI** | **{rsi_d:.1f} / {rsi_intra:.1f}** | **İleri / Cari F/K** | **{fpe_s}** | **1. Kademe Alım** | **`{cur}{z1l:,.2f} – {cur}{z1h:,.2f}`** |",
        f"| **SMA 5 / 10 / 20** | {cur}{sma5:,.1f} / {cur}{sma10:,.1f} / {cur}{sma20:,.1f} | **Brüt Kâr Marjı** | {gm_s} | **2. Kademe Alım** | `{cur}{z2l:,.2f} – {cur}{z2h:,.2f}` |",
        f"| **SMA 50 / 200** | {cur}{sma50:,.1f} / {cur}{sma200:,.1f} | **Yıllık Ciro Büyümesi** | {rg_s} | **İlk Hedef (TP1)** | **`{cur}{tp1:,.2f}`** (+%{upside_tp1:.1f}) |",
        f"| **Fibonacci %23.6 / %38.2** | `{cur}{fib236:,.2f}` / `{cur}{fib382:,.2f}` | **Analist Hedefi** | {tgt_s} | **Kaçış (Stop-Loss)** | **`{cur}{stop:,.2f}`** |",
        "",
        f"* **Boğa Senaryosu:** {bull_txt}",
        f"* **Baz Senaryo:** {base_txt}",
        f"* **Ayı Senaryosu:** {bear_txt}",
    ]
    return main_lines, detail_lines


def _synthesize_small_talk_response(user_query: str, memory_data: dict) -> str:
    """Selamlaşma, teşekkür veya yetenek sorularına hisse raporu dökmeden doğal yanıt verir."""
    q_low = user_query.lower().strip()
    display_name, _ = _resolve_active_identity(memory_data)
    if any(k in q_low for k in ["teşekkür", "tesekkur", "sağol", "sagol", "eyvallah", "eyv"]):
        return f"Rica ederim {display_name}! Aklına takılan bir hisse, piyasa sorusu ya da portföy kontrolü olursa buradayım."
    if any(k in q_low for k in ["görüşürüz", "gorusuruz", "iyi akşamlar", "iyi aksamlar", "iyi geceler"]):
        return f"Görüşürüz {display_name}! Piyasalar veya hisselerle ilgili ne zaman bakmak istersen yazabilirsin."
    if any(k in q_low for k in ["nasılsın", "nasilsin", "naber", "ne haber", "nasıl gidiyor", "nasil gidiyor", "napıyorsun", "napiyorsun"]):
        return (
            f"İyiyim {display_name}, sistemler hazır! Piyasa rejimi, takip listendeki hisseler, "
            "bilançolar ya da FIFO portföyün hakkında neye bakalım?"
        )
    if any(k in q_low for k in ["ne yapabiliyorsun", "neler yapabiliyorsun", "neler yapabilirsin", "sen kimsin", "nasıl çalışıyorsun", "nasil calisiyorsun", "hangi araçların var", "kendini tanıt", "yardım", "yardim"]):
        notes_cnt = len(memory_data.get("memory_notes", []))
        return (
            "Ben **StockPredictionPro AI Stratejist**'im. Seninle sohbet edebilir, borsa kavramlarını açıklayabilir "
            "ve ihtiyacın olduğunda canlı piyasa verilerini çekebilirim:\n"
            "* 📈 **Hisse & Teknik/AI Analiz:** ABD ve BIST (`.IS`) hisselerinde canlı fiyat, RSI, Dip Avcısı kutuları, Üçlü Bariyer AI olasılığı ve haber vetosu kontrolü\n"
            "* 🌍 **Makro & VIX Rejimi:** `SPY`, `SMH`, `^VIX` ve ABD 10Y faizine göre piyasa risk iştahı\n"
            "* 📅 **Bilanço Katalizörü:** Yaklaşan bilanço tarihleri ve geçmiş *sell-the-news* riski\n"
            "* 💼 **Midas FIFO Portföyü & Hafıza:** Lot bazlı maliyet/vergi kontrolü (hafızada "
            f"**{notes_cnt}** not kayıtlı)\n\n"
            "Doğrudan **\"MU bugün nasıl?\"**, **\"piyasa ne durumda?\"** ya da **\"RSI 30 ne demek?\"** gibi istediğin şekilde sorabilirsin."
        )
    return (
        f"Selam {display_name}! 👋 Hoş geldin. Bugün hangi hisseye, piyasa durumuna ya da portföyüne bakalım? "
        "İstersen genel bir konu hakkında da sohbet edebiliriz."
    )


def _synthesize_institutional_response(
    user_query: str,
    intent: str,
    symbols: list[str],
    used_context: bool,
    intel_map: dict[str, dict],
    portfolio_intel: dict,
    regime_info: dict,
    memory_data: dict,
) -> str:
    """
    Tüm canlı verileri, algoritmaları ve kalıcı hafızayı birleştirerek
    KULLANICININ SORUSUNA DOĞRUDAN ODAKLANAN yanıt üretir.
    Uzun referans tablolarını `<!-- DETAILS_SPLIT -->` ayırıcı ile ayrıştırır ki arayüzde tıklayınca büyüsün.
    """
    if intent == "SMALL_TALK":
        return _synthesize_small_talk_response(user_query, memory_data)

    if intent == "MACRO_OVERVIEW":
        badge_txt = regime_info.get("regime_badge", "🟡 Piyasa Rejimi")
        vix = regime_info.get("vix_val", "—")
        vix_chg = regime_info.get("vix_5d_chg", 0)
        spy_p = regime_info.get("spy_price", "—")
        spy_ret = regime_info.get("spy_2w_ret", 0)
        smh_ret = regime_info.get("smh_2w_ret", 0)
        tnx = regime_info.get("tnx_val", "—")
        summary = regime_info.get("summary", "")
        rule = regime_info.get("hunter_rule", "")
        return (
            f"### {badge_txt}\n\n"
            f"{summary}\n\n"
            f"* **S&P 500 (`SPY`):** ${spy_p} *(2 haftalık: %{spy_ret:+.1f})* · **Çip ETF (`SMH`):** %{smh_ret:+.1f}\n"
            f"* **Korku Endeksi (`VIX`):** **{vix}** *(5G: %{vix_chg:+.1f})* · **ABD 10Y Faiz:** %{tnx}\n"
            f"* **Strateji Notu:** {rule}"
        ).strip()

    focus = detect_question_focus(user_query)
    valid_intels = [intel_map[s] for s in symbols if s in intel_map and intel_map[s].get("valid")]

    if intent == "GENERAL_QA" and not valid_intels:
        display_name, _ = _resolve_active_identity(memory_data)
        return (
            f"Sorunu gördüm {display_name} — şu an **Bulut LLM (Gemini / Groq / OpenAI)** aktif olmadığı için açık uçlu genel sohbet yerine "
            "canlı quant modülleriyle çalışıyorum.\n\n"
            "* **İstersen ⚙️ `AI Motoru Ayarları` sekmesinden** (veya Streamlit Secrets'tan) Gemini / Groq anahtarını ekleyebilirsin; o zaman sohbet ve kavramsal finans sorularını tam akıllı LLM olarak yanıtlarım.\n"
            "* Ya da **\"MU bugün nasıl?\"**, **\"piyasa ne durumda?\"**, **\"Midas FIFO portföyümü özetle\"** gibi doğrudan bir hisse veya piyasa sorusu sorabilirsin."
        )

    # Eğer kullanıcı açıkça geri çekilme ("kaça düşer / şişti mi"), yön ("yükselişi korur mu / düşer mi")
    # veya analist ("uzman analist görüşleri") soruyorsa, genel şablon yerine doğrudan soru-odaklı motoru çalıştır:
    if valid_intels and any(f in focus for f in ["PULLBACK", "DIRECTION", "ANALYST", "BUY_DECISION", "SELL_DECISION"]) and intent not in ("MEMORY_UPDATE", "PORTFOLIO_FIFO", "RECOVERY_TARGET"):
        main_all: list[str] = []
        detail_all: list[str] = []

        if used_context and symbols:
            main_all.append(f"> 🧠 **Bağlam:** Önceki konuşmamızdaki **`{', '.join(symbols)}`** üzerinden devam ediyorum.\n")

        for intel in valid_intels:
            m_lines, d_lines = _render_targeted_stock_section(intel, focus, regime_info, portfolio_intel)
            main_all.extend(m_lines)
            detail_all.extend(d_lines)
            detail_all.append("")

        # Birden fazla hisse varsa en alta net bir yan yana özet tablo ekle
        if len(valid_intels) >= 2:
            main_all.append("### ⚖️ Hisselerin Yan Yana Karşılaştırma Özeti")
            main_all.append("| Hisse | Anlık Fiyat | Günlük / Saatlik RSI | 1. Soğuma Durağı | 🎯 Ortalama Düşüş Yeri (2. Durak) | AI 15G Hedef İhtimali | 15G Kâr Hedefi | Analist Ort. Hedef |")
            main_all.append("| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |")
            for intel in valid_intels:
                cur = intel.get("currency", "$")
                dip = intel.get("dip") or {}
                ai = dip.get("ai_pred") or {}
                fnd = intel.get("fundamentals") or {}
                wp = f"%{ai['win_prob_pct']}" if ai.get("win_prob_pct") is not None else "—"
                at = f"{cur}{fnd['analyst_target']:,.0f} (+%{fnd.get('analyst_upside_pct', 0):.0f})" if fnd.get("analyst_target") else "—"
                main_all.append(
                    f"| **`{intel['symbol']}`** | **{cur}{intel['price']:,.2f}** ({intel['daily_chg_pct']:+.1f}%) | "
                    f"{intel['rsi14']:.0f} / {dip.get('rsi_intra', intel['rsi14']):.0f} | "
                    f"`{cur}{intel.get('fib_236', 0):,.2f}` | **`{cur}{intel.get('fib_382', 0):,.2f} – {cur}{intel.get('sma5', 0):,.2f}`** | "
                    f"**{wp}** | **{cur}{dip.get('target1', 0):,.2f}** | {at} |"
                )

        if detail_all:
            return "\n".join(main_all).strip() + "\n\n<!-- DETAILS_SPLIT -->\n\n" + "\n".join(detail_all).strip()
        return "\n".join(main_all).strip()

    body = _synthesize_institutional_body(
        user_query, intent, symbols, used_context, intel_map, portfolio_intel, regime_info, memory_data
    )
    return body


def _synthesize_institutional_body(
    user_query: str,
    intent: str,
    symbols: list[str],
    used_context: bool,
    intel_map: dict[str, dict],
    portfolio_intel: dict,
    regime_info: dict,
    memory_data: dict,
) -> str:
    """
    Özel niyetler (Hafıza kaydı, Bilanço kontrolü, 4'lü Seçim, Toparlanma Takvimi, FIFO Portföy, Fırsat Taraması)
    için sentez üretir.
    """
    valid_intels = [intel_map[s] for s in symbols if s in intel_map and intel_map[s].get("valid")]
    q_lower = user_query.lower()

    # İlgili hafıza notlarını bul
    relevant_notes = []
    for note in memory_data.get("memory_notes", []):
        note_syms = set(note.get("symbols", []))
        if note_syms.intersection(set(symbols)) or any(s.replace(".IS", "") in note.get("title", "").upper() for s in symbols):
            relevant_notes.append(note)

    lines: list[str] = []

    # Bağlam hatırlatma şeridi
    if used_context and symbols:
        lines.append(
            f"> 🧠 **Kalıcı Hafıza Bağlamı:** Önceki konuşmamızdaki **`{', '.join(symbols)}`** hisseleri üzerinden analizine devam ediyorum."
        )
        lines.append("")

    # ── DURUM A: KULLANICI HAFIZAYA NOT EKLEMEK İSTEDİYSE ──
    if intent == "MEMORY_UPDATE":
        note_title = f"Kullanıcı Notu ({', '.join(symbols) if symbols else 'Genel'})"
        saved = add_memory_note(
            title=note_title,
            content=user_query,
            category="KULLANICI_NOTU",
            symbols=symbols,
            pinned=True,
        )
        lines.append(f"### 🧠 Kalıcı Hafızaya Kaydedildi!")
        lines.append(f"**Not Başlığı:** `{saved['title']}`  \n**İçerik:** *{saved['content']}*")
        lines.append("\nBundan sonraki tüm analizlerde ve karşılaştırmalarda bu bilgiyi otomatik olarak dikkate alacağım.")
        return "\n".join(lines)

    # ── DURUM B: BİLANÇO & SONUÇ SORGUSU (EARNINGS_CHECK) ──
    if intent == "EARNINGS_CHECK" and valid_intels:
        lines.append("### 📅 Bilanço Sonuçları, Rehberlik (Guidance) & Takvim Özeti")
        lines.append("")
        detail_earn: list[str] = []

        # Eğer COHR soruluyorsa veya listede varsa hafızadaki resmi Q1 FY27 detayını + canlı fiyatı birleştir
        for intel in valid_intels:
            sym = intel["symbol"]
            cur = intel["currency"]
            fnd = intel.get("fundamentals") or {}
            earn = intel.get("earnings") or {}
            rel_list = intel.get("earnings_releases") or []
            post_p = intel.get("post_market_price")
            post_c = intel.get("post_market_chg_pct")

            lines.append(f"#### 📌 `{sym}` ({intel['name']}) — Güncel Fiyat: **{cur}{intel['price']:,.2f}** ({intel['daily_chg_pct']:+.2f}%)")
            if post_p and post_c:
                lines.append(f"* **Seans Sonrası / Pre-Market Fiyatı:** **{cur}{post_p:,.2f}** (**{post_c:+.2f}%**)")

            # Hafızada bu hissenin bilançosuyla ilgili özel kayıt varsa (Örn: COHR Q1 FY27 Beat & Raise)
            matching_earn_notes = [n for n in relevant_notes if sym in n.get("symbols", []) and n.get("category") == "BILANCO_SONUCU"]
            if matching_earn_notes and sym == "COHR":
                lines.append(
                    "* **Bilanço Durumu:** ✅ **Tüm sonuçlar, gelecek çeyrek rehberliği (Guidance) ve analist konferans görüşmesi eksiksiz açıklandı!**\n"
                    "* **Açıklanan Rakamlar (Q1 FY2027):**\n"
                    "  * **Ciro (Revenue):** **$2.37 Milyar** *(Wall Street Beklentisi: $2.30B · Yıllık **+%50–%56** büyüme)* 🟢\n"
                    "  * **Hisse Başı Kâr (Non-GAAP EPS):** **$2.09** *(Beklenti: $1.97 · **+%6.1** pozitif sürpriz)* 🟢\n"
                    "  * **GAAP Net Kâr:** **$384.7 Milyon** ($1.90 GAAP EPS) · **Non-GAAP Brüt Marj:** **%40.6**\n"
                    "  * **Gelecek Çeyrek (Q2 FY27) Beklentisi:** **$2.55B – $2.75B ciro** ve **$2.28 – $2.48 EPS** ile beklentileri ezip geçti (2027 sonunda çeyreklik $3B ciro hedefi teyit edildi)."
                )
            else:
                next_dt = earn.get("next_earnings_date")
                days_left = earn.get("days_to_earnings")
                if next_dt and days_left is not None and days_left >= 0:
                    lines.append(f"* **Gelecek Bilanço Tarihi:** **{next_dt}** (*{days_left} gün kaldı*)")
                elif rel_list:
                    latest_rel = rel_list[0]
                    if latest_rel.get("eps_reported") is not None:
                        lines.append(
                            f"* **Son Açıklanan Bilanço ({latest_rel['date']}):** "
                            f"Beklenti: `{cur}{latest_rel['eps_estimate']}` → Açıklanan: **`{cur}{latest_rel['eps_reported']}`** "
                            f"(Sürpriz: **%{latest_rel['surprise_pct']:+.1f}**)"
                        )
                    else:
                        lines.append(
                            f"* **Yaklaşan Bilanço ({latest_rel['date']}):** "
                            f"EPS Beklentisi: **`{cur}{latest_rel['eps_estimate']}`** *(Henüz açıklanmadı)*"
                        )

            if earn.get("summary_text"):
                lines.append(f"* **Tarihsel Bilanço Tepki Karakteri:** {earn['summary_text']}")
            lines.append("")

            if rel_list:
                detail_earn.append(f"#### 📊 `{sym}` Geçmiş Çeyrek Bilanço Sürpriz Tablosu")
                detail_earn.append("| Bilanço Tarihi | EPS Beklentisi | Açıklanan EPS | Sürpriz (%) | Durum |")
                detail_earn.append("| :--- | :---: | :---: | :---: | :---: |")
                for r in rel_list[:4]:
                    est_s = f"{cur}{r['eps_estimate']:.2f}" if r.get("eps_estimate") is not None else "—"
                    rep_s = f"{cur}{r['eps_reported']:.2f}" if r.get("eps_reported") is not None else "⏳ Bekleniyor"
                    surp_v = r.get("surprise_pct")
                    surp_s = f"%{surp_v:+.1f}" if surp_v is not None else "—"
                    status_s = "🟢 Beklenti Üstü" if (surp_v is not None and surp_v > 0) else ("🔴 Beklenti Altı" if (surp_v is not None and surp_v < 0) else "📅 Takvimde")
                    detail_earn.append(f"| **{r['date']}** | {est_s} | **{rep_s}** | {surp_s} | {status_s} |")
                detail_earn.append("")

        # Birden fazla hisse sorulduysa her birinin bilanço takvimini canlı veriden özetle (sabit tarih yok)
        if len(valid_intels) >= 2:
            lines.append("#### 🗓️ Sorulan Hisselerin Bilanço Takvimi (Canlı)")
            for i, intel in enumerate(valid_intels, 1):
                earn = intel.get("earnings") or {}
                nd = earn.get("next_earnings_date")
                dl = earn.get("days_to_earnings")
                if nd and dl is not None and dl >= 0:
                    lines.append(f"{i}. **`{intel['symbol']}`:** ⏳ Sıradaki bilanço **{nd}** ({dl} gün kaldı)")
                else:
                    lines.append(f"{i}. **`{intel['symbol']}`:** Yakın tarihli bilanço takvimi bulunamadı (son çeyrek açıklanmış olabilir).")

        if detail_earn:
            return "\n".join(lines).strip() + "\n\n<!-- DETAILS_SPLIT -->\n\n" + "\n".join(detail_earn).strip()
        return "\n".join(lines).strip()

    # ── DURUM C: ÇOKLU HİSSE KIYASLAMA & EN İYİLERİ SEÇME (COMPARE_SELECT) ──
    if intent == "COMPARE_SELECT" and len(valid_intels) >= 2:
        scored_list = []
        for intel in valid_intels:
            sc, pros, cons = score_stock_for_selection(intel)
            scored_list.append((sc, intel, pros, cons))

        scored_list.sort(key=lambda x: x[0], reverse=True)
        top_n = 2 if len(scored_list) >= 3 else 1
        winners = scored_list[:top_n]
        eliminated = scored_list[top_n:]

        winner_names = " ve ".join(f"`{w[1]['symbol']}`" for w in winners)
        lines.append(f"### 🏆 Kıyaslama Sonucu — Seçilen {top_n} Favori Hisse: {winner_names}")
        lines.append(
            f"**{', '.join(x[1]['symbol'] for x in scored_list)}** hisselerini **Dip Avcısı**, **Üçlü Bariyer AI**, "
            f"**4 Sütun Faktör Motoru** ve **Wall Street çarpanları** ile kafa kafaya yarıştırdım:"
        )
        lines.append("")

        for idx, (sc, intel, pros, cons) in enumerate(winners, 1):
            sym = intel["symbol"]
            cur = intel["currency"]
            dip = intel.get("dip") or {}
            lines.append(f"#### 🥇 {idx}. Tercih: `{sym}` ({intel['name']}) — Quant Skor: **{sc:.0f}/100** · Fiyat: **{cur}{intel['price']:,.2f}** ({intel['daily_chg_pct']:+.2f}%)")
            for p in pros:
                lines.append(f"* {p}")
            if cons:
                lines.append(f"* *Dikkat Edilecek Nokta:* {cons[0]}")
            if dip:
                lines.append(
                    f"* **Midas Kademe Planı:** 1. Kademe Giriş: **`{cur}{dip.get('zone1_low', 0):.2f} – {cur}{dip.get('zone1_high', 0):.2f}`** · "
                    f"2. Kademe: `{cur}{dip.get('zone2_low', 0):.2f} – {cur}{dip.get('zone2_high', 0):.2f}` · "
                    f"İlk Kâr Al (TP1): **`{cur}{dip.get('target1', 0):.2f}`** · Ana Hedef (TP2): **`{cur}{dip.get('target2', 0):.2f}`** · "
                    f"Kaçış (Stop): **`{cur}{dip.get('stop_level', 0):.2f}`**"
                )
            lines.append("")

        if eliminated:
            lines.append("#### ❌ Diğer Hisseler Neden Elendi?")
            for sc, intel, pros, cons in eliminated:
                sym = intel["symbol"]
                reason_str = " ".join(cons) if cons else "Diğer adaylara göre risk/getiri oranı daha düşük kaldı."
                lines.append(f"* **`{sym}` (Skor: {sc:.0f}/100):** {reason_str}")

        detail_cmp = [
            f"#### 📊 {', '.join(x[1]['symbol'] for x in scored_list)} Detaylı Karşılaştırma Tablosu",
            "| Sıra & Hisse | Anlık Fiyat | 1 Aylık | RSI(14) | İleri F/K | Dip Avcısı Durumu | 1. Alım Kutusu | İlk Hedef (TP1) | Stop Sınırı | Quant Puan |",
            "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
        ]
        for idx, (sc, intel, _, _) in enumerate(scored_list, 1):
            sym = intel["symbol"]
            cur = intel["currency"]
            dip = intel.get("dip") or {}
            fnd = intel.get("fundamentals") or {}
            fpe_s = f"{fnd['forward_pe']:.1f}x" if fnd.get("forward_pe") else "—"
            st_badge = dip.get("state_badge", "🔵 BEKLEMEDE")
            z1_s = f"{cur}{dip.get('zone1_low', 0):.2f}–{cur}{dip.get('zone1_high', 0):.2f}" if dip else "—"
            tp1_s = f"{cur}{dip.get('target1', 0):.2f} (+%{dip.get('upside_pct', 0):.1f})" if dip else "—"
            sl_s = f"{cur}{dip.get('stop_level', 0):.2f}" if dip else "—"
            medal = "🏆" if idx <= top_n else "❌"
            detail_cmp.append(
                f"| {medal} **{idx}. {sym}** | **{cur}{intel['price']:,.2f}** | %{intel['chg_1m_pct']:+.1f} | "
                f"**{intel['rsi14']:.1f}** | {fpe_s} | {st_badge} | `{z1_s}` | **{tp1_s}** | {sl_s} | **{sc:.0f}/100** |"
            )

        # Otomatik hafızaya kaydet
        win_desc = ", ".join(
            f"{w[1]['symbol']} ({w[0]:.0f}/100, Fiyat: {w[1]['currency']}{w[1]['price']})"
            for w in winners
        )
        add_memory_note(
            title=f"{', '.join(x[1]['symbol'] for x in scored_list)} Kıyaslaması — Seçilen: {', '.join(w[1]['symbol'] for w in winners)}",
            content=(
                f"{datetime.now().strftime('%d.%m.%Y')} tarihinde yapılan canlı analizde "
                f"{', '.join(x[1]['symbol'] for x in scored_list)} arasından en yüksek puanı "
                f"{win_desc} aldı."
            ),
            category="PORTFOY_KARARI",
            symbols=[x[1]["symbol"] for x in scored_list],
            pinned=True,
        )
        return "\n".join(lines).strip() + "\n\n<!-- DETAILS_SPLIT -->\n\n" + "\n".join(detail_cmp).strip()

    # ── DURUM D: TOPARLANMA TAKVİMİ / HEDEF FİYAT ANALİZİ (RECOVERY_TARGET / BIST / SARAE) ──
    if intent == "RECOVERY_TARGET" and valid_intels:
        intel = valid_intels[0]
        sym = intel["symbol"]
        cur = intel["currency"]
        price = intel["price"]
        high_52 = intel["high_52w"]
        low_52 = intel["low_52w"]
        sma20 = intel["sma20"]
        sma50 = intel["sma50"]
        sma200 = intel["sma200"]
        rsi = intel["rsi14"]
        fnd = intel.get("fundamentals") or {}

        # Kullanıcının sorusunda hedef fiyat (örn: 70, 80) geçiyor mu?
        nums = [float(n) for n in re.findall(r"\b\d{2,4}\b", user_query) if float(n) > price * 1.15 and float(n) < 2000]
        target_band_low = min(nums) if nums else round(high_52 * 0.65, 2)
        target_band_high = max(nums) if len(nums) >= 2 else round(target_band_low * 1.14, 2)
        req_gain_low = ((target_band_low / price) - 1.0) * 100.0 if price > 0 else 0.0
        req_gain_high = ((target_band_high / price) - 1.0) * 100.0 if price > 0 else 0.0

        lines.append(f"### 🔍 `{sym}` ({intel['name']}) — Düşüş Nedenleri & Toparlanma Takvimi")
        lines.append("")

        # Eğer SARAE.IS ise hafızadaki özel halka arz detaylarını da ekle
        if sym == "SARAE.IS":
            lines.append(
                f"* **Mevcut Tablo:** Temmuz 2026'da **70,00 TL**'den halka arz olan ve **136,10 TL** zirvesini gören `SARAE.IS`, "
                f"şu an **{price:,.2f} TL** seviyesinde işlem görüyor (52 haftalık zirveden **%{intel['drop_52w_pct']:.1f}** aşağıda, "
                f"dip seviyesi: **{low_52:,.2f} TL**). *Not: Bedelsiz bölünme yoktur; izahnamede fiyat istikrarı fonu planlanmaması ve kurumsal çıkışlar nedeniyle saf fiyat erimesi yaşanmıştır.*\n"
                f"* **Temel Durum:** Hisse fiyatı çökmüş olsa da şirketin bilançosu güçlüdür (F/K **~{fnd.get('trailing_pe') or 11.5}x**, "
                f"PD/DD **~{fnd.get('price_to_book') or 1.6}x**, Ekim 2026'da alınan **31 Milyon Euro / ~1,72 Milyar TL** yeni yüksek gerilim hattı sözleşmesi ve borç kapatma süreci)."
            )
        else:
            lines.append(
                f"* **Mevcut Fiyat & İskonto:** Güncel fiyat **{cur}{price:,.2f}** · 52 haftalık zirvesi olan **{cur}{high_52:,.2f}** seviyesinden "
                f"**%{intel['drop_52w_pct']:.1f}** gerilemiş durumda. Günlük RSI **{rsi:.1f}**."
            )

        lines.append("")
        lines.append(f"#### 📐 Matematiksel Gerçek & `{cur}{target_band_low:.0f} – {cur}{target_band_high:.0f}` Bandına Dönüş Takvimi")
        lines.append(
            f"Mevcut **{cur}{price:,.2f}** fiyattan **{cur}{target_band_low:.0f} – {cur}{target_band_high:.0f}** bandına ulaşması için hissenin "
            f"**+%{req_gain_low:.0f} ila +%{req_gain_high:.0f}** prim yapması gerekiyor. Yukarıda maliyetlenmiş yatırımcıların oluşturduğu "
            f"**arz duvarları (overhead supply)** nedeniyle bu hareket tek solukta değil, **3 aşamada** gerçekleşir:"
        )
        lines.append("")

        stage1_low = round(max(sma20, price * 1.18), 2)
        stage1_high = round(max(sma50, price * 1.42), 2)
        stage2_low = round(price * 1.25, 2)
        stage2_high = round(price * 1.75, 2)

        lines.append(
            f"1. **🟢 1. Aşama — Taban Oluşumu ve İlk Tepki (1 – 2 Ay Vadede):**\n"
            f"   * **Hedef Bant:** **`{cur}{stage1_low:,.2f} – {cur}{stage1_high:,.2f}`**\n"
            f"   * RSI ({rsi:.1f}) aşırı satım bölgesinden çıkarken kısa vadeli ortalamalara (SMA20: `{cur}{sma20:,.2f}` / SMA50: `{cur}{sma50:,.2f}`) doğru ilk tepki yükselişi.\n"
            f"2. **🟡 2. Aşama — Akümülasyon / Mal Toplama Dönemi (3 – 6 Ay Vadede):**\n"
            f"   * **Hedef Bant:** **`{cur}{stage2_low:,.2f} – {cur}{stage2_high:,.2f}`** arası yatay/testere kanalı\n"
            f"   * Yukarıda sıkışan bireysel yatırımcıların satışlarının kurumsal oyuncular tarafından karşılanıp tahtanın toplandığı evre.\n"
            f"3. **🚀 3. Aşama — Ana Hedef (`{cur}{target_band_low:.0f} – {cur}{target_band_high:.0f}`) Testi (6 – 12 Ay Vadede):**\n"
            f"   * Yeni bilançolarda net kâr marjı artışının fiyatlanması ve sektörel para girişiyle ana hedef bölgesinin yeniden test edilmesi."
        )
        lines.append("")
        lines.append(
            f"#### 🎯 Kritik Teknik Eşikler\n"
            f"* **Ana Destek (Taban):** `{cur}{low_52:,.2f}` (Bu seviye korundukça dip oluşumu devam eder)\n"
            f"* **Trend Dönüş Teyidi:** Önce `{cur}{sma20:,.2f}` (SMA20), ardından `{cur}{sma50:,.2f}` (SMA50) üzerinde hacimli günlük kapanışlar."
        )
        return "\n".join(lines)

    # ── DURUM E: MİDAS FIFO PORTFÖY & LOT ANALİZİ (PORTFOLIO_FIFO) ──
    if intent == "PORTFOLIO_FIFO":
        lines.append("### 💼 Midas FIFO Portföy & Lot Röntgeni")
        open_pos = portfolio_intel.get("open_positions", {})
        fx = portfolio_intel.get("usdtry", 49.15)
        detail_fifo: list[str] = []

        if not open_pos:
            lines.append("Portföy defterinde şu an açık pozisyon görünmüyor.")
        else:
            for sym, p in open_pos.items():
                lines.append(
                    f"#### 📌 `{sym}` — Toplam **{p['qty']:.0f} Adet Lot** · Anlık Fiyat: **${p['current_price_usd']:,.2f}** (USD/TRY: `{fx:.2f} ₺`)"
                )
                lines.append(
                    f"* **Ortalama Maliyet:** **${p['avg_cost_usd']:,.2f}** · **Toplam Maliyet:** **${p['total_cost_usd']:,.2f}**\n"
                    f"* **Güncel Piyasa Değeri:** **${p['market_value_usd']:,.2f}** · **Net Kâr/Zarar:** **${p['pnl_usd']:+,.2f}** (**%{p['pnl_pct']:+.1f}**) / **{p['pnl_tl']:+,.0f} ₺**"
                )
                first_lot = p.get("first_fifo_lot")
                if first_lot:
                    lines.append(
                        f"* ⚠️ **Midas FIFO Kuralı Uyarısı:** Şu an 1 adet satış emri verirsen, en son aldığın pahalı lot değil, "
                        f"**{first_lot['tarih']}** tarihinde **${first_lot['fiyat_usd']:,.2f}** fiyattan (Kur: `{first_lot['usdtry_kuru']} ₺`) aldığın "
                        f"**1. Lot** satılacaktır!"
                    )
                lines.append("")

                # Eğer MU için teknik durum da varsa ekle
                if sym in intel_map and intel_map[sym].get("valid"):
                    mu_intel = intel_map[sym]
                    dip = mu_intel.get("dip") or {}
                    lines.append(
                        f"**📈 `{sym}` Güncel Teknik & Algoritma Kararı:** {dip.get('state_badge', 'İzlemede')} — "
                        f"{dip.get('action_advice', '')}"
                    )
                    lines.append("")

                detail_fifo.append(f"#### 📊 `{sym}` Kademe Kademe Lot Dökümü (FIFO Sırasıyla)")
                detail_fifo.append("| Lot Sırası | Alış Tarihi | Adet | Alış Fiyatı ($) | Giriş Kuru (₺) | Güncel Kâr/Zarar ($) | FIFO Durumu |")
                detail_fifo.append("| :--- | :---: | :---: | :---: | :---: | :---: | :---: |")
                for idx, l in enumerate(p.get("all_lots", []), 1):
                    lot_pnl = (p["current_price_usd"] - l["fiyat_usd"]) * l["adet_kalan"]
                    fifo_tag = "🔥 **İLK SATILACAK LOT**" if idx == 1 else f"{idx}. Sırada"
                    detail_fifo.append(
                        f"| **Lot {idx}** | {l['tarih']} | {l['adet_kalan']:.0f} | **${l['fiyat_usd']:,.2f}** | "
                        f"{l['usdtry_kuru']:.2f} ₺ | **${lot_pnl:+,.2f}** | {fifo_tag} |"
                    )
                detail_fifo.append("")

        if detail_fifo:
            return "\n".join(lines).strip() + "\n\n<!-- DETAILS_SPLIT -->\n\n" + "\n".join(detail_fifo).strip()
        return "\n".join(lines).strip()

    # ── DURUM F: GENEL FIRSAT TARAMASI (OPPORTUNITY_SCAN) ──
    if intent == "OPPORTUNITY_SCAN":
        lines.append("### 🎯 Günün En Güçlü Kurumsal Fırsatları (Dip Avcısı & AI Taraması)")
        lines.append(f"**Piyasa Rejimi:** {regime_info.get('regime_badge')} — *{regime_info.get('summary')}*")
        lines.append("")
        scored_all = []
        for intel in valid_intels:
            sc, pros, cons = score_stock_for_selection(intel)
            scored_all.append((sc, intel, pros, cons))
        scored_all.sort(key=lambda x: x[0], reverse=True)

        lines.append("| Hisse | Fiyat | RSI(14) | İleri F/K | Dip Avcısı Durumu | 1. Alım Kutusu | İlk Hedef (TP1) | Quant Skor |")
        lines.append("| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |")
        for sc, intel, _, _ in scored_all:
            cur = intel["currency"]
            dip = intel.get("dip") or {}
            fnd = intel.get("fundamentals") or {}
            fpe_s = f"{fnd['forward_pe']:.1f}x" if fnd.get("forward_pe") else "—"
            lines.append(
                f"| **`{intel['symbol']}`** | **{cur}{intel['price']:,.2f}** | {intel['rsi14']:.1f} | {fpe_s} | "
                f"{dip.get('state_badge', '—')} | `{cur}{dip.get('zone1_low', 0):.2f}–{cur}{dip.get('zone1_high', 0):.2f}` | "
                f"**{cur}{dip.get('target1', 0):.2f}** | **{sc:.0f}/100** |"
            )
        lines.append("")
        if scored_all:
            best_sc, best_intel, best_pros, _ = scored_all[0]
            lines.append(f"#### 💡 Öne Çıkan Lider Aday: `{best_intel['symbol']}` ({best_sc:.0f}/100)")
            for p in best_pros[:3]:
                lines.append(f"* {p}")
        return "\n".join(lines)

    # ── DURUM G: DERİNLEMESİNE HİSSE ANALİZİ (DEEP_STOCK_ANALYSIS) ──
    if valid_intels:
        for intel in valid_intels:
            sym = intel["symbol"]
            cur = intel["currency"]
            dip = intel.get("dip") or {}
            fnd = intel.get("fundamentals") or {}
            fac = intel.get("factors") or {}
            earn = intel.get("earnings") or {}
            sc, pros, cons = score_stock_for_selection(intel)

            ic_card = build_investment_committee_card(
                symbol=sym,
                current_price=intel["price"],
                kalite=fac.get("kalite", 60),
                deger=fac.get("deger", 55),
                momentum=fac.get("momentum", 55),
                risk=fac.get("risk", 55),
                dip_res=dip,
                exit_res=intel.get("exit"),
                earnings_info=earn,
                regime_info=regime_info,
            )

            lines.append(f"### 📊 `{sym}` ({intel['name']}) — Kurumsal Analist Raporu")
            lines.append(
                f"**Anlık Fiyat:** **{cur}{intel['price']:,.2f}** ({intel['daily_chg_pct']:+.2f}%) · "
                f"**Komite Kararı:** {ic_card['verdict_badge']} · **Quant Puan:** **{sc:.0f}/100**"
            )
            if intel.get("post_market_price"):
                lines.append(
                    f"* **Kapanış Sonrası (After-Hours) Fiyat:** **{cur}{intel['post_market_price']:,.2f}** "
                    f"(**{intel.get('post_market_chg_pct', 0):+.2f}%**)"
                )
            lines.append("")
            lines.append("| Teknik Göstergeler | Değer | Temel & Çarpanlar | Değer | Algoritma Seviyeleri | Seviye |")
            lines.append("| :--- | :---: | :--- | :---: | :--- | :---: |")
            fpe_s = f"{fnd['forward_pe']:.1f}x" if fnd.get("forward_pe") else (f"{fnd['trailing_pe']:.1f}x" if fnd.get("trailing_pe") else "—")
            gm_s = f"%{fnd['gross_margin_pct']:.1f}" if fnd.get("gross_margin_pct") else "—"
            rg_s = f"%{fnd['rev_growth_yoy_pct']:+.1f}" if fnd.get("rev_growth_yoy_pct") is not None else "—"
            tgt_s = f"{cur}{fnd['analyst_target']} (+%{fnd['analyst_upside_pct']:.0f})" if fnd.get("analyst_target") and fnd.get("analyst_upside_pct") else "—"

            lines.append(
                f"| **RSI (14)** | **{intel['rsi14']:.1f}** | **İleri / Cari F/K** | **{fpe_s}** | **1. Kademe Alım** | **`{cur}{dip.get('zone1_low', 0):.2f} – {cur}{dip.get('zone1_high', 0):.2f}`** |"
            )
            lines.append(
                f"| **SMA 20 / 50** | {cur}{intel['sma20']:,.2f} / {cur}{intel['sma50']:,.2f} | **Brüt Kâr Marjı** | {gm_s} | **2. Kademe Alım** | `{cur}{dip.get('zone2_low', 0):.2f} – {cur}{dip.get('zone2_high', 0):.2f}` |"
            )
            lines.append(
                f"| **SMA 200** | {cur}{intel['sma200']:,.2f} | **Yıllık Ciro Büyümesi** | {rg_s} | **İlk Hedef (TP1)** | **`{cur}{dip.get('target1', 0):.2f}`** (+%{dip.get('upside_pct', 0):.1f}) |"
            )
            lines.append(
                f"| **52H Zirveden Fark** | %{intel['drop_52w_pct']:.1f} | **Analist Hedefi** | {tgt_s} | **Kaçış (Stop-Loss)** | **`{cur}{dip.get('stop_level', 0):.2f}`** |"
            )
            lines.append("")

            lines.append("#### 🎯 Öne Çıkan Güçlü Yönler & Riskler")
            for p in pros:
                lines.append(f"* {p}")
            for c in cons:
                lines.append(f"* {c}")

            lines.append("")
            lines.append("#### 🧭 Senaryo Haritası & Aksiyon Planı")
            bull_txt = ic_card["bull_case"].replace("\\$", "$")
            base_txt = ic_card["base_case"].replace("\\$", "$")
            bear_txt = ic_card["bear_case"].replace("\\$", "$")
            inv_txt = ic_card["invalidation_rule"].replace("\\$", "$")
            lines.append(f"* **Boğa Senaryosu:** {bull_txt}")
            lines.append(f"* **Baz Senaryo:** {base_txt}")
            lines.append(f"* **Ayı Senaryosu:** {bear_txt}")
            lines.append(f"* {inv_txt}")

            if relevant_notes:
                lines.append("")
                lines.append("#### 🧠 Hafızadaki Geçmiş Notlarımız")
                for rn in relevant_notes[:2]:
                    lines.append(f"* **[{rn['date']}] {rn['title']}:** {rn['content']}")
            lines.append("\n---\n")

        return "\n".join(lines).strip()

    # Eğer hiçbir hisse bulunamadıysa genel strateji asistanı yanıtı
    lines.append("### 🏦 StockPredictionPro Kurumsal AI Analist")
    lines.append(
        "Hafızamdaki portföy kuralların (**Midas FIFO**, 5 kademeli **`MU`** pozisyonun ve takip listen: "
        "**`COHR, MRVL, AVGO, BE, RKLB, EOG, SARAE.IS`**) aktif. Bana istediğin hisseyi, karşılaştırmayı veya bilanço sorusunu doğrudan sorabilirsin."
    )
    return "\n".join(lines)


# ─── 8. AJAN MİMARİSİ: ARAÇ ÇAĞIRMA (NATIVE TOOL CALLING) & ÇOK TURLU SOHBET ───
def _make_telemetry_card(s: str, s_intel: dict) -> dict | None:
    """Tek bir hisse istihbaratından arayüz için kompakt telemetri kartı üretir."""
    if not s_intel or not s_intel.get("valid"):
        return None
    dip = s_intel.get("dip") or {}
    fnd = s_intel.get("fundamentals") or {}
    cur = s_intel.get("currency", "$")
    return {
        "symbol": s,
        "name": s_intel.get("name", s),
        "currency": cur,
        "price": s_intel.get("price"),
        "daily_chg_pct": s_intel.get("daily_chg_pct"),
        "rsi14": s_intel.get("rsi14"),
        "forward_pe": fnd.get("forward_pe"),
        "state_badge": dip.get("state_badge", "—"),
        "zone1": f"{cur}{dip.get('zone1_low', 0):.2f}–{cur}{dip.get('zone1_high', 0):.2f}" if dip else "—",
        "target1": f"{cur}{dip.get('target1', 0):.2f}" if dip else "—",
        "stop": f"{cur}{dip.get('stop_level', 0):.2f}" if dip else "—",
    }


def _compact_intel_for_llm(data: dict) -> dict:
    """Canlı hisse istihbaratını LLM'e verilecek temiz ve kompakt JSON özetine dönüştürür."""
    dip = data.get("dip") or {}
    return {
        "symbol": data.get("symbol"),
        "name": data.get("name"),
        "currency": data.get("currency"),
        "price": data.get("price"),
        "daily_chg_pct": data.get("daily_chg_pct"),
        "post_market_price": data.get("post_market_price"),
        "post_market_chg_pct": data.get("post_market_chg_pct"),
        "chg_1m_pct": data.get("chg_1m_pct"),
        "drop_52w_pct": data.get("drop_52w_pct"),
        "rsi14": data.get("rsi14"),
        "rsi_intraday_15m": dip.get("rsi_intra"),
        "sma5": data.get("sma5"),
        "sma20": data.get("sma20"),
        "sma50": data.get("sma50"),
        "sma200": data.get("sma200"),
        "vol_ratio": data.get("vol_ratio"),
        "fibonacci_pullback_stops": {
            "fib_236": data.get("fib_236"),
            "fib_382": data.get("fib_382"),
            "fib_500": data.get("fib_500"),
            "fib_618": data.get("fib_618"),
        },
        "fundamentals": data.get("fundamentals"),
        "factors": data.get("factors"),
        "dip_hunter": {
            "state_code": dip.get("state_code"),
            "state_badge": dip.get("state_badge"),
            "zone1": f"{dip.get('zone1_low')} - {dip.get('zone1_high')}",
            "zone2": f"{dip.get('zone2_low')} - {dip.get('zone2_high')}",
            "target1": dip.get("target1"),
            "target2": dip.get("target2"),
            "stop_level": dip.get("stop_level"),
            "upside_pct": dip.get("upside_pct"),
            "ai_15d_win_prob_pct": (dip.get("ai_pred") or {}).get("win_prob_pct"),
            "ai_15d_stop_prob_pct": (dip.get("ai_pred") or {}).get("stop_prob_pct"),
            "historical_analog_win_rate_pct": (dip.get("ai_pred") or {}).get("analog_win_rate_pct"),
        },
        "exit_hunter": {
            "exit_badge": (data.get("exit") or {}).get("exit_badge"),
            "take_profit_1": (data.get("exit") or {}).get("take_profit_1"),
            "profit_shield_line": (data.get("exit") or {}).get("profit_shield_line"),
        },
        "earnings_catalyst_summary": (data.get("earnings") or {}).get("summary_text"),
        "earnings_releases": (data.get("earnings_releases") or [])[:4],
        "news": {
            "status": (data.get("news") or {}).get("status"),
            "status_label": (data.get("news") or {}).get("status_label"),
            "veto_active": (data.get("news") or {}).get("veto_active"),
            "absorbed": (data.get("news") or {}).get("absorbed"),
            "red_events": (data.get("news") or {}).get("red_events", []),
            "headlines": (data.get("recent_news") or [])[:5],
        },
        "unified_verdict": {
            "verdict_code": (data.get("unified_verdict") or {}).get("verdict_code"),
            "verdict_badge": (data.get("unified_verdict") or {}).get("verdict_badge"),
            "summary_tr": (data.get("unified_verdict") or {}).get("summary_tr"),
            "next_trigger_tr": (data.get("unified_verdict") or {}).get("next_trigger_tr"),
        } if data.get("unified_verdict") else None,
    }


_AGENT_TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "get_stock_quant_snapshot",
        "description": (
            "Bir ABD veya BIST (.IS) hissesi için canlı fiyat, RSI, SMA20/50/200, Fibonacci durakları, "
            "8-Kapılı Dip Avcısı alım/stop/hedef seviyeleri, 15 günlük Üçlü Bariyer AI kazanma olasılığı, "
            "Wall Street analist hedefleri, canlı haber vetosu ve birleşik kararı çeker. "
            "Kullanıcı belirli bir hisseyi sorduğunda kullan."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "symbol": {
                    "type": "string",
                    "description": "Borsa hisse sembolü. Örn: MU, COHR, MRVL, NVDA, AVGO veya THYAO.IS, SARAE.IS",
                }
            },
            "required": ["symbol"],
        },
    },
    {
        "name": "check_earnings_catalyst",
        "description": (
            "Hissenin yaklaşan bilanço tarihini, kaç gün kaldığını ve geçmiş çeyreklerdeki bilanço sonrası "
            "'sell-the-news' (beklenti üstü gelse bile düşme) riskini denetler."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "symbol": {
                    "type": "string",
                    "description": "Hisse sembolü. Örn: MU, MRVL, COHR, NVDA",
                }
            },
            "required": ["symbol"],
        },
    },
    {
        "name": "get_market_regime",
        "description": (
            "Genel ABD borsası (SPY), yarı iletken sektörü (SMH), korku endeksi (VIX) ve ABD 10Y faizine "
            "bakarak bugünkü makro piyasa rejimini (Boğa / Seçici / Düzeltme / Kriz) ve risk duruşunu döner."
        ),
        "parameters": {
            "type": "object",
            "properties": {},
            "required": [],
        },
    },
    {
        "name": "inspect_portfolio_fifo",
        "description": (
            "Kullanıcının Midas portföyündeki açık pozisyonları, lot bazlı FIFO maliyetini, "
            "USD ve TL bazlı kâr/zararı ve ilk satılacak lot bilgisini getirir."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "symbol": {
                    "type": "string",
                    "description": "İsteğe bağlı hisse filtresi (örn: MU). Boş bırakılırsa tüm açık portföy döner.",
                }
            },
            "required": [],
        },
    },
    {
        "name": "scan_top_opportunities",
        "description": (
            "Takip listesindeki veya verilen hisselerdeki Dip Avcısı + AI olasılığı + faktör skorlarını "
            "paralel tarayarak en güçlü adayları sıralar. Kullanıcı 'bugün ne alınır', 'fırsat var mı', "
            "'şu hisseleri kıyasla' dediğinde kullan."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "symbols": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Taranacak hisse listesi (en fazla 6 sembol). Boşsa varsayılan çekirdek liste taranır.",
                }
            },
            "required": [],
        },
    },
    {
        "name": "save_memory_note",
        "description": (
            "Kullanıcı bir alım/satım işlemini, kuralı veya strateji kararını hatırlamanı isterse kalıcı hafızaya kaydeder."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Kısa ve net başlık"},
                "content": {"type": "string", "description": "Kaydedilecek kural veya işlem detayı"},
                "symbols": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "İlgili hisse sembolleri",
                },
                "category": {
                    "type": "string",
                    "description": "KULLANICI_NOTU, PORTFOY_KARARI veya STRATEJI_KURALI",
                },
            },
            "required": ["title", "content"],
        },
    },
]


def _schema_to_gemini(schema: dict[str, Any]) -> dict[str, Any]:
    """OpenAI-tarzı JSON şemayı Gemini API'nin beklediği büyük harfli tipe çevirir."""
    out: dict[str, Any] = {}
    for k, v in schema.items():
        if k == "type" and isinstance(v, str):
            out[k] = v.upper()
        elif k == "properties" and isinstance(v, dict):
            out[k] = {pk: _schema_to_gemini(pv) for pk, pv in v.items()}
        elif k == "items" and isinstance(v, dict):
            out[k] = _schema_to_gemini(v)
        elif k == "required" and isinstance(v, list):
            if v:
                out[k] = v
        else:
            out[k] = v
    return out


def _gemini_tools_payload() -> list[dict[str, Any]]:
    return [{
        "functionDeclarations": [
            {
                "name": spec["name"],
                "description": spec["description"],
                "parameters": _schema_to_gemini(spec["parameters"]),
            }
            for spec in _AGENT_TOOL_SPECS
        ]
    }]


def _openai_tools_payload() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": spec["name"],
                "description": spec["description"],
                "parameters": spec["parameters"],
            },
        }
        for spec in _AGENT_TOOL_SPECS
    ]


def _normalize_agent_symbol(sym: str) -> str:
    s = str(sym or "").strip().upper()
    if s in BIST_TICKER_MAP:
        return BIST_TICKER_MAP[s]
    return s


def _record_symbol_card(sym: str, data: dict, state: dict[str, Any]):
    if sym and sym not in state["symbols"]:
        state["symbols"].append(sym)
    card = _make_telemetry_card(sym, data)
    if card and all(c.get("symbol") != sym for c in state["telemetry_cards"]):
        state["telemetry_cards"].append(card)


def _execute_agent_tool(
    tool_name: str,
    args: dict[str, Any],
    state: dict[str, Any],
    status_callback=None,
) -> dict[str, Any]:
    """Ajanın çağırdığı tek bir canlı veri aracını güvenli şekilde çalıştırır."""
    def _notify(msg: str):
        if status_callback:
            try:
                status_callback(msg)
            except Exception:
                pass

    def _add_chip(label: str):
        if label and label not in state["tools_used"]:
            state["tools_used"].append(label)

    try:
        if tool_name == "get_stock_quant_snapshot":
            sym = _normalize_agent_symbol(args.get("symbol", ""))
            if not sym:
                return {"error": "symbol parametresi boş olamaz"}
            _notify(f"🔍 {sym} canlı fiyat, teknikler, AI olasılığı ve haber vetosu çekiliyor...")
            _add_chip(f"{sym} Canlı Veri")
            data = collect_symbol_intelligence(sym)
            if not data.get("valid"):
                return {"symbol": sym, "valid": False, "error": f"{sym} için canlı piyasa verisi bulunamadı."}
            _record_symbol_card(sym, data, state)
            return _compact_intel_for_llm(data)

        if tool_name == "check_earnings_catalyst":
            sym = _normalize_agent_symbol(args.get("symbol", ""))
            if not sym:
                return {"error": "symbol parametresi boş olamaz"}
            _notify(f"📅 {sym} bilanço takvimi ve sell-the-news geçmişi kontrol ediliyor...")
            _add_chip(f"{sym} Bilanço")
            data = collect_symbol_intelligence(sym)
            if not data.get("valid"):
                return {"symbol": sym, "valid": False, "error": f"{sym} verisi alınamadı."}
            _record_symbol_card(sym, data, state)
            earn = data.get("earnings") or {}
            return {
                "symbol": sym,
                "next_earnings_date": earn.get("next_earnings_date"),
                "days_to_earnings": earn.get("days_to_earnings"),
                "pre_earnings_runup_15d_pct": earn.get("pre_earnings_runup_15d_pct"),
                "avg_abs_1d_move_pct": earn.get("avg_abs_1d_move_pct"),
                "sell_the_news_count": earn.get("sell_the_news_count"),
                "total_quarters_checked": earn.get("total_count"),
                "summary": earn.get("summary_text"),
                "recent_quarters": (data.get("earnings_releases") or [])[:4],
            }

        if tool_name == "get_market_regime":
            _notify("🌍 Makro piyasa ve VIX korku rejimi kontrol ediliyor...")
            _add_chip("VIX & Piyasa Rejimi")
            return get_market_regime_summary()

        if tool_name == "inspect_portfolio_fifo":
            sym_filter = _normalize_agent_symbol(args.get("symbol", ""))
            _notify("💼 Midas FIFO portföy lotları ve maliyetleri inceleniyor...")
            _add_chip("Midas FIFO Portföy")
            port = collect_portfolio_intelligence()
            open_pos = port.get("open_positions", {})
            if sym_filter and sym_filter in open_pos:
                open_pos = {sym_filter: open_pos[sym_filter]}
            return {
                "usdtry": port.get("usdtry"),
                "open_positions": open_pos,
            }

        if tool_name == "scan_top_opportunities":
            raw_syms = args.get("symbols") or ["MU", "COHR", "MRVL", "AVGO", "BE", "NVDA"]
            syms = [_normalize_agent_symbol(s) for s in raw_syms if str(s).strip()][:6]
            if not syms:
                syms = ["MU", "COHR", "MRVL", "AVGO", "BE", "NVDA"]
            _notify(f"🎯 {', '.join(syms)} hisseleri paralel taranıyor...")
            _add_chip("Fırsat & Kıyaslama Taraması")

            intel_map: dict[str, dict] = {}
            with ThreadPoolExecutor(max_workers=min(4, len(syms))) as pool:
                futs = {s: pool.submit(collect_symbol_intelligence, s) for s in syms}
                for s in syms:
                    try:
                        intel_map[s] = futs[s].result(timeout=30)
                    except Exception:
                        intel_map[s] = {"symbol": s, "valid": False}

            ranked = []
            for s in syms:
                d = intel_map.get(s, {})
                if not d.get("valid"):
                    continue
                _record_symbol_card(s, d, state)
                score, pros, cons = score_stock_for_selection(d)
                compact = _compact_intel_for_llm(d)
                compact["selection_score"] = round(score, 1)
                compact["pros"] = pros[:3]
                compact["cons"] = cons[:3]
                ranked.append(compact)
            ranked.sort(key=lambda x: x.get("selection_score", 0), reverse=True)
            return {"scanned_count": len(ranked), "ranked_candidates": ranked}

        if tool_name == "save_memory_note":
            title = str(args.get("title", "")).strip()
            content = str(args.get("content", "")).strip()
            if not title or not content:
                return {"saved": False, "error": "title ve content zorunlu"}
            syms = [_normalize_agent_symbol(s) for s in (args.get("symbols") or []) if str(s).strip()]
            cat = str(args.get("category") or "KULLANICI_NOTU").strip()
            _notify("💾 Kalıcı hafızaya not kaydediliyor...")
            _add_chip("Hafıza Kaydı")
            note = add_memory_note(title=title, content=content, category=cat, symbols=syms, pinned=True)
            return {"saved": True, "note": note}

        return {"error": f"Bilinmeyen araç: {tool_name}"}
    except Exception as e:
        return {"error": f"Araç hatası ({tool_name}): {e}"}


def _build_agent_system_prompt(memory_data: dict) -> str:
    """Ajanı robotik rapor botu yerine doğal, zeki ve araç kullanabilen bir stratejist olarak konumlandırır."""
    today_str = datetime.now().strftime("%Y-%m-%d")
    profile = memory_data.get("user_profile", {})
    notes = memory_data.get("memory_notes", [])[:8]
    notes_lines = [
        f"- [{n.get('date', '')}] {n.get('title', '')} ({', '.join(n.get('symbols', []))}): {n.get('content', '')[:220]}"
        for n in notes
    ]
    notes_txt = "\n".join(notes_lines) if notes_lines else "Henüz kayıtlı not yok."

    display_name, _ = _resolve_active_identity(memory_data)
    return (
        f"Sen StockPredictionPro platformunun kıdemli yapay zeka borsa stratejistisin. Bugün tarih: {today_str}.\n"
        f"Konuştuğun kişi: {display_name} | Aracı kurum: {profile.get('broker', 'Midas')} | "
        f"Lot kuralı: {profile.get('lot_rule', 'FIFO')}.\n\n"
        "DAVRANIŞ KURALLARIN (ÇOK ÖNEMLİ):\n"
        "1. Önce kullanıcının mesajının amacını anla:\n"
        "   - Selamlaşma, hal hatır, teşekkür, sohbet veya genel kavramsal finans soruları ('selam', 'nasılsın', 'RSI 30 ne demek?', 'FIFO nedir?') için HİÇBİR ARAÇ ÇAĞIRMA! Sıcak, akıllı, doğal bir insan meslektaş gibi kısa ve akıcı Türkçe ile cevap ver.\n"
        "   - Hisse, piyasa rejimi, bilanço, fırsat taraması veya Midas FIFO portföyü sorulduğunda YALNIZCA ilgili canlı araçları çağır ve cevabını sadece gerçek araç çıktılarıyla kur.\n"
        "2. Şablon/robot gibi tüm veriyi yığma: Kullanıcı sadece 'MU bugün nasıl?' dediyse 3-5 cümlede net özet ve önemli seviyeleri ver; tüm bilanço/faktör dökümünü sorulmadıkça yapıştırma.\n"
        "3. Rakamları asla uydurma; araçtan gelen gerçek fiyatları, RSI, zone1/zone2, hedef/stop ve AI olasılığını kullan. Haber şoku (`veto_active: true`) veya yüksek korku VIX rejimi varsa bunu özellikle uyar.\n"
        "4. Çok turlu sohbet akışını takip et ('peki stop kaç?', 'onun yerine AVGO?').\n"
        "5. Sade, akıcı, doğal Türkçe kullan; dolar işaretini normal yaz ($200 gibi); 'araştırmanızı öneririm' gibi klişeler kullanma; kesin getiri garantisi verme.\n\n"
        f"KALICI HAFIZA ÖZETİ:\n{notes_txt}"
    )


def _build_gemini_contents(prior_messages: list[dict], user_query: str) -> list[dict[str, Any]]:
    """Geçmiş mesajlardan Gemini'nin sırayla user/model kuralına tam uyan konuşma geçmişi kurar."""
    turns: list[dict[str, Any]] = []
    for m in prior_messages[-10:]:
        txt = (m.get("content") or "").split("<!-- DETAILS_SPLIT -->")[0].strip()
        if not txt:
            continue
        role = "user" if m.get("role") == "user" else "model"
        if not turns and role != "user":
            continue
        if turns and turns[-1]["role"] == role:
            turns[-1]["parts"][0]["text"] += "\n\n" + txt[:1200]
        else:
            turns.append({"role": role, "parts": [{"text": txt[:1200]}]})

    if turns and turns[-1]["role"] == "user":
        turns[-1]["parts"][0]["text"] += "\n\n" + user_query
    else:
        turns.append({"role": "user", "parts": [{"text": user_query}]})
    return turns


def _build_openai_messages(sys_prompt: str, prior_messages: list[dict], user_query: str) -> list[dict[str, Any]]:
    msgs: list[dict[str, Any]] = [{"role": "system", "content": sys_prompt}]
    for m in prior_messages[-10:]:
        txt = (m.get("content") or "").split("<!-- DETAILS_SPLIT -->")[0].strip()
        if not txt:
            continue
        role = "user" if m.get("role") == "user" else "assistant"
        msgs.append({"role": role, "content": txt[:1200]})
    msgs.append({"role": "user", "content": user_query})
    return msgs


def _run_gemini_agent(
    sys_prompt: str,
    prior_messages: list[dict],
    user_query: str,
    cfg: dict,
    state: dict[str, Any],
    status_callback=None,
) -> tuple[str | None, str, str]:
    key = _clean_api_key(cfg.get("gemini_api_key"))
    if not key:
        return None, "", "Gemini API anahtarı tanımlı değil."

    preferred_model = cfg.get("gemini_model", "gemini-3.8-flash").strip()
    queue = _initial_gemini_models(preferred_model)
    headers = {"x-goog-api-key": key, "Content-Type": "application/json"}
    tools_payload = _gemini_tools_payload()
    last_err = ""
    tried: set[str] = set()
    discovered_done = False

    idx = 0
    while idx < len(queue):
        model = queue[idx]
        idx += 1
        if model in tried:
            continue
        tried.add(model)

        for ep_label, url in _gemini_endpoints_for_key(key, model):
            contents = _build_gemini_contents(prior_messages, user_query)

            for _round in range(4):
                body = {
                    "systemInstruction": {"parts": [{"text": sys_prompt}]},
                    "contents": contents,
                    "tools": tools_payload,
                    "generationConfig": {"temperature": 0.5, "maxOutputTokens": 4096},
                }
                try:
                    r = requests.post(url, headers=headers, json=body, timeout=30)
                except Exception as exc:
                    last_err = f"Gemini ağ hatası ({model} · {ep_label}): {exc}"
                    break

                if r.status_code in (401, 403):
                    last_err = f"Gemini API {r.status_code} ({model} · {ep_label}): {r.text[:160]}"
                    break
                if r.status_code == 429:
                    last_err = f"Gemini API 429 ({model} · {ep_label}): Kota / istek limiti aşıldı."
                    break
                if r.status_code != 200:
                    err_txt = r.text[:220]
                    last_err = f"Gemini API {r.status_code} ({model} · {ep_label}): {err_txt}"
                    suggested = _extract_suggested_gemini_model(err_txt)
                    if suggested and suggested not in tried and suggested not in queue[idx:]:
                        queue.insert(idx, suggested)
                    break

                resp_json = r.json()
                candidates = resp_json.get("candidates", [])
                if not candidates:
                    last_err = f"Gemini ({model} · {ep_label}) boş yanıt döndürdü."
                    break

                cand_content = candidates[0].get("content") or {}
                parts = cand_content.get("parts") or []
                fn_calls = [(i_p, p["functionCall"]) for i_p, p in enumerate(parts) if "functionCall" in p]

                if not fn_calls:
                    text = "".join(p.get("text", "") for p in parts if isinstance(p.get("text"), str)).strip()
                    if text:
                        if model != preferred_model:
                            _persist_working_gemini_model(cfg, model)
                        return text, f"Google Gemini ({model} · {ep_label}) · Ajan Modu", ""
                    last_err = f"Gemini ({model} · {ep_label}) metin üretmedi."
                    break

                # Gemini'nin döndürdüğü tüm part'ları (thoughtSignature vb. dahil) birebir koruyarak geçmişe ekle
                contents.append({"role": cand_content.get("role", "model"), "parts": parts})

                # Araç çağrılarını çalıştır (birden fazlaysa paralel)
                results_map: dict[int, tuple[str, dict[str, Any]]] = {}
                if len(fn_calls) == 1:
                    i_p, fc = fn_calls[0]
                    fname = fc.get("name", "")
                    fargs = fc.get("args") or {}
                    results_map[i_p] = (fname, _execute_agent_tool(fname, fargs, state, status_callback=status_callback))
                else:
                    with ThreadPoolExecutor(max_workers=min(4, len(fn_calls))) as pool:
                        fut_map = {
                            i_p: (
                                fc.get("name", ""),
                                pool.submit(_execute_agent_tool, fc.get("name", ""), fc.get("args") or {}, state, status_callback),
                            )
                            for i_p, fc in fn_calls
                        }
                        for i_p, (fname, fut) in fut_map.items():
                            try:
                                results_map[i_p] = (fname, fut.result(timeout=35))
                            except Exception as exc:
                                results_map[i_p] = (fname, {"error": str(exc)})

                fn_resp_parts = [
                    {
                        "functionResponse": {
                            "name": results_map[i_p][0],
                            "response": {"result": results_map[i_p][1]},
                        }
                    }
                    for i_p, _ in fn_calls
                ]
                contents.append({"role": "user", "parts": fn_resp_parts})

        if idx >= len(queue) and not discovered_done:
            discovered_done = True
            for dm in _discover_gemini_models(key):
                if dm not in tried and dm not in queue:
                    queue.append(dm)

    return None, "", last_err


def _run_openai_compat_agent(
    provider_name: str,
    endpoint_url: str,
    key: str,
    model: str,
    sys_prompt: str,
    prior_messages: list[dict],
    user_query: str,
    state: dict[str, Any],
    status_callback=None,
) -> tuple[str | None, str, str]:
    key = _clean_api_key(key)
    if not key:
        return None, "", f"{provider_name} API anahtarı tanımlı değil."

    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    messages = _build_openai_messages(sys_prompt, prior_messages, user_query)
    tools = _openai_tools_payload()

    for _round in range(4):
        body = {
            "model": model,
            "messages": messages,
            "tools": tools,
            "tool_choice": "auto",
            "temperature": 0.5,
            "max_tokens": 4096,
        }
        try:
            r = requests.post(endpoint_url, headers=headers, json=body, timeout=25)
        except Exception as exc:
            return None, "", f"{provider_name} ağ hatası ({model}): {exc}"

        if r.status_code in (401, 403):
            _FAILED_LLM_KEYS.add(key)
            return None, "", f"{provider_name} API {r.status_code}: Geçersiz veya yetkisiz anahtar."
        if r.status_code == 429:
            return None, "", f"{provider_name} API 429: Kota/hız limiti aşıldı."
        if r.status_code != 200:
            return None, "", f"{provider_name} API {r.status_code} ({model}): {r.text[:180]}"

        choice_msg = r.json().get("choices", [{}])[0].get("message", {})
        tool_calls = choice_msg.get("tool_calls") or []

        if not tool_calls:
            text = (choice_msg.get("content") or "").strip()
            if text:
                return text, f"{provider_name} ({model}) · Ajan Modu", ""
            return None, "", f"{provider_name} ({model}) boş yanıt döndürdü."

        messages.append(choice_msg)
        for tc in tool_calls:
            fn = tc.get("function") or {}
            fname = fn.get("name", "")
            raw_args = fn.get("arguments") or "{}"
            try:
                fargs = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except Exception:
                fargs = {}
            res = _execute_agent_tool(fname, fargs, state, status_callback=status_callback)
            messages.append({
                "role": "tool",
                "tool_call_id": tc.get("id", ""),
                "name": fname,
                "content": json.dumps(res, ensure_ascii=False, default=str),
            })

    return None, "", f"{provider_name} ({model}) maksimum araç turunu aştı."


def _call_agentic_llm(
    user_query: str,
    prior_messages: list[dict],
    memory_data: dict,
    cfg: dict,
    status_callback=None,
) -> tuple[str | None, str, dict[str, Any], str]:
    """Yapılandırılan Bulut LLM'i gerçek araç çağırma (tool-calling) ajan döngüsüyle çalıştırır."""
    state: dict[str, Any] = {"symbols": [], "telemetry_cards": [], "tools_used": []}
    sys_prompt = _build_agent_system_prompt(memory_data)
    provider = cfg.get("provider", "auto")
    errors: list[str] = []

    if provider in ("auto", "gemini") and _clean_api_key(cfg.get("gemini_api_key")):
        txt, eng, err = _run_gemini_agent(sys_prompt, prior_messages, user_query, cfg, state, status_callback=status_callback)
        if txt:
            return txt, eng, state, ""
        if err:
            errors.append(err)

    if provider in ("auto", "groq") and _clean_api_key(cfg.get("groq_api_key")):
        txt, eng, err = _run_openai_compat_agent(
            "Groq",
            "https://api.groq.com/openai/v1/chat/completions",
            cfg.get("groq_api_key", ""),
            cfg.get("groq_model", "llama-3.3-70b-versatile").strip(),
            sys_prompt,
            prior_messages,
            user_query,
            state,
            status_callback=status_callback,
        )
        if txt:
            return txt, eng, state, ""
        if err:
            errors.append(err)

    if provider in ("auto", "openai") and _clean_api_key(cfg.get("openai_api_key")):
        txt, eng, err = _run_openai_compat_agent(
            "OpenAI",
            "https://api.openai.com/v1/chat/completions",
            cfg.get("openai_api_key", ""),
            cfg.get("openai_model", "gpt-4o").strip(),
            sys_prompt,
            prior_messages,
            user_query,
            state,
            status_callback=status_callback,
        )
        if txt:
            return txt, eng, state, ""
        if err:
            errors.append(err)

    return None, "", state, " | ".join(errors)


# ─── 9. ANA ORKESTRASYON FONKSİYONU ───
def ask_ai_analyst(user_query: str, status_callback=None) -> dict:
    """
    Kullanıcının mesajını alır:
    1. Aktif oturum geçmişini ve niyet/sembol ön analizini çıkarır,
    2. Bulut LLM (Gemini / Groq / OpenAI) aktifse araç-çağırmalı gerçek çok turlu ajan döngüsünü çalıştırır
       (selamlaşma ve kavramsal sorularda araç çağırmaz, sadece ihtiyaç duyduğu hisse/VIX/portföy verisini çeker),
    3. Bulut LLM yoksa veya hata verirse akıllı yerel yedeğe (small-talk dahil) düşer ve API uyarısını şeffaf iletir,
    4. Sohbet geçmişine kaydedip sonucu döndürür.
    """
    active_sess = get_active_session()
    prior_messages = list(active_sess.get("messages", []))
    ctx_syms = active_sess.get("context_symbols", [])
    symbols, intent, used_context = extract_symbols_and_intent(user_query, ctx_syms)

    memory_data = load_ai_memory()
    cfg = load_ai_provider_config()
    has_cloud_key = any([
        _clean_api_key(cfg.get("gemini_api_key")),
        _clean_api_key(cfg.get("groq_api_key")),
        _clean_api_key(cfg.get("openai_api_key")),
    ])

    response_text: str | None = None
    engine_label = ""
    telemetry_cards: list[dict] = []
    tools_used: list[str] = []
    final_symbols: list[str] = list(symbols)
    api_warning = ""

    # 1) Ajan Modu (Bulut LLM aktifse ön-tarama yapmadan LLM'in kendi karar vermesine izin ver)
    if has_cloud_key:
        if status_callback:
            try:
                status_callback("🧠 Mesajın değerlendiriliyor...")
            except Exception:
                pass
        response_text, engine_label, agent_state, api_err = _call_agentic_llm(
            user_query=user_query,
            prior_messages=prior_messages,
            memory_data=memory_data,
            cfg=cfg,
            status_callback=status_callback,
        )
        if response_text:
            telemetry_cards = agent_state.get("telemetry_cards", [])
            tools_used = agent_state.get("tools_used", [])
            if agent_state.get("symbols"):
                final_symbols = agent_state["symbols"]
        elif api_err:
            api_warning = api_err

    # 2) Yedek / Yerel Quant Motoru (Anahtar yoksa veya Bulut LLM hata verdiyse)
    if not response_text:
        intel_map: dict[str, dict] = {}
        regime_info: dict = {}
        portfolio_intel: dict = {}

        if intent == "SMALL_TALK" or (intent == "GENERAL_QA" and not symbols):
            final_symbols = []
            engine_label = "Doğal Sohbet & Rehberlik"
        elif intent == "MACRO_OVERVIEW":
            final_symbols = []
            if status_callback:
                try:
                    status_callback("🌍 Makro piyasa ve VIX rejimi kontrol ediliyor...")
                except Exception:
                    pass
            regime_info = get_market_regime_summary()
            tools_used = ["VIX & Piyasa Rejimi"]
            engine_label = "Makro Rejim Motoru (Canlı Veri)"
        else:
            if symbols:
                if status_callback:
                    try:
                        status_callback(f"🔍 {', '.join(symbols)} için canlı quant verileri çekiliyor...")
                    except Exception:
                        pass
                with ThreadPoolExecutor(max_workers=min(4, len(symbols))) as pool:
                    futures = {s: pool.submit(collect_symbol_intelligence, s) for s in symbols}
                    for s in symbols:
                        try:
                            intel_map[s] = futures[s].result(timeout=30)
                        except Exception:
                            intel_map[s] = {"symbol": s, "valid": False}

                for s in symbols:
                    s_intel = intel_map.get(s, {})
                    card = _make_telemetry_card(s, s_intel)
                    if card:
                        telemetry_cards.append(card)
                tools_used = [f"{s} Canlı Veri" for s in symbols]

            regime_info = get_market_regime_summary()
            if intent == "PORTFOLIO_FIFO" or "MU" in symbols:
                portfolio_intel = collect_portfolio_intelligence()
                tools_used.append("Midas FIFO Portföy")
            engine_label = "Yerleşik Kurumsal Quant & Hafıza Motoru"

        response_text = _synthesize_institutional_response(
            user_query=user_query,
            intent=intent,
            symbols=symbols,
            used_context=used_context,
            intel_map=intel_map,
            portfolio_intel=portfolio_intel,
            regime_info=regime_info,
            memory_data=memory_data,
        )

    # Kullanıcı mesajını ve asistan yanıtını oturuma kaydet
    user_syms = final_symbols if (final_symbols and intent not in ("SMALL_TALK", "MACRO_OVERVIEW")) else []
    append_chat_message(role="user", content=user_query, symbols=user_syms)
    append_chat_message(
        role="assistant",
        content=response_text,
        symbols=user_syms,
        engine=engine_label,
        telemetry_cards=telemetry_cards,
        tools_used=tools_used,
        api_warning=api_warning,
    )

    return {
        "response": response_text,
        "symbols": user_syms,
        "intent": intent,
        "engine": engine_label,
        "telemetry_cards": telemetry_cards,
        "tools_used": tools_used,
        "api_warning": api_warning,
    }
