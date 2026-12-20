"""
StockPredictionPro — Borsa Yapay Zeka Tahmin Motoru v2.0
(Triple-Barrier + Leakage-Free + Sample-Uniqueness + Purged Walk-Forward Calibrated Hybrid AI)
================================================================================================
Özellikler (v2.0):
1. Sıfır Gelecekten Veri Sızıntısı (Zero Look-Ahead Bias):
   - Hiçbir özellikte veya benchmark hizalamasında `.bfill()` kullanılmaz.
   - Warmup satırları eğitimden temizlenir (`dropna`), sadece geçmişe dayalı `ffill` kullanılır.
2. Dinamik Piyasa & Sektör Benchmark Seçimi:
   - BIST (`.IS`) hisseleri: `XU100.IS` / `XU030.IS`
   - Yarı iletken hisseleri: `SPY` / `SMH`
   - Diğer ABD hisseleri: `SPY` / kendi sektör ETF'i (`XLK`, `XLE`, `XLU`, `XLI`, ...) veya `QQQ`
3. Gerçek Bariyer Eşleştirme & López de Prado Sample Uniqueness:
   - Dışarıdan hedef/stop verildiğinde yerel ML modeli ve tarihsel ikizler doğrudan o
     `(tp_mult, sl_mult)` bariyeriyle eğitilir; eski `asym_ratio ** 0.45` yapay şişmesi kaldırılır.
   - Örtüşen 15 günlük pencerelerde eşzamanlı açık bariyer sayısına göre `sample_weight` verilir.
4. Purged Walk-Forward Out-of-Fold Isotonic Kalibrasyon & Canlı Brier Skoru:
   - 3-katlı genişleyen pencereli Purged CV (`embargo = horizon + 2` bar).
   - `HistGradientBoostingClassifier` + `RandomForestClassifier` topluluğu.
   - Ağırlıklı OOF Brier skoru vs. baz oran Brier skoru raporlanır.
"""
from __future__ import annotations

import json
import os
import threading
import time
import numpy as np
import pandas as pd
import yfinance as yf

MODEL_VERSION = "2.0-purged-calibrated"
_BENCHMARK_TTL_SEC = 900
_BENCH_LOCK = threading.Lock()
_SERIES_CACHE: dict[str, tuple[float, pd.Series]] = {}

_SEMIS_SET = {
    "MU", "NVDA", "AMD", "AVGO", "MRVL", "COHR", "TSM", "INTC",
    "QCOM", "AMAT", "LRCX", "KLAC", "SNPS", "LITE", "SMCI", "ARM",
    "ASML", "TXN",
}

try:
    import streamlit as st
    _cache_data = st.cache_data
except Exception:
    def _cache_data(*args, **kwargs):
        def _decorator(func):
            return func
        return _decorator

try:
    from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
    from sklearn.isotonic import IsotonicRegression
    _SKLEARN_AVAILABLE = True
except Exception:
    _SKLEARN_AVAILABLE = False

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WEIGHTS_PATH = os.path.join(PROJECT_ROOT, "web", "data", "stock_ai_weights.json")

DEFAULT_WEIGHTS = {
    "feature_cols": [
        "rsi_14", "rsi_5", "adx_14",
        "dist_sma20_atr", "dist_sma50_atr", "trend_200d_atr",
        "mom_6m_atr", "drop_35d_atr", "bb_pct_b",
        "reversal_candle", "lower_wick_vol",
        "rel_spy_atr", "rel_smh_atr",
        "vix_level", "vix_change_5d",
    ],
    "means": [
        44.5, 41.2, 24.8,
        -0.85, -0.45, 1.10,
        2.40, -2.65, 0.28,
        -0.02, 0.35,
        -0.15, -0.18,
        19.5, 1.2,
    ],
    "scales": [
        11.5, 18.2, 9.5,
        1.45, 2.30, 4.80,
        6.50, 1.95, 0.32,
        0.55, 0.42,
        1.25, 1.40,
        5.8, 12.5,
    ],
    "coef": [
        -0.1470, -0.1006, 0.1378,
        0.2010, 0.0340, -0.1237,
        0.1786, 0.1132, -0.0263,
        -0.0036, 0.0456,
        0.0161, -0.1351,
        0.1805, 0.0497,
    ],
    "intercept": 0.2215,
    "oos_metrics": {
        "baseline_win_rate": 54.9,
        "baseline_avg_return_pct": 1.03,
        "ai_top_win_rate": 59.8,
        "ai_top_avg_return_pct": 2.14,
        "test_samples": 2837,
        "universe_size": 20,
    },
}


def load_ai_weights() -> dict:
    if os.path.exists(WEIGHTS_PATH):
        try:
            with open(WEIGHTS_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return DEFAULT_WEIGHTS


def _resolve_benchmarks_for_symbol(symbol: str) -> tuple[str, str, str]:
    """
    Hissenin kendi evrenine göre (piyasa_benchmark, sektor_benchmark, sektor_etiket_tr) döner.
    """
    sym = (symbol or "").strip().upper()
    if sym.endswith(".IS"):
        return ("XU100.IS", "XU030.IS", "BIST-30 endeksine")
    base = sym.replace(".IS", "")
    if base in _SEMIS_SET:
        return ("SPY", "SMH", "çip sektörüne (SMH)")
    try:
        from stock_value_engine import KURUMSAL_HAVUZ, SEKTOR_ETFLERI
        sector = KURUMSAL_HAVUZ.get(base)
        etf = SEKTOR_ETFLERI.get(sector) if sector else None
        if etf:
            return ("SPY", etf, f"{sector} sektörüne ({etf})")
    except Exception:
        pass
    return ("SPY", "QQQ", "Nasdaq-100'e (QQQ)")


def _calc_rsi(series: pd.Series, period: int = 14) -> pd.Series:
    """Wilder EMA RSI (TradingView / kurumsal standart ile uyumlu, sızıntısız)."""
    s = series.astype(float)
    delta = s.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    rsi = rsi.mask((avg_loss == 0) & (avg_gain > 0), 100.0)
    rsi = rsi.mask((avg_loss == 0) & (avg_gain == 0), 50.0)
    return rsi


def _to_naive_date_index(idx: pd.Index) -> pd.DatetimeIndex:
    """Farklı kaynaklardan (tz-aware EST vs tz-naive UTC) gelen tarih indekslerini ortak gün tabanına hizalar."""
    dt_idx = pd.to_datetime(idx)
    if getattr(dt_idx, "tz", None) is not None:
        dt_idx = dt_idx.tz_localize(None)
    return dt_idx.normalize()


def _calc_adx_and_atr(df: pd.DataFrame, period: int = 14) -> tuple[pd.Series, pd.Series]:
    """Wilder EWM ATR ve ADX hesabı — SIFIR `.bfill()` (gelecekten veri sızıntısı yok)."""
    h = df["High"].astype(float)
    l = df["Low"].astype(float)
    c = df["Close"].astype(float)
    up = h.diff()
    dn = -l.diff()
    pdm = pd.Series(np.where((up > dn) & (up > 0), up, 0.0), index=df.index)
    mdm = pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0), index=df.index)
    tr = pd.concat([h - l, (h - c.shift(1)).abs(), (l - c.shift(1)).abs()], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    atr_safe = atr.replace(0.0, np.nan)
    pdi = 100.0 * (pdm.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean() / atr_safe)
    mdi = 100.0 * (mdm.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean() / atr_safe)
    dx = 100.0 * ((pdi - mdi).abs() / (pdi + mdi).replace(0.0, np.nan))
    adx = dx.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    return adx, atr


def _get_benchmark_series(ticker_sym: str) -> pd.Series:
    """Tekil benchmark kapanış serisini 15 dakika bellek içi TTL önbellekle çeker."""
    sym = (ticker_sym or "").strip().upper()
    if not sym:
        return pd.Series(dtype=float)
    now = time.time()
    with _BENCH_LOCK:
        cached = _SERIES_CACHE.get(sym)
        if cached is not None and (now - cached[0]) < _BENCHMARK_TTL_SEC:
            return cached[1]
    try:
        hist = yf.Ticker(sym).history(period="2y", interval="1d")
        if hist is not None and not hist.empty and "Close" in hist.columns:
            s_obj = pd.to_numeric(hist["Close"], errors="coerce").dropna()
            s_obj.index = _to_naive_date_index(s_obj.index)
            s_obj = s_obj[~s_obj.index.duplicated(keep="last")].sort_index().ffill()
            with _BENCH_LOCK:
                _SERIES_CACHE[sym] = (now, s_obj)
            return s_obj
    except Exception:
        pass
    return pd.Series(dtype=float)


def _get_market_benchmarks() -> tuple[pd.Series, pd.Series, pd.Series]:
    """Geriye dönük uyumluluk için (SPY, SMH, ^VIX) üçlüsünü döndürür."""
    return (
        _get_benchmark_series("SPY"),
        _get_benchmark_series("SMH"),
        _get_benchmark_series("^VIX"),
    )


def _extract_features_df(
    df: pd.DataFrame,
    spy_c: pd.Series,
    smh_c: pd.Series,
    vix_c: pd.Series,
) -> tuple[pd.DataFrame, pd.Series]:
    """
    Hisse günlük verisinden 15 volatilite-nötr yapay zeka özelliğini çıkarır.
    SIFIR `.bfill()`: Hiçbir özellik veya benchmark gelecek verisiyle geriye doldurulmaz.
    Warmup satırları NaN olarak korunur ve eğitimde temizlenir.
    """
    c = df["Close"].astype(float)
    h = df["High"].astype(float)
    l = df["Low"].astype(float)
    o = df["Open"].astype(float)
    v = df["Volume"].astype(float)

    adx_s, atr_s = _calc_adx_and_atr(df, 14)
    atr_safe = atr_s.replace(0.0, np.nan)

    sma20 = c.rolling(20, min_periods=20).mean()
    sma50 = c.rolling(50, min_periods=50).mean()
    sma200_win = min(200, max(50, len(df) // 2))
    sma200 = c.rolling(sma200_win, min_periods=min(50, sma200_win)).mean()
    bb_std = c.rolling(20, min_periods=20).std()

    feat = pd.DataFrame(index=df.index)
    feat["rsi_14"] = _calc_rsi(c, 14)
    feat["rsi_5"] = _calc_rsi(c, 5)
    feat["adx_14"] = adx_s
    feat["dist_sma20_atr"] = ((c - sma20) / atr_safe).clip(-6.0, 6.0)
    feat["dist_sma50_atr"] = ((c - sma50) / atr_safe).clip(-8.0, 8.0)
    feat["trend_200d_atr"] = ((c - sma200) / atr_safe).clip(-12.0, 12.0)

    shift_6m = min(126, max(20, len(df) // 3))
    feat["mom_6m_atr"] = ((c - c.shift(shift_6m)) / atr_safe).clip(-15.0, 15.0)
    feat["drop_35d_atr"] = ((c - h.rolling(min(35, len(df)), min_periods=10).max()) / atr_safe).clip(-10.0, 0.5)

    bb_width = (4.0 * bb_std).replace(0.0, np.nan)
    feat["bb_pct_b"] = ((c - (sma20 - 2.0 * bb_std)) / bb_width).clip(-0.5, 1.5)

    rng = (h - l).replace(0.0, np.nan)
    feat["reversal_candle"] = (((c - l) / rng) * np.sign(c - o)).clip(-1.0, 1.0)
    vol_ma20 = v.rolling(20, min_periods=10).mean().replace(0.0, np.nan)
    vol_ratio = (v / vol_ma20).clip(0.0, 4.0)
    feat["lower_wick_vol"] = (((np.minimum(c, o) - l) / rng) * vol_ratio).clip(0.0, 4.0)

    atr_pct_safe = (atr_safe / c).replace(0.0, np.nan)
    df_dates = _to_naive_date_index(df.index)
    c_pct10 = c.pct_change(10).values
    atr_pct_vals = atr_pct_safe.values

    # Piyasa benchmarkı — sadece ileri yönlü ffill (sıfır bfill!)
    if spy_c is not None and not spy_c.empty:
        spy_s = spy_c[~spy_c.index.duplicated(keep="last")].sort_index()
        spy_al = spy_s.reindex(df_dates).ffill()
        spy_pct10 = spy_al.pct_change(10).values
        rel_mkt = ((c_pct10 - spy_pct10) / atr_pct_vals)
        feat["rel_spy_atr"] = pd.Series(rel_mkt, index=df.index).clip(-6.0, 6.0)
    else:
        feat["rel_spy_atr"] = 0.0

    # Sektör benchmarkı — sadece ileri yönlü ffill (sıfır bfill!)
    if smh_c is not None and not smh_c.empty:
        smh_s = smh_c[~smh_c.index.duplicated(keep="last")].sort_index()
        smh_al = smh_s.reindex(df_dates).ffill()
        smh_pct10 = smh_al.pct_change(10).values
        rel_sec = ((c_pct10 - smh_pct10) / atr_pct_vals)
        feat["rel_smh_atr"] = pd.Series(rel_sec, index=df.index).clip(-6.0, 6.0)
    else:
        feat["rel_smh_atr"] = 0.0

    # VIX — sadece ileri yönlü ffill (sıfır bfill!)
    if vix_c is not None and not vix_c.empty:
        vix_s = vix_c[~vix_c.index.duplicated(keep="last")].sort_index()
        vix_al = vix_s.reindex(df_dates).ffill()
        feat["vix_level"] = pd.Series(vix_al.values, index=df.index)
        feat["vix_change_5d"] = pd.Series((vix_al.pct_change(5).values * 100.0), index=df.index).clip(-40.0, 80.0)
    else:
        feat["vix_level"] = 18.5
        feat["vix_change_5d"] = 0.0

    return feat, atr_s


def _compute_triple_barrier_history(
    df: pd.DataFrame,
    atr_s: pd.Series,
    horizon: int = 15,
    tp_mult: float = 1.8,
    sl_mult: float = 1.8,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Üçlü Bariyer (Triple-Barrier) simülasyonu:
    Her geçmiş gün için sonraki `horizon` (15) işlem gününde +tp_mult ATR hedefe mi
    yoksa -sl_mult ATR stopa mı önce değdiğini ve gerçek çıkış bar indeksini (`t1_idx`) hesaplar.
    """
    c_arr = df["Close"].values
    h_arr = df["High"].values
    l_arr = df["Low"].values
    atr_arr = atr_s.values
    n = len(df)

    labels = np.full(n, np.nan)
    rets = np.full(n, np.nan)
    t1_idx = np.full(n, -1, dtype=int)

    start_idx = min(50, max(15, n // 5))
    for i in range(start_idx, n - horizon):
        a = atr_arr[i]
        if np.isnan(a) or a <= 0:
            continue
        entry = c_arr[i]
        tp = entry + tp_mult * a
        sl = entry - sl_mult * a
        outcome = np.nan
        hit_j = i + horizon
        for j in range(i + 1, i + 1 + horizon):
            if l_arr[j] <= sl:
                outcome = 0.0
                rets[i] = (sl - entry) / entry
                hit_j = j
                break
            if h_arr[j] >= tp:
                outcome = 1.0
                rets[i] = (tp - entry) / entry
                hit_j = j
                break
        if np.isnan(outcome):
            end_p = c_arr[i + horizon]
            rets[i] = (end_p - entry) / entry
            outcome = 1.0 if end_p > entry + 0.20 * a else 0.0
            hit_j = i + horizon
        labels[i] = outcome
        t1_idx[i] = hit_j

    return labels, rets, t1_idx


def _compute_sample_uniqueness(
    t0_indices: np.ndarray,
    t1_indices: np.ndarray,
    n_bars: int,
) -> tuple[np.ndarray, float]:
    """
    López de Prado (AFML Ch. 4) Sample Uniqueness ağırlıkları:
    Örtüşen bariyer pencerelerinde eşzamanlı açık işlem sayısının tersiyle ortalama benzersizlik.
    Dönüş: (normalized_weights [mean=1.0], effective_sample_size)
    """
    m = len(t0_indices)
    if m == 0 or n_bars <= 0:
        return np.ones(m, dtype=float), float(m)

    concurrency = np.zeros(n_bars + 1, dtype=float)
    for t0, t1 in zip(t0_indices, t1_indices):
        lo = max(0, int(t0))
        hi = min(n_bars - 1, int(t1))
        if hi >= lo:
            concurrency[lo : hi + 1] += 1.0

    uniqueness = np.zeros(m, dtype=float)
    for idx, (t0, t1) in enumerate(zip(t0_indices, t1_indices)):
        lo = max(0, int(t0))
        hi = min(n_bars - 1, int(t1))
        if hi >= lo:
            denom = concurrency[lo : hi + 1]
            safe_denom = np.where(denom > 0, denom, 1.0)
            uniqueness[idx] = float(np.mean(1.0 / safe_denom))
        else:
            uniqueness[idx] = 1.0

    eff_n = float(np.sum(uniqueness))
    mean_u = float(np.mean(uniqueness))
    norm_w = uniqueness / mean_u if mean_u > 0 else np.ones(m, dtype=float)
    return norm_w, eff_n


def _fit_predict_ensemble(
    X_tr: np.ndarray,
    y_tr: np.ndarray,
    w_tr: np.ndarray,
    X_te: np.ndarray,
) -> np.ndarray:
    """Sample-uniqueness ağırlıklı HistGradientBoosting + RandomForest topluluğu."""
    leaf_sz = max(6, len(y_tr) // 16)
    probs_list = []

    hgb = HistGradientBoostingClassifier(
        max_iter=55,
        max_depth=3,
        min_samples_leaf=leaf_sz,
        l2_regularization=2.5,
        learning_rate=0.05,
        random_state=42,
    )
    hgb.fit(X_tr, y_tr, sample_weight=w_tr)
    probs_list.append(hgb.predict_proba(X_te)[:, 1])

    rf = RandomForestClassifier(
        n_estimators=50,
        max_depth=4,
        min_samples_leaf=leaf_sz,
        random_state=42,
    )
    rf.fit(X_tr, y_tr, sample_weight=w_tr)
    probs_list.append(rf.predict_proba(X_te)[:, 1])

    return 0.55 * probs_list[0] + 0.45 * probs_list[1]


def predict_stock_triple_barrier(
    symbol: str,
    target_price: float | None = None,
    stop_price: float | None = None,
    days_to_earnings: int | None = None,
    df_daily: pd.DataFrame | None = None,
) -> dict:
    """
    Bir hisse için sızıntısız, sample-uniqueness ağırlıklı ve Purged Walk-Forward
    Isotonic kalibreli Üçlü Bariyer Yapay Zeka tahmini üretir.
    """
    symbol = symbol.strip().upper()
    is_bist = symbol.endswith(".IS")
    weights = load_ai_weights()
    feature_cols = weights["feature_cols"]
    means = np.array(weights["means"], dtype=float)
    scales = np.where(np.array(weights["scales"], dtype=float) == 0, 1.0, np.array(weights["scales"], dtype=float))
    coef = np.array(weights["coef"], dtype=float)
    intercept = float(weights["intercept"])
    oos_info = weights.get("oos_metrics", DEFAULT_WEIGHTS["oos_metrics"])

    mkt_bench, sec_bench, sec_label_tr = _resolve_benchmarks_for_symbol(symbol)
    horizon = 15
    embargo = horizon + 2

    try:
        if df_daily is not None and len(df_daily) >= 60:
            df = df_daily.copy()
        else:
            tk = yf.Ticker(symbol)
            df = tk.history(period="2y", interval="1d")
        if df is None or len(df) < 60:
            raise ValueError("Yetersiz veri")

        mkt_c = _get_benchmark_series(mkt_bench)
        sec_c = _get_benchmark_series(sec_bench)
        vix_c = _get_benchmark_series("^VIX")

        feat_df, atr_s = _extract_features_df(df, mkt_c, sec_c, vix_c)

        # Son satır (canlı çıkarım): sadece eksik makro sütun varsa güvenli nötr değer ver
        latest_series = feat_df[feature_cols].iloc[-1].copy()
        for col in feature_cols:
            if pd.isna(latest_series[col]):
                latest_series[col] = 18.5 if col == "vix_level" else 0.0
        latest_row = latest_series.values.astype(float)

        current_price = float(df["Close"].iloc[-1])
        last_atr = float(atr_s.iloc[-1]) if pd.notna(atr_s.iloc[-1]) else np.nan
        current_atr = last_atr if (np.isfinite(last_atr) and last_atr > 0) else current_price * 0.03

        # 1. Dinamik bariyer geometrisi (gerçek hedef ve stop mesafesine birebir hizala!)
        sym_tp = current_price + 1.8 * current_atr
        sym_sl = max(0.01, current_price - 1.8 * current_atr)
        ai_target = round(
            min(float(target_price), current_price + 3.2 * current_atr) if target_price else sym_tp,
            2,
        )
        ai_stop = round(float(stop_price) if stop_price else sym_sl, 2)
        tp_dist = max(ai_target - current_price, current_atr * 0.6)
        sl_dist = max(current_price - ai_stop, current_atr * 0.6)
        tp_mult = float(np.clip(tp_dist / current_atr, 1.0, 3.2))
        sl_mult = float(np.clip(sl_dist / current_atr, 1.0, 3.2))

        # 2. Evrensel Lojistik Ön-Olasılık (±1.8 ATR için eğitilmiş -> hafif prior düzeltmesi)
        z_latest = (latest_row - means) / scales
        logit = float(np.dot(z_latest, coef) + intercept)
        p_universal = 1.0 / (1.0 + np.exp(-np.clip(logit, -5.0, 5.0)))
        prior_ratio = float(np.clip(sl_mult / tp_mult, 0.72, 1.38))
        p_u_c = float(np.clip(p_universal, 0.05, 0.95))
        u_odds = (p_u_c / (1.0 - p_u_c)) * (prior_ratio ** 0.25)
        p_universal_adj = u_odds / (1.0 + u_odds)

        # 3. Hissenin Kendi Geçmişinde Gerçek (tp_mult, sl_mult) Üçlü Bariyer Etiketleri
        labels, rets, t1_idx = _compute_triple_barrier_history(
            df, atr_s, horizon=horizon, tp_mult=tp_mult, sl_mult=sl_mult
        )
        valid_feat_mask = feat_df[feature_cols].notna().all(axis=1).values
        valid_mask = (~np.isnan(labels)) & valid_feat_mask & (t1_idx >= 0)

        analog_count = 0
        analog_win_rate = p_universal_adj
        analog_avg_ret_pct = 0.0
        p_local_raw = p_universal_adj
        p_local_cal = p_universal_adj
        eff_n = 0.0
        brier_score: float | None = None
        baseline_brier: float | None = None
        brier_skill_score: float | None = None
        local_model_trusted = False
        base_rate = p_universal_adj
        calibration_method = "prior_only"

        if valid_mask.sum() >= 30:
            t0_hist = np.flatnonzero(valid_mask)
            t1_hist = t1_idx[valid_mask]
            X_hist = feat_df[feature_cols].values[valid_mask]
            y_hist = labels[valid_mask]
            r_hist = rets[valid_mask]

            sample_w, eff_n = _compute_sample_uniqueness(t0_hist, t1_hist, len(df))
            base_rate = float(np.average(y_hist, weights=sample_w))

            # Tarihsel İkizler (en az 5 iş günü aralıklı bağımsız olaylar)
            X_hist_norm = (X_hist - means) / scales
            dists = np.linalg.norm(X_hist_norm - z_latest, axis=1)
            k_analog = min(25, max(10, len(dists) // 6))
            sorted_idx = np.argsort(dists)
            selected_idx: list[int] = []
            for cand in sorted_idx:
                if all(abs(int(t0_hist[cand]) - int(t0_hist[prev_c])) >= 5 for prev_c in selected_idx):
                    selected_idx.append(int(cand))
                    if len(selected_idx) >= k_analog:
                        break
            if len(selected_idx) < min(8, len(sorted_idx)):
                selected_idx = [int(x) for x in sorted_idx[:k_analog]]
            nearest_idx = np.array(selected_idx, dtype=int)
            analog_count = int(len(nearest_idx))
            analog_win_rate = float(np.average(y_hist[nearest_idx], weights=sample_w[nearest_idx]))
            analog_avg_ret_pct = float(np.mean(r_hist[nearest_idx]) * 100.0)

            # Sample-uniqueness ağırlıklı HistGradientBoosting + RandomForest & Purged Walk-Forward CV
            if _SKLEARN_AVAILABLE and len(np.unique(y_hist)) > 1 and len(y_hist) >= 60:
                try:
                    n_s = len(y_hist)
                    oof_probs_list: list[np.ndarray] = []
                    oof_y_list: list[np.ndarray] = []
                    oof_w_list: list[np.ndarray] = []

                    # 3-katlı genişleyen pencereli Purged Walk-Forward CV (embargo = 17 bar)
                    if n_s >= 90:
                        edges = [0, n_s // 4, n_s // 2, (3 * n_s) // 4, n_s]
                        for fold in range(1, 4):
                            val_start = edges[fold]
                            val_end = edges[fold + 1]
                            val_t0_start = int(t0_hist[val_start])
                            # Eğitimde hem bariyer bitişi val_t0_start'tan önce hem de embargo boşluğunu koru
                            tr_mask = t1_hist < (val_t0_start - embargo)
                            if tr_mask.sum() < 35 or len(np.unique(y_hist[tr_mask])) < 2:
                                # İlk katta embargo fazla daraltırsa sadece bariyer örtüşmesini temizle
                                tr_mask = t1_hist < val_t0_start
                            if tr_mask.sum() < 30 or len(np.unique(y_hist[tr_mask])) < 2:
                                continue
                            p_val = _fit_predict_ensemble(
                                X_hist[tr_mask], y_hist[tr_mask], sample_w[tr_mask], X_hist[val_start:val_end]
                            )
                            oof_probs_list.append(p_val)
                            oof_y_list.append(y_hist[val_start:val_end])
                            oof_w_list.append(sample_w[val_start:val_end])

                    # Son canlı tahmin için tüm temiz geçmişle eğit
                    p_local_raw = float(
                        _fit_predict_ensemble(X_hist, y_hist, sample_w, latest_row.reshape(1, -1))[0]
                    )

                    if oof_probs_list:
                        oof_p = np.concatenate(oof_probs_list)
                        oof_y = np.concatenate(oof_y_list)
                        oof_w = np.concatenate(oof_w_list)
                        brier_score = float(np.average((oof_p - oof_y) ** 2, weights=oof_w))
                        oof_base = float(np.average(oof_y, weights=oof_w))
                        baseline_brier = float(np.average((oof_base - oof_y) ** 2, weights=oof_w))
                        if baseline_brier > 1e-6:
                            brier_skill_score = 1.0 - (brier_score / baseline_brier)
                            local_model_trusted = bool(brier_skill_score > 0.0)

                        n_pos = int(np.sum(oof_y == 1))
                        n_neg = int(np.sum(oof_y == 0))
                        if len(oof_p) >= 45 and n_pos >= 8 and n_neg >= 8:
                            iso = IsotonicRegression(y_min=0.18, y_max=0.82, out_of_bounds="clip")
                            iso.fit(oof_p, oof_y, sample_weight=oof_w)
                            p_local_cal = float(iso.predict([p_local_raw])[0])
                            calibration_method = "purged_oof_isotonic"
                        else:
                            p_local_cal = 0.75 * p_local_raw + 0.25 * base_rate
                            calibration_method = "shrinkage_prior"
                    else:
                        p_local_cal = 0.75 * p_local_raw + 0.25 * base_rate
                        calibration_method = "shrinkage_prior"
                except Exception:
                    p_local_raw = analog_win_rate
                    p_local_cal = 0.75 * analog_win_rate + 0.25 * base_rate
                    calibration_method = "analog_fallback"
            else:
                p_local_raw = analog_win_rate
                p_local_cal = 0.75 * analog_win_rate + 0.25 * base_rate
                calibration_method = "analog_fallback"

        # 4. Evren-duyarlı + Brier-frenli hibrit harman (sıfır yapay asym_ratio şişmesi!)
        if eff_n >= 10.0:
            if brier_skill_score is not None and brier_skill_score <= 0.0:
                # Güven freni: Yerel ağaç modeli OOF'ta baz oranı yenemediyse baz orana büz ve ağırlığını düşür
                p_local_eff = 0.25 * p_local_cal + 0.75 * base_rate
                if is_bist:
                    raw_prob = 0.20 * p_universal_adj + 0.30 * p_local_eff + 0.50 * analog_win_rate
                else:
                    raw_prob = 0.50 * p_universal_adj + 0.15 * p_local_eff + 0.35 * analog_win_rate
            else:
                if is_bist:
                    raw_prob = 0.15 * p_universal_adj + 0.55 * p_local_cal + 0.30 * analog_win_rate
                else:
                    raw_prob = 0.35 * p_universal_adj + 0.40 * p_local_cal + 0.25 * analog_win_rate
        else:
            raw_prob = 0.65 * p_universal_adj + 0.35 * analog_win_rate

        # Bilançoya 5 günden az kaldıysa yazı-tura belirsizliği nedeniyle güveni törpüle
        earnings_penalty = False
        if days_to_earnings is not None and 0 <= days_to_earnings <= 5:
            raw_prob = min(raw_prob, 0.48)
            earnings_penalty = True

        win_prob_pct = int(round(np.clip(raw_prob * 100.0, 20.0, 82.0)))
        stop_prob_pct = 100 - win_prob_pct

        # 5. Sade Türkçe Etken Açıklamaları
        f_dict = dict(zip(feature_cols, latest_row))
        positives: list[str] = []
        negatives: list[str] = []

        if f_dict["mom_6m_atr"] > 1.0:
            positives.append("Son 6 aylık ana yükseliş gücü sağlam (kurumsal ilgi pozitif).")
        elif f_dict["mom_6m_atr"] < -1.5:
            negatives.append("Son 6 aylık ana trend zayıf (hisse uzun süredir baskı altında).")

        if f_dict["rsi_14"] <= 42 or f_dict["rsi_5"] <= 35:
            positives.append("Kısa vadeli satışlar doygunluğa ulaşmış (ucuzluk/tepki potansiyeli yüksek).")
        elif f_dict["rsi_14"] >= 66:
            negatives.append("Hisse kısa vadede fazla ısınmış, kar satışı görme ihtimali var.")

        if f_dict["lower_wick_vol"] >= 0.45 or f_dict["reversal_candle"] > 0.25:
            positives.append("Son mumlarda dipten güçlü alıcı (hacim ve alt fitil) tepkisi var.")
        elif f_dict["reversal_candle"] < -0.35:
            negatives.append("Son işlem gününde satıcılar mumu en diplerde kapattı (baskı henüz bitmedi).")

        if f_dict["rel_spy_atr"] > 0.2 or f_dict["rel_smh_atr"] > 0.2:
            positives.append(f"Ana endekse ({mkt_bench}) ve {sec_label_tr} göre daha dirençli duruyor.")
        elif f_dict["rel_spy_atr"] < -0.8:
            negatives.append(f"Son 2 haftada {mkt_bench} ortalamasından daha sert satış yedi.")

        if f_dict["trend_200d_atr"] >= 0:
            positives.append("200 günlük uzun vadeli ana trend desteğinin üzerinde (güvenli bölge).")
        else:
            negatives.append("200 günlük uzun vadeli ortalamasının altında (düşüş trendi baskısı var).")

        if earnings_penalty:
            negatives.insert(0, f"Bilanço (karne) gününe {days_to_earnings} gün kaldığı için yapay zeka güvenlik kalkanını açtı.")

        if not positives:
            positives.append("Volatilite ve fiyat salınımı normal sınırlar içerisinde.")
        if not negatives:
            negatives.append("Belirgin bir teknik çöküş sinyali görünmüyor, piyasa havası takip edilmeli.")

        # 6. Durum Rozeti ve Sade Türkçe Özet
        if win_prob_pct >= 60:
            ai_code = "AI_GUCLU_ONAY"
            ai_badge = f"🤖 AI ONAYLI YÜKSEK İHTİMAL (%{win_prob_pct} Hedef Başarısı)"
            ai_color = "#00e676"
            verdict_short = "Yapay Zeka Onaylıyor (İstatistiksel Avantaj Yüksek)"
        elif win_prob_pct >= 53:
            ai_code = "AI_OLUMLU"
            ai_badge = f"🤖 AI OLUMLU / DENGELİ (%{win_prob_pct} Hedef Başarısı)"
            ai_color = "#29b6f6"
            verdict_short = "Yapay Zeka Olumlu Bakıyor (Kademeli Girişe Uygun)"
        elif win_prob_pct >= 46:
            ai_code = "AI_KARARSIZ"
            ai_badge = f"🤖 AI BEKLE-GÖR DİYOR (%{win_prob_pct} Hedef Başarısı)"
            ai_color = "#ffa726"
            verdict_short = "Yapay Zeka Kararsız (Yeşil Dönüş Mumu Beklenmeli)"
        else:
            ai_code = "AI_TEHLIKE"
            ai_badge = f"🤖 AI UYARISI: RİSK YÜKSEK (%{win_prob_pct} Hedef Başarısı)"
            ai_color = "#ef5350"
            verdict_short = "Yapay Zeka Onaylamıyor (Stop Olma İhtimali Daha Yüksek)"

        analog_sentence = (
            f"Geçmiş 2 yılda {symbol} benzer fiyat/indikatör durumuna **{analog_count} kez** geldi; "
            f"bunların **%{analog_win_rate * 100:.0f}'inde** yukarı tepki vererek 15 günde ortalama **%{analog_avg_ret_pct:+.1f}** getiri sağladı."
            if analog_count >= 8
            else "Modelimiz 20 ABD hissesinin 2.837 geçmiş dip senaryosunu baz alarak bu durumu değerlendirdi."
        )
        brier_note = (
            f" (OOF Brier: {brier_score:.3f} vs baz {baseline_brier:.3f}, kalibrasyon: {calibration_method})"
            if brier_score is not None and baseline_brier is not None
            else ""
        )
        ai_summary_tr = (
            f"🧠 **Yapay Zeka v2.0 (Üçlü Bariyer — Sızıntısız & Kalibreli):** Önümüzdeki **15 işlem günü** içinde {symbol} hissesinin "
            f"kaçış sınırına (**\\${ai_stop:.2f}**) düşmeden önce kâr hedefine (**\\${ai_target:.2f}**) ulaşma olasılığı **%{win_prob_pct}** olarak hesaplandı.{brier_note} "
            f"{analog_sentence}"
        )

        return {
            "symbol": symbol,
            "available": True,
            "model_version": MODEL_VERSION,
            "win_prob_pct": win_prob_pct,
            "stop_prob_pct": stop_prob_pct,
            "p_universal_pct": round(p_universal_adj * 100.0, 1),
            "p_stock_rf_pct": round(p_local_cal * 100.0, 1),
            "p_local_raw_pct": round(p_local_raw * 100.0, 1),
            "brier_score": round(brier_score, 4) if brier_score is not None else None,
            "baseline_brier": round(baseline_brier, 4) if baseline_brier is not None else None,
            "brier_skill_score": round(brier_skill_score, 4) if brier_skill_score is not None else None,
            "local_model_trusted": bool(local_model_trusted),
            "calibration_method": calibration_method,
            "effective_sample_size": round(eff_n, 1),
            "market_benchmark": mkt_bench,
            "sector_benchmark": sec_bench,
            "barrier_tp_atr": round(tp_mult, 2),
            "barrier_sl_atr": round(sl_mult, 2),
            "analog_count": analog_count,
            "analog_win_rate_pct": round(analog_win_rate * 100.0, 1),
            "analog_avg_ret_pct": round(analog_avg_ret_pct, 2),
            "ai_target": ai_target,
            "ai_stop": ai_stop,
            "horizon_days": horizon,
            "ai_code": ai_code,
            "ai_badge": ai_badge,
            "ai_color": ai_color,
            "verdict_short": verdict_short,
            "ai_summary_tr": ai_summary_tr,
            "positives": positives[:3],
            "negatives": negatives[:3],
            "oos_metrics": oos_info,
        }
    except Exception:
        return {
            "symbol": symbol,
            "available": False,
            "model_version": MODEL_VERSION,
            "win_prob_pct": 50,
            "stop_prob_pct": 50,
            "brier_score": None,
            "baseline_brier": None,
            "brier_skill_score": None,
            "local_model_trusted": False,
            "calibration_method": "unavailable",
            "effective_sample_size": 0.0,
            "market_benchmark": mkt_bench,
            "sector_benchmark": sec_bench,
            "barrier_tp_atr": 1.8,
            "barrier_sl_atr": 1.8,
            "analog_count": 0,
            "analog_win_rate_pct": 50.0,
            "analog_avg_ret_pct": 0.0,
            "ai_target": target_price or 0.0,
            "ai_stop": stop_price or 0.0,
            "horizon_days": horizon,
            "ai_code": "AI_KARARSIZ",
            "ai_badge": "🤖 AI VERİ BEKLİYOR (%50)",
            "ai_color": "#8892b0",
            "verdict_short": "Standart Teknik Analiz Geçerli",
            "ai_summary_tr": "Yapay zeka geçmiş veri karşılaştırması şu an için nötr (%50) görünüyor.",
            "positives": [],
            "negatives": [],
            "oos_metrics": oos_info,
        }
