---
layout: default
title: "Backtesting Trading Strategies"
grand_parent: English
parent: Skill Guides
nav_order: 11
lang_peer: /ja/skills/backtesting-trading-strategies/
permalink: /en/skills/backtesting-trading-strategies/
generated: true
---

# Backtesting Trading Strategies
{: .no_toc }

Backtest crypto and traditional trading strategies against historical data.
Calculates performance metrics (Sharpe, Sortino, max drawdown), generates equity curves,
and optimizes strategy parameters. Use when user wants to test a trading strategy,
validate signals, or compare approaches.
Trigger with phrases like "backtest strategy", "test trading strategy", "historical performance",
"simulate trades", "optimize parameters", or "validate signals".

{: .fs-6 .fw-300 }

<span class="badge badge-free">No API</span>

[Download Skill Package (.skill)](https://github.com/tradermonty/claude-trading-skills/raw/main/skill-packages/backtesting-trading-strategies.skill){: .btn .btn-primary .fs-5 .mb-4 .mb-md-0 .mr-2 }
[View Source on GitHub](https://github.com/tradermonty/claude-trading-skills/tree/main/skills/backtesting-trading-strategies){: .btn .fs-5 .mb-4 .mb-md-0 }

<details open markdown="block">
  <summary>Table of Contents</summary>
  {: .text-delta }
- TOC
{:toc}
</details>

---

## 1. Overview

Simulate trading strategies against historical data. Results describe a historical simulation, not expected future performance. The framework includes 8 built-in strategies, the metrics listed below, and parameter optimization.

**Key Features:**

- 8 pre-built trading strategies (SMA, EMA, RSI, MACD, Bollinger, Breakout, Mean Reversion, Momentum)
- Performance metrics (Sharpe, Sortino, Calmar, VaR, max drawdown)
- Parameter grid search optimization
- Equity curve visualization
- Trade-by-trade analysis

---

## 2. Prerequisites

Before invoking this skill, the user installs the required dependencies in the
Python environment used for the simulation:

```bash
set -euo pipefail
pip install -r ${CLAUDE_SKILL_DIR}/requirements.txt
```

`pyyaml` (settings overrides) and `matplotlib` (equity chart PNG) are optional;
the scripts fall back to built-in defaults and skip the chart without them.
No API key is needed: data comes from Yahoo Finance via `yfinance`, or from the
free CoinGecko API with `fetch_data.py --source coingecko`.

---

## 3. Quick Start

Invoke this skill by describing your analysis needs to Claude.

---

## 4. Workflow

See the skill's SKILL.md for the complete workflow.

---

## 5. Resources

**References:**

- `skills/backtesting-trading-strategies/references/errors.md`
- `skills/backtesting-trading-strategies/references/examples.md`
- `skills/backtesting-trading-strategies/references/implementation.md`

**Scripts:**

- `skills/backtesting-trading-strategies/scripts/backtest.py`
- `skills/backtesting-trading-strategies/scripts/fetch_data.py`
- `skills/backtesting-trading-strategies/scripts/metrics.py`
- `skills/backtesting-trading-strategies/scripts/optimize.py`
- `skills/backtesting-trading-strategies/scripts/strategies.py`
