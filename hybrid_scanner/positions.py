"""
Open-position monitor: how is each stock you actually hold doing?

Signal tracking (``tracking.py``) follows the scanner's own signals for a few
days and treats a touch of the stop or target as the end of the trade. Many
traders don't place real stop or target orders, so the position stays open
after either level is touched. This module follows *your* holdings, at *your*
buy price, every day until you remove them from the file. It never closes a
position: it reports the levels and leaves the decision to you.

The positions file is plain CSV, editable in TextEdit::

    # comment lines start with '#'
    ticker, bought_on,  price,  shares, stop, target
    NVDA,   2026-10-14, 183.20, 50,     ,          # stop/target blank: use the signal's
    JCI,    2026-10-15, 98.40,  100,    94.10, 107.00

``shares``, ``stop`` and ``target`` are optional. A blank stop or target is
filled from the scanner signal that fired on or just before the buy date.
Dates may be ``YYYY-MM-DD``, ``DD.MM.YYYY`` or ``DD/MM/YYYY``.

An optional ``account`` column groups the report by account, with subtotals.
Broker symbols are accepted as typed: ``EXPD.NYSE``, ``CINF.NAS`` and
``CBOE.US`` become EXPD, CINF and CBOE; share classes such as ``BRK.B``
become Yahoo's ``BRK-B``.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pandas as pd

from .models import EntrySignal

#: How far before the buy date a signal may be and still supply stop/target.
SIGNAL_LOOKBACK_DAYS = 10

COLUMNS = ("ticker", "bought_on", "price", "shares", "stop", "target", "account")
_ALIASES = {
    "symbol": "ticker", "stock": "ticker",
    "date": "bought_on", "bought": "bought_on", "buy_date": "bought_on", "entry_date": "bought_on",
    "entry": "price", "entry_price": "price", "buy_price": "price", "cost": "price",
    "qty": "shares", "quantity": "shares", "stop_loss": "stop", "sl": "stop", "tp": "target",
    "target_price": "target", "acct": "account", "portfolio": "account",
}

#: Exchange suffixes brokers append to US symbols (MetaTrader and others).
EXCHANGE_SUFFIXES = {"NYSE", "NAS", "NASDAQ", "NSDQ", "US", "ARCA", "NYSEARCA", "AMEX", "BATS", "CBOE",
                     "N", "O", "OQ", "Q", "K", "P", "XNYS", "XNAS"}

STATUS_LABELS = {
    "below_stop": "✗ Below your stop",
    "gave_back": "↘ Hit target, now back below it",
    "above_target": "✓ At or above target",
    "weakening": "◐ Weakening — below its 20-day average",
    "holding": "● Holding — trend intact",
    "waiting": "… No data since purchase yet",
}
#: Statuses that call for a decision — these go into the notification.
ATTENTION = {"below_stop": "below stop", "gave_back": "gave back target", "above_target": "at target",
             "weakening": "weakening"}


@dataclass
class Position:
    ticker: str
    bought_on: pd.Timestamp
    price: float
    shares: float | None = None
    stop: float | None = None
    target: float | None = None
    #: Where stop/target came from: "you", "signal 10-14", or "" (none).
    levels_from: str = ""
    account: str = ""


@dataclass
class PositionReview:
    position: Position
    status: str
    last_close: float | None = None
    last_date: pd.Timestamp | None = None
    pnl_pct: float | None = None
    pnl_value: float | None = None
    r_now: float | None = None      # (last − buy price) / (buy price − stop)
    days_held: int = 0              # trading days since the buy date
    notes: list[str] = field(default_factory=list)

    @property
    def label(self) -> str:
        return STATUS_LABELS[self.status]


# --------------------------------------------------------------------------- #
# Reading the file
# --------------------------------------------------------------------------- #
def _number(text: str) -> float | None:
    text = text.strip().replace("$", "").replace("'", "").replace(" ", "")
    return float(text) if text else None


def normalize_symbol(text: str) -> str:
    """Broker symbol → Yahoo ticker: 'EXPD.NYSE' → 'EXPD', '#AAPL' → 'AAPL',
    'BRK.B' → 'BRK-B'."""
    sym = text.strip().upper().lstrip("#")
    for sep in (".", ":", "_"):
        if sep in sym:
            base, suffix = sym.rsplit(sep, 1)
            if suffix in EXCHANGE_SUFFIXES:
                sym = base
                break
    if ":" in sym:  # 'NYSE:EXPD'
        prefix, rest = sym.split(":", 1)
        if prefix in EXCHANGE_SUFFIXES:
            sym = rest
    return sym.replace(".", "-")


def _date(text: str) -> pd.Timestamp:
    text = text.strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return pd.Timestamp(datetime.strptime(text, fmt))
        except ValueError:
            continue
    raise ValueError(f"date {text!r} not understood — use YYYY-MM-DD, e.g. 2026-10-14")


def read_positions(path: str | Path) -> tuple[list[Position], list[str]]:
    """Parse the positions file. Returns (positions, problems); a bad line is
    reported and skipped, never fatal."""
    lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    rows = [(n, line) for n, line in enumerate(lines, 1) if line.strip() and not line.lstrip().startswith("#")]
    if not rows:
        return [], []
    delim = ";" if ";" in rows[0][1] and "," not in rows[0][1] else ","
    parsed = [(n, [c.strip() for c in cells])
              for (n, _), cells in zip(rows, csv.reader([r[1] for r in rows], delimiter=delim))]

    columns = list(COLUMNS)
    first = [c.lower().replace(" ", "_") for c in parsed[0][1]]
    if first and _ALIASES.get(first[0], first[0]) == "ticker":
        columns = [_ALIASES.get(c, c) for c in first]
        parsed = parsed[1:]
    if "account" not in columns:  # older header: a value after the last column is the account
        columns.append("account")

    positions, problems = [], []
    for n, cells in parsed:
        rec = {col: (cells[i] if i < len(cells) else "") for i, col in enumerate(columns)}
        try:
            ticker = normalize_symbol(rec.get("ticker", ""))
            if not ticker:
                raise ValueError("no ticker")
            price = _number(rec.get("price", ""))
            if price is None or price <= 0:
                raise ValueError("buy price missing")
            pos = Position(ticker, _date(rec.get("bought_on", "")), price, _number(rec.get("shares", "")),
                           _number(rec.get("stop", "")), _number(rec.get("target", "")),
                           account=rec.get("account", "").strip())
        except ValueError as exc:
            problems.append(f"line {n}: {exc}")
            continue
        if pos.stop is not None or pos.target is not None:
            pos.levels_from = "you"
        positions.append(pos)
    return positions, problems


def fill_levels_from_signals(positions: list[Position], history: dict[str, list[EntrySignal]],
                             lookback_days: int = SIGNAL_LOOKBACK_DAYS) -> None:
    """Fill a blank stop/target from the latest signal on or shortly before
    the buy date. Levels you typed in are never overwritten."""
    for pos in positions:
        if pos.stop is not None and pos.target is not None:
            continue
        earliest = pos.bought_on - pd.Timedelta(days=lookback_days)
        sigs = [s for s in history.get(pos.ticker, [])
                if earliest <= pd.Timestamp(s.timestamp).normalize() <= pos.bought_on]
        if not sigs:
            continue
        sig = max(sigs, key=lambda s: s.timestamp)
        filled = False
        if pos.stop is None:
            pos.stop, filled = sig.stop_loss, True
        if pos.target is None:
            pos.target, filled = sig.target_price, True
        if filled:
            tag = f"signal {pd.Timestamp(sig.timestamp):%m-%d}"
            pos.levels_from = tag if not pos.levels_from else f"{pos.levels_from} + {tag}"


# --------------------------------------------------------------------------- #
# Reviewing a position
# --------------------------------------------------------------------------- #
def review_position(pos: Position, df: pd.DataFrame | None, fast_ma: int = 20, slow_ma: int = 50) -> PositionReview:
    """Status of one holding against its daily bars. Stop/target touches are
    counted from the day *after* the buy date (the buy day's range may
    predate the purchase)."""
    if df is None or df.empty or df.index[-1].normalize() < pos.bought_on:
        return PositionReview(pos, "waiting")
    close = df["close"].astype(float)
    last, last_date = float(close.iloc[-1]), df.index[-1]
    after = df[df.index.normalize() > pos.bought_on]
    r = PositionReview(pos, "holding", last, last_date, last / pos.price - 1, days_held=len(after))
    if pos.shares:
        r.pnl_value = (last - pos.price) * pos.shares
    risk = pos.price - pos.stop if pos.stop is not None and pos.stop < pos.price else None
    if risk:
        r.r_now = (last - pos.price) / risk

    stop_hit = after.index[after["low"] <= pos.stop] if pos.stop is not None else after.index[:0]
    target_hit = after.index[after["high"] >= pos.target] if pos.target is not None else after.index[:0]
    ema = close.ewm(span=fast_ma, adjust=False).mean().iloc[-1]
    sma = close.rolling(slow_ma).mean().iloc[-1]
    below_fast, below_slow = last < ema, pd.notna(sma) and last < sma

    if pos.stop is not None and last < pos.stop:
        r.status = "below_stop"
    elif len(target_hit) and last >= pos.target:
        r.status = "above_target"
    elif len(target_hit):
        r.status = "gave_back"
    elif below_fast:
        r.status = "weakening"

    if len(stop_hit) and r.status != "below_stop":
        r.notes.append(f"touched stop {stop_hit[0]:%m-%d}, recovered")
    elif len(stop_hit):
        r.notes.append(f"first below stop {stop_hit[0]:%m-%d}")
    if len(target_hit):
        r.notes.append(f"reached target {target_hit[0]:%m-%d}")
    if len(after):
        peak = float(after["high"].max())
        if peak > pos.price and last < peak:
            r.notes.append(f"{last / peak - 1:.1%} from high since purchase ({peak:,.2f})")
    if below_slow:
        r.notes.append(f"below {slow_ma}-day average")
    elif below_fast and r.status != "weakening":
        r.notes.append(f"below {fast_ma}-day average")
    if pos.stop is None:
        r.notes.append("no stop level — add one in positions.csv")
    return r


def review_positions(positions: list[Position], frames: dict[str, pd.DataFrame], **kw) -> list[PositionReview]:
    """Reviews grouped by account (in file order of first appearance)."""
    order = {a: i for i, a in enumerate(dict.fromkeys(p.account for p in positions))}
    ranked = sorted(positions, key=lambda p: order[p.account])  # stable: keeps file order within an account
    return [review_position(p, frames.get(p.ticker), **kw) for p in ranked]


@dataclass
class AccountTotal:
    account: str
    positions: int
    value: float | None      # shares × last close, over positions with shares
    pnl_value: float | None  # sum of P/L $ over positions with shares


def account_totals(reviews: list[PositionReview]) -> list[AccountTotal]:
    """Per-account subtotals, only when the file uses the account column."""
    if not any(r.position.account for r in reviews):
        return []
    out = []
    for acct in dict.fromkeys(r.position.account for r in reviews):
        rs = [r for r in reviews if r.position.account == acct]
        sized = [r for r in rs if r.position.shares and r.last_close is not None]
        out.append(AccountTotal(acct or "(no account)", len(rs),
                                sum(r.position.shares * r.last_close for r in sized) if sized else None,
                                sum(r.pnl_value for r in sized) if sized else None))
    return out


def attention_summary(reviews: list[PositionReview]) -> str:
    """Short text for the notification, e.g. '⚠ NVDA below stop · JCI at target'."""
    items = list(dict.fromkeys(f"{r.position.ticker} {ATTENTION[r.status]}"
                               for r in reviews if r.status in ATTENTION))  # same stock in two accounts: once
    return ("⚠ " + " · ".join(items)) if items else ""


TEMPLATE = """\
# MY OPEN POSITIONS — the scanner checks each one every evening.
#
# One line per position. Delete the line when you sell.
#   ticker     the stock symbol, e.g. NVDA
#   bought_on  the date you bought, YYYY-MM-DD (e.g. 2026-10-14)
#   price      your buy price
#   shares     how many (optional — for profit/loss in dollars)
#   stop       optional; leave empty to use the scanner signal's stop
#   target     optional; leave empty to use the scanner signal's target
#   account    optional; a name for the account, e.g. Account 1 — the report
#              groups positions by account, with totals
#
# Broker symbols work as typed: EXPD.NYSE, CINF.NAS and CBOE.US are fine.
#
# Examples (delete the # at the start to use them):
# NVDA, 2026-10-14, 183.20, 50, , , Account 1
# EXPD.NYSE, 2026-11-20, 201.50, 0.5, 194.13, 232.65, Account 2
#
ticker, bought_on, price, shares, stop, target, account
"""
