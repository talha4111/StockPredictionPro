"""Faz 3 (P2) Brier Güven Freni, Kurumsal Faktör Motoru, Yİ-ÜFE Vergi & EWMA/HRP Risk Testleri."""
from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import patch

import numpy as np
import pandas as pd


def _last_weekday():
    d = datetime.now().date()
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def test_ai_brier_skill_score_and_gate():
    """Brier Skill Score alanı dönmeli ve local_model_trusted BSS > 0 ile tutarlı olmalı."""
    from web.components import stock_ai_predictor as sap

    rng = np.random.default_rng(123)
    dates = pd.bdate_range(end=_last_weekday(), periods=320)
    rets = rng.normal(0.0005, 0.02, size=320)
    closes = 100.0 * np.exp(np.cumsum(rets))
    df = pd.DataFrame(
        {
            "Open": closes * 0.999,
            "High": closes * 1.015,
            "Low": closes * 0.985,
            "Close": closes,
            "Volume": np.full(320, 2_000_000.0),
        },
        index=dates,
    )
    bench = pd.Series(closes * 0.9, index=dates)
    vix = pd.Series(np.full(320, 18.0), index=dates)

    with patch.object(sap, "_get_benchmark_series", side_effect=lambda s: vix if s == "^VIX" else bench):
        res = sap.predict_stock_triple_barrier("MU", df_daily=df)

    assert "brier_skill_score" in res and "local_model_trusted" in res
    assert res["brier_skill_score"] is not None
    expected_trust = res["brier_skill_score"] > 0.0
    assert res["local_model_trusted"] is expected_trust


def test_residual_momentum_removes_beta_only_rally():
    """Saf 2x SPY takibi ~0 residual alfa üretirken, gerçek alfa lideri yüksek pozitif skor üretmeli."""
    import stock_value_engine as sve

    rng = np.random.default_rng(7)
    dates = pd.bdate_range(end=_last_weekday(), periods=260)
    r_spy = rng.normal(0.0008, 0.01, size=260)
    spy = pd.Series(100.0 * np.exp(np.cumsum(r_spy)), index=dates)

    # 2x beta + sıfır alfa (+ çok ufak beyaz gürültü ki resid_std > 0)
    r_beta_only = 2.0 * r_spy + rng.normal(0.0, 0.0005, size=260)
    beta_only = pd.Series(100.0 * np.exp(np.cumsum(r_beta_only)), index=dates)

    # Gerçek idiyosinkratik lider (sürekli pozitif alfa)
    r_alpha = 1.0 * r_spy + 0.003 + rng.normal(0.0, 0.008, size=260)
    alpha_leader = pd.Series(100.0 * np.exp(np.cumsum(r_alpha)), index=dates)

    rm_beta = sve._hesapla_residual_momentum(beta_only, spy)
    rm_alpha = sve._hesapla_residual_momentum(alpha_leader, spy)

    assert rm_beta is not None and rm_alpha is not None
    assert abs(rm_beta) < 1.8
    assert rm_alpha > rm_beta + 1.5


def test_new_factor_definitions_present():
    import stock_value_engine as sve

    assert any(m[0] == "gross_profitability" for m in sve.FAKTOR_TANIMLARI["kalite"])
    assert any(m[0] == "ebitda_ev_yield" for m in sve.FAKTOR_TANIMLARI["deger"])
    assert any(m[0] == "residual_momentum_12_1" for m in sve.FAKTOR_TANIMLARI["momentum"])


def test_tax_engine_yi_ufe_threshold_and_brackets():
    """<%10 Yİ-ÜFE'de endeksleme kapalı; >=%10'da açık ve matrah indirimi pozitif olmalı."""
    from web.components.tax_engine import (
        calculate_trade_tax_row,
        estimate_turkish_income_tax,
        summarize_annual_tax,
    )

    # Kısa vade (<%10): 2026-07 -> 2026-10 (önceki aylar: 2026-06=5552.52 -> 2026-09=5901.26 = +6.28%)
    short_trade = {
        "sembol": "MU",
        "alis_tarihi": "2026-07-10",
        "satis_tarihi": "2026-10-15",
        "adet": 10.0,
        "alis_fiyati_usd": 100.0,
        "satis_fiyati_usd": 120.0,
        "alis_kuru": 40.0,
        "satis_kuru": 42.0,
        "brut_alis_tl": 40_000.0,
        "brut_satis_tl": 50_400.0,
        "alis_komisyon_tl": 60.0,
        "satis_komisyon_tl": 63.0,
        "kar_usd": 197.0,
    }
    r_short = calculate_trade_tax_row(short_trade)
    assert r_short["endeksleme_uygulandi"] is False
    assert r_short["ufe_artis_pct"] < 10.0
    assert r_short["endeksli_matrah_tl"] == r_short["ham_kar_tl"]
    assert r_short["enflasyon_matrah_indirimi_tl"] == 0.0

    # Uzun vade (>=%10): 2025-02 -> 2026-10 (önceki aylar: 2025-01=3861.33 -> 2026-09=5901.26 = +52.83%)
    long_trade = {
        "sembol": "NVDA",
        "alis_tarihi": "2025-02-10",
        "satis_tarihi": "2026-10-15",
        "adet": 10.0,
        "alis_fiyati_usd": 100.0,
        "satis_fiyati_usd": 150.0,
        "alis_kuru": 36.0,
        "satis_kuru": 42.0,
        "brut_alis_tl": 36_000.0,
        "brut_satis_tl": 63_000.0,
        "alis_komisyon_tl": 54.0,
        "satis_komisyon_tl": 63.0,
        "kar_usd": 497.0,
    }
    r_long = calculate_trade_tax_row(long_trade)
    assert r_long["endeksleme_uygulandi"] is True
    assert r_long["ufe_artis_pct"] >= 50.0
    assert r_long["enflasyon_matrah_indirimi_tl"] > 18_000.0
    assert r_long["endeksli_matrah_tl"] < r_long["ham_kar_tl"]

    # Gelir vergisi dilimi (2025: 158.000 @ %15 = 23.700, kalan 42.000 @ %20 = 8.400 -> toplam 32.100)
    tx25 = estimate_turkish_income_tax(200_000.0, year=2025)
    assert abs(tx25["vergi_tl"] - 32_100.0) < 0.01
    assert estimate_turkish_income_tax(-5000.0, year=2026)["vergi_tl"] == 0.0

    summary = summarize_annual_tax([short_trade, long_trade])
    assert "2026" in summary
    assert summary["2026"]["endeksli_islem_sayisi"] == 1
    assert summary["2026"]["toplam_islem_sayisi"] == 2
    assert summary["2026"]["vergi_tasarrufu_tl"] > 0.0


def test_dynamic_sector_map_fixes_vrt_and_bist():
    from web.components.portfolio_risk import get_symbol_sector

    assert get_symbol_sector("VRT") == "Yarı İletken / AI Donanım"
    assert get_symbol_sector("THYAO.IS") == "BIST Ulaştırma"
    assert get_symbol_sector("ASELS.IS") == "BIST Savunma"
    assert get_symbol_sector("AAPL") == "Büyük Teknoloji & Yazılım"


def test_ewma_fhs_var_reacts_to_volatility_spike():
    """Son günlerde volatilite patladığında EWMA-FHS VaR, statik 1Y VaR'dan daha yüksek risk göstermeli."""
    from web.components.stress_test import _calc_ewma_fhs_var_cvar

    rng = np.random.default_rng(11)
    calm = rng.normal(0.0, 0.008, size=220)
    spike = np.array([-0.045, 0.038, -0.052, 0.041, -0.048, -0.035, 0.030, -0.055])
    s = pd.Series(np.concatenate([calm, spike]))
    out = _calc_ewma_fhs_var_cvar(s, lam=0.94)

    assert out["vol_regime_ratio"] > 1.3
    assert abs(out["var_95"]) > abs(out["static_var_95"])
    assert abs(out["cvar_95"]) >= abs(out["var_95"])


def test_hrp_weights_sum_to_one_and_favor_low_vol():
    """HRP ağırlıkları pozitif, toplam 1.0 olmalı ve düşük oynak/bağımsız varlığa en yüksek payı vermeli."""
    from web.components.stress_test import compute_hrp_weights

    rng = np.random.default_rng(29)
    n = 250
    base = rng.normal(0.0, 0.03, size=n)
    df = pd.DataFrame(
        {
            "SEMI_A": base + rng.normal(0.0, 0.01, size=n),
            "SEMI_B": base + rng.normal(0.0, 0.01, size=n),
            "DEFENSIVE": rng.normal(0.0, 0.007, size=n),
        }
    )
    w = compute_hrp_weights(df)
    assert abs(sum(w.values()) - 1.0) < 1e-6
    assert all(val > 0.0 for val in w.values())
    assert w["DEFENSIVE"] > w["SEMI_A"] and w["DEFENSIVE"] > w["SEMI_B"]


def test_multifactor_stress_scenarios_no_beta_discount():
    """SMH -%20 şokunda eski *0.80 indirimi olmamalı; gerçek semi_beta birebir uygulanmalı."""
    from web.components.stress_test import run_stress_scenarios

    rows = run_stress_scenarios(10_000.0, portfolio_beta=1.2, usdtry=40.0, portfolio_semi_beta=1.8, tail_beta=1.6)
    smh20 = [r for r in rows if "-%20" in r["Senaryo"]][0]
    assert smh20["Beklenen Portföy Değişimi"] == "%-36.0"
    assert any("USD/TRY" in r["Senaryo"] for r in rows)
