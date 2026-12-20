"""Faz 2 (P1) Özne-Odaklı Haber İstihbaratı & Sızıntısız/Kalibreli Üçlü Bariyer ML Testleri."""
from __future__ import annotations

import os
from datetime import datetime, timedelta
from unittest.mock import patch

import numpy as np
import pandas as pd


def _last_weekday():
    d = datetime.now().date()
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def _make_synthetic_ohlcv(n_days: int = 340, seed: int = 42) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range(end=_last_weekday(), periods=n_days)
    log_rets = rng.normal(0.0008, 0.022, size=n_days)
    closes = 100.0 * np.exp(np.cumsum(log_rets))
    opens = closes * (1.0 + rng.normal(0.0, 0.005, size=n_days))
    highs = np.maximum(opens, closes) * (1.0 + np.abs(rng.normal(0.008, 0.006, size=n_days)))
    lows = np.minimum(opens, closes) * (1.0 - np.abs(rng.normal(0.008, 0.006, size=n_days)))
    vols = rng.integers(1_000_000, 6_000_000, size=n_days).astype(float)
    return pd.DataFrame(
        {"Open": opens, "High": highs, "Low": lows, "Close": closes, "Volume": vols},
        index=dates,
    )


# ─── HABER İSTİHBARATI ÖZNE AYRIŞTIRMA TESTLERİ ───

def test_clause_attribution_multi_ticker_downgrade_vs_top_pick(monkeypatch):
    """MU downgraded; AMD, Broadcom top picks -> MU=RED, AMD=GREEN, AVGO=GREEN."""
    monkeypatch.setenv("NEWS_LLM_ARBITER", "0")
    from web.components.news_intelligence import classify_headline

    title = "Micron downgraded at Wells Fargo on limited catalysts; AMD, Broadcom top picks"
    mu_res = classify_headline(title, "MU")
    amd_res = classify_headline(title, "AMD")
    avgo_res = classify_headline(title, "AVGO")

    assert mu_res["category_level"] == "RED" and mu_res["company_specific"] is True
    assert amd_res["category_level"] == "GREEN" and amd_res["company_specific"] is True
    assert avgo_res["category_level"] == "GREEN" and avgo_res["company_specific"] is True


def test_reversal_downgrade_not_red(monkeypatch):
    """'Reverses Its Lumentum Downgrade' -> MRVL ve LITE için RED olmamalı."""
    monkeypatch.setenv("NEWS_LLM_ARBITER", "0")
    from web.components.news_intelligence import classify_headline

    title = "Marvell Stock Climbs as BofA Reverses Its Lumentum Downgrade"
    mrvl_res = classify_headline(title, "MRVL")
    lite_res = classify_headline(title, "LITE")

    assert mrvl_res["category_level"] != "RED"
    assert lite_res["category_level"] != "RED"


def test_rally_stalls_not_operational_halt(monkeypatch):
    """'Micron stalls chip rally' operasyon/üretim durması sayılmamalı."""
    monkeypatch.setenv("NEWS_LLM_ARBITER", "0")
    from web.components.news_intelligence import classify_headline

    title = "Stocks rise for third day but Micron stalls chip rally"
    res = classify_headline(title, "MU")
    assert res["category_level"] != "RED"


def test_real_company_shock_preserved(monkeypatch):
    """Gerçek şirket soruşturması kesinlikle RED ve company_specific=True kalmalı."""
    monkeypatch.setenv("NEWS_LLM_ARBITER", "0")
    from web.components.news_intelligence import classify_headline

    title = "Nvidia stock closes lower after company opens probe into CEO Jensen Huang"
    res = classify_headline(title, "NVDA")
    assert res["category_level"] == "RED"
    assert res["category_label"] == "Hukuk / Soruşturma"
    assert res["company_specific"] is True


def test_negation_filters_false_red(monkeypatch):
    """'avoids antitrust lawsuit' ve 'no delay' RED tetiklememeli."""
    monkeypatch.setenv("NEWS_LLM_ARBITER", "0")
    from web.components.news_intelligence import classify_headline

    title = "Nvidia avoids antitrust lawsuit and reports no delay in Blackwell launch"
    res = classify_headline(title, "NVDA")
    assert res["category_level"] != "RED"


# ─── ÜÇLÜ BARİYER ML SIZINTISIZLIK & KALİBRASYON TESTLERİ ───

def test_zero_look_ahead_leakage_in_features():
    """200. günden sonraki fiyatları 10x yapmak ilk 150 günün özelliklerini HİÇ değiştirmemeli."""
    from web.components import stock_ai_predictor as sap

    df_orig = _make_synthetic_ohlcv(260, seed=7)
    df_mut = df_orig.copy()
    df_mut.iloc[200:] = df_mut.iloc[200:] * 10.0

    bench_orig = df_orig["Close"] * 0.8
    bench_mut = bench_orig.copy()
    bench_mut.iloc[200:] = bench_mut.iloc[200:] * 10.0

    f_orig, atr_orig = sap._extract_features_df(df_orig, bench_orig, bench_orig, pd.Series(dtype=float))
    f_mut, atr_mut = sap._extract_features_df(df_mut, bench_mut, bench_mut, pd.Series(dtype=float))

    # İlk 150 barın ATR ve tüm 15 özelliği birebir aynı olmalı (NaN dahil)
    np.testing.assert_allclose(atr_orig.iloc[:150].values, atr_mut.iloc[:150].values, equal_nan=True)
    for col in f_orig.columns:
        np.testing.assert_allclose(
            f_orig[col].iloc[:150].values,
            f_mut[col].iloc[:150].values,
            rtol=1e-12,
            atol=1e-12,
            equal_nan=True,
            err_msg=f"Look-ahead leak detected in feature: {col}",
        )


def test_sample_uniqueness_weights():
    """Örtüşen 15 günlük pencerelerde effective_sample_size < N ve ağırlık ortalaması = 1.0 olmalı."""
    from web.components.stock_ai_predictor import _compute_sample_uniqueness

    t0 = np.arange(0, 100)
    t1 = t0 + 15
    weights, eff_n = _compute_sample_uniqueness(t0, t1, n_bars=120)

    assert len(weights) == 100
    assert abs(float(np.mean(weights)) - 1.0) < 1e-6
    assert eff_n < 20.0  # 100 adet 15g örtüşen pencere çok daha düşük etkin örneklem sayısına sahip olmalı


def test_dynamic_benchmarks_by_universe():
    """Her hisse kendi ülke/sektör endeksini almalı."""
    from web.components.stock_ai_predictor import _resolve_benchmarks_for_symbol

    assert _resolve_benchmarks_for_symbol("THYAO.IS")[0] == "XU100.IS"
    assert _resolve_benchmarks_for_symbol("MU")[1] == "SMH"
    assert _resolve_benchmarks_for_symbol("EOG")[1] == "XLE"
    assert _resolve_benchmarks_for_symbol("VST")[1] == "XLU"


def test_end_to_end_purged_calibration_and_no_stop_inflation():
    """340 günlük sentetik seride Purged OOF Isotonic kalibrasyon, Brier skoru çalışmalı ve uzak stop yapay şişirme yapmamalı."""
    from web.components import stock_ai_predictor as sap

    df = _make_synthetic_ohlcv(340, seed=19)
    bench = df["Close"] * 0.9
    vix = pd.Series(np.full(len(df), 19.0), index=df.index)
    price = float(df["Close"].iloc[-1])

    with patch.object(sap, "_get_benchmark_series", side_effect=lambda s: vix if s == "^VIX" else bench):
        res_sym = sap.predict_stock_triple_barrier(
            "TEST", target_price=price * 1.08, stop_price=price * 0.92, df_daily=df
        )
        res_far = sap.predict_stock_triple_barrier(
            "TEST", target_price=price * 1.08, stop_price=price * 0.50, df_daily=df
        )

    assert res_sym["available"] is True
    assert res_sym["model_version"] == "2.0-purged-calibrated"
    assert res_sym["effective_sample_size"] > 0
    assert res_sym["brier_score"] is not None and 0.0 <= res_sym["brier_score"] <= 1.0
    assert res_sym["baseline_brier"] is not None and 0.0 <= res_sym["baseline_brier"] <= 1.0
    assert res_sym["calibration_method"] in {"purged_oof_isotonic", "shrinkage_prior"}
    assert res_far["barrier_sl_atr"] <= 3.2
    assert 20 <= res_sym["win_prob_pct"] <= 82
