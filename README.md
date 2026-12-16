# KV bot

Telegram signal bot for BTCUSDT 15m: Key Volume zones + Swing Failure Patterns, with-trend only.
**Signals only, no orders.** No Binance API key. Times are UTC+7.

## Setup
```
cp config.example.json config.json
pip install -r requirements.txt
python kvbot.py --telegram-test   # after putting the @BotFather token in config.json
```

## Run
| Command | What it does |
|---|---|
| `python kvbot.py` | run forever, one pass after each 15m close |
| `python kvbot.py --once` | one pass (cron) |
| `python kvbot.py --replay sample_m15.csv` | replay a CSV of 15m candles; prints R per trade, max drawdown, a tune/holdout split (`--holdout 30`) and what each filter's skipped setups would have made |
| `python kvbot.py --pullback` | open and closed 4h pullback positions |
| `python kvbot.py --pullback-replay sample_m15.csv` | backtest the 4h pullback strategy on 15m candles aggregated to 4h (tune/holdout, long/short) |
| `python kvbot.py --filters` | live journal: taken trades next to skipped setups followed as if taken, per filter |
| `python kvbot.py --trend` | print the current trend view |
| `python kvbot.py --chart out.png` | draw the chart |
| `python kvbot.py --patterns out.png` | draw the chart patterns of the stored view on 4h candles |
| `python kvbot.py --views` | score the recorded auto-trend views against price (also sent on Mondays) |
| `./kvbotctl.sh start` | macOS background service (`stop`, `restart`, `status`, `logs`) |
| `python3 -m unittest test_kvbot` | tests |

Linux: `kvbot.service` (systemd). Docker: `docker build -t kvbot . && docker run -d -v $PWD:/data kvbot`.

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

All keys and defaults: `DEFAULTS` in `kvbot.py`. The file is re-read every 15 minutes.

## Limits
Unproven strategy: a 62-day replay gave +4.0R (trend down), −8.0R (up), −2.0R (auto), and most
signals never filled. Web-searched news can be wrong. Not investment advice.
