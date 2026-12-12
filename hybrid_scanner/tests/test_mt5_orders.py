import re
from pathlib import Path

from hybrid_scanner.main import main
from hybrid_scanner.mt5_orders import HEADER, order_lines, write_mt5_orders
from hybrid_scanner.tests.test_notifiers import _signal

EA = Path(__file__).parents[1] / "mql5" / "HybridAutoTrader.mq5"


def test_order_lines_format_and_dedupe():
    sig = _signal("CBOE", day=2)  # Fri 2026-10-02: entry 100, stop 96, target 108
    lines = order_lines([sig, sig])
    assert lines[0] == HEADER and len(lines) == 2
    assert lines[1] == "CBOE-20261002,2026.10.02,CBOE,100.0000,96.0000,108.0000,2026.10.07"  # +3 business days


def test_write_is_atomic_and_accepts_a_folder(tmp_path):
    path = write_mt5_orders(tmp_path, [_signal("FDS")])
    assert path.name == "hybrid_orders.csv" and not path.with_suffix(".tmp").exists()
    text = path.read_bytes()
    assert text.startswith(b"id,") and b"\r\n" in text and text.isascii()
    # No signals: the file is rewritten with the header only, so nothing old is re-offered.
    write_mt5_orders(path, [])
    assert path.read_text().strip() == HEADER


def test_cli_writes_orders_only_when_asked(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["--source", "synthetic", "--universe", "sp500", "--mt5-orders", str(tmp_path / "o.csv")]) == 0
    lines = (tmp_path / "o.csv").read_text().splitlines()
    assert lines[0] == HEADER and all(len(line.split(",")) == 7 for line in lines)
    assert main(["--source", "synthetic", "--tickers", "AAA"]) == 0
    assert not (tmp_path / "hybrid_orders.csv").exists()


def test_expert_advisor_ships_with_safe_defaults():
    src = EA.read_text()
    assert src.isascii()  # MetaEditor misreads non-ASCII in BOM-less files
    assert re.search(r"input bool\s+DryRun\s*=\s*true", src)
    assert re.search(r"input double RiskPercent\s*=\s*1\.0", src)
    assert re.search(r"input int\s+MaxOpenPositions\s*=\s*3", src)
    assert src.count("{") == src.count("}") and src.count("(") == src.count(")")
    # Columns the EA reads must match what Python writes.
    assert "StringSplit(lines[i], ',', f) < 7" in src and len(HEADER.split(",")) == 7
