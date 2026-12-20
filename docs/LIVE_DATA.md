# Live crypto prices

The engine normally reads a simulated feed. `scripts/live_feed.py` replaces the simulator with real BTC or ETH
trades from a public exchange websocket. It sends the same UDP multicast packets (feed A on `--port`, feed B on
`--port + 1`, identical sequence numbers), so the engine, the website and the tests are unchanged.

## Run it

```bash
python3 -m backend --no-sim --port 8080       # terminal 1: backend, no simulator
python3 scripts/live_feed.py --asset btc      # terminal 2: Binance BTC/USDT
python3 scripts/live_feed.py --asset eth --source coinbase
```

If you run the backend on another port, pass the matching feed port: the backend uses
`30001 + (port - 8080)`, and `--port` on the adapter must equal it (or start the backend with `--feed-port`).

Use `--rebase 40` if you keep the default book (one put at strike 40): the price is scaled so the first trade maps
to 40 and later moves keep their percentage size. Without it, set the book strikes near the real price on the
Configuration page (BTC near 90,000 would make a strike-40 put worthless).

## What is real

| Input to the engine | Source | Real market quote? |
|---|---|---|
| spot | last traded price (rebased if `--rebase`) | yes (a trade, not a mid or a quote) |
| volatility | realised, from one-second returns (EWMA, half-life 10 min), refreshed every 60 s, rounded to 0.01 | no: it is an estimate, not implied volatility |
| rate | constant from `--rate` (default 0.05) | no |

Volatility is refreshed once a minute on purpose: the engine marks its risk stale when volatility changes, so a
value that moved on every tick would keep it permanently stale. Until 120 seconds of data exist, `--vol-init` is used.

The engine calls a feed silent after 500 ms without a packet, but a real market can be quiet for longer than that.
So while the last trade is still fresh, the adapter repeats the last traded price every `--heartbeat-ms` (default
250, new sequence number, same price). The status line counts these as `repeats`, and the website's "market updates"
counters include them, so they can be higher than the exchange's trade rate. `--heartbeat-ms 0` turns this off, and
then a quiet market makes the engine report "BOTH feeds silent" and flip back and forth.

If no trade arrives for `--stale-seconds` (default 5), nothing is sent and the engine reports a silent feed. The
adapter never invents prices. It reconnects with backoff (1 s up to 30 s) and keeps its sequence numbers rising
across restarts (they start at the current time in milliseconds), so the engine does not discard a restarted feed;
the jump is counted as one very large gap. If you restart only the adapter while the engine keeps running, the
Market feed page shows a gap count in the millions (the milliseconds since the previous run). That is an artefact of
the restart, not missing data: use Restart engine on the Configuration page (or restart the backend before the adapter)
to reset the counters.

## Limits (say these in an interview)

* Latency is the internet plus a Python process. It says nothing about the engine, and it is not an HFT feed.
* Crypto trades around the clock, so volatility is annualised with 365 days.
* A Bermudan put on BTC is an exercise, not a traded product. The point is a real, moving input.
* Exchange terms apply to the public data. Binance blocks some countries (including the US); use `--source coinbase` there.

## Tested, and not tested

Tested (`backend/tests/test_live_feed.py`, 19 tests, no internet): message parsing, the packet layout, volatility
estimate recovering a known value, websocket framing (RFC 6455 key example, ping/pong, fragments, long and
oversized frames, pings between fragments, bad handshake), and fake exchange to multicast packets on both feeds, including repeats in a quiet market and silence after the stale window.
Also checked by hand: the real C++ engine received the packets from a mock exchange built on the separate
`websockets` library, with zero gaps, and recovered after the mock was killed and restarted.

Not tested: a connection to the real Binance or Coinbase servers (the development sandbox cannot reach them), TLS
against those hosts, and the exact message formats beyond what their public documentation describes. If a source
changes its format, `parse_price` returns nothing and the adapter sends nothing; the status line shows
`trades: 0`.
