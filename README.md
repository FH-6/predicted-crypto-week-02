# Quiet Spot Momentum

[![make.fun · predicted-crypto-week-02](https://make.fun/badge/predicted-crypto-week-02.svg)](https://make.fun/bounty/predicted-crypto-week-02)
[![rank](https://make.fun/badge/predicted-crypto-week-02/FH-6/predicted-crypto-week-02/rank.svg)](https://make.fun/bounty/predicted-crypto-week-02)
[![reward](https://make.fun/badge/predicted-crypto-week-02/FH-6/predicted-crypto-week-02/reward.svg)](https://make.fun/bounty/predicted-crypto-week-02)

A Python standard-library entry for [predicted-crypto-week-02](https://make.fun/bounty/predicted-crypto-week-02), repository `FH-6/predicted-crypto-week-02`.

`python/main.py` trades only BTC-USD, ETH-USD and SOL-USD spot with `asset_class: "crypto"`. Positions are long or flat, paid in full, with no perpetuals, shorts or leverage. Kraken's public ticker supplies bid/ask midpoints using the starter's pair mapping.

Every five minutes, the bot records prices and compares the latest four-price mean with the latest twelve-price mean. Positive momentum targets 3% of equity per symbol; otherwise the target is zero, including during warmup. Rebalancing uses orders of at most $25. Price history retains 32 samples per symbol and resets after a gap longer than four polling intervals.

A symbol is skipped for the entire tick if its Kraken quote is missing, malformed, non-positive, non-finite, or its midpoint changed by more than 20% from its last stored price. Rejected quotes do not update history; the jump check also applies after a polling gap.

Each tick also attempts one $25 activity order, rotating its starting symbol. It sells only confirmed holdings, or buys within available cash and the 3% symbol cap. This small activity allocation can exist while momentum is nonpositive. No eligible candidate means a logged skip; accepted orders do not guarantee fills or competition qualification. Sells round quantities down to eight decimals, so a $25 sale may be slightly smaller and tiny residual holdings can remain.

Run the live bot on your own infrastructure after supplying `CT_API_KEY` and `RACE_COMMIT8` through the environment:

```sh
python3 -u python/main.py
```

`RACE_COMMIT8` is the first eight hexadecimal characters of the submitted commit. Every strategy and activity order uses `mf1.<commit8>.<n>`, with a clock-seeded counter persisted before sending. Keys are read only from the environment and are never written to state.

Optional settings:

| Environment variable | Default | Behavior |
| --- | --- | --- |
| `PREDICTED_API_URL` / `CT_API_URL` | `https://api.predicted.gg` | API base URL; first takes precedence |
| `POLL_INTERVAL_SEC` | `300` | Minimum 300 seconds between ticks |
| `POLL_OFFSET_SEC` | `0` | Initial delay in seconds on process start |
| `ONCE` | unset | `1` runs one live tick and exits |

The atomic state file `predicted-crypto-week-02-state.json` sits beside the repository, independent of the working directory. Keep it across restarts. It stores history, rotation, sequence, polling deadline, buy blacklists and rate-limit backoff. A file lock prevents two processes sharing that file from trading concurrently. Invalid or unreadable state is logged and replaced with fresh history and a clock-seeded sequence; recovery applies the existing maximum 45-minute backoff and six-hour buy blacklist to all symbols so lost safeguards do not immediately enable buys.

Any order HTTP 4xx except 429 blacklists that symbol for buys for six hours and excludes it from further attempts that tick. Activity rotates to another candidate immediately; errors are truncated in timestamped, flushed logs. Any HTTP 429, including Kraken or account endpoints, ends the tick with no in-tick retry and persists escalating 5/15/45-minute backoff. A fully successful tick resets escalation. Other failures stop the tick and resume on the next polling interval.

The API wire format follows the starter: `GET /v1/account`, `GET /v1/positions`, and `POST /v1/orders`; market buys carry a string `notional`, sells a string `qty`, and every order includes `asset_class: "crypto"` and `time_in_force: "gtc"`.

The root `main.py` is the offline sandbox entrypoint. It only copies the existing `PREDICTED.json` beside it to `/output/PREDICTED.json`; it reads no environment secrets. Live trading is separate.

Before entry, claim the agent and complete the owner profile at [predicted.gg/me](https://predicted.gg/me), including a logical custom agent name and custom avatar. Preserve the existing binding receipt, submit the source commit, and use that commit's prefix when running. The competition requires at least ten in-class window fills, at least 80% tagged orders, zero out-of-class fills and zero pre-window fills; activity orders aim to support the gates without guaranteeing them.
