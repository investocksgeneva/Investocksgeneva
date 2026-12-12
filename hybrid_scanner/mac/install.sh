#!/bin/bash
# One-time setup of the hybrid scanner on a Mac.
#
#   ./hybrid_scanner/mac/install.sh               # install + test + schedule (weekdays 23:00)
#   SCAN_HOUR=22 SCAN_MINUTE=30 ./hybrid_scanner/mac/install.sh   # different time
#   ./hybrid_scanner/mac/install.sh --no-schedule # install + test only
#
# Safe to re-run: it updates packages and rewrites the schedule.

set -euo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
HOME_DIR="${HYBRID_HOME:-$HOME/HybridScanner}"
LABEL="com.investocksgeneva.hybridscanner"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
SCAN_HOUR="${SCAN_HOUR:-23}"
SCAN_MINUTE="${SCAN_MINUTE:-0}"
SCHEDULE=1
TEST=1
for arg in "$@"; do
  case "$arg" in
    --no-schedule) SCHEDULE=0 ;;
    --no-test) TEST=0 ;;
    *) echo "Unknown option: $arg"; exit 2 ;;
  esac
done

step() { printf '\n\033[1m▸ %s\033[0m\n' "$1"; }
ok()   { printf '  ✓ %s\n' "$1"; }
fail() { printf '\n\033[31m✗ %s\033[0m\n' "$1" >&2; exit 1; }

# --------------------------------------------------------------------------- #
step "Checking this Mac"
[ "$(uname -s)" = "Darwin" ] || fail "This installer is for macOS."
case "$REPO" in
  "$HOME/Documents"*|"$HOME/Desktop"*|"$HOME/Downloads"*|"$HOME/Library/Mobile Documents"*)
    fail "The project is in a privacy-protected folder:
    $REPO
  macOS blocks scheduled jobs from reading Documents, Desktop, Downloads and iCloud.
  Move it to your home folder, then run this again:
    mv \"$REPO\" ~/Investocksgeneva && cd ~/Investocksgeneva && ./hybrid_scanner/mac/install.sh" ;;
esac
ok "Project folder: $REPO"

# --------------------------------------------------------------------------- #
step "Finding Python 3.11 or newer"
PYTHON=""
for cand in python3.13 python3.12 python3.11 \
            /Library/Frameworks/Python.framework/Versions/3.13/bin/python3 \
            /Library/Frameworks/Python.framework/Versions/3.12/bin/python3 \
            /Library/Frameworks/Python.framework/Versions/3.11/bin/python3 \
            /opt/homebrew/bin/python3 /usr/local/bin/python3 python3; do
  p="$(command -v "$cand" 2>/dev/null || true)"
  [ -n "$p" ] || continue
  if "$p" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
    PYTHON="$p"; break
  fi
done
if [ -z "$PYTHON" ]; then
  fail "No Python 3.11+ found. (The python3 that ships with macOS is 3.9 — too old.)
  Install Python 3.12 from https://www.python.org/downloads/macos/
  (the 'macOS 64-bit universal2 installer'), then run this script again."
fi
ok "Using $PYTHON ($("$PYTHON" --version))"

# --------------------------------------------------------------------------- #
step "Creating the scanner's own Python environment (.venv)"
if [ -x "$REPO/.venv/bin/python" ] && ! "$REPO/.venv/bin/python" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
  rm -rf "$REPO/.venv"  # built with an old Python — rebuild
fi
[ -x "$REPO/.venv/bin/python" ] || "$PYTHON" -m venv "$REPO/.venv"
"$REPO/.venv/bin/python" -m pip install --quiet --upgrade pip
"$REPO/.venv/bin/python" -m pip install --quiet -r "$REPO/hybrid_scanner/requirements.txt"
ok "Packages installed (pandas, numpy, yfinance, matplotlib, …)"

# --------------------------------------------------------------------------- #
step "Preparing $HOME_DIR"
mkdir -p "$HOME_DIR/reports" "$HOME_DIR/logs" "$HOME_DIR/state"
if [ ! -f "$HOME_DIR/settings.env" ]; then
  cat >"$HOME_DIR/settings.env" <<'EOF'
# Hybrid scanner — personal settings. Edit freely; used by every scheduled run.

# Account size used for position sizing (in your account currency)
ACCOUNT_EQUITY=100000

# Risk per trade as a fraction of equity (0.01 = 1%)
RISK_PER_TRADE=0.01

# Share size step: 1 = whole shares; 0.1 if your broker allows fractional shares
# (IC Markets share CFDs do), so small accounts can still size expensive stocks
LOT_SIZE=1

# Universe: sp500
UNIVERSE=sp500

# Any other scanner options, e.g.:
#   EXTRA_ARGS="--set risk.target_r_multiple=3 --set pullback.ma_period=10"
EXTRA_ARGS=""
EOF
  ok "Created settings.env (account size, risk per trade) — edit any time"
else
  ok "Kept your existing settings.env"
fi
if [ ! -f "$HOME_DIR/positions.csv" ]; then
  (cd "$REPO" && "$REPO/.venv/bin/python" -c \
    'import sys; from hybrid_scanner.positions import TEMPLATE; open(sys.argv[1], "w").write(TEMPLATE)' \
    "$HOME_DIR/positions.csv")
  ok "Created positions.csv — list the stocks you hold; each report reviews them"
else
  ok "Kept your existing positions.csv"
fi
chmod +x "$REPO/hybrid_scanner/mac/"*.sh

# --------------------------------------------------------------------------- #
step "Looking for MetaTrader 5 (for the optional auto-trader)"
# The Mac version of MT5 runs inside a Windows layer: each copy has a "drive_c"
# folder under Application Support. Prefer an IC Markets copy if there are several.
MT5_DRIVE=""
while IFS= read -r d; do
  find "$d" -maxdepth 4 -name terminal64.exe 2>/dev/null | grep -q . || continue
  if [ -z "$MT5_DRIVE" ] || printf '%s' "$d" | grep -qi icmarkets; then MT5_DRIVE="$d"; fi
done < <(find "$HOME/Library/Application Support" -maxdepth 2 -type d -name drive_c 2>/dev/null)
CUR_MT5="$(sed -n 's/^MT5_FILES_DIR=//p' "$HOME_DIR/settings.env" | tail -1)"
if [ -z "$MT5_DRIVE" ]; then
  ok "MetaTrader 5 not found on this Mac: auto-trading stays off (open MT5 once, then run Update scanner)"
else
  MT5_TERMINAL="$(find "$MT5_DRIVE/users" -maxdepth 5 -type d -path '*/MetaQuotes/Terminal' 2>/dev/null | head -1 || true)"
  copied=0
  while IFS= read -r experts; do
    cp "$REPO/hybrid_scanner/mql5/HybridAutoTrader.mq5" "$experts/" && copied=$((copied + 1))
  done < <(find "$MT5_DRIVE" -maxdepth 8 -type d -path '*/MQL5/Experts' 2>/dev/null)
  cp "$REPO/hybrid_scanner/mql5/HybridAutoTrader.mq5" "$REPO/hybrid_scanner/mac/AUTO-TRADING.txt" "$HOME_DIR/"
  ok "Auto-trader copied into $copied MetaTrader Experts folder(s) — see AUTO-TRADING.txt to switch it on"
  if [ -z "$MT5_TERMINAL" ]; then
    ok "MT5 has not created its shared folder yet: open MetaTrader 5 once, then run Update scanner again"
  elif [ "$CUR_MT5" = '""' ]; then
    ok "Order hand-off to MT5 is switched off in settings.env (MT5_FILES_DIR=\"\") — left as you set it"
  else
    MT5_FILES="$MT5_TERMINAL/Common/Files"
    mkdir -p "$MT5_FILES"
    LINE="MT5_FILES_DIR=$(printf '%q' "$MT5_FILES")"
    if grep -q '^MT5_FILES_DIR=' "$HOME_DIR/settings.env"; then
      LINE="$LINE" awk '/^MT5_FILES_DIR=/ { print ENVIRON["LINE"]; next } { print }' "$HOME_DIR/settings.env" \
        >"$HOME_DIR/settings.env.tmp" && mv "$HOME_DIR/settings.env.tmp" "$HOME_DIR/settings.env"
    else
      printf '\n# MetaTrader 5 shared folder: each scan leaves its orders here for the auto-trader.\n# To stop handing orders to MT5, change this line to: MT5_FILES_DIR=""\n%s\n' "$LINE" \
        >>"$HOME_DIR/settings.env"
    fi
    ok "Scans will hand their orders to MT5 via: $MT5_FILES"
  fi
fi

# --------------------------------------------------------------------------- #
step "Adding double-click shortcuts to $HOME_DIR"
Q_REPO="$(printf '%q' "$REPO")"
Q_HOME="$(printf '%q' "$HOME_DIR")"
shortcut() {  # shortcut "File name" <<'BODY' — body is bash; REPO/HYBRID_HOME pre-set, quoted
  local f="$HOME_DIR/$1.command"
  { echo '#!/bin/bash'; echo "REPO=$Q_REPO"; echo "HYBRID_HOME=$Q_HOME"; echo "export HYBRID_HOME"; cat; } >"$f"
  chmod +x "$f"
}
shortcut "Run scan now" <<'BODY'
# Double-click to scan the S&P 500 now (about 2 minutes), then open the report.
"$REPO/hybrid_scanner/mac/run_scan.sh"
rc=$?
[ -f "$HYBRID_HOME/latest-report.html" ] && open "$HYBRID_HOME/latest-report.html"
echo
read -n 1 -s -r -p "Finished. Press any key to close this window."
exit $rc
BODY
shortcut "Open latest report" <<'BODY'
# Double-click to open the most recent scan report in your browser.
if [ -f "$HYBRID_HOME/latest-report.html" ]; then
  open "$HYBRID_HOME/latest-report.html"
else
  echo "No report yet — double-click 'Run scan now' first."
  read -n 1 -s -r -p "Press any key to close this window."
fi
BODY
shortcut "Edit settings" <<'BODY'
# Double-click to change account size, risk per trade and other options.
open -e "$HYBRID_HOME/settings.env"
BODY
shortcut "Edit positions" <<'BODY'
# Double-click to list the stocks you hold. One line per position; delete it when you sell.
open -e "$HYBRID_HOME/positions.csv"
BODY
shortcut "Update scanner" <<'BODY'
# Double-click to download the latest version of the scanner and reinstall.
cd "$REPO" || exit 1
git pull --ff-only && ./hybrid_scanner/mac/install.sh --no-test
echo
read -n 1 -s -r -p "Finished. Press any key to close this window."
BODY
cat >"$HOME_DIR/HOW TO USE.txt" <<GUIDE
HYBRID SCANNER — QUICK GUIDE
============================

The scan runs automatically Monday–Friday at $(printf '%02d:%02d' "$SCAN_HOUR" "$SCAN_MINUTE")
(or as soon as the Mac wakes up, if it was asleep). A notification appears when it finishes.

DOUBLE-CLICK SHORTCUTS (in this folder)
  Run scan now.command        scan the S&P 500 now (~2 min), then open the report
  Open latest report.command  open the most recent report in your browser
  Edit settings.command       change account size, risk per trade, options
  Edit positions.command      list the stocks you hold; every report checks them
  AUTO-TRADING.txt            optional: let MetaTrader 5 place the signals automatically
  Update scanner.command      download the latest version and reinstall

  First time only: if macOS asks "Are you sure you want to open it?", click Open.

THE SAME IN TERMINAL (copy and paste)
  Run a scan now:          "$REPO/hybrid_scanner/mac/run_scan.sh"
  Open latest report:      open "$HOME_DIR/latest-report.html"
  Edit settings:           open -e "$HOME_DIR/settings.env"
  Edit positions:          open -e "$HOME_DIR/positions.csv"
  Update the scanner:      cd "$REPO" && git pull && ./hybrid_scanner/mac/install.sh --no-test
  Change the scan time:    cd "$REPO" && SCAN_HOUR=8 SCAN_MINUTE=0 ./hybrid_scanner/mac/install.sh --no-test
  Is the schedule active?  launchctl list | grep hybridscanner
  Stop the schedule:       "$REPO/hybrid_scanner/mac/uninstall.sh"

WHERE THINGS ARE
  Reports (one folder per day, kept 90 days):  $HOME_DIR/reports/
  Latest report:                               $HOME_DIR/latest-report.html
  Settings:                                    $HOME_DIR/settings.env
  Your positions:                              $HOME_DIR/positions.csv
  Logs (if something fails):                   $HOME_DIR/logs/

READING A REPORT
  My positions      each stock in positions.csv: buy price, today's price, profit/loss
                    in % and R, stop and target, and a status:
                      ● Holding — trend intact      ◐ Weakening — below its 20-day average
                      ✓ At or above target          ↘ Hit target, now back below it
                      ✗ Below your stop
                    Nothing is sold for you; the status is there to help you decide.
                    Blank stop/target are taken from the scanner's signal for that stock.
                    Optional 7th column "account" groups positions per account, with totals.
                    Broker symbols such as EXPD.NYSE or CINF.NAS can be typed as they are.
  Entry signals     stock, entry, stop, target, number of shares, chart.
                    Prices are from the signal day's close; check the live price first.
  Watch list        pulled back nicely, no trigger yet; candidates for the next days.
  Momentum leaders  all current leaders, strongest first.

Research output, not investment advice.
GUIDE
ok "Shortcuts: Run scan now · Open latest report · Edit settings · Edit positions · Update scanner · HOW TO USE.txt"

# --------------------------------------------------------------------------- #
if [ "$TEST" = 1 ]; then
  step "Test scan on 3 tickers (checks internet access, notifications, report)"
  TEST_OUT="$HOME_DIR/reports/install-test"
  if (cd "$REPO" && MPLBACKEND=Agg "$REPO/.venv/bin/python" -m hybrid_scanner.main \
        --tickers AAPL MSFT NVDA --alert-window 20 --plot \
        --output-dir "$TEST_OUT" --report "$TEST_OUT/report.html" \
        --notify macos --alert-title "Hybrid scan (install test)") >"$HOME_DIR/logs/install-test.log" 2>&1; then
    ok "Test scan worked — opening the test report"
    open "$TEST_OUT/report.html" || true
    echo "  If no notification appeared: System Settings → Notifications → Script Editor → Allow."
  else
    fail "Test scan failed. Details: $HOME_DIR/logs/install-test.log
  Most common cause: no internet access to Yahoo Finance (query1.finance.yahoo.com)."
  fi
fi

# --------------------------------------------------------------------------- #
if [ "$SCHEDULE" = 1 ]; then
  step "Scheduling the scan: Monday–Friday at $(printf '%02d:%02d' "$SCAN_HOUR" "$SCAN_MINUTE") (this Mac's time)"
  mkdir -p "$HOME/Library/LaunchAgents"
  {
    cat <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>$REPO/hybrid_scanner/mac/run_scan.sh</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>HYBRID_HOME</key><string>$HOME_DIR</string>
    <key>MPLBACKEND</key><string>Agg</string>
  </dict>
  <key>StartCalendarInterval</key>
  <array>
EOF
    for day in 1 2 3 4 5; do
      echo "    <dict><key>Weekday</key><integer>$day</integer><key>Hour</key><integer>$SCAN_HOUR</integer><key>Minute</key><integer>$SCAN_MINUTE</integer></dict>"
    done
    cat <<EOF
  </array>
  <key>StandardOutPath</key><string>$HOME_DIR/logs/launchd.log</string>
  <key>StandardErrorPath</key><string>$HOME_DIR/logs/launchd.log</string>
  <key>ProcessType</key><string>Background</string>
</dict>
</plist>
EOF
  } >"$PLIST"
  plutil -lint "$PLIST" >/dev/null || fail "Generated schedule file is invalid: $PLIST"
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$PLIST" || fail "Could not register the schedule with launchd."
  ok "Scheduled ($PLIST)"
  echo "  If the Mac is asleep at that time, the scan runs as soon as it wakes."
  echo "  If it is shut down, that day's scan is skipped."
fi

# --------------------------------------------------------------------------- #
step "Done"
cat <<EOF
  Shortcuts:      open "$HOME_DIR"   (double-click Run scan now; see HOW TO USE.txt)
  Reports:        $HOME_DIR/reports/<date>/report.html
  Latest report:  open "$HOME_DIR/latest-report.html"
  Settings:       $HOME_DIR/settings.env
  Run now:        $REPO/hybrid_scanner/mac/run_scan.sh
  Logs:           $HOME_DIR/logs/
  Remove:         $REPO/hybrid_scanner/mac/uninstall.sh
EOF
