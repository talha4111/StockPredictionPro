# Installing `StockPredictionPro` MCP Server (Agent & One-Click Guide)

This document provides step-by-step instructions for **Cline** and other MCP-compatible coding agents to install and configure the `stockpredictionpro-quant` local `stdio` MCP server.

## Safety & Scope

- **Strictly Read-Only Telemetry:** All 4 tools carry `readOnlyHint: true`, `destructiveHint: false`, and `idempotentHint: true`.
- **No Trade Execution or Wallet Access:** This MCP server never places live orders, never accesses brokerage/exchange API keys, and never touches cryptocurrency wallets.
- **No API Keys Required:** Works out of the box using public market feeds (`yfinance`, Google News RSS) and local JSON/SQLite state. If no local portfolio ledger is present, `inspect_fifo_lots` falls back cleanly with empty/default holdings.

---

## Step 1: Clone & Install Dependencies

Choose a clean installation path (for example `~/mcp-servers/StockPredictionPro` on macOS/Linux or `%USERPROFILE%\mcp-servers\StockPredictionPro` on Windows):

### macOS / Linux

```bash
git clone https://github.com/talha4111/StockPredictionPro.git
cd StockPredictionPro
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

### Windows (PowerShell)

```powershell
git clone https://github.com/talha4111/StockPredictionPro.git
cd StockPredictionPro
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install --upgrade pip
pip install -r requirements.txt
```

---

## Step 2: Verify JSON-RPC Handshake (`tools/list`)

Run a quick check to confirm `mcp_server.py` initializes cleanly and outputs valid JSON-RPC lines on `stdout`:

```bash
python -c "import json, subprocess, sys; reqs = '\n'.join([json.dumps({'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-03-26'}}), json.dumps({'jsonrpc':'2.0','id':2,'method':'tools/list','params':{}})]) + '\n'; p = subprocess.run([sys.executable, 'mcp_server.py'], input=reqs, text=True, capture_output=True, timeout=15); print(p.stdout)"
```

Expected: `serverInfo.name == "stockpredictionpro-quant"` and 4 tools returned (`get_stock_quant_snapshot`, `check_earnings_catalyst`, `inspect_fifo_lots`, `get_market_regime`).

---

## Step 3: Register in Cline (`cline_mcp_settings.json`)

Add the following entry to Cline's MCP settings JSON, replacing `/absolute/path/to/...` with the actual absolute paths from Step 1:

### macOS / Linux

```json
{
  "mcpServers": {
    "stockpredictionpro": {
      "command": "/absolute/path/to/StockPredictionPro/.venv/bin/python",
      "args": [
        "/absolute/path/to/StockPredictionPro/mcp_server.py"
      ],
      "disabled": false,
      "autoApprove": [
        "get_stock_quant_snapshot",
        "check_earnings_catalyst",
        "inspect_fifo_lots",
        "get_market_regime"
      ]
    }
  }
}
```

### Windows

```json
{
  "mcpServers": {
    "stockpredictionpro": {
      "command": "C:\\absolute\\path\\to\\StockPredictionPro\\.venv\\Scripts\\python.exe",
      "args": [
        "C:\\absolute\\path\\to\\StockPredictionPro\\mcp_server.py"
      ],
      "disabled": false,
      "autoApprove": [
        "get_stock_quant_snapshot",
        "check_earnings_catalyst",
        "inspect_fifo_lots",
        "get_market_regime"
      ]
    }
  }
}
```

---

## Exposed Tools & Example Prompts

| Tool | Description |
| :--- | :--- |
| `get_stock_quant_snapshot` | Live quote, `RSI14`, `SMA20/50/200`, Dip-Hunter Zone 1/Zone 2/Stop/Targets, 15-day Triple-Barrier ML probabilities, news shock veto, and 6-layer `unified_verdict` for US or BIST (`.IS`) tickers. |
| `check_earnings_catalyst` | Days to next earnings, 15-day runup, and historical 8-quarter post-earnings sell-the-news risk guardrail. |
| `inspect_fifo_lots` | Per-lot FIFO cost basis and dual-currency (USD/TRY) unrealized PnL breakdown. |
| `get_market_regime` | Macro risk posture (`SPY`, `SMH`, `VIX`, US 10Y Yield) with explicit sizing rules (`KRIZ_YUKSEK_RISK` when `VIX >= 25`). |

### Example Test Prompt

> *"Use stockpredictionpro tools to check MU and COHR: inspect current market regime, run triple barrier probabilities, check upcoming earnings catalyst guardrails, and explain any conflict between stock-level signals and macro regime."*

See [`docs/workbuddy_mu_walkthrough.md`](docs/workbuddy_mu_walkthrough.md) for a real-world walkthrough of resolving conflicting tool outputs.
