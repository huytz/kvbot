# KV bot

Telegram crypto signal bot. **Signals only, no orders**, no Binance API key. Times are UTC+7.

- **4h pullback** (default on, BTC/ETH/SOL): EMA200 trend + RSI(14) back through 40/60, 3×ATR trailing stop, no target.
- **15m Key Volume + SFP** (default off, BTCUSDT): no edge after fees in backtests.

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
| `kvbot --pullback` | open and closed 4h pullback positions |
| `kvbot --pullback-replay CSV` | backtest the 4h pullback on 15m candles |
| `kvbot --replay CSV` | backtest the 15m strategy (`--holdout 30` = tune/holdout split) |
| `kvbot --filters` | taken trades next to skipped setups, per filter |
| `kvbot --trend` / `--views` | current trend view / recorded views scored against price |
| `kvbot --chart PNG` / `--patterns PNG` | draw the chart / the stored chart patterns |
| `scripts/kvbotctl.sh start` | macOS service (`stop`, `restart`, `status`, `logs`) |
| `python -m unittest discover -s tests -t .` | tests |

Sample candles: `tests/data/sample_m15.csv`. Linux: `deploy/kvbot.service`.
Docker: `docker build -t kvbot . && docker run -d -v $PWD:/data kvbot`.

## Telegram commands
Answered only in the configured chat (`commands`, default on).

| Command | Answer |
|---|---|
| `/status`, `/help` | open positions, command list |
| `/list`, `/add STRK`, `/remove STRK` | show or change `pullback_symbols` in `config.json` |
| `/check STRK [1d\|1w]` | Elliott wave chart from the Claude CLI: count, expected and alternate path, spot buy zone, double bottom or cup and handle. 1d reads the last 999 spot candles; 1w reads the whole spot history on a log axis |

## Config
All keys and defaults: `DEFAULTS` in `src/kvbot/config.py`. The file is re-read every 15 minutes.

| Key | Meaning |
|---|---|
| `pullback`, `pullback_symbols` | the 4h strategy and its symbols, one position per symbol |
| `pullback_market` | its candles: `perp` (Binance USDT futures, default) or `spot` |
| `keyvolume` | `true` = also run the 15m strategy |
| `signal_only` | default on: Telegram gets only `[TRADE]` messages (entry, stop moved, closed), each as one 4h picture with the text as caption. `false` = trend, patterns and news are also sent, tagged `[CONTEXT]` |
| `chart` | `false` = no pictures |
| `language` | `en` (default) or `vi` |
| `healthcheck_url` | https address pinged after every good pass (e.g. healthchecks.io). Empty = off |
| `fee_maker_pct`, `fee_taker_pct`, `slippage_pct` | costs taken off every result in R (default 0 = gross) |
| `trend` | `down` / `up` / `unclear`, or `auto`: the Claude CLI gives an Elliott view of 1d and 4h and names chart patterns, which the bot scores and draws on 4h |
| `pattern_filter`, `pattern_min_score` | a confirmed pattern scoring at least 60 blocks 15m signals against it |
| `invalidation_4h_close` | a 4h close beyond it stops 15m signals; `null` = off |
| `events`, `events_source` | macro calendar (UTC), level 3 silences the bot from 60 min before to 60 min after; `claude` = looked up on the web |

## Good to know
- With `signal_only` on, the daily "running" line and the bot's errors go to the log only. Set
  `healthcheck_url` to learn that the bot died.
- Every pullback message is stored in the same database commit as its position and removed once
  Telegram accepts it, so an outage cannot lose a signal. Late ones are marked `resent, delayed`
  or `LATE by Nh`.
- Between 4h closes the stop is checked every minute on 1m candles.
- Code: `src/kvbot/` (`app.py` is the loop, `strategies/` holds the two strategies). A new
  strategy goes in `strategies/` and is called from `app.once`.

## Limits
Backtests 2019–2026 with futures taker fees: the 15m rules showed no edge on BTC, ETH or SOL; the
4h pullback made about +0.25 to +0.39R per trade on all three, ~35% wins, drawdowns up to 15R.
Past results do not predict future ones; web-searched news can be wrong. Not investment advice.
