"""Faz 1 (P0) Borsa Tarafı Acil Kırıklar & Çekirdek Sinyal Motoru Doğrulama Testleri."""
from __future__ import annotations

import os
import sqlite3
import tempfile
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

import numpy as np
import pandas as pd
import pytest


def _last_weekday():
    # Tamamlanmış son ABD işlem gününü (intraday açık barı dışlayarak) döndürür
    d = datetime.now().date() - timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def _make_daily_df(
    closes: list[float],
    low_offset: float = 0.012,
    high_offset: float = 0.012,
    volume: float = 5_000_000.0,
) -> pd.DataFrame:
    dates = pd.bdate_range(end=_last_weekday(), periods=len(closes))
    close_arr = np.array(closes, dtype=float)
    return pd.DataFrame(
        {
            "Open": close_arr * 0.999,
            "High": close_arr * (1.0 + high_offset),
            "Low": close_arr * (1.0 - low_offset),
            "Close": close_arr,
            "Volume": np.full(len(closes), volume),
        },
        index=dates,
    )


def test_export_latest_scan_handles_empty_db():
    """Yeni/boş SQLite DB'de `no such table: hisse_sinyalleri` hatası vermeden 0 dönmeli."""
    from web.scripts.piyasa_tarama_job import export_latest_scan

    with tempfile.TemporaryDirectory() as tmp:
        db_path = os.path.join(tmp, "empty.db")
        out_path = os.path.join(tmp, "out.json")
        conn = sqlite3.connect(db_path)
        conn.close()

        count = export_latest_scan(db_path=db_path, out_path=out_path)
        assert count == 0
        # Tablo güvenli biçimde oluşturulmuş olmalı
        conn = sqlite3.connect(db_path)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        conn.close()
        assert "hisse_sinyalleri" in tables


def test_vix_fallback_to_cboe_csv():
    """yfinance hata verince vix_verisi_oku() CBOE CSV yedeğine geçmeli."""
    import stock_value_engine as sve

    last_wd = _last_weekday()
    today_str = last_wd.strftime("%m/%d/%Y")
    fake_csv = f"DATE,OPEN,HIGH,LOW,CLOSE\n{today_str},18.0,19.0,17.5,18.25\n"

    bad_tk = MagicMock()
    bad_tk.history.side_effect = RuntimeError("Yahoo 429")

    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.text = fake_csv

    with patch.object(sve.yf, "Ticker", return_value=bad_tk), patch.object(
        sve.requests, "get", return_value=fake_resp
    ):
        res = sve.vix_verisi_oku()

    assert res.uygun is True
    assert res.source == "cboe_csv"
    assert abs(res.value - 18.25) < 1e-6


def test_spy_fallback_to_yahoo_v8_chart():
    """yfinance hata verince spy_12ay_verisi_oku() crumb-free v8 chart API'ye geçmeli."""
    import stock_value_engine as sve

    dates = pd.bdate_range(end=_last_weekday(), periods=40)
    closes = np.linspace(500.0, 550.0, 40).tolist()

    bad_tk = MagicMock()
    bad_tk.history.side_effect = RuntimeError("Invalid Crumb")

    fake_df = pd.DataFrame({"Close": closes}, index=pd.to_datetime([d.date() for d in dates]))
    with patch.object(sve.yf, "Ticker", return_value=bad_tk), patch.object(
        sve, "_yahoo_v8_chart_df", return_value=fake_df
    ):
        res = sve.spy_12ay_verisi_oku()

    assert res.uygun is True
    assert res.source == "yahoo_v8_chart"
    assert abs(res.value - 0.10) < 1e-6


def test_earnings_calendar_nasdaq_fallback_and_unverified():
    """Yahoo 401 verdiğinde Nasdaq fallback devreye girmeli; hepsi çökerse verified=False dönmeli."""
    from web.components import earnings_calendar as ec

    ec.clear_earnings_caches()
    bad_tk = MagicMock()
    type(bad_tk).calendar = property(lambda self: (_ for _ in ()).throw(RuntimeError("401 Invalid Crumb")))
    type(bad_tk).earnings_dates = property(lambda self: (_ for _ in ()).throw(RuntimeError("lxml missing")))

    target_d = (datetime.now().date() + timedelta(days=4)).isoformat()
    with patch.object(ec, "_get_nasdaq_upcoming_map", return_value=({"MU": target_d}, 10)):
        info = ec.get_upcoming_earnings("MU", tk=bad_tk)

    assert info["verified"] is True
    assert info["source"] == "nasdaq_calendar"
    assert info["status"] == "FOUND"
    assert info["days_to_earnings"] == 4

    # Tüm kaynaklar başarısız -> UNVERIFIED (asla sessizce temiz deme)
    ec.clear_earnings_caches()
    with patch.object(ec, "_get_nasdaq_upcoming_map", return_value=({}, 0)):
        info_fail = ec.get_upcoming_earnings("MU", tk=bad_tk)

    assert info_fail["verified"] is False
    assert info_fail["status"] == "UNVERIFIED"
    assert info_fail["days_to_earnings"] is None


def test_dip_hunter_tier_matched_rr_and_avwap():
    """Zone 1 geri çekilmesinde yeni kademeye uyumlu stop ile R/R >= 1.5 üretilebilmeli."""
    from web.components import dip_hunter as dh

    # 200 günlük yükseliş + son 12 günde zirveden dengeli geri çekilme
    base = np.linspace(100.0, 140.0, 180).tolist()
    rally = np.linspace(140.0, 165.0, 15).tolist()
    pullback = np.linspace(165.0, 151.0, 12).tolist()
    df_daily = _make_daily_df(base + rally + pullback, low_offset=0.01, high_offset=0.01)

    fake_tk = MagicMock()
    fake_tk.history.side_effect = lambda period="1y", interval="1d": (
        df_daily if interval == "1d" else pd.DataFrame()
    )

    fake_ai = {
        "available": True,
        "win_prob_pct": 62,
        "stop_prob_pct": 38,
        "analog_count": 20,
        "analog_win_rate_pct": 60.0,
        "analog_avg_ret_pct": 3.5,
        "ai_badge": "AI",
        "ai_color": "#00c853",
        "ai_summary_tr": "",
        "positives": [],
        "negatives": [],
    }
    fake_news = {
        "symbol": "TEST",
        "status": "TEMIZ",
        "status_label": "Temiz",
        "status_color": "#8b9bb4",
        "score": 0,
        "veto_active": False,
        "absorbed": False,
        "post_shock_low": None,
        "shock_date": None,
        "red_events": [],
        "positive_events": [],
        "headlines": [],
        "analyst_actions": [],
        "fetched_ok": True,
    }
    fake_earn = {
        "symbol": "TEST",
        "days_to_earnings": 45,
        "next_earnings_date": "05.02.2027",
        "verified": True,
        "source": "yfinance_calendar",
        "status": "FOUND",
    }

    with patch.object(dh.yf, "Ticker", return_value=fake_tk), patch.object(
        dh, "_get_earnings_info", return_value=fake_earn
    ), patch("web.components.stock_ai_predictor.predict_stock_triple_barrier", return_value=fake_ai), patch(
        "web.components.news_intelligence.get_news_intelligence", return_value=fake_news
    ), patch("web.components.news_intelligence.diagnose_drawdown", return_value=None):
        res = dh.analyze_stock_dip.__wrapped__("TEST", vix_value=17.0, regime_code="BOGADA")

    assert res is not None
    assert "tier1_stop" in res and "catastrophic_stop" in res and "active_stop" in res
    assert res["tier1_stop"] >= res["catastrophic_stop"]
    assert res["avwap_support"] is not None
    assert res["earnings_verified"] is True
    assert res["rr_ratio"] >= 1.5, f"Beklenen R/R >= 1.5, gelen: {res['rr_ratio']}"


def test_exit_hunter_avoids_premature_rsi69_sell_and_uses_chandelier():
    """Güçlü trendde RSI 69 (yorulma yok) erken satış vermemeli; Chandelier stop fiyatın altında olmalı."""
    from web.components import dip_hunter as dh

    # İstikrarlı ama aşırı köpürmemiş yükseliş (RSI ~68-71 civarı hedefle)
    prices = [100.0 + i * 0.45 + (0.6 if i % 3 == 0 else -0.35) for i in range(130)]
    df_daily = _make_daily_df(prices, low_offset=0.008, high_offset=0.008)

    fake_tk = MagicMock()
    fake_tk.history.side_effect = lambda period="6mo", interval="1d": (
        df_daily if interval == "1d" else pd.DataFrame()
    )
    fake_earn = {
        "symbol": "TREND",
        "days_to_earnings": None,
        "next_earnings_date": None,
        "verified": False,
        "source": "unverified",
        "status": "UNVERIFIED",
    }

    with patch.object(dh.yf, "Ticker", return_value=fake_tk), patch.object(
        dh, "_get_earnings_info", return_value=fake_earn
    ):
        res = dh.analyze_stock_exit.__wrapped__("TREND")

    assert res is not None
    assert res["chandelier_stop"] < res["current_price"]
    assert res["profit_shield_line"] < res["current_price"]
    assert res["trailing_mode"] == "Chandelier 22G-2.5ATR"
    assert res["earnings_verified"] is False
    assert "doğrulanamadı" in res["exit_checklist"][3]["detay"].lower()
