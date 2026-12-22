"""
StockPredictionPro Local Stdio MCP Server
Exposes live quantitative telemetry, Dip Hunter staged zones, Triple-Barrier AI
probabilities, Earnings Catalyst sell-the-news checks, and Midas FIFO lot tracking
to MCP-compatible AI workspaces (e.g., Tencent WorkBuddy via ~/.workbuddy-ai/mcp.json).
"""
from __future__ import annotations

import contextlib
import json
import os
import sys
from typing import Any

# Ensure UTF-8 streams on Windows and keep stdout strictly reserved for JSON-RPC lines.
if hasattr(sys.stdin, "reconfigure"):
    sys.stdin.reconfigure(encoding="utf-8")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

_REAL_STDOUT = sys.stdout
PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

SERVER_INFO = {
    "name": "stockpredictionpro-quant",
    "version": "1.2.1",
}

SERVER_INSTRUCTIONS = (
    "Read-only quantitative equity research MCP server for US equities and BIST (.IS) "
    "tickers; never executes trades or modifies external accounts. Recommended workflow: "
    "1) Call get_market_regime first to establish macro posture (SPY, SMH, VIX, 10Y yield). "
    "2) Call get_stock_quant_snapshot for technicals, Dip-Hunter staged entry/stop zones "
    "(including Anchored VWAP and active_stop), Fail-Closed news shock veto, factor scores, "
    "and calibrated 15-day Triple-Barrier AI probabilities (with brier_skill_score). "
    "3) Call check_earnings_catalyst before sizing any position near earnings to audit "
    "sell-the-news risk. 4) Call inspect_fifo_lots before recommending adds or trims on "
    "held positions so FIFO cost-basis and tax effects are weighed. Fail-Closed rule: if "
    "news_verified, earnings_verified, or regime_verified is false, or local_model_trusted "
    "is false, treat upstream signals as unverified and avoid aggressive entry suggestions."
)

_READ_ONLY_ANNOTATIONS = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": True,
}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_stock_quant_snapshot",
        "title": "Get Stock Quant Snapshot",
        "description": (
            "Fetch a single-ticker quantitative research snapshot for US equities or BIST (.IS) "
            "symbols. Use this for live technicals, Dip-Hunter staged entry/stop levels, news "
            "shock veto status, calibrated 15-day Triple-Barrier AI odds, factor scores, and "
            "the 6-layer unified verdict. Use check_earnings_catalyst for 8-quarter earnings "
            "history and inspect_fifo_lots for held lot-level cost basis. Returns price, "
            "technicals (SMA20/50/200, RSI14, Fib levels), dip_hunter (zone1/zone2, "
            "avwap_support, tier1_stop, active_stop, target1/target2), news (news_verified, "
            "veto_active, red_events), triple_barrier_ai (win_prob_pct, brier_skill_score, "
            "local_model_trusted), factors, factor_conflicts, and unified_verdict. Returns "
            "valid=false with an error message when no live market data is found."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 16,
                    "description": (
                        "Ticker symbol without broker prefix (US. and HK. prefixes are normalized). "
                        "Use .IS suffix for BIST equities."
                    ),
                    "examples": ["MU", "NVDA", "MSFT", "THYAO.IS"],
                }
            },
            "required": ["symbol"],
            "additionalProperties": False,
        },
        "annotations": {
            "title": "Stock Quant & Dip-Hunter Snapshot",
            **_READ_ONLY_ANNOTATIONS,
        },
    },
    {
        "name": "check_earnings_catalyst",
        "title": "Check Earnings Catalyst Guardrail",
        "description": (
            "Audit upcoming earnings risk and historical post-earnings behavior before sizing "
            "a trade. Call alongside get_stock_quant_snapshot whenever evaluating an entry or "
            "add; do not rely on it for technical zones or macro regime. Returns "
            "guardrail_status (SAFE_WINDOW / CAUTION_HALF_SIZE / BLOCK_NEW_FULL_SIZE), "
            "next_earnings_date, days_to_earnings, earnings_verified, earnings_source "
            "(yfinance with Nasdaq fallback), pre_earnings_runup_15d_pct, "
            "avg_abs_1d_move_pct, sell_the_news_count, and recent_quarters. Fails closed by "
            "returning earnings_verified=false when both upstream sources fail."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 16,
                    "description": "US stock ticker symbol to audit for upcoming earnings and historical reaction.",
                    "examples": ["MU", "AVGO", "NVDA"],
                }
            },
            "required": ["symbol"],
            "additionalProperties": False,
        },
        "annotations": {
            "title": "Earnings Catalyst & Sell-the-News Audit",
            **_READ_ONLY_ANNOTATIONS,
        },
    },
    {
        "name": "inspect_fifo_lots",
        "title": "Inspect Portfolio FIFO Lots",
        "description": (
            "Inspect per-lot FIFO cost basis, unrealized USD and TRY PnL, and tax/trimming "
            "awareness for currently held portfolio positions (instead of aggregate average cost "
            "alone). Call before recommending adds, trims, or exits on an existing holding. "
            "Returns usdtry, broker, lot_rule, open_positions (including first_fifo_lot and "
            "all_lots with dates, quantities, FX rates, and commissions), and matching "
            "fifo_notes. Returns an empty open_positions map when no matching holdings exist."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {
                    "type": "string",
                    "maxLength": 16,
                    "description": "Optional ticker filter (e.g. MU). Omit or pass empty string to return all held positions.",
                    "examples": ["MU", ""],
                }
            },
            "additionalProperties": False,
        },
        "annotations": {
            "title": "Per-Lot FIFO Tax & Cost Basis Inspector",
            **_READ_ONLY_ANNOTATIONS,
        },
    },
    {
        "name": "get_market_regime",
        "title": "Get Macro Market Regime",
        "description": (
            "Fetch the current macro market regime across SPY, SMH, ^VIX, and ^TNX using "
            "crumb-proof fallbacks (yfinance -> CBOE VIX CSV -> Yahoo v8 Chart). Call this "
            "first in any multi-tool workflow to set position-sizing posture before inspecting "
            "individual tickers. Returns regime_code, regime_badge, summary, hunter_rule, "
            "spy_2w_ret, smh_2w_ret, vix_val, tnx_val, regime_verified, and regime_source. "
            "Fails closed with regime_verified=false (VERI_DOGRULANAMADI) when all upstream "
            "data sources are unavailable."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        "annotations": {
            "title": "Macro Regime & VIX Risk Filter",
            **_READ_ONLY_ANNOTATIONS,
        },
    },
]


def _normalize_symbol(raw_symbol: str) -> str:
    sym = (raw_symbol or "").strip().upper()
    if sym.startswith("US."):
        sym = sym[3:]
    elif sym.startswith("HK."):
        sym = f"{sym[3:]}.HK"
    return sym


def _handle_stock_quant_snapshot(args: dict[str, Any]) -> dict[str, Any]:
    from web.components.ai_analyst import collect_symbol_intelligence

    sym = _normalize_symbol(str(args.get("symbol", "")))
    if not sym:
        return {"error": "Missing required parameter: symbol"}

    intel = collect_symbol_intelligence(sym)
    if not intel.get("valid"):
        return {"symbol": sym, "valid": False, "error": f"No live market data found for {sym}"}

    dip = intel.get("dip") or {}
    ai_pred = intel.get("ai_pred") or {}
    fnd = intel.get("fundamentals") or {}
    conflicts = intel.get("conflicts") or {}
    news = dip.get("news") or intel.get("news") or {}
    diagnosis = dip.get("diagnosis") or intel.get("diagnosis") or {}

    return {
        "symbol": intel.get("symbol"),
        "name": intel.get("name"),
        "currency": intel.get("currency"),
        "price": intel.get("price"),
        "daily_chg_pct": intel.get("daily_chg_pct"),
        "chg_5d_pct": intel.get("chg_5d_pct"),
        "chg_1m_pct": intel.get("chg_1m_pct"),
        "high_52w": intel.get("high_52w"),
        "drop_52w_pct": intel.get("drop_52w_pct"),
        "technicals": {
            "rsi14": intel.get("rsi14"),
            "sma20": intel.get("sma20"),
            "sma50": intel.get("sma50"),
            "sma200": intel.get("sma200"),
            "vol_ratio": intel.get("vol_ratio"),
            "fib_382": intel.get("fib_382"),
            "fib_500": intel.get("fib_500"),
        },
        "dip_hunter": {
            "state_code": dip.get("state_code"),
            "state_badge": dip.get("state_badge"),
            "passed_checks": f"{dip.get('passed_count', 0)}/{dip.get('total_checks', 8)}",
            "zone1_low": dip.get("zone1_low"),
            "zone1_high": dip.get("zone1_high"),
            "zone2_low": dip.get("zone2_low"),
            "zone2_high": dip.get("zone2_high"),
            "stop_level": dip.get("stop_level"),
            "tier1_stop": dip.get("tier1_stop"),
            "catastrophic_stop": dip.get("catastrophic_stop"),
            "active_stop": dip.get("active_stop"),
            "active_tier": dip.get("active_tier"),
            "avwap_support": dip.get("avwap_support"),
            "target1": dip.get("target1"),
            "target2": dip.get("target2"),
            "upside_pct": dip.get("upside_pct"),
        },
        "gates": dip.get("gates", []),
        "size_hint": dip.get("size_hint", "YOK"),
        "rr_ratio": dip.get("rr_ratio"),
        "news": {
            "status": news.get("status"),
            "score": news.get("score"),
            "veto_active": news.get("veto_active"),
            "absorbed": news.get("absorbed"),
            "news_verified": news.get("news_verified"),
            "red_events": news.get("red_events", []),
        },
        "diagnosis": {
            "code": diagnosis.get("code"),
            "label": diagnosis.get("label"),
        },
        "triple_barrier_ai": {
            "available": ai_pred.get("available"),
            "model_version": ai_pred.get("model_version"),
            "horizon_days": ai_pred.get("horizon_days", 15),
            "win_prob_pct": ai_pred.get("win_prob_pct"),
            "stop_prob_pct": ai_pred.get("stop_prob_pct"),
            "brier_score": ai_pred.get("brier_score"),
            "brier_skill_score": ai_pred.get("brier_skill_score"),
            "local_model_trusted": ai_pred.get("local_model_trusted"),
            "calibration_method": ai_pred.get("calibration_method"),
            "effective_sample_size": ai_pred.get("effective_sample_size"),
            "market_benchmark": ai_pred.get("market_benchmark"),
            "sector_benchmark": ai_pred.get("sector_benchmark"),
            "analog_count": ai_pred.get("analog_count"),
            "analog_win_rate_pct": ai_pred.get("analog_win_rate_pct"),
            "analog_avg_ret_pct": ai_pred.get("analog_avg_ret_pct"),
            "verdict": ai_pred.get("verdict_short"),
        },
        "fundamentals": {
            "forward_pe": fnd.get("forward_pe"),
            "gross_margin_pct": fnd.get("gross_margin_pct"),
            "rev_growth_yoy_pct": fnd.get("rev_growth_yoy_pct"),
            "analyst_target": fnd.get("analyst_target"),
            "recommendation": fnd.get("recommendation"),
        },
        "factors": intel.get("factors"),
        "factor_conflicts": conflicts.get("conflicts", []),
        "unified_verdict": intel.get("unified_verdict"),
    }


def _handle_earnings_catalyst(args: dict[str, Any]) -> dict[str, Any]:
    from web.components.ai_analyst import collect_symbol_intelligence

    sym = _normalize_symbol(str(args.get("symbol", "")))
    if not sym:
        return {"error": "Missing required parameter: symbol"}

    intel = collect_symbol_intelligence(sym)
    earn = intel.get("earnings") or {}
    days = earn.get("days_to_earnings")
    verified = earn.get("earnings_verified")

    if days is not None and days <= 7:
        guardrail = "BLOCK_NEW_FULL_SIZE — Earnings within 7 days (binary event risk)"
    elif days is not None and days <= 21:
        guardrail = "CAUTION_HALF_SIZE — Earnings within 21 days (check sell-the-news rate)"
    elif days is None and verified is False:
        guardrail = "UNVERIFIED_EARNINGS_DATA — Could not verify upcoming earnings date; check manually before sizing"
    else:
        guardrail = "SAFE_WINDOW — No immediate earnings event trap"

    return {
        "symbol": sym,
        "guardrail_status": guardrail,
        "next_earnings_date": earn.get("next_earnings_date"),
        "days_to_earnings": days,
        "earnings_verified": verified,
        "earnings_source": earn.get("earnings_source"),
        "pre_earnings_runup_15d_pct": earn.get("pre_earnings_runup_15d_pct"),
        "priced_in_warning": earn.get("priced_in_warning"),
        "avg_abs_1d_move_pct": earn.get("avg_abs_1d_move_pct"),
        "drop_count_1d": earn.get("drop_count_1d"),
        "total_quarters_checked": earn.get("total_count"),
        "sell_the_news_count": earn.get("sell_the_news_count"),
        "summary": earn.get("summary_text"),
        "recent_quarters": intel.get("earnings_releases", []),
    }


def _handle_fifo_lots(args: dict[str, Any]) -> dict[str, Any]:
    from web.components.ai_analyst import collect_portfolio_intelligence, load_ai_memory

    sym_filter = _normalize_symbol(str(args.get("symbol", "")))
    port = collect_portfolio_intelligence()
    mem = load_ai_memory()
    profile = mem.get("user_profile", {})
    open_positions = port.get("open_positions", {})
    if sym_filter and sym_filter in open_positions:
        open_positions = {sym_filter: open_positions[sym_filter]}

    fifo_notes = [
        {
            "id": n.get("id"),
            "date": n.get("date"),
            "title": n.get("title"),
            "symbols": n.get("symbols", []),
            "content": n.get("content"),
        }
        for n in mem.get("memory_notes", [])
        if any(
            k in (str(n.get("title", "")) + " " + str(n.get("content", "")) + " " + " ".join(n.get("symbols", []))).lower()
            for k in ["fifo", "midas", "lot", sym_filter.lower() if sym_filter else "mu"]
        )
    ]

    return {
        "usdtry": port.get("usdtry"),
        "broker": profile.get("broker"),
        "lot_rule": profile.get("lot_rule"),
        "open_positions": open_positions,
        "fifo_notes": fifo_notes,
    }


def _handle_market_regime(_args: dict[str, Any]) -> dict[str, Any]:
    from web.components.investment_committee import get_market_regime_summary

    return get_market_regime_summary()


def _dispatch_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    with contextlib.redirect_stdout(sys.stderr):
        if name == "get_stock_quant_snapshot":
            return _handle_stock_quant_snapshot(arguments)
        if name == "check_earnings_catalyst":
            return _handle_earnings_catalyst(arguments)
        if name == "inspect_fifo_lots":
            return _handle_fifo_lots(arguments)
        if name == "get_market_regime":
            return _handle_market_regime(arguments)
    raise ValueError(f"Unknown tool: {name}")


def _send(payload: dict[str, Any]) -> None:
    line = json.dumps(payload, ensure_ascii=False, default=str)
    _REAL_STDOUT.write(line + "\n")
    _REAL_STDOUT.flush()


def _process_request(req: dict[str, Any]) -> None:
    req_id = req.get("id")
    method = req.get("method", "")
    params = req.get("params") or {}

    # Notifications have no id and expect no response.
    if req_id is None:
        return

    if method == "initialize":
        proto = params.get("protocolVersion") or "2024-11-05"
        _send({
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": proto,
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
                "instructions": SERVER_INSTRUCTIONS,
            },
        })
        return

    if method == "ping":
        _send({"jsonrpc": "2.0", "id": req_id, "result": {}})
        return

    if method == "tools/list":
        _send({"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}})
        return

    if method == "resources/list":
        _send({"jsonrpc": "2.0", "id": req_id, "result": {"resources": []}})
        return

    if method == "prompts/list":
        _send({"jsonrpc": "2.0", "id": req_id, "result": {"prompts": []}})
        return

    if method == "tools/call":
        tool_name = params.get("name", "")
        arguments = params.get("arguments") or {}
        try:
            data = _dispatch_tool(tool_name, arguments)
            _send({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=2, default=str)}],
                    "isError": False,
                },
            })
        except Exception as exc:
            _send({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"Tool execution error: {exc}"}],
                    "isError": True,
                },
            })
        return

    _send({
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    })


def main() -> None:
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(req, dict):
            _process_request(req)


if __name__ == "__main__":
    main()
