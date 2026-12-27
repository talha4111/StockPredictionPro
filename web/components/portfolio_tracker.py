"""
StockPredictionPro — Portföy Defteri & FIFO Motoru
Midas uyumlu FIFO lot eşleştirme, Dolar & TL kâr/zarar, vergi taslağı
ve Google Sheets / Yerel JSON çift katmanlı kalıcı depolama.
"""
import json
import os
import sqlite3
import uuid
from datetime import datetime
import pandas as pd
import yfinance as yf

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LOCAL_DATA_DIR = os.path.join(PROJECT_ROOT, "web", "data")
LOCAL_FILE = os.path.join(LOCAL_DATA_DIR, "portfolio_transactions.json")
_LAST_LOAD_STATUS: dict = {"verified": True, "source": "empty", "error": None}


def get_last_portfolio_load_status() -> dict:
    """Son load_transactions / calculate_fifo_portfolio çağrısının doğrulama durumunu döndürür."""
    return dict(_LAST_LOAD_STATUS)


def get_current_usdtry():
    """Anlık USD/TRY kurunu yfinance üzerinden çeker."""
    try:
        tk = yf.Ticker("USDTRY=X")
        fast = getattr(tk, "fast_info", {})
        price = fast.get("lastPrice") or getattr(fast, "last_price", None)
        if price and price > 0:
            return round(float(price), 4)
        h = tk.history(period="2d")
        if not h.empty:
            return round(float(h["Close"].iloc[-1]), 4)
    except Exception:
        pass
    return 49.15


def _clean_cell_str(val, default: str = "") -> str:
    """Pandas NaN / None / bos hucre degerlerini guvenle temiz metne cevirir."""
    if val is None:
        return default
    try:
        if pd.isna(val):
            return default
    except Exception:
        pass
    txt = str(val).strip()
    if not txt or txt.lower() == "nan":
        return default
    return txt


def _clean_cell_float(val, default: float = 0.0) -> float:
    """Pandas NaN / None / gecersiz sayisal hucreleri guvenle float'a cevirir."""
    if val is None:
        return default
    try:
        if pd.isna(val):
            return default
        fval = float(val)
        return default if pd.isna(fval) else fval
    except Exception:
        return default


def get_current_user_name():
    """Oturum açmış güncel kullanıcının (veya yapılandırılmış yönetici hesabının) adını döndürür."""
    try:
        import streamlit as st
        user = st.session_state.get("user")
        if user and isinstance(user, dict) and user.get("username"):
            return str(user["username"]).strip().lower()
    except Exception:
        pass

    env_user = os.environ.get("ADMIN_USERNAME", "").strip().lower()
    if env_user:
        return env_user

    try:
        import streamlit as st
        if hasattr(st, "secrets"):
            sec_u = None
            if "auth" in st.secrets:
                sec_u = st.secrets["auth"].get("admin_username")
            elif "admin_username" in st.secrets:
                sec_u = st.secrets.get("admin_username")
            if sec_u and str(sec_u).strip():
                return str(sec_u).strip().lower()
    except Exception:
        pass

    return "talha6641"


# ─── DEPOLAMA KATMANI (Google Sheets + Yerel Fallback) ───
def load_transactions(target_user: str = None, filter_by_user: bool = True):
    """
    İşlemleri okur ve çok kullanıcılı izolasyon kuralına göre
    sadece ilgili kullanıcının işlemlerini döndürür.
    """
    global _LAST_LOAD_STATUS
    raw_tx = []
    loaded_ok = False
    source = "empty"
    load_error = None

    default_owner = (target_user or get_current_user_name()).strip().lower() or "talha6641"

    # 1. Google Sheets bağlantısını dene (Streamlit Secrets varsa)
    try:
        import streamlit as st
        if hasattr(st, "connection"):
            conn = st.connection("gsheets", type="GSheetsConnection")
            df = conn.read(worksheet="Islemler", ttl=5)
            if df is not None and not df.empty:
                records = df.to_dict(orient="records")
                for r in records:
                    sym_clean = _clean_cell_str(r.get("sembol")).upper()
                    if sym_clean:
                        fx_val = _clean_cell_float(r.get("usdtry_kuru"), 0.0)
                        raw_tx.append({
                            "id": _clean_cell_str(r.get("id"), uuid.uuid4().hex[:8]),
                            "user": _clean_cell_str(r.get("user"), default_owner).lower(),
                            "tarih": _clean_cell_str(r.get("tarih"), datetime.now().strftime("%Y-%m-%d"))[:10],
                            "sembol": sym_clean,
                            "islem_tipi": _clean_cell_str(r.get("islem_tipi"), "ALIS").upper(),
                            "adet": _clean_cell_float(r.get("adet"), 0.0),
                            "fiyat_usd": _clean_cell_float(r.get("fiyat_usd"), 0.0),
                            "komisyon_usd": _clean_cell_float(r.get("komisyon_usd"), 1.50),
                            "usdtry_kuru": fx_val if fx_val > 0 else get_current_usdtry(),
                            "notlar": _clean_cell_str(r.get("notlar"), ""),
                        })
                if raw_tx:
                    loaded_ok = True
                    source = "gsheets"
    except Exception:
        pass

    # 2. Yerel dosya fallback
    if not raw_tx:
        if os.path.exists(LOCAL_FILE):
            try:
                with open(LOCAL_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, list):
                    raw_tx = data
                    loaded_ok = True
                    source = "local_json"
                else:
                    source = "local_json"
                    load_error = "portfolio_transactions.json liste formatında değil"
            except Exception as exc:
                source = "local_json"
                load_error = f"Portföy dosyası okunamadı ({type(exc).__name__})"
            if load_error is not None:
                try:
                    from web.components.system_health import record_health_event
                    record_health_event(
                        "portfolio_tracker",
                        "UNVERIFIED",
                        "local_json",
                        message=load_error[:300],
                    )
                except Exception:
                    pass
        else:
            loaded_ok = True
            source = "empty"

    _LAST_LOAD_STATUS = {
        "verified": bool(loaded_ok and load_error is None),
        "source": source,
        "error": load_error,
    }

    # Kullanıcı Bazlı İzolasyon (Multi-Tenant Isolation)
    if filter_by_user:
        active_u = (target_user or get_current_user_name()).strip().lower()
        return [
            t for t in raw_tx
            if _clean_cell_str(t.get("user"), default_owner).lower() == active_u
            or (
                active_u in ("talha", "talha6641")
                and _clean_cell_str(t.get("user"), default_owner).lower() in ("talha", "talha6641")
            )
        ]

    return raw_tx


def save_transactions(transactions, merge_all_users: bool = True):
    """İşlemleri hem yerel JSON'a hem de bağlıysa Google Sheets'e kaydeder."""
    os.makedirs(LOCAL_DATA_DIR, exist_ok=True)
    
    # 1. Yerel JSON'a yaz
    try:
        with open(LOCAL_FILE, "w", encoding="utf-8") as f:
            json.dump(transactions, f, indent=2, ensure_ascii=False)
    except Exception:
        pass

    # 2. Google Sheets bağlıysa oraya da yaz
    try:
        import streamlit as st
        if hasattr(st, "connection"):
            conn = st.connection("gsheets", type="GSheetsConnection")
            df = pd.DataFrame(transactions)
            conn.update(worksheet="Islemler", data=df)
            return True, "Google Sheets ve Yerel Belleğe Kaydedildi"
    except Exception:
        pass

    return True, "Yerel Belleğe Kaydedildi"


def add_transaction(tarih, sembol, islem_tipi, adet, fiyat_usd, komisyon_usd=1.50, usdtry_kuru=None, notlar=""):
    """Yeni bir alış veya satış işlemi ekler (Oturum açan kullanıcıya zimmetler)."""
    if not usdtry_kuru:
        usdtry_kuru = get_current_usdtry()

    current_u = get_current_user_name()

    tx = {
        "id": uuid.uuid4().hex[:8],
        "user": current_u.lower(),
        "tarih": str(tarih),
        "sembol": sembol.upper().strip(),
        "islem_tipi": islem_tipi.upper(),
        "adet": float(adet),
        "fiyat_usd": float(fiyat_usd),
        "komisyon_usd": float(komisyon_usd),
        "usdtry_kuru": float(usdtry_kuru),
        "notlar": str(notlar),
    }

    all_tx = load_transactions(filter_by_user=False)
    all_tx.append(tx)
    success, msg = save_transactions(all_tx)
    return success, msg, tx


def delete_transaction(tx_id):
    """Bir işlemi kimliğine (id) göre siler."""
    all_tx = load_transactions(filter_by_user=False)
    filtered = [t for t in all_tx if t.get("id") != tx_id]
    save_transactions(filtered)
    return True


# ─── FIFO (FIRST-IN, FIRST-OUT) HESAP MOTORU ───
def calculate_fifo_portfolio(transactions=None):
    """
    Tüm işlemleri tarihe göre sırayla okur.
    Midas mantığıyla (FIFO) lotları eritir.
    
    Döndürür:
      - open_positions: {sembol: {'adet': ..., 'maliyet_usd': ..., 'maliyet_tl': ..., 'lotlar': [...]}}
      - closed_trades: Gerçekleşmiş satışlar ve her birinin lot bazında kâr/zararı
      - summary: Genel portföy metrikleri
    """
    if transactions is None:
        transactions = load_transactions()
    else:
        global _LAST_LOAD_STATUS
        _LAST_LOAD_STATUS = {"verified": True, "source": "in_memory", "error": None}

    # Tarihe, işlem tipine (aynı gün ALIS her zaman SATIS'tan önce) ve kayıt sırasına göre sırala
    indexed_tx = list(enumerate(transactions))
    sorted_tx = [
        tx
        for _, tx in sorted(
            indexed_tx,
            key=lambda item: (
                str(item[1].get("tarih", "")),
                0 if str(item[1].get("islem_tipi", "ALIS")).upper() == "ALIS" else 1,
                item[0],
            ),
        )
    ]

    buy_pools = {}   # sembol -> list of available buy lots
    closed_trades = []

    for tx in sorted_tx:
        sym = tx["sembol"]
        tx_type = tx["islem_tipi"]
        qty = float(tx["adet"] or 0.0)
        price = float(tx["fiyat_usd"] or 0.0)
        fee = float(tx.get("komisyon_usd") or 0.0)
        fx = float(tx.get("usdtry_kuru") or 49.0)
        tarih = tx["tarih"]
        tx_id = tx.get("id")

        if sym not in buy_pools:
            buy_pools[sym] = []

        if tx_type == "ALIS":
            buy_pools[sym].append({
                "id": tx_id,
                "tarih": tarih,
                "adet_kalan": qty,
                "adet_orijinal": qty,
                "fiyat_usd": price,
                "usdtry_kuru": fx,
                "komisyon_usd": fee,
                "maliyet_lot_tl": price * fx,
            })

        elif tx_type == "SATIS" and qty > 0:
            qty_to_sell = qty
            while qty_to_sell > 0.00001 and len(buy_pools[sym]) > 0:
                first_lot = buy_pools[sym][0]
                matched_qty = min(qty_to_sell, first_lot["adet_kalan"])
                orig_buy_qty = float(first_lot.get("adet_orijinal") or first_lot["adet_kalan"] or 1.0)

                # Satış komisyonunu bu lota düşen pay oranında, alış komisyonunu ise orijinal alış lotu oranında düş
                sell_fee_share = fee * (matched_qty / qty) if qty > 0 else 0.0
                buy_fee_share = float(first_lot.get("komisyon_usd", 0.0)) * (matched_qty / orig_buy_qty) if orig_buy_qty > 0 else 0.0

                buy_cost_usd = (matched_qty * first_lot["fiyat_usd"]) + buy_fee_share
                sell_val_usd = (matched_qty * price) - sell_fee_share
                profit_usd = sell_val_usd - buy_cost_usd

                brut_alis_tl = matched_qty * (first_lot["fiyat_usd"] * first_lot["usdtry_kuru"])
                alis_komisyon_tl = buy_fee_share * first_lot["usdtry_kuru"]
                brut_satis_tl = matched_qty * (price * fx)
                satis_komisyon_tl = sell_fee_share * fx
                buy_cost_tl = brut_alis_tl + alis_komisyon_tl
                sell_val_tl = brut_satis_tl - satis_komisyon_tl
                profit_tl = sell_val_tl - buy_cost_tl

                try:
                    d_buy = datetime.strptime(first_lot["tarih"], "%Y-%m-%d")
                    d_sell = datetime.strptime(tarih, "%Y-%m-%d")
                    holding_days = (d_sell - d_buy).days
                except Exception:
                    holding_days = 0

                closed_trades.append({
                    "sembol": sym,
                    "satis_tarihi": tarih,
                    "alis_tarihi": first_lot["tarih"],
                    "adet": matched_qty,
                    "alis_fiyati_usd": first_lot["fiyat_usd"],
                    "satis_fiyati_usd": price,
                    "alis_kuru": first_lot["usdtry_kuru"],
                    "satis_kuru": fx,
                    "brut_alis_tl": brut_alis_tl,
                    "brut_satis_tl": brut_satis_tl,
                    "alis_komisyon_tl": alis_komisyon_tl,
                    "satis_komisyon_tl": satis_komisyon_tl,
                    "kar_usd": profit_usd,
                    "kar_tl": profit_tl,
                    "tutma_gunu": holding_days,
                    "alis_lot_id": first_lot["id"],
                    "satis_tx_id": tx_id,
                })

                first_lot["adet_kalan"] -= matched_qty
                qty_to_sell -= matched_qty

                if first_lot["adet_kalan"] <= 0.0001:
                    buy_pools[sym].pop(0)

    # Kalan açık pozisyonları yapılandır
    open_positions = {}
    for sym, lots in buy_pools.items():
        active_lots = [l for l in lots if l["adet_kalan"] > 0.0001]
        if active_lots:
            total_qty = sum(l["adet_kalan"] for l in active_lots)
            total_cost_usd = sum(l["adet_kalan"] * l["fiyat_usd"] for l in active_lots)
            total_cost_tl = sum(l["adet_kalan"] * l["fiyat_usd"] * l["usdtry_kuru"] for l in active_lots)
            avg_price_usd = total_cost_usd / total_qty if total_qty > 0 else 0.0
            avg_cost_tl = total_cost_tl / total_qty if total_qty > 0 else 0.0

            open_positions[sym] = {
                "toplam_adet": total_qty,
                "toplam_maliyet_usd": total_cost_usd,
                "ortalama_fiyat_usd": avg_price_usd,
                "toplam_maliyet_tl": total_cost_tl,
                "ortalama_maliyet_tl": avg_cost_tl,
                "lot_sayisi": len(active_lots),
                "lotlar": active_lots,
            }

    return open_positions, closed_trades
