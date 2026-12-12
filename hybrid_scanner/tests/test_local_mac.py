"""Local (Mac) run support: notifier command, HTML report, holiday state file."""
from datetime import datetime

import pandas as pd

from hybrid_scanner.main import main
from hybrid_scanner.models import ScanReport
from hybrid_scanner.notifiers import MacNotifier
from hybrid_scanner.report import summarize_for_notification, write_html_report
from hybrid_scanner.tests.test_notifiers import _signal


def test_mac_notifier_passes_text_as_arguments(monkeypatch):
    monkeypatch.setattr("hybrid_scanner.notifiers.shutil.which", lambda name: None)
    calls = []
    n = MacNotifier('Scan "today"', "2 signal(s): PANW, APH", "Watch: NVDA", runner=lambda cmd, **kw: calls.append(cmd),
                    platform="darwin")
    n.send([])
    cmd = calls[0]
    assert cmd[0] == "osascript" and n.ok
    # User text arrives only as trailing argv items — never inside the -e script source.
    script = " ".join(cmd[1:cmd.index("end run") + 1])
    assert "PANW" not in script and '"today"' not in script
    assert cmd[-3:] == ["2 signal(s): PANW, APH", 'Scan "today"', "Watch: NVDA"]


def test_mac_notifier_uses_terminal_notifier_with_report_link(monkeypatch, tmp_path):
    monkeypatch.setattr("hybrid_scanner.notifiers.shutil.which", lambda name: "/opt/homebrew/bin/terminal-notifier")
    calls = []
    report = tmp_path / "report.html"
    n = MacNotifier("T", "M", "S", open_path=report, runner=lambda cmd, **kw: calls.append(cmd), platform="darwin")
    n.send([])
    assert "-open" in calls[0] and calls[0][calls[0].index("-open") + 1] == report.resolve().as_uri()


def test_mac_notifier_failure_is_counted(monkeypatch):
    monkeypatch.setattr("hybrid_scanner.notifiers.shutil.which", lambda name: None)

    def boom(cmd, **kw):
        raise FileNotFoundError("osascript")

    n = MacNotifier("T", "M", runner=boom, platform="darwin")
    n.send([])
    assert not n.ok


def test_mac_notifier_noop_off_macos():
    calls = []
    n = MacNotifier("T", "M", runner=lambda cmd, **kw: calls.append(cmd), platform="linux")
    n.send([])
    assert calls == [] and n.ok


def _report(**kw):
    return ScanReport(as_of=datetime(2026, 10, 9), signals=[], momentum_candidates=[], rejections=[], **kw)


def test_html_report_contents_and_escaping(tmp_path):
    sig = _signal("PANW")
    sig.reason = "<script>alert(1)</script>"
    path = write_html_report(tmp_path / "r.html", _report(errors={"CDNS": "no data"}), [sig],
                             title="Hybrid scan", n_tickers=503)
    html = path.read_text()
    assert "Hybrid scan — 2026-10-09" in html and "PANW" in html and "Entry <b>100.00</b>" in html
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html
    assert "Failed to load:</b> CDNS" in html
    assert "prefers-color-scheme: dark" in html  # follows system appearance


def test_html_report_without_signals(tmp_path):
    html = write_html_report(tmp_path / "r.html", _report(), [], title="Scan", n_tickers=10).read_text()
    assert "No new entry signals" in html


def test_notification_summary():
    msg, sub = summarize_for_notification(_report(), [_signal("PANW"), _signal("APH")])
    assert msg == "2 signal(s): PANW, APH" and "momentum candidates" in sub
    msg, _ = summarize_for_notification(_report(), [])
    assert msg == "No new entry signals"


def test_cli_output_dir_report_and_holiday_state(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    args = ["--source", "synthetic", "--alert-window", "60", "--export", "--plot", "--notify", "macos",
            "--output-dir", "out/day1", "--report", "out/day1/report.html", "--state-file", "state.txt"]
    assert main(args) == 0
    assert (tmp_path / "out/day1/report.html").exists()
    assert (tmp_path / "out/day1/signals.csv").exists()
    assert list((tmp_path / "out/day1/plots").glob("*.png"))
    assert pd.Timestamp((tmp_path / "state.txt").read_text())  # last reported bar recorded
    # Same data again (= market holiday): quiet exit, nothing written.
    args2 = [a.replace("day1", "day2") for a in args]
    assert main(args2) == 0
    assert not (tmp_path / "out/day2").exists()


def _mt5_block():
    """The installer's MetaTrader-detection section, runnable on its own."""
    from pathlib import Path

    src = (Path(__file__).parents[1] / "mac" / "install.sh").read_text()
    start = src.index('step "Looking for MetaTrader 5')
    end = src.index("# ----", start)
    return src[start:end]


def _run_mt5_block(tmp_path, settings_text):
    import shutil
    import subprocess
    from pathlib import Path

    repo = Path(__file__).parents[2]
    home = tmp_path / "home"
    prefix = home / "Library/Application Support/net.metaquotes.wine.metatrader5/drive_c"
    (prefix / "Program Files/MetaTrader 5/MQL5/Experts").mkdir(parents=True)
    (prefix / "Program Files/MetaTrader 5/terminal64.exe").write_text("")
    (prefix / "users/user/AppData/Roaming/MetaQuotes/Terminal").mkdir(parents=True)
    hdir = home / "HybridScanner"
    hdir.mkdir()
    (hdir / "settings.env").write_text(settings_text)
    script = ('set -euo pipefail\nstep() { echo "> $1"; }\nok() { echo "  ok $1"; }\n'
              f'REPO={shutil.os.fspath(repo)!r}\nHOME_DIR={shutil.os.fspath(hdir)!r}\n' + _mt5_block())
    out = subprocess.run(["bash", "-c", script], env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
                         capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return prefix, hdir, out.stdout


def test_installer_finds_mt5_and_sets_folder(tmp_path):
    import subprocess

    prefix, hdir, out = _run_mt5_block(tmp_path, "ACCOUNT_EQUITY=1000\n")
    assert (prefix / "Program Files/MetaTrader 5/MQL5/Experts/HybridAutoTrader.mq5").exists()
    files = prefix / "users/user/AppData/Roaming/MetaQuotes/Terminal/Common/Files"
    assert files.is_dir() and (hdir / "AUTO-TRADING.txt").exists()
    # settings.env must source cleanly in bash and give back the exact folder (it contains a space).
    got = subprocess.run(["bash", "-c", f"source {hdir / 'settings.env'}; printf %s \"$MT5_FILES_DIR\""],
                         capture_output=True, text=True).stdout
    assert got == str(files)
    # Re-running replaces the line instead of adding another.
    _, again, _ = _run_mt5_block(tmp_path / "again", (hdir / "settings.env").read_text())
    lines = (again / "settings.env").read_text().splitlines()
    assert sum(line.startswith("MT5_FILES_DIR=") for line in lines) == 1


def test_installer_respects_mt5_switched_off(tmp_path):
    _, hdir, out = _run_mt5_block(tmp_path, 'MT5_FILES_DIR=""\n')
    assert "switched off" in out and (hdir / "settings.env").read_text() == 'MT5_FILES_DIR=""\n'
