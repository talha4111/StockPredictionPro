"""Faz 4 — Güvenilirlik, Fail-Closed Kalkanı, Self-Healing & Watchdog Testleri."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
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

    from web.components import ai_analyst

    fake_open = {
        "MU": {
            "lotlar": [{"fiyat_usd": 800.0}] * 5,
            "ortalama_fiyat_usd": 800.0,
        }
    }
    with patch.object(ai_analyst, "calculate_fifo_portfolio", return_value=(fake_open, [])):
        brake = ai_analyst._resolve_portfolio_brake("MU", 790.0, dip_stub)
    assert brake is not None
    assert brake["held"] is True
    assert brake["allowed"] is False
    assert brake["lot_count"] == 5
    uv_held = build_unified_verdict("MU", dip_res=dip_stub, portfolio_brake=brake)
    held_labels = {v["label"]: v["short"] for v in uv_held["votes"]}
    assert "Fren" in held_labels["💼 Portföy"]

    # Fail-closed: FIFO okuma hatasında 'Lot Yok' yerine 'Doğrulanamadı' ve alım bekletme
    with patch.object(ai_analyst, "calculate_fifo_portfolio", side_effect=OSError("disk locked")):
        err_brake = ai_analyst._resolve_portfolio_brake("MU", 790.0, dip_stub)
    assert err_brake is not None and err_brake["verified"] is False
    uv_unv = build_unified_verdict("MU", dip_res={**dip_stub, "state_code": "ALIM_FIRSATI"}, portfolio_brake=err_brake)
    assert uv_unv["verdict_code"] == "BEKLE_PORTFOY_DOGRULANAMADI"
    unv_labels = {v["label"]: v["short"] for v in uv_unv["votes"]}
    assert "Doğrulanamadı" in unv_labels["💼 Portföy"]

    # Bozuk JSON dosyası -> verified=False; hiç olmayan dosya -> None ve verified=True
    import os
    import tempfile
    from web.components import portfolio_tracker

    with tempfile.TemporaryDirectory() as tmpdir:
        corrupt_path = os.path.join(tmpdir, "corrupt.json")
        with open(corrupt_path, "w", encoding="utf-8") as f:
            f.write("{bad json")
        with patch.object(portfolio_tracker, "LOCAL_FILE", corrupt_path):
            corrupt_brake = ai_analyst._resolve_portfolio_brake("MU", 790.0, dip_stub)
            assert corrupt_brake is not None and corrupt_brake["verified"] is False
            assert portfolio_tracker.get_last_portfolio_load_status()["verified"] is False

        missing_path = os.path.join(tmpdir, "missing.json")
        with patch.object(portfolio_tracker, "LOCAL_FILE", missing_path):
            missing_brake = ai_analyst._resolve_portfolio_brake("MU", 790.0, dip_stub)
            assert missing_brake is None
            assert portfolio_tracker.get_last_portfolio_load_status()["verified"] is True

    # Google Sheets NaN temizligi, ADMIN_USERNAME fallback ve requirements senkronu
    assert portfolio_tracker._clean_cell_str(float("nan"), "mehmet") == "mehmet"
    assert portfolio_tracker._clean_cell_float(float("nan"), 1.50) == 1.50
    with patch.dict(os.environ, {"ADMIN_USERNAME": "Mehmet"}):
        assert portfolio_tracker.get_current_user_name() == "mehmet"

    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root_dir, "requirements.txt"), encoding="utf-8") as rf:
        root_reqs = [ln.strip() for ln in rf if ln.strip() and not ln.startswith("#")]
    with open(os.path.join(root_dir, "web", "requirements.txt"), encoding="utf-8") as wf:
        web_reqs = [ln.strip() for ln in wf if ln.strip() and not wf.name.endswith("__") and not ln.startswith("#")]
    assert root_reqs == web_reqs
    assert any(ln.startswith("curl_cffi") for ln in web_reqs)
    assert any(ln.startswith("lxml") for ln in web_reqs)
    assert any(ln.startswith("pillow") for ln in web_reqs)

    with open(os.path.join(root_dir, "web", "data", "dip_alert_state.json"), encoding="utf-8") as sf:
        import json as _json
        assert _json.load(sf) == {}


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

    # v1.2.1 MCP metadata, instructions & strict TDQS schema checks
    assert mcp_server.SERVER_INFO["version"] == "1.2.1"
    assert mcp_server.SERVER_INSTRUCTIONS.strip()
    captured = []
    with patch.object(mcp_server, "_send", side_effect=captured.append):
        mcp_server._process_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert len(captured) == 1
    assert captured[0]["result"]["instructions"] == mcp_server.SERVER_INSTRUCTIONS
    assert captured[0]["result"]["serverInfo"]["version"] == "1.2.1"
    for tool in mcp_server.TOOLS:
        assert tool["inputSchema"].get("additionalProperties") is False
        assert tool["annotations"]["readOnlyHint"] is True
        assert len(tool["description"]) >= 80

    # Fork-dostu dinamik AI Analist selamlaması (sabit isim sızmamalı)
    from web.components import ai_analyst

    greet = ai_analyst._synthesize_small_talk_response("selam", {"user_profile": {"name": "Mehmet"}})
    assert "Mehmet" in greet and "Talha" not in greet


def test_send_telegram_message_falls_back_to_plain_text_on_markdown_400():
    """Markdown HTTP 400 hatasında parse_mode olmadan düz metin tekrar denemeli."""
    from unittest.mock import MagicMock
    from web.components.dip_hunter import send_telegram_message

    resp_400 = MagicMock(status_code=400, text="Bad Request: can't parse entities")
    resp_200 = MagicMock(status_code=200, text="OK")
    with patch("web.components.dip_hunter.requests.post", side_effect=[resp_400, resp_200]) as m_post:
        ok, info = send_telegram_message("123:abc", "999", "Haber_basligi *bozuk")

    assert ok is True
    assert "fallback" in info.lower() or "düz metin" in info.lower()
    assert m_post.call_count == 2
    assert m_post.call_args_list[0].kwargs["json"].get("parse_mode") == "Markdown"
    assert "parse_mode" not in m_post.call_args_list[1].kwargs["json"]


def test_scan_and_notify_resets_beklemede_so_repeat_alerts_fire():
    """Hisse BEKLEMEDE'ye geçtiğinde state sessizce sıfırlanmalı ve sonraki PUSUDA_IZLE yeniden bildirilmeli."""
    from web.components import dip_hunter

    saved_states = []
    sent_msgs = []
    fake_cfg = {
        "symbols": ["MSFT"],
        "telegram_bot_token": "tok",
        "telegram_chat_id": "cid",
        "notifications_enabled": True,
    }
    res_beklemede = {
        "symbol": "MSFT",
        "current_price": 490.0,
        "daily_change_pct": 0.5,
        "state_code": "BEKLEMEDE",
        "state_badge": "BEKLE",
        "zone1_low": 460.0,
        "zone1_high": 470.0,
        "zone2_low": 430.0,
        "zone2_high": 440.0,
        "avwap_support": 455.0,
        "stop_level": 420.0,
        "active_stop": 445.0,
        "target1": 520.0,
        "target2": 540.0,
        "upside_pct": 6.1,
        "passed_count": 5,
        "total_checks": 8,
        "checklist": [],
        "gates": [],
    }
    res_pusu = {**res_beklemede, "state_code": "PUSUDA_IZLE", "current_price": 468.0, "passed_count": 7}

    state_store = {"MSFT": {"state_code": "PUSUDA_IZLE", "price": 465.0, "timestamp": "2026-11-01T10:00:00"}}

    def fake_save(st):
        saved_states.append(dict(st))
        state_store.clear()
        state_store.update(st)

    with (
        patch.object(dip_hunter, "load_dip_config", return_value=fake_cfg),
        patch.object(dip_hunter, "load_alert_state", side_effect=lambda: dict(state_store)),
        patch.object(dip_hunter, "save_alert_state", side_effect=fake_save),
        patch.object(dip_hunter, "analyze_stock_dip", side_effect=[res_beklemede, res_pusu]),
        patch.object(dip_hunter, "analyze_stock_exit", return_value=None),
        patch.object(dip_hunter, "send_telegram_message", side_effect=lambda t, c, m: (sent_msgs.append(m), (True, "OK"))[1]),
        patch("web.components.portfolio_tracker.calculate_fifo_portfolio", return_value=({}, [])),
        patch("web.components.investment_committee.get_market_regime_summary", return_value={"vix_val": 18.0, "regime_code": "SECICI_YATAY"}),
        patch("web.components.signal_journal.record_signal"),
        patch("web.components.signal_journal.evaluate_open_signals"),
    ):
        dip_hunter.scan_and_notify_all()
        assert len(sent_msgs) == 0
        assert state_store["MSFT"]["state_code"] == "BEKLEMEDE"

        dip_hunter.scan_and_notify_all()
        assert len(sent_msgs) == 1
        assert "MSFT" in sent_msgs[0]
        assert state_store["MSFT"]["state_code"] == "PUSUDA_IZLE"


def test_universal_support_touch_alert_and_3day_cooldown():
    """Evrensel destek/AVWAP dokunuşu 3 günlük soğuma süresiyle tek kez bildirilmeli."""
    from web.components import dip_hunter

    assert dip_hunter.is_support_touch_alert({
        "state_code": "PUSUDA_IZLE",
        "current_price": 735.0,
        "zone1_low": 764.61,
        "avwap_support": 732.91,
        "active_stop": 708.16,
    }) is True
    assert dip_hunter.is_support_touch_alert({
        "state_code": "TEHLIKE",
        "current_price": 700.0,
        "zone1_low": 764.61,
        "avwap_support": 732.91,
        "active_stop": 708.16,
    }) is False
    assert dip_hunter.is_support_touch_alert({
        "state_code": "PUSUDA_IZLE",
        "current_price": 700.0,
        "zone1_low": 764.61,
        "avwap_support": 732.91,
        "active_stop": 708.16,
    }) is False

    sent_msgs = []
    state_store = {"MU": {"state_code": "HABER_VETOSU", "price": 796.0}}
    fake_cfg = {
        "symbols": ["MU"],
        "telegram_bot_token": "tok",
        "telegram_chat_id": "cid",
        "notifications_enabled": True,
    }
    res_touch = {
        "symbol": "MU",
        "current_price": 735.0,
        "daily_change_pct": -2.1,
        "state_code": "HABER_VETOSU",
        "state_badge": "⛔ HABER ŞOKU",
        "zone1_low": 764.61,
        "zone1_high": 809.77,
        "zone2_low": 528.94,
        "zone2_high": 567.32,
        "avwap_support": 732.91,
        "stop_level": 496.26,
        "active_stop": 708.16,
        "target1": 933.1,
        "target2": 1022.24,
        "upside_pct": 27.0,
        "passed_count": 6,
        "total_checks": 8,
        "checklist": [],
        "gates": ["Dönüş onayı yok"],
    }

    with (
        patch.object(dip_hunter, "load_dip_config", return_value=fake_cfg),
        patch.object(dip_hunter, "load_alert_state", side_effect=lambda: dict(state_store)),
        patch.object(dip_hunter, "save_alert_state", side_effect=lambda st: (state_store.clear(), state_store.update(st))),
        patch.object(dip_hunter, "analyze_stock_dip", return_value=res_touch),
        patch.object(dip_hunter, "analyze_stock_exit", return_value=None),
        patch.object(dip_hunter, "send_telegram_message", side_effect=lambda t, c, m: (sent_msgs.append(m), (True, "OK"))[1]),
        patch("web.components.portfolio_tracker.calculate_fifo_portfolio", return_value=({}, [])),
        patch("web.components.investment_committee.get_market_regime_summary", return_value={"vix_val": 18.0, "regime_code": "DUZELTME_BASKISI"}),
        patch("web.components.signal_journal.record_signal"),
        patch("web.components.signal_journal.evaluate_open_signals"),
    ):
        dip_hunter.scan_and_notify_all()
        assert len(sent_msgs) == 1
        assert "KRİTİK DESTEK / AVWAP DOKUNUŞU: MU" in sent_msgs[0]
        assert "last_support_touch_date" in state_store["MU"]

        # Same day -> cooldown blocks duplicate touch alert
        dip_hunter.scan_and_notify_all()
        assert len(sent_msgs) == 1


def test_daily_summary_message_formatting_and_once_per_day_dedup():
    """Günlük özet mesajı en yakın adayları sıralamalı ve aynı gün yalnızca 1 kez gitmeli."""
    from web.components import dip_hunter

    sample = [
        {"symbol": "MSFT", "state_code": "PUSUDA_IZLE", "current_price": 461.65, "zone1_low": 465.0, "zone1_high": 478.9, "avwap_support": 455.0, "rr_ratio": 4.73, "passed_count": 7, "gates": ["AI"]},
        {"symbol": "NVDA", "state_code": "PUSUDA_IZLE", "current_price": 141.63, "zone1_low": 137.2, "zone1_high": 143.0, "avwap_support": 135.0, "rr_ratio": 2.49, "passed_count": 7, "gates": ["Dönüş", "AI"]},
        {"symbol": "MU", "state_code": "HABER_VETOSU", "current_price": 796.6, "zone1_low": 764.6, "zone1_high": 809.8, "avwap_support": 732.9, "rr_ratio": 1.55, "passed_count": 6, "gates": ["Dönüş", "AI"]},
    ]
    msg = dip_hunter.format_daily_summary_message(sample, "DUZELTME_BASKISI", 17.69)
    assert "Günlük Alım Avcısı Özeti (3 Hisse)" in msg
    assert "DUZELTME_BASKISI" in msg
    assert msg.index("MSFT") < msg.index("NVDA") < msg.index("MU")

    sent_msgs = []
    state_store = {"MSFT": {"state_code": "PUSUDA_IZLE"}}
    fake_cfg = {
        "symbols": ["MSFT"],
        "telegram_bot_token": "tok",
        "telegram_chat_id": "cid",
        "notifications_enabled": True,
    }
    res_msft = {
        **sample[0],
        "current_price": 480.0,
        "daily_change_pct": 0.1,
        "zone2_low": 420.0,
        "zone2_high": 430.0,
        "stop_level": 410.0,
        "active_stop": 450.71,
        "target1": 513.43,
        "target2": 530.0,
        "upside_pct": 11.2,
        "total_checks": 8,
        "checklist": [],
    }
    with (
        patch.object(dip_hunter, "load_dip_config", return_value=fake_cfg),
        patch.object(dip_hunter, "load_alert_state", side_effect=lambda: dict(state_store)),
        patch.object(dip_hunter, "save_alert_state", side_effect=lambda st: (state_store.clear(), state_store.update(st))),
        patch.object(dip_hunter, "analyze_stock_dip", return_value=res_msft),
        patch.object(dip_hunter, "analyze_stock_exit", return_value=None),
        patch.object(dip_hunter, "send_telegram_message", side_effect=lambda t, c, m: (sent_msgs.append(m), (True, "OK"))[1]),
        patch("web.components.portfolio_tracker.calculate_fifo_portfolio", return_value=({}, [])),
        patch("web.components.investment_committee.get_market_regime_summary", return_value={"vix_val": 17.69, "regime_code": "DUZELTME_BASKISI"}),
        patch("web.components.signal_journal.record_signal"),
        patch("web.components.signal_journal.evaluate_open_signals"),
    ):
        dip_hunter.scan_and_notify_all(send_daily_summary=True)
        assert len(sent_msgs) == 1
        assert "Günlük Alım Avcısı Özeti" in sent_msgs[0]
        assert "_meta" in state_store

        dip_hunter.scan_and_notify_all(send_daily_summary=True)
        assert len(sent_msgs) == 1

    from web.scripts.alim_avcisi_tarayici import should_send_auto_summary

    for h in (20, 21, 23, 0, 1, 5):
        assert should_send_auto_summary(h) is True
    for h in (6, 15, 19):
        assert should_send_auto_summary(h) is False
    assert dip_hunter._summary_trading_day(datetime(2026, 12, 22, 21, 17, tzinfo=timezone.utc)) == "2026-12-22"
    assert dip_hunter._summary_trading_day(datetime(2026, 12, 23, 1, 31, tzinfo=timezone.utc)) == "2026-12-22"

    # Fork-dostu WATCHLIST_SYMBOLS env override (watchlist.json'a dokunmadan)
    import os as _os
    with (
        patch.dict(_os.environ, {"WATCHLIST_SYMBOLS": "aapl, msft; NVDA, AAPL"}),
        patch.object(dip_hunter, "CONFIG_PATH", "__nonexistent_dip_cfg__.json"),
    ):
        cfg_env = dip_hunter.load_dip_config()
    assert cfg_env["symbols"] == ["AAPL", "MSFT", "NVDA"]


def test_dip_hunter_records_exact_skip_reason_on_short_history():
    """25 işlem gününden kısa geçmişe sahip hisseler sessizce yutulmamalı; tam sebep kaydedilmeli."""
    import pandas as pd
    from unittest.mock import MagicMock
    from web.components import dip_hunter

    short_df = pd.DataFrame({
        "Open": [100.0] * 23,
        "High": [102.0] * 23,
        "Low": [99.0] * 23,
        "Close": [101.0] * 23,
        "Volume": [1000] * 23,
    })
    empty_df = pd.DataFrame()

    fake_short_tk = MagicMock()
    fake_short_tk.history.return_value = short_df
    with patch("web.components.dip_hunter.yf.Ticker", return_value=fake_short_tk):
        res_short = dip_hunter.analyze_stock_dip("ANT", vix_value=18.0, regime_code="SECICI_YATAY")
    assert res_short is None
    assert "23/25" in dip_hunter.get_last_skip_reason("ANT")

    fake_empty_tk = MagicMock()
    fake_empty_tk.history.return_value = empty_df
    with patch("web.components.dip_hunter.yf.Ticker", return_value=fake_empty_tk):
        res_empty = dip_hunter.analyze_stock_dip("FAKE", vix_value=18.0, regime_code="SECICI_YATAY")
    assert res_empty is None
    assert "alınamadı" in dip_hunter.get_last_skip_reason("FAKE").lower()
