# External skills: TradingView Data API (hypier/tradingview-skills)

This guide points to a third-party skill collection that is **not bundled in this
repository**. Install it yourself from the author's repository.

- Source: <https://github.com/hypier/tradingview-skills>
- Reviewed at commit `f14c507` (2026-12-13)

## Why the skills are not copied here

The source repository has **no license file**, so all rights stay with its author.
This repository is public and MIT-licensed; copying the files here would
re-publish them under MIT without permission. Install them for your own use from
the source instead. If the author adds an open-source license later, they can be
imported under `skills/` like any other skill.

## Paid third-party service required

The live-data skills call the **TradingView Data API at tradingviewapi.com**, a
third-party commercial service. It is not run by TradingView Inc. Access is one of:

| Access path | What you need |
|-------------|---------------|
| Hosted MCP (`tradingview_*` tools) | Account at <https://console.tvapis.com/start>; plan Basic (testing) or Ultra / Mega. The Pro plan does **not** include MCP |
| `tvapi` CLI (Console REST) | Node.js 22+, `npm install -g @tradingviewapi/cli`, then `tvapi login` or `TRADINGVIEW_API_KEY` |
| RapidAPI REST | `RAPIDAPI_KEY` for the "tradingview-data1" RapidAPI listing (billed separately from Console) |

## The four skills

| Skill | Use it for | Data access | Recommendation |
|-------|------------|-------------|----------------|
| `tradingview-quantitative` | Screening, multi-timeframe technicals, event studies, portfolio risk, signal validation | Hosted MCP; `tvapi` fallback for portfolio risk and screening | Install |
| `equity-research-analyst` | Initiation reports, earnings previews and notes, catalyst calendars, sector overviews | Hosted MCP; `tvapi` fallback for earnings previews only | Install |
| `tradingview-api-integration` | Querying the API directly: quotes, OHLCV, options, ETFs, financials, screeners, calendars, news | Hosted MCP, `tvapi`, or bundled `scripts/tv_api.py` (Console or RapidAPI key) | Install if you want raw data or to build on the API |
| `tradingview-openclaw` | Analysis frameworks for the OpenClaw agent, no live data | None | Skip: written for OpenClaw and overlaps `tradingview-quantitative` |

## Install

With the `skills` CLI (installs one package per command):

```bash
npx skills add hypier/tradingview-skills/tradingview-quantitative
npx skills add hypier/tradingview-skills/equity-research-analyst
npx skills add hypier/tradingview-skills/tradingview-api-integration
```

Or manually for Claude Code:

```bash
git clone --depth 1 https://github.com/hypier/tradingview-skills /tmp/tradingview-skills
mkdir -p ~/.claude/skills
cp -R /tmp/tradingview-skills/tradingview-quantitative ~/.claude/skills/
```

Then connect the hosted MCP server in Claude Code and sign in when the browser opens:

```bash
claude mcp add --transport http tradingview https://mcp.tradingviewapi.com/mcp
```

Restart the session after installing.

## Security review (2026-12-14)

- `tradingview-api-integration/scripts/tv_api.py`: standard-library HTTP client. Sends
  the API key only to the API host. `--save-key` writes the key to `.api-key` inside the
  skill folder with mode 600; never commit that file. Setting `TRADINGVIEW_API_BASE`
  redirects requests (and the key) to another host, so leave it unset.
- `tradingview-quantitative/scripts/render_research_board.py`: renders a local JSON file
  to an HTML report. No network access.
- No skill places orders, touches wallets or brokers, or runs shell commands. Re-check
  the scripts after updating, because the source can change.

## How they fit with this repository

These skills read market data and write research; they do not execute trades. Feed
their output into the existing pipeline the same way as other screeners, for example
`position-sizer` for sizing and `trader-memory-core` for the thesis journal.
