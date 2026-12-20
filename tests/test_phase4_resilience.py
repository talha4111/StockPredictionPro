"""Faz 4 — Güvenilirlik, Fail-Closed Kalkanı, Self-Healing & Watchdog Testleri."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from unittest.mock import MagicMock, patch

import numpy as np
import pandas as pd


def _last_weekday():
    d = datetime.now().date()
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def _make_daily_df(closes: list[float]) -> pd.DataFrame:
    dates = pd.bdate_range(end=_last_weekday(), periods=len(closes))
    arr = np.array(closes, dtype=float)
    return pd.DataFrame(
        {
            "Open": arr * 0.999,
            "High": arr * 1.01,
            "Low": arr * 0.99,
            "Close": arr,
            "Volume": np.full(len(closes), 3_000_000.0),
        },
        index=dates,
    )


def test_resilient_call_retry_fallback_and_total_failure():
    from web.components import system_health as sh

    sh.clear_health_state()
    calls = {"n": 0}

    def flaky_ok():
        calls["n"] += 1
        if calls["n"] < 2:
            raise RuntimeError("temp 429")
        return 42

    val, src, st = sh.resilient_call("test_flaky", flaky_ok, retries=2, base_delay=0.0, primary_source="primary_api")
    assert (val, src, st) == (42, "primary_api", "OK")

    def always_bad():
        raise RuntimeError("401 Invalid Crumb")

    val2, src2, st2 = sh.resilient_call(
        "test_fb",
        always_bad,
        fallbacks=[("nasdaq_fb", lambda: "recovered")],
        retries=2,
        base_delay=0.0,
        primary_source="yahoo",
    )
    assert (val2, src2, st2) == ("recovered", "nasdaq_fb", "DEGRADED")
    summary = sh.get_health_summary()
    assert summary["components"]["test_fb"]["last_status"] == "DEGRADED"

    val3, src3, st3 = sh.resilient_call(
        "test_all_fail",
        always_bad,
        fallbacks=[("fb1", always_bad)],
        retries=1,
        base_delay=0.0,
    )
    assert (val3, src3, st3) == (None, "failed", "ERROR")
    assert sh.get_health_summary()["overall"] == "ERROR"


def test_assess_scan_freshness_states():
    from web.components.system_health import assess_scan_freshness

    today = date(2026, 12, 21)  # Pazartesi
    assert assess_scan_freshness("2026-12-18", max_business_days=3, today=today)["status"] == "FRESH"
    stale = assess_scan_freshness("2026-11-24", max_business_days=3, today=today)
    assert stale["status"] == "STALE" and stale["business_days_old"] > 10
    assert assess_scan_freshness(None, max_business_days=3, today=today)["status"] == "MISSING"


def test_news_intelligence_fail_closed_when_all_sources_down():
    """RSS ve analist kaynağı ikisi birden çöktüğünde asla 'TEMIZ' dönmemeli."""
    from web.components import news_intelligence as ni
    from web.components import system_health as sh

    sh.clear_health_state()
    with patch.object(ni, "_fetch_news_headlines_with_status", return_value=([], False, "HTTP 503")), patch.object(
        ni, "_fetch_analyst_actions_with_status", return_value=([], False, "401 Crumb")
    ):
        res = ni.get_news_intelligence("MU")

    assert res["status"] == "DOGRULANAMADI"
    assert res["news_verified"] is False
    assert sh.get_health_summary()["components"]["news_intelligence"]["last_status"] == "UNVERIFIED"


def test_market_regime_self_healing_and_fail_closed():
    """yf.download çökünce CBOE/v8 yedeğiyle kurtarmalı; hepsi çökünce VERI_DOGRULANAMADI dönmeli."""
    from web.components import investment_committee as ic
    import stock_value_engine as sve

    fake_vix = sve.VeriSonucu(value=19.2, status="OK", source="cboe_csv", as_of="2026-12-18")
    fake_spy = pd.DataFrame(
        {"Close": np.linspace(500.0, 560.0, 60)},
        index=pd.bdate_range(end=_last_weekday(), periods=60),
    )

    with patch.object(ic.yf, "download", side_effect=RuntimeError("Yahoo 429")), patch.object(
        sve, "vix_verisi_oku", return_value=fake_vix
    ), patch.object(sve, "_yahoo_v8_chart_df", return_value=fake_spy):
        r_ok = ic.get_market_regime_summary.__wrapped__()

    assert r_ok["regime_verified"] is True
    assert "cboe_csv" in r_ok["regime_source"]
    assert r_ok["regime_code"] != "VERI_DOGRULANAMADI"

    # Tüm kaynaklar çöktü -> Fail-Closed (sahte SECICI_YATAY yok!)
    bad_vix = sve.VeriSonucu(value=None, status="ERROR", source="all_failed", error="offline")
    with patch.object(ic.yf, "download", side_effect=RuntimeError("offline")), patch.object(
        sve, "vix_verisi_oku", return_value=bad_vix
    ), patch.object(sve, "_yahoo_v8_chart_df", side_effect=RuntimeError("offline")):
        r_fail = ic.get_market_regime_summary.__wrapped__()

    assert r_fail["regime_verified"] is False
    assert r_fail["regime_code"] == "VERI_DOGRULANAMADI"


def test_dip_hunter_locks_buy_on_unverified_news_earnings_or_regime():
    """Haber, bilanço veya rejim doğrulanamadıysa Dip Avcısı ALIM_FIRSATI kapısını kilitlemeli."""
    from web.components import dip_hunter as dh

    closes = np.linspace(100.0, 140.0, 180).tolist() + np.linspace(140.0, 165.0, 15).tolist() + np.linspace(165.0, 151.0, 12).tolist()
    df_daily = _make_daily_df(closes)
    fake_tk = MagicMock()
    fake_tk.history.side_effect = lambda period="1y", interval="1d": df_daily if interval == "1d" else pd.DataFrame()
    fake_ai = {
        "available": True, "win_prob_pct": 66, "stop_prob_pct": 34,
        "analog_count": 20, "analog_win_rate_pct": 62.0, "analog_avg_ret_pct": 4.0,
        "ai_badge": "AI", "ai_color": "#00c853", "ai_summary_tr": "", "positives": [], "negatives": [],
    }
    unv_news = {
        "symbol": "TEST", "status": "DOGRULANAMADI", "status_label": "Doğrulanamadı",
        "status_color": "#ffa726", "score": 0, "veto_active": False, "absorbed": False,
        "news_verified": False, "post_shock_low": None, "shock_date": None,
        "red_events": [], "positive_events": [], "headlines": [], "analyst_actions": [], "fetched_ok": False,
    }
    unv_earn = {
        "symbol": "TEST", "days_to_earnings": None, "next_earnings_date": None,
        "verified": False, "source": "unverified", "status": "UNVERIFIED",
    }

    with patch.object(dh.yf, "Ticker", return_value=fake_tk), patch.object(
        dh, "_get_earnings_info", return_value=unv_earn
    ), patch("web.components.stock_ai_predictor.predict_stock_triple_barrier", return_value=fake_ai), patch(
        "web.components.news_intelligence.get_news_intelligence", return_value=unv_news
    ), patch("web.components.news_intelligence.diagnose_drawdown", return_value=None):
        res = dh.analyze_stock_dip.__wrapped__("TEST", vix_value=17.0, regime_code="VERI_DOGRULANAMADI")

    assert res is not None
    assert res["state_code"] != "ALIM_FIRSATI"
    joined_gates = " | ".join(res["gates"]).lower()
    assert "haber" in joined_gates
    assert "bilanço" in joined_gates
    assert "rejim" in joined_gates
    assert res["checklist"][5]["ok"] is False


def test_watchdog_flags_stale_scan_data():
    """Uzak scan-data 2026-11-24 tarihliyse watchdog ok=False ve STALE döndürmeli."""
    from web.scripts import health_watchdog as hw

    with patch.object(hw, "_check_scan_data", return_value={"name": "scan-data tazeliği", "status": "STALE", "detail": "2026-11-24"}), \
         patch.object(hw, "_check_cboe_vix", return_value={"name": "CBOE VIX CSV", "status": "OK", "detail": "ok"}), \
         patch.object(hw, "_check_yahoo_v8", return_value={"name": "Yahoo v8 Chart (SPY)", "status": "OK", "detail": "ok"}), \
         patch.object(hw, "_check_nasdaq_earnings", return_value={"name": "Nasdaq Earnings API", "status": "OK", "detail": "ok"}), \
         patch.object(hw, "_check_google_news_rss", return_value={"name": "Google News RSS", "status": "OK", "detail": "ok"}):
        report = hw.run_health_checks()

    assert report["ok"] is False
    assert len(report["failed"]) == 1
    assert report["failed"][0]["status"] == "STALE"
