# Weighing Conflicting MCP Tool Outputs in WorkBuddy: A Real-World Quant Example (`MU`)

> **Repository:** [StockPredictionPro](../README.md) · **MCP Server:** [`mcp_server.py`](../mcp_server.py) · **Client:** Tencent WorkBuddy (`Hy4 preview`)

When you connect multiple local MCP tools to an AI agent, the most interesting test isn't when all tools agree. It's when two tools return contradictory signals and the model has to decide which constraint wins.

In this walkthrough, I'll share a real run where I wired **StockPredictionPro** (a local Python `stdio` MCP server) into **Tencent WorkBuddy (Hy4 preview)** and asked it to evaluate Micron (`MU`) alongside two peer stocks. One tool flagged `MU` as a **5/5 Buy Opportunity**, while another tool flagged a **High-Fear / Crisis Macro Regime (`VIX 29.91`)**. Instead of blindly echoing the green badge, WorkBuddy weighed both outputs, ran the reward-to-risk math, and talked me out of a premature entry.

---

## 1. The Setup: 4 Local `stdio` MCP Tools

StockPredictionPro exposes four quantitative tools over a local `stdio` JSON-RPC 2.0 server (`mcp_server.py`):

- `get_market_regime` — Macro posture (`SPY`, `SMH`, `VIX`, US 10Y yield) and sizing guardrails.
- `get_stock_quant_snapshot` — Technicals (`RSI14`, `SMA20/50/200`), Dip-Hunter staged entry zones (`Zone 1`, `Zone 2`, `Stop`, `Targets`), 15-day Triple-Barrier ML probabilities, and factor scores.
- `check_earnings_catalyst` — Days until next earnings and historical post-earnings "sell-the-news" drop rate.
- `inspect_fifo_lots` — Per-lot FIFO cost basis and dual-currency (USD/TRY) PnL for existing holdings.

Configuration in `~/.workbuddy-ai/mcp.json`:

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

### The Prompt

> *"Use stockpredictionpro tools to check COHR, MRVL, and MU: check current market regime, run triple barrier probabilities, check upcoming earnings catalyst guardrails, and inspect my MU FIFO lots before giving a staged sizing recommendation."*

---

## 2. The Conflict: Bullish Stock Signal vs. Crisis Macro Regime

During the live run (`2026-11-20 17:23 TRT`), the tools returned a sharp disagreement on **Micron (`MU`)**:

### Tool A (`get_stock_quant_snapshot` for `MU`) -> Looked Like a Green Light

```json
{
  "symbol": "MU",
  "price": 690.44,
  "chg_1m_pct": -24.4,
  "drop_52w_pct": -45.0,
  "technicals": { "rsi14": 32.8, "sma20": 800.80, "sma50": 919.80, "sma200": 771.30 },
  "dip_hunter": {
    "state_badge": "🟢 ALIM FIRSATI",
    "passed_checks": "5/5",
    "zone1_low": 665.16, "zone1_high": 714.80,
    "zone2_low": 595.08, "zone2_high": 637.27,
    "stop_level": 562.42, "target1": 832.36, "target2": 1052.43
  },
  "triple_barrier_ai": {
    "horizon_days": 15, "win_prob_pct": 67, "stop_prob_pct": 33,
    "analog_count": 25, "analog_win_rate_pct": 84.0, "analog_avg_ret_pct": 10.01
  },
  "factors": { "kalite": 95.0, "momentum": 23.1, "composite": 68.0 }
}
```

Taken on its own, `MU` looked tempting:
- Passed **5/5** Dip-Hunter checks and was trading right inside **Zone 1** (`$665.16–$714.80`) at `$690.44`.
- Deeply oversold (`RSI14: 32.8`, `-45%` off 52-week highs) with **95/100** fundamental quality.
- The 15-day Triple-Barrier ML model estimated a **67%** chance of hitting Target 1 before Stop, backed by an **84%** win rate across 25 historical analogs.

### Tool B (`get_market_regime`) -> Hit the Brakes

```json
{
  "regime_code": "KRIZ_YUKSEK_RISK",
  "regime_badge": "🔴 YÜKSEK KORKU / SAVUNMA REJİMİ",
  "vix_val": 29.91,
  "vix_5d_chg": 55.0,
  "spy_price": 715.87,
  "spy_2w_ret": -2.34,
  "tnx_val": 4.99,
  "hunter_rule": "Alım Avcısı'nda 1. kademede acele etme; sadece 2. kademe (derin iskonto) bölgesinde ve güçlü dönüş mumunda küçük parçayla gir."
}
```

At the exact same moment, `VIX` had surged **+55%** in five days to **29.91**, triggering `KRIZ_YUKSEK_RISK` (High Fear / Defensive Regime) with an explicit rule: *do not rush into Zone-1 entries; wait for deep-discount Zone-2 support and enter small*.

### Tool C (`inspect_fifo_lots` for `MU`) -> Added Portfolio Context

```json
{
  "broker": "Midas (ABD Borsaları & BIST)",
  "lot_rule": "FIFO (First-In, First-Out)",
  "open_positions": {
    "MU": {
      "qty": 5.0,
      "avg_cost_usd": 856.0,
      "current_price_usd": 690.44,
      "pnl_usd": -827.80,
      "pnl_pct": -19.3,
      "first_fifo_lot": {
        "tarih": "2026-03-15",
        "adet_kalan": 1.0,
        "fiyat_usd": 450.0,
        "usdtry_kuru": 38.50
      }
    }
  }
}
```

I was already holding **5 shares** of `MU` at an `$856.00` average cost (`-19.3%`), and because the broker enforces strict **FIFO**, any future partial trim would sell my cheapest, oldest `$450` lot (bought at `38.50 TRY/USD`, now `50.57 TRY/USD`) rather than a newly added dip lot.

---

## 3. How WorkBuddy Resolved the Contradiction

A naive agent would have seen `"5/5 Buy Opportunity"` + `"67% AI win probability"` and recommended buying Zone 1 immediately.

Instead, WorkBuddy reconciled all three tools in a single pass:

1. **Prioritized Macro Over Micro:** It explicitly called out the contradiction between the per-stock Dip-Hunter badge (`Buy Opportunity`) and `get_market_regime` (`VIX 29.91 / KRIZ_YUKSEK_RISK`), enforcing the macro override rule (`no Zone-1 entries when VIX >= 25`).
2. **Proved It With Reward-to-Risk Math:** Using the exact levels returned by `get_stock_quant_snapshot`:

| Entry Scenario | Entry Price | Risk to Stop (`$562.42`) | Reward to TP1 (`$832.36`) | Reward / Risk (to TP1) |
| :--- | :---: | :---: | :---: | :---: |
| **Zone 1 (Spot)** | `$690.44` | `-$128.02` (`-18.5%`) | `+$141.92` (`+20.6%`) | **`1.11R`** *(Poor asymmetry)* |
| **Zone 2 (Midpoint)** | `$616.18` | `-$53.76` (`-8.7%`) | `+$216.18` (`+35.1%`) | **`4.02R`** *(>4x asymmetry)* |

Entering at `$690.44` during a `VIX 29.91` spike offered barely `1.11R` to Target 1. Waiting for Zone 2 (`$595.08–$637.27`) cut downside risk more than in half and pushed the payoff to **`4.02R`** (and over **`8.0R`** to Target 2 at `$1,052.43`).

3. **Factored in Account & Tax Constraints:** Combined with the existing 5-share concentration and the FIFO tax trap (`$450` first lot), WorkBuddy recommended holding off on Zone 1 entirely and keeping cash reserved for a smaller, disciplined Zone-2 limit bid only if panic deepened.
4. **Caught a Subtle Schema Edge Case Too:** On the side, WorkBuddy even noticed a 1-day offset between `next_earnings_date` and the upcoming quarter row in `check_earnings_catalyst` (fiscal period vs. release date) and automatically used `days_to_earnings` as the authoritative value in its caveats section.

---

## 4. What Changed in My Codebase Afterward

Watching WorkBuddy reason through a contradiction in my *own* tool outputs exposed an architectural flaw in my platform: my per-stock engine was still emitting an isolated `"Buy Opportunity"` badge without checking macro regime or news vetoes first.

That single run motivated me to build our **6-Layer Unified Verdict Engine** ([`web/components/unified_verdict.py`](../web/components/unified_verdict.py)), which now synthesizes six independent checks—News Shock Veto, Macro/VIX Regime, 15-Day Triple-Barrier AI, 8-Gate Dip Hunter (requiring `R/R >= 1.5`), Earnings Window, and Portfolio Concentration/FIFO Brake—into one conflict-free verdict before the tool even returns JSON.

---

## 5. Three Tips for Developers Building Multi-Tool MCP Workflows

If you're trying this pattern with your own MCP tools in WorkBuddy, three design details made a big difference:

1. **Return explicit policy rules alongside raw numbers.** Including `hunter_rule` inside `get_market_regime` gave the model an unambiguous tie-breaker instead of forcing it to guess what `VIX: 29.91` means for my strategy.
2. **Keep global context separate from per-entity snapshots.** Splitting `get_market_regime` and `inspect_fifo_lots` from `get_stock_quant_snapshot` makes conflicts visible and easy for the agent to audit out loud.
3. **Treat agent-spotted contradictions as product feedback.** If an LLM consistently overrides one of your tools using another tool's output, that's a strong signal to push that guardrail down into your backend logic.

*Disclaimer: StockPredictionPro is built for quantitative research and educational purposes only. Nothing in this walkthrough is financial or investment advice.*
