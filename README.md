# KV bot

Telegram crypto signal bot with two strategies: Key Volume zones + Swing Failure Patterns on
BTCUSDT 15m (with-trend only), and an EMA200 + RSI pullback on 4h for BTC, ETH and SOL.
**Signals only, no orders.** No Binance API key. Times are UTC+7.

## Setup
```
python3 -m venv .venv && .venv/bin/pip install -e .
cp config.example.json config.json
.venv/bin/kvbot --telegram-test   # after putting the @BotFather token in config.json
```

## Run
| Command | What it does |
|---|---|
| `kvbot` | run forever, one pass after each 15m close |
| `kvbot --once` | one pass (cron) |
| `kvbot --replay tests/data/sample_m15.csv` | replay a CSV of 15m candles; prints R per trade, max drawdown, a tune/holdout split (`--holdout 30`) and what each filter's skipped setups would have made |
| `kvbot --pullback` | open and closed 4h pullback positions |
| `kvbot --pullback-replay tests/data/sample_m15.csv` | backtest the 4h pullback strategy on 15m candles aggregated to 4h (tune/holdout, long/short) |
| `kvbot --filters` | live journal: taken trades next to skipped setups followed as if taken, per filter |
| `kvbot --trend` | print the current trend view |
| `kvbot --chart out.png` | draw the chart |
| `kvbot --patterns out.png` | draw the chart patterns of the stored view on 4h candles |
| `kvbot --views` | score the recorded auto-trend views against price (also sent on Mondays) |
| `scripts/kvbotctl.sh start` | macOS background service (`stop`, `restart`, `status`, `logs`) |
| `python -m unittest discover -s tests -t .` | tests (or `pytest`) |

Linux: `deploy/kvbot.service` (systemd, venv in `/opt/kvbot/.venv`). Docker: `docker build -t kvbot . && docker run -d -v $PWD:/data kvbot`.

## Layout
```
src/kvbot/
  cli.py, app.py          command line, the running loop (one pass per 15m close)
  core.py, config.py      constants and helpers, config defaults and checks
  market.py, journal.py   Binance/CSV candles, SQLite journal and statistics
  telegram.py, claude.py  messages and outbox, calls to the local claude CLI
  trend.py, patterns.py   auto trend (Elliott view, swing view), chart patterns
  news.py                 macro calendar and quiet windows
  chart.py, render.py     chart data and matplotlib drawing
  strategies/             keyvolume.py (15m), pullback.py (4h)
tests/                    unit tests, data/sample_m15.csv
scripts/                  kvbotctl.sh (macOS launchd), start-kvbot.command
deploy/                   kvbot.service (systemd)
```
A new strategy goes in `src/kvbot/strategies/` and is called from `app.once`.

## Config
| Key | Meaning |
|---|---|
| `trend` | `down` / `up` / `unclear`, or `auto`: the local `claude` CLI gives an Elliott view of 1d and 4h, and names chart patterns (flags, pennants, head and shoulders, cup and handle, double tops, triangles, wedges); the bot scores every reading on price and volume rules, keeps the best and draws it on 4h with entry, stop and target computed from the candles |
| `pattern_filter`, `pattern_min_score` | a confirmed chart pattern scoring at least 60 blocks 15m signals against it (default on) |
| `pullback`, `pullback_symbols` | second strategy, 4h candles: EMA200 trend + RSI(14) pullback back through 40/60, stop beyond the last 6 candles + 0.5×ATR, trailed 3×ATR, no target; one position per symbol, signals only (default on, BTC/ETH/SOL) |
| `fee_maker_pct`, `fee_taker_pct`, `slippage_pct` | costs taken off every result in R: maker fee on the limit entry and TP, taker fee plus slippage on the stop (default 0 = gross R) |
| `invalidation_4h_close` | a 4h close beyond it stops signals; `null` = off |
| `events` | macro calendar (UTC); level 3 silences the bot from 60 min before to 60 min after |
| `events_source` | `claude`: calendar and published figures looked up on the web |
| `chart` | `false` = no chart images |
| `keyvolume` | `true` = also run the 15m Key Volume + SFP strategy (default off: no edge after fees) |
| `signal_only` | Telegram gets only `[TRADE]` messages: one per LONG or SHORT signal, with the setup, the trend view, the chart pattern and coming level-3 news as its explanation, then its stop moves and close (default on). An entry is sent as one picture message: a dark 4h chart with the long/short box (risk to the stop in red, a 2R reward guide in green), EMA200, volume and RSI, with the text as its caption. Stop moves and closes carry the same picture, with the box drawn from the entry candle, the current and first stop and the exit. `false` = trend, pattern and news are also sent on their own, tagged `[CONTEXT]`, with charts |

| `pullback_market` | candles of the 4h strategy: `perp` (Binance USDT futures, default) or `spot` |
| `language` | `en` (default) or `vi`: language of signal texts, command answers, chart labels and the Claude analysis; the `[TRADE] LONG/SHORT …` headline stays as it is |
| `commands` | answer `/status`, `/help`, `/list`, `/add STRK`, `/remove STRK` and `/check STRK` (an Elliott wave count chart of any symbol on 1d, or 1w with `/check STRK 1w`, which reads the whole spot history and draws it on a log price axis; with the expected path ahead, an alternate, a long-term spot buy zone, and a double bottom or cup and handle when the candles pass fixed rules; the count comes from the Claude CLI) sent from the configured chat (default on); add/remove rewrite `pullback_symbols` in `config.json` |
| `healthcheck_url` | https address pinged after every good pass, e.g. a healthchecks.io check: it alerts when the bot stops pinging. Empty = off |

With `signal_only` on, the daily "running" line and the bot's own errors go to the log only, so
set `healthcheck_url` to learn that the bot died, and use `/status` to see what is open.

Delivery: every 4h pullback message is written to the outbox in the same database commit as the
position and removed once Telegram accepted it, so a crash or an outage cannot lose a signal; a
message that goes out later is marked `resent, delayed`. An entry found while catching up on
missed candles is marked `LATE by Nh`. Between 4h closes the stop is checked every minute on 1m candles.

All keys and defaults: `DEFAULTS` in `src/kvbot/config.py`. The file is re-read every 15 minutes.

## Limits
Backtests (2019–2026, futures taker fees assumed): the 15m Key Volume + SFP rules showed no edge
after fees on BTC, ETH or SOL; the 4h pullback made about +0.25 to +0.39R per trade on all three,
with ~35% wins and drawdowns up to 15R. The trend in replays is the swing view, not Claude. Past
results do not predict future ones; web-searched news can be wrong. Not investment advice.
