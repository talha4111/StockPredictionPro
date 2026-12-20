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


def test_shareholder_yield_in_factor_engine_and_sec_pit():
    """Hisse geri alımında pozitif, seyreltmede negatif shareholder_yield üretilmeli."""
    import sec_point_in_time as sec
    import stock_value_engine as sve

    assert any(m[0] == "shareholder_yield" for m in sve.FAKTOR_TANIMLARI["deger"])

    # 1) SEC PIT: 1000 hisseden 950 hisseye düşüş = +%5 net buyback yield
    payload = {
        "facts": {
            "dei": {
                "EntityCommonStockSharesOutstanding": {
                    "units": {
                        "shares": [
                            {"val": 1000, "end": "2024-12-31", "filed": "2025-02-01", "form": "10-K", "accn": "a1"},
                            {"val": 950, "end": "2025-12-31", "filed": "2026-02-01", "form": "10-K", "accn": "a2"},
                        ]
                    }
                }
            }
        }
    }
    snap = sec.build_factor_snapshot(payload, "2026-03-01", raw_close=10.0)
    assert snap["net_buyback_yield"] is not None and abs(snap["net_buyback_yield"] - 0.05) < 1e-6
    assert snap["shareholder_yield"] is not None and abs(snap["shareholder_yield"] - 0.05) < 1e-6

    # 2) yfinance quarterly_cashflow: -$40B net issuance / $1000B market cap = +4% buyback yield
    fake_tk = MagicMock()
    fake_tk.quarterly_cashflow = pd.DataFrame(
        [[-10e9, -10e9, -10e9, -10e9]],
        index=["Net Common Stock Issuance"],
    )
    bb_y = sve._hesapla_net_buyback_yield(fake_tk, 1_000e9)
    assert bb_y is not None and abs(bb_y - 0.04) < 1e-6


def test_unified_verdict_fail_closed_vote_chips():
    """Haber, rejim ve bilanço doğrulanamadığında 6'lı oy şeridi '⚠️ Doğrulanamadı' göstermeli."""
    from web.components.unified_verdict import build_unified_verdict

    dip_stub = {
        "current_price": 100.0,
        "state_code": "PUSUDA_IZLE",
        "zone1_low": 98.0,
        "zone1_high": 102.0,
        "zone2_low": 90.0,
        "zone2_high": 94.0,
        "stop_level": 86.0,
        "active_stop": 95.0,
        "target1": 112.0,
        "regime_code": "VERI_DOGRULANAMADI",
        "vix_value": 0.0,
        "days_to_earnings": None,
        "earnings_verified": False,
        "news": {"status": "DOGRULANAMADI", "news_verified": False},
        "ai_pred": {"available": True, "win_prob_pct": 61},
        "gates": ["Haber akışı doğrulanamadı"],
    }
    uv = build_unified_verdict("MU", dip_res=dip_stub, regime_info={"regime_verified": False})
    by_label = {v["label"]: v["short"] for v in uv["votes"]}
    assert "Doğrulanamadı" in by_label["🗞️ Haber"]
    assert "Doğrulanamadı" in by_label["🌍 Piyasa"]
    assert "Doğrulanamadı" in by_label["📅 Bilanço"]


def test_telegram_formatters_active_stop_and_unverified_earnings():
    """Telegram formatlayıcılarında kademe stopu ve doğrulanamayan bilanço uyarısı açıkça yazmalı."""
    from web.components.dip_hunter import (
        format_plain_exit_telegram_message,
        format_plain_telegram_message,
    )

    buy_msg = format_plain_telegram_message({
        "symbol": "AMD",
        "current_price": 513.0,
        "daily_change_pct": 1.2,
        "state_code": "ALIM_FIRSATI",
        "drop_from_peak_pct": -15.0,
        "zone1_low": 500.0,
        "zone1_high": 520.0,
        "zone2_low": 440.0,
        "zone2_high": 460.0,
        "stop_level": 341.75,
        "active_stop": 464.95,
        "target1": 588.48,
        "target2": 630.0,
        "upside_pct": 14.7,
        "passed_count": 8,
        "total_checks": 8,
        "checklist": [],
        "action_advice": "Test tavsiye",
    })
    assert "464.95 / $341.75" in buy_msg

    exit_msg = format_plain_exit_telegram_message({
        "symbol": "MU",
        "current_price": 806.0,
        "daily_change_pct": -0.5,
        "exit_code": "KARI_KORU_TUT",
        "headline": "Trend devam",
        "take_profit_1": 880.0,
        "take_profit_2": 940.0,
        "profit_shield_line": 760.5,
        "earnings_date_str": None,
        "days_to_earnings": None,
        "earnings_verified": False,
        "has_position": False,
        "action_advice": "Tut",
    })
    assert "doğrulanamadı" in exit_msg.lower()


def test_mcp_snapshot_exposes_v21_telemetry():
    """MCP get_stock_quant_snapshot yeni Faz 1-4 telemetri alanlarını dışarı açmalı."""
    import mcp_server

    fake_intel = {
        "valid": True,
        "symbol": "MU",
        "name": "Micron",
        "currency": "USD",
        "price": 806.48,
        "dip": {
            "state_code": "PUSUDA_IZLE",
            "state_badge": "İZLE",
            "passed_count": 7,
            "total_checks": 8,
            "zone1_low": 780.0,
            "zone1_high": 810.0,
            "zone2_low": 700.0,
            "zone2_high": 730.0,
            "stop_level": 494.61,
            "tier1_stop": 710.30,
            "catastrophic_stop": 494.61,
            "active_stop": 710.30,
            "active_tier": 1,
            "avwap_support": 731.53,
            "target1": 947.48,
            "target2": 990.0,
            "upside_pct": 17.5,
            "rr_ratio": 1.47,
            "news": {"status": "TEMIZ", "news_verified": True, "score": 5, "veto_active": False, "absorbed": False},
        },
        "ai_pred": {
            "available": True,
            "model_version": "2.0-purged-calibrated",
            "win_prob_pct": 53,
            "stop_prob_pct": 47,
            "brier_score": 0.2652,
            "brier_skill_score": -0.1092,
            "local_model_trusted": False,
            "calibration_method": "purged_oof_isotonic",
            "effective_sample_size": 62.8,
            "market_benchmark": "SPY",
            "sector_benchmark": "SMH",
            "analog_count": 20,
            "analog_win_rate_pct": 55.0,
            "analog_avg_ret_pct": 2.4,
            "verdict_short": "Olumlu",
        },
    }
    with patch("web.components.ai_analyst.collect_symbol_intelligence", return_value=fake_intel):
        snap = mcp_server._handle_stock_quant_snapshot({"symbol": "MU"})

    assert snap["dip_hunter"]["tier1_stop"] == 710.30
    assert snap["dip_hunter"]["avwap_support"] == 731.53
    assert snap["news"]["news_verified"] is True
    assert snap["triple_barrier_ai"]["brier_skill_score"] == -0.1092
    assert snap["triple_barrier_ai"]["calibration_method"] == "purged_oof_isotonic"
