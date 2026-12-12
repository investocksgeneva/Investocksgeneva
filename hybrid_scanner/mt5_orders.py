"""
Order hand-off to MetaTrader 5.

The scanner writes today's entry signals to a small CSV in MT5's shared
("Common") files folder. The Expert Advisor ``mql5/HybridAutoTrader.mq5``,
running inside MT5, reads it, sizes each order from the live account equity,
and places a market buy with the signal's stop-loss and take-profit at the
next session.

Division of labour:

* **Python** decides *what* to trade: ticker, signal levels, how long the
  order stays valid.
* **MT5** decides *how much*, at the moment of the trade: equity, risk %,
  the broker's volume step, margin, open-position and total-risk limits,
  and whether the price has run too far from the signal. Only the terminal
  knows those numbers.

The file is rewritten on every successful scan and holds only the latest
bar's signals. Every order has a stable id (``TICKER-YYYYMMDD``) that the EA
records once handled, so re-reading the file never places an order twice.
"""

from __future__ import annotations

import os
from pathlib import Path

import pandas as pd

from .models import EntrySignal

ORDERS_FILE = "hybrid_orders.csv"
HEADER = "id,signal_date,ticker,entry,stop,target,valid_until"
#: An order not filled within this many business days after its signal bar
#: is dropped: the setup is stale by then.
DEFAULT_VALID_DAYS = 3


def order_id(signal: EntrySignal) -> str:
    return f"{signal.ticker}-{pd.Timestamp(signal.timestamp):%Y%m%d}"


def order_lines(signals: list[EntrySignal], valid_days: int = DEFAULT_VALID_DAYS) -> list[str]:
    """CSV lines (header first). Dates use MT5's ``YYYY.MM.DD`` format."""
    lines = [HEADER]
    seen: set[str] = set()
    for s in signals:
        oid = order_id(s)
        if oid in seen:
            continue
        seen.add(oid)
        day = pd.Timestamp(s.timestamp).normalize()
        valid_until = day + pd.offsets.BDay(valid_days)
        lines.append(f"{oid},{day:%Y.%m.%d},{s.ticker},{s.entry_price:.4f},{s.stop_loss:.4f},"
                     f"{s.target_price:.4f},{valid_until:%Y.%m.%d}")
    return lines


def write_mt5_orders(path: str | Path, signals: list[EntrySignal], valid_days: int = DEFAULT_VALID_DAYS) -> Path:
    """Write the order file atomically (MT5 polls it, so it must never see a
    half-written file). ``path`` may be the file or its folder."""
    path = Path(path)
    if path.is_dir():
        path = path / ORDERS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\r\n".join(order_lines(signals, valid_days)) + "\r\n", encoding="ascii")
    os.replace(tmp, path)
    return path
