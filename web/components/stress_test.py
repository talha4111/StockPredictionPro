"""
StockPredictionPro — Portföy Risk Komuta Merkezi, Stres Testi & Yoğunlaşma Röntgeni v2.0
========================================================================================
- EWMA (λ=0.94) Filtered Historical Simulation (FHS) Dinamik VaR (%95) & CVaR / ES (%95)
- López de Prado Hierarchical Risk Parity (HRP) — Ward kümeleme + diagonal shrinkage + rekürsif bölme
- Çoklu-Faktör Betalar: SPY betası, SMH (çip/AI) ampirik betası ve kuyruk (stres günü) betası
- Tarihsel ve Sektörel Şok Stres Testleri (gerçek semi_beta + tail_beta + USD/TRY kur şoku)
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import yfinance as yf
from scipy.cluster.hierarchy import leaves_list, linkage
from scipy.spatial.distance import squareform

try:
    import streamlit as st
    _cache_data = st.cache_data
except Exception:
    def _cache_data(**_kwargs):
        def _wrap(fn):
            return fn
        return _wrap


@_cache_data(ttl=600, show_spinner=False)
def get_historical_returns(
    symbols: tuple,
    benchmark: str = "SPY",
    period: str = "1y",
    extra_benchmarks: tuple = ("SMH",),
):
    """
    Portföy/takip hisselerinin, ana benchmark'ın (SPY) ve ek sektör benchmark'larının (SMH)
    1 yıllık günlük getirilerini çeker.
    """
    all_syms = list(dict.fromkeys(list(symbols) + [benchmark] + list(extra_benchmarks or ())))
    try:
        data = yf.download(all_syms, period=period, progress=False, group_by="ticker")
        closes = pd.DataFrame()
        for s in all_syms:
            try:
                if len(all_syms) == 1:
                    closes[s] = data["Close"]
                elif s in data and "Close" in data[s]:
                    closes[s] = data[s]["Close"]
            except Exception:
                pass
        closes = closes.dropna(how="all").ffill()
        if benchmark in closes.columns:
            closes = closes.dropna(subset=[benchmark])
        returns = closes.pct_change().iloc[1:]
        return returns
    except Exception:
        return pd.DataFrame()


def _calc_ewma_fhs_var_cvar(port_ret: pd.Series, lam: float = 0.94) -> dict[str, float]:
    """
    EWMA (λ=0.94) Filtered Historical Simulation (FHS) VaR ve CVaR (%95).
    Statik 1Y yüzdeliğin aksine son haftalardaki oynaklık sıçramalarını anında yakalar.
    """
    r = pd.to_numeric(port_ret, errors="coerce").dropna().values.astype(float)
    n = len(r)
    if n < 10:
        static_var = float(np.percentile(r, 5)) if n > 0 else -0.032
        return {
            "var_95": static_var,
            "cvar_95": static_var * 1.35,
            "static_var_95": static_var,
            "static_cvar_95": static_var * 1.35,
            "ewma_ann_vol_pct": 35.0,
            "vol_regime_ratio": 1.0,
        }

    # Statik tarihsel VaR / CVaR (karşılaştırma için)
    static_var = float(np.percentile(r, 5))
    s_tail = r[r <= static_var]
    static_cvar = float(np.mean(s_tail)) if len(s_tail) > 0 else static_var * 1.35
    static_vol = float(np.std(r, ddof=1))

    # EWMA koşullu varyans serisi
    seed_n = min(15, n)
    var_t = float(np.var(r[:seed_n], ddof=1)) if seed_n > 1 else static_vol ** 2
    if not np.isfinite(var_t) or var_t <= 1e-10:
        var_t = max(static_vol ** 2, 1e-6)

    sigmas = np.empty(n, dtype=float)
    for t in range(n):
        sigmas[t] = np.sqrt(max(var_t, 1e-10))
        var_t = lam * var_t + (1.0 - lam) * (r[t] ** 2)
    sigma_now = float(np.sqrt(max(var_t, 1e-10)))

    # Standartlaştırılmış şoklar -> bugünkü koşullu volatiliteyle yeniden ölçekleme
    z_shocks = r / sigmas
    fhs_returns = z_shocks * sigma_now

    fhs_var = float(np.percentile(fhs_returns, 5))
    f_tail = fhs_returns[fhs_returns <= fhs_var]
    fhs_cvar = float(np.mean(f_tail)) if len(f_tail) > 0 else fhs_var * 1.35

    vol_ratio = (sigma_now / static_vol) if static_vol > 1e-8 else 1.0
    return {
        "var_95": fhs_var,
        "cvar_95": fhs_cvar,
        "static_var_95": static_var,
        "static_cvar_95": static_cvar,
        "ewma_ann_vol_pct": round(sigma_now * np.sqrt(252.0) * 100.0, 1),
        "vol_regime_ratio": round(float(vol_ratio), 2),
    }


def _calc_ewma_single_ann_vol(s_ret: pd.Series, lam: float = 0.94) -> float:
    r = pd.to_numeric(s_ret, errors="coerce").dropna().values.astype(float)
    if len(r) < 10:
        return 45.0
    seed_n = min(15, len(r))
    var_t = float(np.var(r[:seed_n], ddof=1)) if seed_n > 1 else float(np.var(r))
    if not np.isfinite(var_t) or var_t <= 1e-10:
        var_t = 1e-6
    for val in r:
        var_t = lam * var_t + (1.0 - lam) * (val ** 2)
    return round(float(np.sqrt(max(var_t, 1e-10)) * np.sqrt(252.0) * 100.0), 1)


def _cluster_variance(cov: np.ndarray, items: list[int]) -> float:
    sub_cov = cov[np.ix_(items, items)]
    diag = np.diag(sub_cov)
    inv_diag = 1.0 / np.where(diag > 1e-10, diag, 1e-10)
    ivp_w = inv_diag / np.sum(inv_diag)
    return float(ivp_w @ sub_cov @ ivp_w)


def compute_hrp_weights(ret_df: pd.DataFrame) -> dict[str, float]:
    """
    López de Prado (2016) Hierarchical Risk Parity (HRP) portföy ağırlıkları.
    Diagonal shrinkage kovaryansı + Ward hiyerarşik kümeleme + rekürsif ikiye bölme.
    """
    if ret_df is None or ret_df.empty:
        return {}
    clean = ret_df.dropna(axis=1, how="all").dropna(how="any")
    cols = list(clean.columns)
    n = len(cols)
    if n == 0:
        return {}
    if n == 1:
        return {cols[0]: 1.0}
    if len(clean) < 10:
        eq = round(1.0 / n, 6)
        return {c: eq for c in cols}

    # Diagonal shrinkage kovaryans matrisi (sayısal kararlılık)
    sample_cov = clean.cov().values.astype(float)
    sample_cov = np.nan_to_num(sample_cov, nan=0.0, posinf=0.0, neginf=0.0)
    cov_shrunk = 0.85 * sample_cov + 0.15 * np.diag(np.diag(sample_cov))
    # Varyans sıfır güvenliği
    for i in range(n):
        if cov_shrunk[i, i] <= 1e-10:
            cov_shrunk[i, i] = 1e-6

    if n == 2:
        v0, v1 = cov_shrunk[0, 0], cov_shrunk[1, 1]
        alpha = 1.0 - (v0 / (v0 + v1))
        return {cols[0]: round(float(alpha), 6), cols[1]: round(float(1.0 - alpha), 6)}

    # Korelasyon mesafesi ve Ward kümeleme
    corr = clean.corr().values.astype(float)
    corr = np.nan_to_num(corr, nan=0.0)
    np.fill_diagonal(corr, 1.0)
    corr = np.clip(corr, -1.0, 1.0)
    dist = np.sqrt(np.clip(0.5 * (1.0 - corr), 0.0, 1.0))
    np.fill_diagonal(dist, 0.0)
    condensed = squareform(dist, checks=False)
    link = linkage(condensed, method="ward")
    sort_ix = list(leaves_list(link))

    # Rekürsif ikiye bölme (Recursive Bisection)
    weights = np.ones(n, dtype=float)
    clusters: list[list[int]] = [sort_ix]
    while clusters:
        next_clusters: list[list[int]] = []
        for cl in clusters:
            if len(cl) <= 1:
                continue
            split = len(cl) // 2
            left, right = cl[:split], cl[split:]
            v_left = _cluster_variance(cov_shrunk, left)
            v_right = _cluster_variance(cov_shrunk, right)
            denom = v_left + v_right
            alpha = 1.0 - (v_left / denom) if denom > 1e-12 else 0.5
            weights[left] *= alpha
            weights[right] *= (1.0 - alpha)
            next_clusters.extend([left, right])
        clusters = next_clusters

    total = float(np.sum(weights))
    if total > 0:
        weights /= total
    else:
        weights = np.full(n, 1.0 / n)
    return {cols[i]: float(weights[i]) for i in range(n)}


def calculate_portfolio_metrics(
    open_positions: dict,
    live_quotes: dict,
    watchlist_symbols: list[str] | None = None,
    benchmark: str = "SPY",
):
    """
    Portföy ağırlıkları, SPY/SMH/Tail betaları, EWMA-FHS VaR & CVaR (%95),
    statik VaR/CVaR karşılaştırması, Maksimum Düşüş, korelasyon matrisi
    ve Hierarchical Risk Parity (HRP) ideal ağırlıklarını hesaplar.
    """
    symbols = list(open_positions.keys())
    if not symbols:
        return None

    values = {}
    total_val = 0.0
    for sym, p in open_positions.items():
        cur_p = live_quotes.get(sym, {}).get("price") or p["ortalama_fiyat_usd"]
        val = p["toplam_adet"] * cur_p
        values[sym] = val
        total_val += val

    if total_val <= 0:
        return None

    weights = {s: values[s] / total_val for s in symbols}

    extra_syms = watchlist_symbols or ["MU", "COHR", "MRVL", "RKLB", "VST", "AVGO"]
    combined_syms = list(dict.fromkeys(symbols + extra_syms))

    ret_df = get_historical_returns(tuple(combined_syms), benchmark=benchmark, period="1y")

    betas = {}
    vols_annual = {}
    ewma_vols_annual = {}
    corr_matrix = pd.DataFrame()
    hrp_weights: dict[str, float] = {}
    portfolio_beta = 1.25
    portfolio_semi_beta = 1.25
    tail_beta = 1.40
    var_95_pct = -0.032
    cvar_95_pct = -0.048
    static_var_95_pct = -0.032
    static_cvar_95_pct = -0.048
    ewma_ann_vol_pct = 35.0
    vol_regime_ratio = 1.0
    max_dd_pct = -0.18
    high_corr_pairs = []
    sizing_rows = []

    if not ret_df.empty and benchmark in ret_df.columns:
        bench_ret = ret_df[benchmark].dropna()

        for s in combined_syms:
            if s in ret_df.columns:
                pair = pd.concat([ret_df[s], bench_ret], axis=1).dropna()
                if len(pair) >= 15:
                    s_ret = pair.iloc[:, 0]
                    b_ret_al = pair.iloc[:, 1]
                    b_var = float(b_ret_al.var())
                    cov = float(s_ret.cov(b_ret_al))
                    b = (cov / b_var) if b_var > 0 else 1.0
                    betas[s] = round(float(b), 2)
                    vol_d = float(s_ret.std())
                    vols_annual[s] = round(vol_d * np.sqrt(252) * 100.0, 1)
                    ewma_vols_annual[s] = _calc_ewma_single_ann_vol(s_ret)
                else:
                    betas[s] = 1.30
                    vols_annual[s] = 45.0
                    ewma_vols_annual[s] = 45.0
            else:
                betas[s] = 1.30
                vols_annual[s] = 45.0
                ewma_vols_annual[s] = 45.0

        # Portföy ağırlıklı betası ve günlük portföy getiri serisi
        portfolio_beta = sum(weights.get(s, 0) * betas.get(s, 1.2) for s in symbols)
        portfolio_semi_beta = portfolio_beta
        tail_beta = round(portfolio_beta * 1.15, 2)

        port_syms_in_df = [s for s in symbols if s in ret_df.columns]
        if port_syms_in_df:
            port_sub = ret_df[port_syms_in_df].dropna(how="any")
            if len(port_sub) >= 10:
                w_sum = sum(weights[s] for s in port_syms_in_df)
                port_daily_ret = sum(port_sub[s] * (weights[s] / w_sum) for s in port_syms_in_df)

                fhs = _calc_ewma_fhs_var_cvar(port_daily_ret, lam=0.94)
                var_95_pct = fhs["var_95"]
                cvar_95_pct = fhs["cvar_95"]
                static_var_95_pct = fhs["static_var_95"]
                static_cvar_95_pct = fhs["static_cvar_95"]
                ewma_ann_vol_pct = fhs["ewma_ann_vol_pct"]
                vol_regime_ratio = fhs["vol_regime_ratio"]

                cum_curve = (1.0 + port_daily_ret).cumprod()
                peak_curve = cum_curve.cummax()
                dd_series = (cum_curve - peak_curve) / peak_curve
                max_dd_pct = float(dd_series.min())

                # Ampirik SMH (Çip/AI) betası
                if "SMH" in ret_df.columns:
                    smh_pair = pd.concat([port_daily_ret, ret_df["SMH"]], axis=1).dropna()
                    if len(smh_pair) >= 20:
                        sv = float(smh_pair.iloc[:, 1].var())
                        if sv > 1e-10:
                            portfolio_semi_beta = round(
                                float(smh_pair.iloc[:, 0].cov(smh_pair.iloc[:, 1]) / sv), 2
                            )

                # Ampirik Kuyruk (Stres Günü: SPY < -%1) betası
                spy_pair = pd.concat([port_daily_ret, bench_ret], axis=1).dropna()
                stress_days = spy_pair[spy_pair.iloc[:, 1] <= -0.01]
                if len(stress_days) >= 10:
                    b_sq = float(np.sum(stress_days.iloc[:, 1].values ** 2))
                    if b_sq > 1e-10:
                        tb = float(np.sum(stress_days.iloc[:, 0].values * stress_days.iloc[:, 1].values) / b_sq)
                        tail_beta = round(max(tb, portfolio_beta), 2)

        # Korelasyon Matrisi ve Hierarchical Risk Parity (HRP) ağırlıkları
        sym_in_df = [s for s in combined_syms if s in ret_df.columns]
        if len(sym_in_df) >= 2:
            corr_matrix = ret_df[sym_in_df].corr().round(2)
            hrp_weights = compute_hrp_weights(ret_df[sym_in_df])
            for i in range(len(sym_in_df)):
                for j in range(i + 1, len(sym_in_df)):
                    s1, s2 = sym_in_df[i], sym_in_df[j]
                    c_val = float(corr_matrix.loc[s1, s2])
                    if c_val >= 0.60:
                        high_corr_pairs.append((s1, s2, round(c_val * 100)))
        elif len(sym_in_df) == 1:
            hrp_weights = {sym_in_df[0]: 1.0}

        # Volatilite + HRP Pozisyon Büyüklüğü Rehberi
        for s in combined_syms:
            ann_vol = vols_annual.get(s, 45.0)
            ewma_vol = ewma_vols_annual.get(s, ann_vol)
            beta_s = betas.get(s, 1.3)
            hrp_pct = round(hrp_weights.get(s, 0.0) * 100.0, 1)
            eff_vol = max(ann_vol, ewma_vol, 15.0)
            rec_max_weight = round(min(28.0, max(8.0, (35.0 / eff_vol) * 22.0)), 1)
            risk_label = (
                "🔴 Çok Oynak (Küçük Lot Gir)"
                if eff_vol >= 55 or beta_s >= 1.6
                else ("🟡 Orta-Yüksek Oynaklık" if eff_vol >= 38 else "🟢 Dengeli Oynaklık")
            )
            sizing_rows.append({
                "Hisse": s,
                "Durum": "💼 Portföyde" if s in symbols else "👀 Takip Listesinde",
                "S&P 500 Betası": f"{beta_s:.2f}x",
                "Yıllık Oynaklık": f"%{ann_vol:.1f}",
                "EWMA Oynaklık": f"%{ewma_vol:.1f}",
                "HRP İdeal Payı": f"%{hrp_pct:.1f}" if hrp_weights else "—",
                "Önerilen Maks. Pay": f"En fazla %{rec_max_weight:.0f}",
                "Risk Notu": risk_label,
            })

    return {
        "total_value_usd": total_val,
        "weights": weights,
        "betas": betas,
        "portfolio_beta": round(portfolio_beta, 2),
        "portfolio_semi_beta": round(portfolio_semi_beta, 2),
        "tail_beta": round(tail_beta, 2),
        "var_method": "EWMA-FHS (λ=0.94)",
        "var_95_pct": round(var_95_pct * 100.0, 2),
        "var_95_usd": round(total_val * abs(var_95_pct), 2),
        "cvar_95_pct": round(cvar_95_pct * 100.0, 2),
        "cvar_95_usd": round(total_val * abs(cvar_95_pct), 2),
        "static_var_95_pct": round(static_var_95_pct * 100.0, 2),
        "static_cvar_95_pct": round(static_cvar_95_pct * 100.0, 2),
        "ewma_ann_vol_pct": ewma_ann_vol_pct,
        "vol_regime_ratio": vol_regime_ratio,
        "max_dd_pct": round(max_dd_pct * 100.0, 1),
        "correlation_matrix": corr_matrix,
        "hrp_weights": {k: round(v, 4) for k, v in hrp_weights.items()},
        "high_corr_pairs": sorted(high_corr_pairs, key=lambda x: x[2], reverse=True),
        "sizing_table": sizing_rows,
    }


def run_stress_scenarios(
    portfolio_value_usd: float,
    portfolio_beta: float,
    usdtry: float,
    portfolio_semi_beta: float | None = None,
    tail_beta: float | None = None,
):
    """
    Çoklu-faktör şok senaryolarını (SPY, SMH çip betası, kuyruk betası ve USD/TRY kur şoku) simüle eder.
    """
    semi_b = float(portfolio_semi_beta) if portfolio_semi_beta is not None else float(portfolio_beta)
    tail_b = float(tail_beta) if tail_beta is not None else max(float(portfolio_beta) * 1.15, float(portfolio_beta))

    scenarios = [
        {
            "isim": "📉 Piyasa Düzeltmesi (S&P 500 -%5)",
            "aciklama": "Borsa genelinde orta ölçekli bir satış dalgası (-%5) yaşandığında.",
            "portfoy_tahmini_kayip_pct": max(-0.95, -0.05 * portfolio_beta),
            "fx_mult": 1.0,
        },
        {
            "isim": "🔌 Teknoloji & Çip Satışı (SMH -%10)",
            "aciklama": f"Gerçek ampirik SMH betası ({semi_b:.2f}x) ile çip/AI satışı.",
            "portfoy_tahmini_kayip_pct": max(-0.95, -0.10 * max(0.5, semi_b)),
            "fx_mult": 1.0,
        },
        {
            "isim": "🔄 AI & Yarı İletken Sert Düzeltmesi (SMH -%20)",
            "aciklama": f"Ampirik SMH betası ({semi_b:.2f}x) ile sert yarı iletken çöküşü.",
            "portfoy_tahmini_kayip_pct": max(-0.95, -0.20 * max(0.5, semi_b)),
            "fx_mult": 1.0,
        },
        {
            "isim": "⚡ Ani Panik / Kuyruk Riski (VIX 35+, SPY -%15)",
            "aciklama": f"Stres günü kuyruk betası ({tail_b:.2f}x) ile korelasyonların 1.0'a yakınsadığı kriz.",
            "portfoy_tahmini_kayip_pct": max(-0.95, min(-0.08, -0.15 * tail_b)),
            "fx_mult": 1.0,
        },
        {
            "isim": "💱 USD/TRY +%15 Kur Şoku (Dolar Kalkanı)",
            "aciklama": "Dolar bazlı hisse fiyatı sabitken kur +%15 yükseldiğinde TL portföy etkisi.",
            "portfoy_tahmini_kayip_pct": 0.0,
            "fx_mult": 1.15,
        },
    ]

    results = []
    for sc in scenarios:
        pct = sc["portfoy_tahmini_kayip_pct"]
        fx_mult = sc["fx_mult"]
        if fx_mult != 1.0 and pct == 0.0:
            kayip_usd = 0.0
            yeni_deger_usd = portfolio_value_usd
            kayip_tl = portfolio_value_usd * usdtry * (fx_mult - 1.0)
            chg_txt = f"+%{(fx_mult - 1.0) * 100:.0f} (₺)"
        else:
            kayip_usd = portfolio_value_usd * pct
            yeni_deger_usd = portfolio_value_usd + kayip_usd
            kayip_tl = kayip_usd * usdtry
            chg_txt = f"%{pct * 100:.1f}"

        results.append({
            "Senaryo": sc["isim"],
            "Açıklama": sc["aciklama"],
            "Beklenen Portföy Değişimi": chg_txt,
            "Tahmini Etki ($)": f"${kayip_usd:+,.2f}",
            "Tahmini Etki (₺)": f"{kayip_tl:+,.0f} ₺",
            "Kalan Portföy ($)": f"${yeni_deger_usd:,.2f}",
        })

    return results
