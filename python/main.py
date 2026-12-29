"""Spot momentum and bounded activity rotation; stdlib only, live execution only."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, ROUND_DOWN
import fcntl
import json
import math
import os
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

SYMBOLS = ("BTC-USD", "ETH-USD", "SOL-USD")
USER_AGENT = "predicted-crypto-week-02-starter"
STATE_PATH = Path(__file__).resolve().parents[2] / "predicted-crypto-week-02-state.json"
BACKOFF = (300, 900, 2700)
CAP = Decimal("0.03")
CLIP = Decimal("25")
ZERO = Decimal("0")


def log(message: str) -> None:
    print(f"[{datetime.now(timezone.utc).isoformat()}] {message}", flush=True)


def number(value) -> Decimal:
    result = Decimal(str(value))
    if not result.is_finite():
        raise ValueError("Non-finite account value")
    return result


def qty_text(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.00000001"), rounding=ROUND_DOWN), "f")


class HttpFailure(RuntimeError):
    def __init__(self, status: int, endpoint: str, body: str):
        self.status = status
        self.endpoint = endpoint
        super().__init__(f"HTTP {status} {endpoint}: {body[:300]}")


class Bot:
    def __init__(self):
        self.key = os.environ.get("CT_API_KEY", "").strip()
        self.commit = os.environ.get("RACE_COMMIT8", "").strip().lower()
        if not self.key:
            raise ValueError("CT_API_KEY is required from the environment")
        if not re.fullmatch(r"[0-9a-f]{8}", self.commit):
            raise ValueError("RACE_COMMIT8 must contain exactly eight hex characters")
        self.base = (os.environ.get("PREDICTED_API_URL", "").strip()
                     or os.environ.get("CT_API_URL", "").strip()
                     or "https://api.predicted.gg").rstrip("/")
        self.poll = max(300, int(os.environ.get("POLL_INTERVAL_SEC", "300")))
        self.offset = max(0, int(os.environ.get("POLL_OFFSET_SEC", "0")))
        # One writer per state file. Retain the open descriptor for the process lifetime.
        self.lock = STATE_PATH.with_suffix(".lock").open("a")
        fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.state = self.load_state()
        self.state["seq"] = max(int(self.state["seq"]), time.time_ns())
        self.save()

    def load_state(self):
        fresh = {"version": 1, "history": {}, "blacklist": {},
                 "seq": 0, "rotation": 0, "rate_level": 0,
                 "backoff_until": 0, "next_tick": 0}
        try:
            state = json.loads(STATE_PATH.read_text())
            if not isinstance(state, dict) or state.get("version") != 1:
                raise ValueError("Unsupported state format")
            for field in ("seq", "rotation", "rate_level"):
                if type(state[field]) is not int or state[field] < 0:
                    raise ValueError("Invalid state counter")
            for field in ("backoff_until", "next_tick"):
                if not math.isfinite(float(state[field])) or number(state[field]) < 0:
                    raise ValueError("Invalid state deadline")
                state[field] = float(state[field])
            if not isinstance(state["history"], dict) or not isinstance(state["blacklist"], dict):
                raise ValueError("Invalid state mappings")
            for deadline in state["blacklist"].values():
                if type(deadline) not in (int, float) or not math.isfinite(deadline) or deadline < 0:
                    raise ValueError("Invalid blacklist deadline")
            for history in state["history"].values():
                if not isinstance(history, list) or len(history) > 32:
                    raise ValueError("Invalid price history")
                previous = -1
                for sample in history:
                    if not isinstance(sample, list) or len(sample) != 2:
                        raise ValueError("Invalid price sample")
                    stamp, price = sample
                    if (type(stamp) not in (int, float) or type(price) not in (int, float)
                            or not math.isfinite(stamp) or not math.isfinite(price)
                            or stamp < previous or price <= 0):
                        raise ValueError("Invalid price sample")
                    previous = stamp
            return state
        except FileNotFoundError:
            return fresh
        except (OSError, UnicodeError, ValueError, TypeError, KeyError, ArithmeticError):
            # Lost safeguards must not immediately enable buys after recovery.
            now = time.time()
            fresh.update(blacklist={symbol: now + 6 * 3600 for symbol in SYMBOLS},
                         rate_level=len(BACKOFF) - 1,
                         backoff_until=now + BACKOFF[-1], next_tick=now + self.poll)
            log("Invalid/unreadable state; reset history, applying 45m backoff and 6h buy blacklist")
            return fresh

    def save(self):
        temporary = STATE_PATH.with_suffix(".tmp")
        with temporary.open("w") as stream:
            json.dump(self.state, stream, allow_nan=False, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, STATE_PATH)

    def request(self, url: str, endpoint: str, payload=None, authenticated=False):
        headers = {"Accept": "application/json", "User-Agent": USER_AGENT,
                   "Content-Type": "application/json"}
        if authenticated:
            headers["Authorization"] = f"Bearer {self.key}"
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = Request(url, data=data, method="GET" if data is None else "POST",
                          headers=headers)
        try:
            with urlopen(request, timeout=30 if authenticated else 15) as response:
                return json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            # Do not log request headers or credentials, including an echoed key.
            body = exc.read(2048).decode("utf-8", errors="replace")
            body = " ".join(body.replace(self.key, "[redacted]").split())
            if exc.code == 429:
                level = min(int(self.state["rate_level"]), len(BACKOFF) - 1)
                delay = BACKOFF[level]
                self.state["rate_level"] = min(level + 1, len(BACKOFF) - 1)
                self.state["backoff_until"] = time.time() + delay
                self.save()
                log(f"HTTP 429 endpoint={endpoint}; persisted backoff={delay}s")
            raise HttpFailure(exc.code, endpoint, body) from None

    def api(self, path, payload=None):
        return self.request(self.base + path, path, payload, authenticated=True)

    def prices(self):
        query = ",".join(symbol.replace("-", "/") for symbol in SYMBOLS)
        doc = self.request(
            f"https://api.kraken.com/0/public/Ticker?assetVersion=1&pair={query}",
            "Kraken /0/public/Ticker")
        if doc.get("error") or not doc.get("result"):
            raise RuntimeError(f"Kraken error: {str(doc.get('error'))[:200]}")
        prices = {}
        for symbol in SYMBOLS:
            try:
                ticker = doc["result"].get(symbol.replace("-", "/"))
                ask, bid = number(ticker["a"][0]), number(ticker["b"][0])
                if ask <= 0 or bid <= 0:
                    raise ValueError("Non-positive quote")
                price = (ask + bid) / 2
                if not math.isfinite(float(price)):
                    raise ValueError("Unrepresentable price")
                history = self.state["history"].get(symbol, [])
                if history and abs(price / number(history[-1][1]) - 1) > Decimal("0.20"):
                    raise ValueError("Price jumped more than 20%")
            except (AttributeError, KeyError, IndexError, TypeError, ValueError, ArithmeticError):
                log(f"{symbol} skipped: missing, invalid, or >20% changed Kraken price")
                continue
            prices[symbol] = price
        return prices

    def snapshot(self, prices):
        account = self.api("/v1/account")
        equity = number(account.get("equity") or 0)
        if equity <= 0:
            raise ValueError("Account equity must be positive")
        positions = {}
        known_value = ZERO
        can_value_all = True
        for item in self.api("/v1/positions").get("items", []):
            symbol = str(item["symbol"])
            quantity = number(item.get("qty") or 0)
            if quantity < 0:
                raise ValueError("Unexpected short position; tick stopped")
            positions[symbol] = positions.get(symbol, ZERO) + quantity
            if quantity:
                if symbol in prices:
                    known_value += quantity * prices[symbol]
                else:
                    can_value_all = False
        # Fully funded spot only; never rely on margin buying power.
        cash = max(ZERO, equity - known_value) if can_value_all else ZERO
        if account.get("cash") is not None:
            cash = min(cash, max(ZERO, number(account["cash"])))
        return equity, positions, cash

    def order(self, symbol, side, amount, rejected, reason):
        if symbol in rejected:
            return False
        if side == "buy" and self.state["blacklist"].get(symbol, 0) > time.time():
            return False
        self.state["seq"] += 1
        # Persist before sending, including when a response is lost.
        self.save()
        order = {"client_order_id": f"mf1.{self.commit}.{self.state['seq']}",
                 "symbol": symbol, "asset_class": "crypto", "side": side,
                 "type": "market", "time_in_force": "gtc"}
        order["notional" if side == "buy" else "qty"] = amount
        try:
            accepted = self.api("/v1/orders", order)
        except HttpFailure as exc:
            if exc.status == 429:
                raise  # Ends the entire tick; no other endpoint or order retry.
            if 400 <= exc.status < 500:
                self.state["blacklist"][symbol] = time.time() + 6 * 3600
                rejected.add(symbol)
                self.save()
                log(f"{symbol} buys blacklisted 6h; {exc}")
                return False
            raise
        info = accepted.get("order") or {}
        receipt = accepted.get("receipt") or {}
        log(f"{reason} {side} {symbol} amount={amount} "
            f"id={order['client_order_id']} order={receipt.get('order_id') or info.get('id', '')} "
            f"status={info.get('status', 'accepted')}")
        return True

    def tick(self):
        prices = self.prices()
        now = time.time()
        positive = {}
        for symbol, price in prices.items():
            history = self.state["history"].setdefault(symbol, [])
            if history and now - history[-1][0] > 4 * self.poll:
                history.clear()
            history.append([now, float(price)])
            del history[:-32]
            # Four-point fast mean above twelve-point slow mean: positive short momentum.
            positive[symbol] = (len(history) >= 12 and
                                sum(p[1] for p in history[-4:]) / 4 >
                                sum(p[1] for p in history[-12:]) / 12)
        self.save()
        rejected = set()
        for symbol in SYMBOLS:
            if symbol not in prices:
                continue
            equity, positions, cash = self.snapshot(prices)
            held = positions.get(symbol, ZERO)
            target = equity * CAP if positive[symbol] else ZERO
            delta = target - held * prices[symbol]
            if delta >= 1:
                amount = min(CLIP, delta, cash).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
                if amount >= 1:
                    self.order(symbol, "buy", format(amount, "f"), rejected, "momentum")
            elif delta <= -1 and held > 0:
                quantity = min(held, CLIP / prices[symbol], -delta / prices[symbol])
                text = qty_text(quantity)
                if number(text) > 0:
                    self.order(symbol, "sell", text, rejected, "momentum")

        # One accepted activity order at most; try each candidate only once on refusal.
        # Prefer selling $25 of confirmed holdings, otherwise buy within the 3% cap.
        start = int(self.state["rotation"]) % len(SYMBOLS)
        self.state["rotation"] = (start + 1) % len(SYMBOLS)
        self.save()
        for index in range(len(SYMBOLS)):
            symbol = SYMBOLS[(start + index) % len(SYMBOLS)]
            if symbol not in prices or symbol in rejected:
                continue
            equity, positions, cash = self.snapshot(prices)
            held = positions.get(symbol, ZERO)
            value = held * prices[symbol]
            if value >= CLIP:
                side, amount = "sell", qty_text(min(held, CLIP / prices[symbol]))
            elif (cash >= CLIP and equity * CAP - value >= CLIP and
                  self.state["blacklist"].get(symbol, 0) <= time.time()):
                side, amount = "buy", "25.00"
            else:
                continue
            if self.order(symbol, side, amount, rejected, "activity"):
                break
        else:
            log("Activity skipped: no eligible $25 spot order within holdings/cash/cap limits")
        self.state["rate_level"] = 0
        self.state["backoff_until"] = 0
        self.save()
        log("Tick complete")

    def run(self):
        log(f"Starting spot bot symbols={','.join(SYMBOLS)} poll={self.poll}s "
            f"offset={self.offset}s commit={self.commit} state={STATE_PATH}")
        ready = time.time() + self.offset
        while True:
            deadline = max(ready, self.state["next_tick"], self.state["backoff_until"])
            delay = deadline - time.time()
            if delay > 0:
                time.sleep(min(delay, 60))
                continue
            # Preserve cadence across a restart, including failed/ambiguous requests.
            self.state["next_tick"] = time.time() + self.poll
            self.save()
            try:
                self.tick()
            except Exception as exc:
                message = str(exc).replace(self.key, "[redacted]")
                log(f"Tick stopped: {type(exc).__name__}: {message[:400]}")
            ready = time.time() + self.poll
            if os.environ.get("ONCE") == "1":
                return


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(line_buffering=True, write_through=True)
    try:
        Bot().run()
    except KeyboardInterrupt:
        log("Stopped")
    except Exception as exc:
        # Startup errors contain no credential values.
        log(f"Startup failed: {type(exc).__name__}: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
