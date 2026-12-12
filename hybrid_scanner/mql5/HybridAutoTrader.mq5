//+------------------------------------------------------------------+
//| HybridAutoTrader.mq5                                             |
//|                                                                  |
//| Places the hybrid scanner's entry signals automatically.         |
//|                                                                  |
//| The scanner (hybrid_scanner, --mt5-orders) writes                |
//| hybrid_orders.csv to MT5's Common\Files folder after each        |
//| evening scan. Every minute this EA reads it and, once the        |
//| stock's market is open, buys at market with the signal's stop-  |
//| loss and take-profit attached.                                   |
//|                                                                  |
//| Safety rules (all inputs):                                       |
//|  * DryRun: log and notify what WOULD be traded, place nothing.   |
//|  * Size from live equity x RiskPercent; never rounded up past it.|
//|    One position's value is capped at MaxPositionValuePercent.    |
//|  * At most MaxOpenPositions of its own positions, and their      |
//|    combined risk to stop under MaxTotalRiskPercent of equity.    |
//|  * No second position in a symbol it already holds.              |
//|  * Skips if the price is already at the stop, or has run more    |
//|    than MaxChaseR risk units above the signal's entry.           |
//|  * Pauses all new orders if equity falls PauseDrawdownPercent    |
//|    below the equity it started with.                             |
//|  * Each order id is handled once (hybrid_processed.txt), so a    |
//|    restart or re-read never duplicates an order.                 |
//| It only touches positions carrying its MagicNumber: your manual  |
//| trades are never counted, modified or closed.                    |
//+------------------------------------------------------------------+
#property copyright "Investocksgeneva hybrid scanner"
#property version   "1.00"
#property description "Places hybrid scanner signals with SL/TP, within hard risk limits."

#include <Trade\Trade.mqh>

input bool   DryRun               = true;    // DryRun: notify only, place no orders
input bool   TradingEnabled       = true;    // Master switch for new orders
input double RiskPercent          = 1.0;     // Risk per trade, % of equity
input int    MaxOpenPositions     = 3;       // Max positions opened by this EA
input double MaxTotalRiskPercent  = 3.0;     // Max combined risk to stops, % of equity
input double PauseDrawdownPercent = 15.0;    // Pause new orders below start equity - this %
input double MaxPositionValuePercent = 100.0; // Cap one position's value, % of equity
input double MaxChaseR            = 0.5;     // Skip if price > entry + this x (entry - stop)
input string SymbolSuffixes       = ".NYSE,.NAS,.US,"; // Broker suffixes to try (last empty = none)
input string OrdersFile           = "hybrid_orders.csv";
input bool   PushNotifications    = true;    // Send alerts to the MT5 phone app
input long   MagicNumber          = 20261212;
input int    TimerSeconds         = 60;
input bool   ResetStartEquity     = false;   // Set true once to restart the drawdown baseline

const string DONE_FILE = "hybrid_processed.txt";
const string DRY_DONE_FILE = "hybrid_processed_dryrun.txt";   // dry run keeps its own list
const string LOG_FILE  = "hybrid_trades_log.csv";

CTrade trade;
string g_status = "starting";
bool   g_pause_notified = false;

//+------------------------------------------------------------------+
string StartEquityKey()
  {
   return "HybridAT_Start_" + IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN));
  }

void Notify(const string msg)
  {
   string text = (DryRun ? "[DRY RUN] " : "") + "Hybrid: " + msg;
   Print(text);
   if(PushNotifications)
      SendNotification(text);   // fails silently if no MetaQuotes ID is set
  }

//+------------------------------------------------------------------+
//| Processed-id bookkeeping (Common\Files, survives restarts)       |
//+------------------------------------------------------------------+
bool IsDone(const string id)
  {
   int h = FileOpen(DryRun ? DRY_DONE_FILE : DONE_FILE, FILE_READ | FILE_TXT | FILE_ANSI | FILE_COMMON | FILE_SHARE_READ);
   if(h == INVALID_HANDLE)
      return false;
   bool found = false;
   while(!FileIsEnding(h))
     {
      string line = FileReadString(h);
      string parts[];
      if(StringSplit(line, ',', parts) > 0 && parts[0] == id)
        {
         found = true;
         break;
        }
     }
   FileClose(h);
   return found;
  }

void AppendLine(const string file, const string line)
  {
   int h = FileOpen(file, FILE_READ | FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_COMMON | FILE_SHARE_READ);
   if(h == INVALID_HANDLE)
     {
      Print("Hybrid: cannot write ", file, " error ", GetLastError());
      return;
     }
   FileSeek(h, 0, SEEK_END);
   FileWriteString(h, line + "\r\n");
   FileClose(h);
  }

// Record a final outcome: the id is never retried after this.
void MarkDone(const string id, const string status, const string detail)
  {
   string stamp = TimeToString(TimeCurrent(), TIME_DATE | TIME_MINUTES);
   AppendLine(DryRun ? DRY_DONE_FILE : DONE_FILE, id + "," + status + "," + stamp);
   AppendLine(LOG_FILE, stamp + "," + id + "," + status + "," + detail + (DryRun ? ",dry-run" : ""));
  }

//+------------------------------------------------------------------+
//| Symbols and prices                                               |
//+------------------------------------------------------------------+
string ResolveSymbol(const string ticker)
  {
   string suffixes[];
   int n = StringSplit(SymbolSuffixes, ',', suffixes);
   string bases[2];
   bases[0] = ticker;
   bases[1] = ticker;
   StringReplace(bases[1], "-", ".");   // BRK-B (Yahoo) -> BRK.B (broker)
   for(int b = 0; b < 2; b++)
      for(int i = 0; i < n; i++)
        {
         string name = bases[b] + suffixes[i];
         bool custom = false;
         if(SymbolExist(name, custom) && SymbolSelect(name, true))
            return name;
        }
   return "";
  }

// True when the symbol is tradable and quoting right now.
bool MarketLive(const string sym, MqlTick &tick)
  {
   if(SymbolInfoInteger(sym, SYMBOL_TRADE_MODE) != SYMBOL_TRADE_MODE_FULL)
      return false;
   if(!SymbolInfoTick(sym, tick) || tick.ask <= 0)
      return false;
   return (TimeCurrent() - tick.time) < 300;
  }

double RoundToTick(const string sym, const double price)
  {
   double ts = SymbolInfoDouble(sym, SYMBOL_TRADE_TICK_SIZE);
   int digits = (int)SymbolInfoInteger(sym, SYMBOL_DIGITS);
   if(ts > 0)
      return NormalizeDouble(MathRound(price / ts) * ts, digits);
   return NormalizeDouble(price, digits);
  }

// Money lost on `volume` if price goes from `from` to `to` (positive number).
double LossMoney(const string sym, const double volume, const double from, const double to)
  {
   double profit = 0;
   if(!OrderCalcProfit(ORDER_TYPE_BUY, sym, volume, from, to, profit))
      return -1;
   return MathMax(0.0, -profit);
  }

//+------------------------------------------------------------------+
//| This EA's open exposure                                          |
//+------------------------------------------------------------------+
int OwnPositions(double &risk_money, const string sym_check, bool &holds_sym)
  {
   int count = 0;
   risk_money = 0;
   holds_sym = false;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0 || PositionGetInteger(POSITION_MAGIC) != MagicNumber)
         continue;
      count++;
      string s = PositionGetString(POSITION_SYMBOL);
      if(s == sym_check)
         holds_sym = true;
      double sl = PositionGetDouble(POSITION_SL);
      if(sl > 0)
        {
         double loss = LossMoney(s, PositionGetDouble(POSITION_VOLUME), PositionGetDouble(POSITION_PRICE_OPEN), sl);
         if(loss > 0)
            risk_money += loss;
        }
     }
   return count;
  }

//+------------------------------------------------------------------+
//| One order line                                                   |
//+------------------------------------------------------------------+
// Returns true if the order reached a final state (done, skipped, expired).
bool HandleOrder(const string id, const string ticker, const double entry, const double stop,
                 const double target, const datetime valid_until)
  {
   if(TimeCurrent() > valid_until + 86400)
     {
      MarkDone(id, "expired", "not filled by " + TimeToString(valid_until, TIME_DATE));
      return true;
     }
   string sym = ResolveSymbol(ticker);
   if(sym == "")
     {
      MarkDone(id, "skipped", "no broker symbol for " + ticker);
      Notify(ticker + " skipped: symbol not found at this broker");
      return true;
     }
   MqlTick tick;
   if(!MarketLive(sym, tick))
      return false;   // market closed: try again next minute

   double ask = tick.ask;
   double risk_ps = entry - stop;
   if(ask <= stop)
     {
      MarkDone(id, "skipped", StringFormat("%s at %.2f already at/below stop %.2f", sym, ask, stop));
      Notify(StringFormat("%s skipped: price %.2f already below stop %.2f", sym, ask, stop));
      return true;
     }
   if(ask > entry + MaxChaseR * risk_ps)
     {
      MarkDone(id, "skipped", StringFormat("%s at %.2f ran above entry %.2f + %.1fR", sym, ask, entry, MaxChaseR));
      Notify(StringFormat("%s skipped: price %.2f too far above signal entry %.2f", sym, ask, entry));
      return true;
     }

   double equity = AccountInfoDouble(ACCOUNT_EQUITY);
   double open_risk;
   bool holds;
   int open_count = OwnPositions(open_risk, sym, holds);
   if(holds)
     {
      MarkDone(id, "skipped", sym + " already held by the auto-trader");
      return true;
     }
   if(open_count >= MaxOpenPositions)
     {
      MarkDone(id, "skipped", StringFormat("max %d positions reached", MaxOpenPositions));
      Notify(StringFormat("%s skipped: already %d positions open", sym, open_count));
      return true;
     }

   // Size: risk money / loss per 1 lot from ask to stop, rounded DOWN to the volume step.
   double sl = RoundToTick(sym, stop);
   double tp = RoundToTick(sym, target);
   double loss_per_lot = LossMoney(sym, 1.0, ask, sl);
   if(loss_per_lot <= 0)
     {
      MarkDone(id, "failed", sym + " cannot compute risk per lot");
      Notify(sym + " skipped: cannot compute position size");
      return true;
     }
   double budget = equity * RiskPercent / 100.0;
   double step = SymbolInfoDouble(sym, SYMBOL_VOLUME_STEP);
   double vmin = SymbolInfoDouble(sym, SYMBOL_VOLUME_MIN);
   double vmax = SymbolInfoDouble(sym, SYMBOL_VOLUME_MAX);
   int vdigits = (int)MathMax(0.0, MathCeil(-MathLog10(step)));
   double volume = NormalizeDouble(MathFloor(budget / loss_per_lot / step + 1e-9) * step, vdigits);
   double contract = SymbolInfoDouble(sym, SYMBOL_TRADE_CONTRACT_SIZE);
   if(contract <= 0)
      contract = 1.0;
   double vcap = MathFloor(equity * MaxPositionValuePercent / 100.0 / (ask * contract) / step + 1e-9) * step;
   volume = NormalizeDouble(MathMin(volume, MathMin(vcap, vmax)), vdigits);
   if(volume < vmin)
     {
      MarkDone(id, "skipped", StringFormat("%s min volume %.2f risks more than %.2f", sym, vmin, budget));
      Notify(StringFormat("%s skipped: smallest size (%.2f) would risk more than %.1f%%", sym, vmin, RiskPercent));
      return true;
     }
   double new_risk = loss_per_lot * volume;
   if(open_risk + new_risk > equity * MaxTotalRiskPercent / 100.0)
     {
      MarkDone(id, "skipped", StringFormat("total risk cap %.1f%% reached", MaxTotalRiskPercent));
      Notify(StringFormat("%s skipped: total risk would exceed %.1f%%", sym, MaxTotalRiskPercent));
      return true;
     }
   double margin = 0;
   if(!OrderCalcMargin(ORDER_TYPE_BUY, sym, volume, ask, margin) ||
      margin > AccountInfoDouble(ACCOUNT_MARGIN_FREE) * 0.9)
     {
      MarkDone(id, "skipped", sym + " not enough free margin");
      Notify(sym + " skipped: not enough free margin");
      return true;
     }
   double min_dist = (double)SymbolInfoInteger(sym, SYMBOL_TRADE_STOPS_LEVEL) * SymbolInfoDouble(sym, SYMBOL_POINT);
   if(ask - sl <= min_dist || tp - ask <= min_dist)
     {
      MarkDone(id, "skipped", sym + " stop/target too close for the broker");
      return true;
     }

   string what = StringFormat("BUY %s %s @ ~%.2f  SL %.2f  TP %.2f  risk %.2f %s",
                              DoubleToString(volume, vdigits), sym, ask, sl, tp, new_risk,
                              AccountInfoString(ACCOUNT_CURRENCY));
   if(DryRun)
     {
      MarkDone(id, "dry-run", what);
      Notify("would " + what);
      return true;
     }

   trade.SetExpertMagicNumber((ulong)MagicNumber);
   trade.SetTypeFillingBySymbol(sym);
   trade.SetDeviationInPoints(50);
   if(trade.Buy(volume, sym, 0.0, sl, tp, "HYB " + id) &&
      (trade.ResultRetcode() == TRADE_RETCODE_DONE || trade.ResultRetcode() == TRADE_RETCODE_PLACED))
     {
      MarkDone(id, "placed", what);
      Notify(what);
      return true;
     }
   uint rc = trade.ResultRetcode();
   if(rc == TRADE_RETCODE_MARKET_CLOSED || rc == TRADE_RETCODE_REQUOTE || rc == TRADE_RETCODE_PRICE_CHANGED ||
      rc == TRADE_RETCODE_PRICE_OFF || rc == TRADE_RETCODE_CONNECTION || rc == TRADE_RETCODE_TIMEOUT)
     {
      Print("Hybrid: ", sym, " temporary error ", rc, " ", trade.ResultRetcodeDescription(), " - retrying");
      return false;
     }
   MarkDone(id, "failed", StringFormat("%s retcode %d %s", sym, rc, trade.ResultRetcodeDescription()));
   Notify(StringFormat("%s order FAILED: %s", sym, trade.ResultRetcodeDescription()));
   return true;
  }

//+------------------------------------------------------------------+
void ProcessOrders()
  {
   int h = FileOpen(OrdersFile, FILE_READ | FILE_TXT | FILE_ANSI | FILE_COMMON | FILE_SHARE_READ);
   if(h == INVALID_HANDLE)
     {
      g_status = "waiting for " + OrdersFile;
      return;
     }
   string lines[];
   int n = 0;
   while(!FileIsEnding(h))
     {
      string line = FileReadString(h);
      StringTrimRight(line);
      StringTrimLeft(line);
      if(line == "" || StringFind(line, "id,") == 0)
         continue;
      ArrayResize(lines, n + 1);
      lines[n++] = line;
     }
   FileClose(h);

   int pending = 0;
   for(int i = 0; i < n; i++)
     {
      string f[];
      if(StringSplit(lines[i], ',', f) < 7)
         continue;
      string id = f[0];
      if(IsDone(id))
         continue;
      if(!HandleOrder(id, f[2], StringToDouble(f[3]), StringToDouble(f[4]), StringToDouble(f[5]),
                      StringToTime(f[6])))
         pending++;
     }
   g_status = pending > 0 ? StringFormat("%d order(s) waiting for the market to open", pending)
                          : "no orders waiting";
  }

void ShowStatus()
  {
   double risk;
   bool dummy;
   int count = OwnPositions(risk, "", dummy);
   double start = GlobalVariableGet(StartEquityKey());
   Comment(StringFormat("Hybrid auto-trader %s%s\n%s\nPositions %d/%d | risk to stops %.2f (cap %.1f%%) | "
                        "equity %.2f (pause below %.2f)",
                        TradingEnabled ? "ON" : "OFF", DryRun ? " - DRY RUN, no real orders" : "",
                        g_status, count, MaxOpenPositions, risk, MaxTotalRiskPercent,
                        AccountInfoDouble(ACCOUNT_EQUITY), start * (1 - PauseDrawdownPercent / 100.0)));
  }

//+------------------------------------------------------------------+
int OnInit()
  {
   if(ResetStartEquity || !GlobalVariableCheck(StartEquityKey()))
      GlobalVariableSet(StartEquityKey(), AccountInfoDouble(ACCOUNT_EQUITY));
   EventSetTimer(MathMax(10, TimerSeconds));
   Print("Hybrid auto-trader started. Start equity ", GlobalVariableGet(StartEquityKey()),
         DryRun ? " (dry run)" : "");
   OnTimer();
   return INIT_SUCCEEDED;
  }

void OnDeinit(const int reason)
  {
   EventKillTimer();
   Comment("");
  }

void OnTimer()
  {
   GlobalVariableSet(StartEquityKey(), GlobalVariableGet(StartEquityKey()));   // keep it from expiring
   if(!TradingEnabled)
     {
      g_status = "TradingEnabled is off: no new orders";
     }
   else if(!DryRun && (!TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) || !MQLInfoInteger(MQL_TRADE_ALLOWED)))
     {
      g_status = "Algo Trading is switched off in MT5: press the Algo Trading button";
     }
   else if(AccountInfoDouble(ACCOUNT_EQUITY) <
           GlobalVariableGet(StartEquityKey()) * (1 - PauseDrawdownPercent / 100.0))
     {
      g_status = "PAUSED: equity fell more than " + DoubleToString(PauseDrawdownPercent, 0) + "% from start";
      if(!g_pause_notified)
         Notify(g_status + ". No new orders until you reset it.");
      g_pause_notified = true;
     }
   else
     {
      g_pause_notified = false;
      ProcessOrders();
     }
   ShowStatus();
  }

void OnTick() {}
//+------------------------------------------------------------------+
