from datetime import datetime

import pandas as pd
import pytest

from hybrid_scanner.main import main
from hybrid_scanner.models import ScanReport
from hybrid_scanner.positions import (TEMPLATE, Position, attention_summary, fill_levels_from_signals,
                                      read_positions, review_position)
from hybrid_scanner.report import summarize_for_notification, write_html_report
from hybrid_scanner.tests.test_notifiers import _signal


def _df(closes, start="2026-09-01", spread=1.0):
    idx = pd.date_range(start, periods=len(closes), freq="B")
    c = pd.Series(closes, index=idx, dtype=float)
    return pd.DataFrame({"open": c, "high": c + spread, "low": c - spread, "close": c, "volume": 1.0})


def _pos(**kw):
    base = dict(ticker="NVDA", bought_on=pd.Timestamp("2026-10-01"), price=100.0, shares=10, stop=96.0, target=108.0)
    return Position(**{**base, **kw})


def _rising_then(tail):
    """60 bars rising to ~100 by 2026-10-01 (bar 22), then ``tail``."""
    head = list(pd.Series(range(60)).mul(0.5).add(70.0))[:23]
    head[-1] = 100.0
    return _df(head + tail)


# --------------------------------------------------------------------------- #
def test_read_template_is_empty_and_valid(tmp_path):
    f = tmp_path / "positions.csv"
    f.write_text(TEMPLATE)
    assert read_positions(f) == ([], [])


def test_read_flexible_formats_and_reports_bad_lines(tmp_path):
    f = tmp_path / "positions.csv"
    f.write_text(TEMPLATE + "nvda, 2026-10-14, 183.20, 50, ,\n"
                 "JCI, 15.10.2026, 98.4, 100, 94.10, 107\n"
                 "AAPL, yesterday, 200, 1\n"
                 ", 2026-10-01, 10\n"
                 "MSFT, 2026-10-01, \n")
    positions, problems = read_positions(f)
    assert [p.ticker for p in positions] == ["NVDA", "JCI"]
    nvda, jci = positions
    assert nvda.bought_on == pd.Timestamp("2026-10-14") and nvda.stop is None and nvda.levels_from == ""
    assert jci.bought_on == pd.Timestamp("2026-10-15") and jci.stop == 94.10 and jci.levels_from == "you"
    assert len(problems) == 3 and "date 'yesterday'" in problems[0]


def test_read_without_header_and_with_semicolons(tmp_path):
    f = tmp_path / "p.csv"
    f.write_text("NVDA;2026-10-14;183.2;50\n")
    (p,), problems = read_positions(f)
    assert p.ticker == "NVDA" and p.shares == 50 and problems == []


def test_levels_filled_from_signal_before_buy_date_never_overwriting_yours():
    sig = _signal("NVDA", day=1)  # 2026-10-01: stop 96, target 108
    mine = _pos(bought_on=pd.Timestamp("2026-10-02"), stop=97.0, target=None)
    blank = _pos(bought_on=pd.Timestamp("2026-10-02"), stop=None, target=None)
    too_late = _pos(bought_on=pd.Timestamp("2026-10-30"), stop=None, target=None)
    fill_levels_from_signals([mine, blank, too_late], {"NVDA": [sig]})
    assert (mine.stop, mine.target, mine.levels_from) == (97.0, 108.0, "signal 10-01")
    assert (blank.stop, blank.target) == (96.0, 108.0)
    assert too_late.stop is None


def test_holding_with_pnl_and_r():
    r = review_position(_pos(), _rising_then([101, 102, 103]))
    assert r.status == "holding" and r.days_held == 3
    assert r.pnl_pct == pytest.approx(0.03) and r.pnl_value == pytest.approx(30) and r.r_now == pytest.approx(0.75)


def test_below_stop_stays_open_and_says_when():
    r = review_position(_pos(), _rising_then([99, 95, 94]))
    assert r.status == "below_stop" and r.r_now == pytest.approx(-1.5)
    assert any(n.startswith("first below stop") for n in r.notes)


def test_touched_stop_then_recovered_is_not_closed():
    r = review_position(_pos(), _rising_then([96.5, 101, 102]))  # low 95.5 on day 1
    assert r.status == "holding" and any("touched stop" in n and "recovered" in n for n in r.notes)


def test_target_reached_then_gave_back():
    r = review_position(_pos(), _rising_then([104, 108, 105]))
    assert r.status == "gave_back" and any("reached target" in n for n in r.notes)
    assert review_position(_pos(), _rising_then([104, 108, 110])).status == "above_target"


def test_weakening_below_fast_average():
    r = review_position(_pos(stop=None), _df([100.0] * 23 + [97, 97.5, 97.2]))
    assert r.status == "weakening" and r.r_now is None
    assert any("no stop level" in n for n in r.notes)


def test_waiting_when_no_bar_after_purchase():
    assert review_position(_pos(bought_on=pd.Timestamp("2027-01-04")), _rising_then([101])).status == "waiting"
    assert review_position(_pos(), None).status == "waiting"


def test_attention_summary_lists_only_decisions():
    df = _rising_then([99, 95, 94])
    reviews = [review_position(_pos(), df), review_position(_pos(ticker="JCI"), _rising_then([101, 102]))]
    assert attention_summary(reviews) == "⚠ NVDA below stop"
    report = ScanReport(as_of=datetime(2026, 10, 5), signals=[], momentum_candidates=[], rejections=[])
    _, subtitle = summarize_for_notification(report, [], reviews)
    assert subtitle.startswith("⚠ NVDA below stop")


def test_report_section(tmp_path):
    report = ScanReport(as_of=datetime(2026, 10, 5), signals=[], momentum_candidates=[], rejections=[])
    r = review_position(_pos(), _rising_then([99, 95, 94]))
    html = write_html_report(tmp_path / "r.html", report, [], title="Scan", n_tickers=1,
                             positions=([r], ["line 9: bad"])).read_text()
    assert "My positions" in html and "Below your stop" in html and "-6.0%" in html and "line 9: bad" in html
    assert html.index("My positions") < html.index("Entry signals")
    empty = write_html_report(tmp_path / "e.html", report, [], title="Scan", n_tickers=1,
                              positions=([], [])).read_text()
    assert "No open positions listed" in empty
    off = write_html_report(tmp_path / "o.html", report, [], title="Scan", n_tickers=1).read_text()
    assert "My positions" not in off


def test_cli_positions(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    f = tmp_path / "positions.csv"
    f.write_text(TEMPLATE + "AAA, 2020-01-02, 50, 10\nZZZ_NOT_IN_UNIVERSE, 2020-01-02, 10\n")
    assert main(["--source", "synthetic", "--tickers", "AAA", "BBB", "--positions", str(f),
                 "--report", "r.html"]) == 0
    out = capsys.readouterr().out
    assert "My positions  (2)" in out and "AAA" in out
    html = (tmp_path / "r.html").read_text()
    assert "My positions" in html
    # A missing file means the feature is off: no section, no error.
    assert main(["--source", "synthetic", "--tickers", "AAA", "--positions", str(tmp_path / "nope.csv"),
                 "--report", "n.html"]) == 0
    assert "My positions" not in (tmp_path / "n.html").read_text()


@pytest.mark.parametrize("raw, want", [
    ("EXPD.NYSE", "EXPD"), ("cinf.nas", "CINF"), ("CBOE.US", "CBOE"), ("#AAPL", "AAPL"),
    ("NYSE:PGR", "PGR"), ("SAP_US", "SAP"), ("BRK.B", "BRK-B"), ("CBOE", "CBOE"), ("HPQ", "HPQ"),
])
def test_broker_symbols(raw, want):
    from hybrid_scanner.positions import normalize_symbol

    assert normalize_symbol(raw) == want


def test_account_column_groups_and_totals(tmp_path):
    from hybrid_scanner.positions import account_totals, review_positions

    f = tmp_path / "positions.csv"
    f.write_text(TEMPLATE + "PGR.NYSE, 2026-10-01, 100, 1, 96, 108, Account 1\n"
                 "CNC.NYSE, 2026-10-01, 100, 2, 96, 108, Account 2\n"
                 "PGR.NYSE, 2026-10-01, 100, 2, 96, 108, Account 2\n"
                 "HPQ.NYSE, 2026-10-01, 100, 1, 96, 108, Account 1\n")
    positions, problems = read_positions(f)
    assert problems == [] and [p.ticker for p in positions] == ["PGR", "CNC", "PGR", "HPQ"]
    frames = {t: _rising_then([99, 95, 94]) for t in ("PGR", "CNC", "HPQ")}
    reviews = review_positions(positions, frames)
    assert [(r.position.account, r.position.ticker) for r in reviews] == [
        ("Account 1", "PGR"), ("Account 1", "HPQ"), ("Account 2", "CNC"), ("Account 2", "PGR")]
    totals = account_totals(reviews)
    assert [(t.account, t.positions, t.pnl_value) for t in totals] == [("Account 1", 2, -12.0), ("Account 2", 2, -24.0)]
    # The same stock in two accounts is named once in the notification.
    assert attention_summary(reviews).count("PGR") == 1
    report = ScanReport(as_of=datetime(2026, 10, 5), signals=[], momentum_candidates=[], rejections=[])
    html = write_html_report(tmp_path / "r.html", report, [], title="Scan", n_tickers=1,
                             positions=(reviews, [])).read_text()
    assert "<th>Account</th>" in html and "Account 2 total" in html and "-24" in html


def test_no_account_column_means_no_grouping():
    from hybrid_scanner.positions import account_totals

    assert account_totals([review_position(_pos(), _rising_then([101]))]) == []


def test_old_header_still_reads_account(tmp_path):
    f = tmp_path / "positions.csv"
    f.write_text("ticker, bought_on, price, shares, stop, target\nEXPD.NYSE, 2026-11-20, 201.5, 0.5, , , Account 2\n")
    (p,), _ = read_positions(f)
    assert (p.ticker, p.account, p.stop) == ("EXPD", "Account 2", None)
