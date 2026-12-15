"""SQLite trade journal: signals, orders, open/closed trades, equity, events."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from autotrader.positions import ManagedPosition

SCHEMA = """
CREATE TABLE IF NOT EXISTS signals (
  id INTEGER PRIMARY KEY, ts TEXT, symbol TEXT, is_signal INTEGER, score REAL, payload TEXT);
CREATE TABLE IF NOT EXISTS orders (
  id INTEGER PRIMARY KEY, ts TEXT, symbol TEXT, side TEXT, qty REAL, price REAL,
  ok INTEGER, broker_id TEXT, status TEXT, message TEXT);
CREATE TABLE IF NOT EXISTS positions (
  symbol TEXT PRIMARY KEY, payload TEXT);
CREATE TABLE IF NOT EXISTS trades (
  id INTEGER PRIMARY KEY, symbol TEXT, qty REAL, entry_date TEXT, entry_price REAL,
  exit_date TEXT, exit_price REAL, pnl REAL, r_multiple REAL, reason TEXT);
CREATE TABLE IF NOT EXISTS equity (
  ts TEXT PRIMARY KEY, equity REAL, cash REAL);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY, ts TEXT, level TEXT, message TEXT);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Journal:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        cols = {r["name"] for r in self.db.execute("PRAGMA table_info(trades)")}
        if "side" not in cols:  # journals created before short trades existed
            self.db.execute("ALTER TABLE trades ADD COLUMN side TEXT DEFAULT 'long'")
            self.db.commit()

    def close(self) -> None:
        self.db.close()

    def event(self, message: str, level: str = "info") -> None:
        self.db.execute(
            "INSERT INTO events(ts, level, message) VALUES (?,?,?)", (_now(), level, message)
        )
        self.db.commit()

    def signal(self, analysis: dict) -> None:
        self.db.execute(
            "INSERT INTO signals(ts, symbol, is_signal, score, payload) VALUES (?,?,?,?,?)",
            (
                _now(),
                analysis["symbol"],
                int(analysis["is_signal"]),
                analysis["score"],
                json.dumps(analysis),
            ),
        )
        self.db.commit()

    def order(self, res, price: float | None) -> None:
        self.db.execute(
            "INSERT INTO orders(ts, symbol, side, qty, price, ok, broker_id, status, message) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (
                _now(),
                res.symbol,
                res.side,
                res.qty,
                res.fill_price or price,
                int(res.ok),
                res.order_id,
                res.status,
                res.message,
            ),
        )
        self.db.commit()

    def save_position(self, pos: ManagedPosition) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO positions(symbol, payload) VALUES (?,?)",
            (pos.symbol, json.dumps(pos.to_dict())),
        )
        self.db.commit()

    def load_positions(self) -> dict[str, ManagedPosition]:
        rows = self.db.execute("SELECT payload FROM positions").fetchall()
        out = {}
        for r in rows:
            p = ManagedPosition(**json.loads(r["payload"]))
            out[p.symbol] = p
        return out

    def close_trade(
        self, pos: ManagedPosition, exit_date: str, exit_price: float, reason: str
    ) -> None:
        pnl = pos.pnl(exit_price)
        r_mult = pos.r_multiple(exit_price)
        self.db.execute(
            "INSERT INTO trades(symbol, qty, entry_date, entry_price, exit_date, exit_price, pnl, "
            "r_multiple, reason, side) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                pos.symbol,
                pos.qty,
                pos.entry_date,
                pos.entry_price,
                exit_date,
                exit_price,
                pnl,
                r_mult,
                reason,
                pos.side,
            ),
        )
        self.db.execute("DELETE FROM positions WHERE symbol = ?", (pos.symbol,))
        self.db.commit()

    def drop_position(self, symbol: str) -> None:
        self.db.execute("DELETE FROM positions WHERE symbol = ?", (symbol,))
        self.db.commit()

    def equity(self, equity: float, cash: float, ts: str | None = None) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO equity(ts, equity, cash) VALUES (?,?,?)",
            (ts or _now(), equity, cash),
        )
        self.db.commit()

    def rows(self, table: str, limit: int = 200) -> list[dict]:
        if table not in {"signals", "orders", "trades", "equity", "events"}:
            raise ValueError(table)
        order = "ts" if table == "equity" else "id"
        cur = self.db.execute(f"SELECT * FROM {table} ORDER BY {order} DESC LIMIT ?", (limit,))  # noqa: S608
        return [dict(r) for r in cur.fetchall()]
