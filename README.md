<div align="center">
  <h1>🚀 StockPredictionPro & QuantBot — Dual-Engine AI Quant Platform (+ MCP Server)</h1>
  <p><strong>Engine 1: Crypto Futures Cross-Sectional Panel ML Execution · Engine 2: Institutional Equity Factor (v3.1), 6-Layer Unified Verdict, Live News Shock Veto, Triple-Barrier ML & Model Context Protocol (MCP) Server</strong></p>

  <p>
    <a href="https://stockpredictionpro-fejlhzqeqvphuetsafqnun.streamlit.app"><img src="https://img.shields.io/badge/Streamlit_Cloud-Live_App_(Private_Terminal)-FF4B4B?logo=streamlit&logoColor=white" height="20" alt="Live App (Private Terminal)" /></a>
    <a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white" height="20" alt="Python Version" /></a>
    <a href="#🔌-mcp-server-integration-workbuddy-cline-cursor--claude-desktop"><img src="https://img.shields.io/badge/MCP-Stdio_Server_Ready-7C3AED" height="20" alt="MCP Compatible" /></a>
    <a href="https://glama.ai/mcp/servers/talha4111/StockPredictionPro"><img src="https://glama.ai/mcp/servers/talha4111/StockPredictionPro/badges/score.svg" height="20" alt="Glama MCP Server" /></a>
    <a href="https://www.tencentcloud.com/act/pro/workbuddy-builder-showcase?lang=en#wb-github"><img src="https://img.shields.io/badge/Tencent_Cloud-Official_WorkBuddy_Showcase-0052D9" height="20" alt="Tencent Cloud Showcase" /></a>
    <a href="#🔐-enterprise-security--architecture"><img src="https://img.shields.io/badge/Security-PBKDF2_%2B_TOTP_2FA_%2B_WAF-0D9488" height="20" alt="Security" /></a>
    <a href="https://opensource.org/licenses/MIT"><img src="https://img.shields.io/badge/License-MIT-22C55E" height="20" alt="License MIT" /></a>
    <a href=".github/workflows/ci_tests.yml"><img src="https://img.shields.io/badge/Tests-191%20Passing%20(67%20Equity%20CI%20%7C%20124%20Crypto)-16A34A" height="20" alt="191 Tests Passing" /></a>
  </p>
</div>

---

## 🤖 Featured MCP Workflow: Tencent WorkBuddy + Hy4 Preview

> **🏆 Official Recognition:** StockPredictionPro is one of the **first 5 developer projects officially featured on [Tencent Cloud's WorkBuddy Builder Showcase](https://www.tencentcloud.com/act/pro/workbuddy-builder-showcase?lang=en#wb-github)** with an interactive MU FIFO cost-basis demo.

**StockPredictionPro** integrates directly with **Tencent WorkBuddy** (tested live using the **Hy4 preview** model) via a local `stdio` JSON-RPC 2.0 **Model Context Protocol (MCP) Server** ([`mcp_server.py`](mcp_server.py), configured via `~/.workbuddy-ai/mcp.json`).

In our verified live workflow (**Hy4 preview** orchestrating the local MCP tools over `COHR`, `MRVL`, and `MU`), **WorkBuddy** executed and synthesized 4 custom quantitative tools:

| Tool Actually Invoked | Model & Transport | Verified Quantitative Output Used by WorkBuddy |
| :--- | :--- | :--- |
| `get_market_regime` | **Hy4 preview** via `stdio` MCP | Detected defensive macro regime (`KRIZ_YUKSEK_RISK`, `VIX 29.91`, rising US 10Y yields) and locked aggressive Tier-1 entries. |
| `get_stock_quant_snapshot` | **Hy4 preview** via `stdio` MCP | Pulled technicals (`SMA20/50/200`, `RSI14`), Dip-Hunter staged Zone-1 / Zone-2 / Stop / Target levels, 15-day Triple-Barrier AI probabilities (`67/33` win/stop), factor scores, and active risk gates. |
| `check_earnings_catalyst` | **Hy4 preview** via `stdio` MCP | Caught `MRVL`'s upcoming earnings (`12 days away`) and historical `±13.3%` post-earnings gap risk, deferring entry until after the print. |
| `inspect_fifo_lots` | **Hy4 preview** via `stdio` MCP | Audited existing `MU` FIFO tax lots (`Midas` USD vs. TRY cost basis) to prevent unnecessary concentration and premature selling/tax events. |

*(See the [MCP Server Integration](#🔌-mcp-server-integration-workbuddy-cline-cursor--claude-desktop) section below for full `mcp.json` setup.)*

📖 **Full Developer Walkthrough:** [Weighing Conflicting MCP Tool Outputs in WorkBuddy (`MU` Example)](docs/workbuddy_mu_walkthrough.md)

---

## 🌍 Flagship Dual-Engine Overview (English)

**StockPredictionPro** is a dual-engine quantitative trading, equity research, and **Model Context Protocol (`stdio` MCP)** ecosystem combining:

### ⚡ ENGINE 1: Crypto Futures Cross-Sectional Panel ML & Resilient Execution Engine (`QuantBot/` — Private Companion Repo)
- **Cross-Sectional Panel ML (`panel_alpha_engine.py`):** Replaces noisy per-coin overfit models with a unified **XGBoost (`0.55`) + HistGradientBoosting (`0.45`)** panel ensemble predicting `BTC-residual` forward returns (`open[t+1] → close[t+h]`, neutral rows retained). Uses **within-timestamp cross-sectional percentile ranks**, **Purged + Embargo Walk-Forward CV**, **López de Prado Sample Uniqueness** weights, **OOF Isotonic calibration**, and a strict Fail-Closed **Brier Skill Score (`BSS`)** quality gate (plus atomic hot-reload into `scanner_loop.py`).
- **Point-in-Time Perpetual Futures Microstructure (`tarayici.py`):** Strictly backward-looking (zero look-ahead) `Funding_ZScore`, `Funding_Cum_24h`, `OI_Pct_Change`, `OI_Price_Regime`, `CVD_ZScore`, `RS_vs_BTC_12` / `RS_vs_BTC_48`, and `GK_Vol_Ratio` (Garman-Klass squeeze ratio), with **V6 availability masking** and a crypto-only universe filter excluding TradFi stock/commodity/stablecoin perps.
- **Institutional Risk, Kill-Switch & Maker-First Execution (`risk_manager.py`, `order_engine.py`, `position_tracker.py`):**
  - **Hard Equity Kill-Switch (Force-Flatten):** Daily drawdown breach (`-4%` Demo / `-2%` Live) cancels algo orders and closes open positions via `reduceOnly` with Telegram alerts.
  - **BTC-Beta Cluster & Risk Budget Caps:** Limits net directional exposure to `±1.50x` BTC-beta, total open SL risk to `≤ 5%`, portfolio heat to `≤ 25%`, and max `3` concurrent positions (`≤ 2`/sector).
  - **Net-of-Cost EV Gate & Post-Only (`GTX`) Execution:** Deducts fees, dynamic slippage (`slippage_model.py`), and 8h funding drag before entry (`net_ev_r ≥ +0.05R`), preferring `GTX` maker entries (`0.02%`) with safe market remainder fallback, plus **Binance Algo Order API** hard-stop reconciliation (`order_sync.py`) and **Symbol Guard** quarantine.
- **24/7 Volatility-Jump Guard & Observability (`analist.py`, `crypto_health.py`, `crypto_watchdog.py`):** Replaces blanket weekend hour locks with a 24/7 realized BTC **volatility-jump detector** and 15-minute TTL cached Fear & Greed; central JSONL black-box logging (`crypto_health.jsonl`), **WebSocket exponential backoff & heartbeat monitoring**, rate-limited ops alerts, **`4/4` passing watchdog**, and **`124/124` passing unit tests**.

### 📈 ENGINE 2: Institutional Equity Factor Platform (v3.1), Fail-Closed 6-Layer Verdict & Risk/Tax Suite (`web/`)
An **11-page Streamlit FinTech & Quant Platform** for US equities (`NVDA`, `MU`, `COHR`, `MRVL`, `RKLB`, `AVGO`, etc.) and BIST (`.IS`), featuring a **Point-in-Time 4-Pillar Cross-Sectional Factor Engine** (*Quality 35% incl. Novy-Marx `GP/Assets`, Value 20% incl. `EV/EBITDA` & `Shareholder Yield`, Momentum 30% incl. Residual Momentum, Risk 15%* — backed by live **SEC EDGAR `companyfacts`**, validated on **QuantConnect 2021–2026** & live **Shadow Paper Testing**) and a Fail-Closed **6-Layer Unified Verdict Engine (`unified_verdict.py`)**:

1. **🗞️ Clause-Level Live News Shock & Event Veto (`news_intelligence.py`):**
   - Scans Google News RSS feeds and analyst revisions with **clause-level entity attribution, reversal/negation handling**, and optional cached LLM micro-arbitration — marking unverified feeds Fail-Closed (`DOGRULANAMADI`).
   - Classifies drawdowns into **Company-Specific Damage (`SIRKET_HASARI`)**, **Macro/Sector Selloff (`MAKRO_SEKTOR`)**, **Idiosyncratic Weakness (`AYRISAN_ZAYIFLIK`)**, or **Healthy Technical Pullback (`SAGLIKLI_DUZELTME`)** with a **Hard Veto (`HABER_VETOSU`)** that auto-lifts on post-shock stabilization.
2. **🌍 Multi-Source Resilient Macro Regime Filter (`investment_committee.py`, `stock_value_engine.py`):**
   - Monitors `SPY`, `SMH`, `^VIX`, and `^TNX` with crumb-proof fallback chains (`yfinance` → **CBOE VIX CSV** → **Yahoo v8 Chart**). Locks Tier-1 buying during high-fear regimes (`VIX ≥ 25`, `KRIZ_YUKSEK_RISK`).
3. **🤖 Zero-Leakage Triple-Barrier Calibrated AI (`stock_ai_predictor.py`):**
   - Predicts 15-trading-day Target vs. Stop-Loss hit probability using **zero `.bfill()` look-ahead**, **López de Prado Sample Uniqueness** weights, dynamic market/sector benchmarks, **3-fold Purged Walk-Forward OOF Isotonic calibration**, and **Brier Skill Score (`BSS`) gating** (`≥ 58%` win-probability gate).
4. **📉 8-Gate Structural Dip, Anchored VWAP & Chandelier Exit Hunter (`dip_hunter.py`):**
   - Non-sliding structural support boxes (Fibonacci `0.618`, 20-day lows, **Anchored VWAP support**), split `tier1_stop` / `catastrophic_stop` / `active_stop`, **Chandelier Exit (`22d - 2.5 ATR`) ratchet**, 3-day no-new-low protection, and Reward/Risk `≥ 1.5R`.
5. **📅 Crumb-Proof Earnings Catalyst & "Sell-the-News" Lab (`earnings_calendar.py`):**
   - Multi-source earnings verification (`yfinance` → **Nasdaq Calendar & Surprise API**), flagging `earnings_verified=False` Fail-Closed when upstream data fails; audits 8 quarters of post-earnings drift and blocks full-size entries near binary events.
6. **💼 Per-Lot FIFO Tax (PPI-Indexed), HRP & FHS VaR Risk Suite (`portfolio_tracker.py`, `tax_engine.py`, `stress_test.py`, `portfolio_risk.py`):**
   - Dual-currency (**USD & TRY**) FIFO lot accounting with **official Turkish Statistical Institute Producer Price Index (PPI, 2021–2026) capital-gains cost indexing**; **EWMA (`λ=0.94`) Filtered Historical Simulation VaR/CVaR**, **López de Prado Hierarchical Risk Parity (HRP)**, multi-factor (`SPY`, `SMH`, `tail_beta`, `USD/TRY`) stress tests, and concentration brakes (`> 40%` stock / `> 60%` sector).
7. **🛡️ Self-Healing Observability, Universal Alerts, Watchdog & CI (`system_health.py`, `health_watchdog.py`, `dip_hunter.py`, `.github/workflows/`):**
   - **13-stock universal Zone-1/AVWAP support-touch Telegram alerts** (with Markdown HTTP 400 plain-text fallback, `BEKLEMEDE` state reset, 3-day cooldown, 4 off-minute market slots, and once-daily evening digest); central JSONL black-box error tracking, stale-scan banners, `if: failure()` Telegram alerts, automated **Dead-Man's Switch Watchdog** (`5/5` green), and **GitHub Actions CI (`67/67` Equity tests passing; `191/191` total)** — alongside the automated 5d/10d/15d `signal_journal.py` scorecard and persistent-memory `ai_analyst.py`.

---

## 🔌 MCP Server Integration (WorkBuddy, Cline, Cursor & Claude Desktop)

`StockPredictionPro` includes a read-only local `stdio` JSON-RPC 2.0 **MCP Server** (`v1.2.1`, [`mcp_server.py`](mcp_server.py), manifest in [`smithery.yaml`](smithery.yaml) and [`glama.json`](glama.json)) publishing standard MCP **`instructions`**, strict **`additionalProperties: false`** tool schemas, and 4 live quantitative tools (including Fail-Closed `news_verified`/`earnings_verified`, `brier_skill_score`, `avwap_support`, and `active_stop` telemetry). All 4 tools carry standard MCP `ToolAnnotations` (`readOnlyHint: true`, `destructiveHint: false`, `idempotentHint: true`) and have been tested live with **Tencent WorkBuddy (Hy4 preview)** as well as standard MCP clients (**Cline**, **Cursor**, **Claude Desktop**):

| MCP Tool Name | Safety Hints | Description |
| :--- | :---: | :--- |
| `get_stock_quant_snapshot` | `readOnly` · `idempotent` | Live quote, technicals (`SMA20/50/200`, `RSI14`, Fib levels), 8-gate Dip Hunter zones, 15-day Triple-Barrier AI win/stop odds, active security gates, news shock status, and drawdown diagnosis. |
| `check_earnings_catalyst` | `readOnly` · `idempotent` | Pre-trade earnings guardrail (`SAFE_WINDOW` / `CAUTION_HALF_SIZE` / `BLOCK_NEW_FULL_SIZE`), days-to-earnings, and historical 8-quarter sell-the-news rate. |
| `inspect_fifo_lots` | `readOnly` · `idempotent` | Per-lot FIFO cost basis, USD vs. TRY unrealized PnL, and tax/trimming awareness. |
| `get_market_regime` | `readOnly` · `idempotent` | Real-time macro regime classification (`SPY`, `SMH`, `VIX`, `10Y Yield`) and position-sizing posture. |

<a href="https://glama.ai/mcp/servers/talha4111/StockPredictionPro">
  <img width="380" height="200" src="https://glama.ai/mcp/servers/talha4111/StockPredictionPro/badge" alt="stockpredictionpro-quant MCP server" />
</a>

Listed on **[Glama MCP Directory](https://glama.ai/mcp/servers/talha4111/StockPredictionPro)** — browse all 4 tool schemas, inspect the automated quality/safety score, or test it directly using the [Glama MCP Inspector](https://glama.ai/mcp/inspector).

```bash
git clone https://github.com/talha4111/StockPredictionPro.git
cd StockPredictionPro
pip install -r requirements.txt
```

```json
{
  "mcpServers": {
    "stockpredictionpro": {
      "command": "python",
      "args": [
        "/absolute/path/to/StockPredictionPro/mcp_server.py"
      ]
    }
  }
}
```

---

## 🇹🇷 Türkçe Özet & Çift Motorlu Mimari

**StockPredictionPro & QuantBot**, iki ana motordan oluşan kurumsal bir algoritmik ticaret ve finansal yapay zeka platformudur:

- ⚡ **Motor 1 — Kripto Vadeli İşlemler Cross-Sectional Panel ML & Dayanıklı İcra Motoru (`QuantBot/` — Özel Eşlikçi Repo):** `XGBoost + HistGradientBoosting` ensemble panel modeli (BTC-residual hedef, Purged Walk-Forward CV, Sample Uniqueness, Isotonic kalibrasyon, Fail-Closed `BSS`), sıfır look-ahead perpetual mikroyapı özellikleri (`Funding_ZScore`, `OI_Price_Regime`, `CVD_ZScore`, `RS_vs_BTC`, `GK_Vol_Ratio`), **Hard Equity Kill-Switch (Force-Flatten)**, BTC-Beta (`±1.50x`) korelasyon limiti, Net-of-Cost EV kapısı + **Post-Only (`GTX`)** maker giriş, `crypto_health.py` kara kutu + WSS backoff/heartbeat ve `crypto_watchdog.py` (`4/4` yeşil, **`124/124` birim test**).
- 📈 **Motor 2 — Küresel Borsa 4-Sütunlu Faktör Platformu (v3.1), Fail-Closed 6 Katmanlı Karar & Vergi/Risk Motoru (`web/`):**
  - **Tek Birleşik Nihai Karar Motoru (`unified_verdict.py`):** Fail-Closed `Haber Şoku`, çok kaynaklı `Piyasa/VIX` (CBOE CSV + Yahoo v8), sızıntısız `AI 15G` (OOF Isotonic + `BSS`), `Anchored VWAP / Chandelier Exit` destekli `Teknik/Dip`, Nasdaq yedekli `Bilanço` ve `Portföy Freni` oylarını tek hükümde birleştirir.
  - **Kurumsal Portföy Riski & Vergi (`stress_test.py`, `tax_engine.py`):** **EWMA (`λ=0.94`) FHS VaR/CVaR**, **López de Prado HRP**, resmi **TÜİK Yİ-ÜFE (2021–2026) GVK Md. 80/81** vergi motoru, `Shareholder Yield` + Novy-Marx `GP/Assets` + SEC EDGAR `companyfacts` yedeği.
  - **Evrensel Telegram Alarm, Kara Kutu, Dead-Man's Switch & CI (`dip_hunter.py`, `system_health.py`, `health_watchdog.py`, `.github/workflows/`):** **13 hisseli** takip listesi, evrensel **Zone-1/AVWAP destek dokunuşu** alarmı (Markdown HTTP 400 düz metin yedekli, `BEKLEMEDE` sıfırlamalı, 4 sakin cron slotlu) + günlük akşam özeti, `if: failure()` Telegram alarmları ve **`67/67` GitHub Actions CI testi** (toplam **`191/191` yeşil test**).

---

## 🔐 Enterprise Security & Architecture
- **Authentication & Access Control:** NIST-compliant `PBKDF2-HMAC-SHA256` password hashing, **RFC 6238 TOTP 2FA** (Google Authenticator), and multi-tenant user portfolio isolation.
- **Application-Layer WAF:** Sliding-window rate limiter (`40 req/min`), payload sanitization, and secret isolation.

---

## 📁 Project Structure (`Proje Yapısı`)

```text
StockPredictionPro/
├── QuantBot/                            # [Private companion repo] Engine 1: Panel ML, Microstructure, Kill-Switch, Watchdog (124 local tests)
├── .github/workflows/                   # Equity CI (67 tests), Auto Market Scan, Dip Hunter Alerts & Dead-Man's Switch Watchdog
├── mcp_server.py                        # Local stdio MCP Server v1.2.1 (instructions + strict schemas; WorkBuddy / Claude / Cursor)
├── web/                                 # Engine 2: 11-Page Streamlit Equity Quant & FinTech Platform
│   ├── app.py                           # Multi-page application entry + WAF, TOTP 2FA & system health banners
│   ├── components/
│   │   ├── unified_verdict.py           # 6-engine Fail-Closed hierarchical single verdict synthesizer
│   │   ├── news_intelligence.py         # Clause-level Google News RSS + shock veto & Fail-Closed guards
│   │   ├── dip_hunter.py                # 8-gate Dip Hunter, Anchored VWAP, Chandelier Exit & split stops
│   │   ├── earnings_calendar.py         # Multi-source earnings verification (yfinance + Nasdaq API)
│   │   ├── stock_ai_predictor.py        # Zero-leakage 15d Triple-Barrier ML (Purged WF, Isotonic, BSS)
│   │   ├── tax_engine.py                # Official PPI-indexed (Turkish Statistical Institute, 2021–2026) FIFO tax engine
│   │   ├── stress_test.py               # EWMA (λ=0.94) FHS VaR/CVaR, HRP & multi-factor stress testing
│   │   ├── portfolio_risk.py            # Averaging-down brake & dynamic GICS/BIST concentration guard
│   │   ├── system_health.py             # Central JSONL black-box, resilient_call & stale-data detection
│   │   ├── signal_journal.py            # Automated 5d/10d/15d out-of-sample signal scorecard
│   │   ├── investment_committee.py      # Multi-source macro regime (SPY/SMH/VIX/TNX) & catalyst lab
│   │   ├── portfolio_tracker.py         # Midas FIFO lot matcher (USD & TRY tax/cost engine)
│   │   ├── ai_analyst.py                # Persistent-memory hybrid LLM + quant analyst engine
│   │   └── security_shield.py           # PBKDF2, RFC 6238 TOTP 2FA & application-layer WAF
│   ├── scripts/                         # Scheduled scan job & health_watchdog.py
│   └── pages/                           # 11 interactive pages (Screener, Single-Stock, Dip Hunter, AI Analyst...)
├── tests/                               # Automated Equity unit test suite (67 tests in GitHub Actions CI)
├── quantconnect_top20/                  # QuantConnect Walk-Forward validation & research pipeline
└── requirements.txt
```

---

## 👨‍💻 Developer (`Geliştirici`)
**Talha Gürler** — [@talha4111](https://github.com/talha4111)

*Disclaimer: This software is built strictly for quantitative research and educational purposes. Nothing herein constitutes financial or investment advice.*
