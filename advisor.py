import telebot
import requests
import time
from datetime import datetime
import pandas as pd
from http.server import HTTPServer, BaseHTTPRequestHandler
import threading

# ================== CONFIG ==================
TELEGRAM_BOT_TOKEN = "9138409587:AAG8uQBV2ffQI4ocaHcheQOEpaaOTxJQ9-c"

# ================== DATA FUNCTIONS ==================
def get_yahoo_candles(symbol, interval="1m", days=2):
    url = "https://query1.finance.yahoo.com/v8/finance/chart"
    start = datetime.now() - __import__('datetime').timedelta(days=days)
    end = datetime.now()
    params = {
        "symbol": symbol,
        "interval": interval,
        "period1": int(start.timestamp()),
        "period2": int(end.timestamp())
    }
    resp = requests.get(url, params=params, timeout=20)
    data = resp.json()
    try:
        quotes = data.get("chart", {}).get("result", [{}])[0].get("indicators", {}).get("quote", [{}])[0]
        candles = []
        times = quotes.get("timestamp", [])
        opens = quotes.get("open", [])
        highs = quotes.get("high", [])
        lows = quotes.get("low", [])
        closes = quotes.get("close", [])
        for i, ts_val in enumerate(times):
            candles.append({
                "time": datetime.fromtimestamp(ts_val),
                "open": opens[i] if opens else 0,
                "high": highs[i] if highs else 0,
                "low": lows[i] if lows else 0,
                "close": closes[i] if closes else 0
            })
        return candles
    except Exception as e:
        print(f"Error fetching {symbol}: {e}")
        return []

def detect_fvg(candles):
    df = pd.DataFrame(candles)
    if len(df) < 3:
        return []
    fvg_list = []
    for i in range(len(df) - 2):
        if df.iloc[i + 2]['high'] < df.iloc[i]['low']:
            fvg_list.append({"type": "bullish", "gap_low": df.iloc[i + 2]['high'], "gap_high": df.iloc[i]['low']})
        if df.iloc[i + 2]['low'] > df.iloc[i]['high']:
            fvg_list.append({"type": "bearish", "gap_low": df.iloc[i]['high'], "gap_high": df.iloc[i + 2]['low']})
    return fvg_list

def detect_liquidity_sweep(candles, window=10):
    df = pd.DataFrame(candles)
    if len(df) < window:
        return False, False, (0, 0)
    recent_high = df['high'].iloc[-window:].max()
    recent_low = df['low'].iloc[-window:].min()
    last = df.iloc[-1]
    prev = df.iloc[-2]
    bullish_sweep = (last['low'] < recent_low and last['close'] > prev['close'])
    bearish_sweep = (last['high'] > recent_high and last['close'] < prev['close'])
    return bullish_sweep, bearish_sweep, (recent_low, recent_high)

def detect_asia_session(candles):
    df = pd.DataFrame(candles)
    df['hour'] = df['time'].dt.hour
    asia_df = df[(df['hour'] >= 0) & (df['hour'] < 8)]
    if len(asia_df) == 0:
        return None, None
    return asia_df['high'].max(), asia_df['low'].min()

def detect_london_sweep(candles, asia_high, asia_low):
    df = pd.DataFrame(candles)
    df['hour'] = df['time'].dt.hour
    london_df = df[(df['hour'] >= 8) & (df['hour'] < 16)]
    if len(london_df) == 0:
        return False, False
    return london_df['high'].max() >= asia_high, london_df['low'].min() <= asia_low

def calculate_v_recovery(candles):
    df = pd.DataFrame(candles)
    if len(df) < 5:
        return False
    low_idx = df['low'].idxmin()
    high_idx = df['high'].idxmax()
    if high_idx > low_idx:
        if 3 <= high_idx - low_idx <= 7:
            return True
    return False

def check_nq_es_signals():
    signals = []
    for symbol in ["NQ=F", "ES=F"]:
        try:
            candles = get_yahoo_candles(symbol, "1m", days=2)
            if len(candles) < 50:
                continue
            name = symbol.replace("=F", "")
            asia_high, asia_low = detect_asia_session(candles)
            if not asia_high or not asia_low:
                continue
            swept_high, swept_low = detect_london_sweep(candles, asia_high, asia_low)
            fvg_list = detect_fvg(candles)
            if not fvg_list:
                continue
            v_recovery = calculate_v_recovery(candles)
            if not (swept_high or swept_low) or not v_recovery:
                continue
            for fvg in fvg_list:
                df = pd.DataFrame(candles)
                last = df.iloc[-1]
                entry = last['close']
                if fvg['type'] == 'bullish':
                    sl = asia_low
                    tp1 = entry + 3 * (entry - sl)
                    tp2 = entry + 4 * (entry - sl)
                    sig = f"📈 **{name} Long**\nEntry: ${entry:.2f}\nSL: ${sl:.2f}\nTP1: ${tp1:.2f} (3:1)\nTP2: ${tp2:.2f} (4:1)"
                    signals.append(sig)
                    break
                else:
                    sl = asia_high
                    tp1 = entry - 3 * (sl - entry)
                    tp2 = entry - 4 * (sl - entry)
                    sig = f"📉 **{name} Short**\nEntry: ${entry:.2f}\nSL: ${sl:.2f}\nTP1: ${tp1:.2f} (3:1)\nTP2: ${tp2:.2f} (4:1)"
                    signals.append(sig)
                    break
        except Exception as e:
            print(f"Error {symbol}: {e}")
    return "\n\n".join(signals) if signals else "📊 **NQ/ES:** No clear signals."

def check_gold_signals():
    try:
        candles = get_yahoo_candles("GC=F", "1m", days=2)
        if len(candles) < 50:
            return "📊 **Gold:** Not enough data."
        fvg_list = detect_fvg(candles)
        if not fvg_list:
            return "📊 **Gold:** No FVG detected."
        bullish_sweep, bearish_sweep, sweep_levels = detect_liquidity_sweep(candles)
        for fvg in fvg_list[-3:]:
            df = pd.DataFrame(candles)
            entry = df.iloc[-1]['close']
            if fvg['type'] == 'bullish':
                sl = sweep_levels[0] if bullish_sweep else df.iloc[-1]['low'] - 5
                tp1 = entry + 3 * (entry - sl)
                tp2 = entry + 4 * (entry - sl)
                if bullish_sweep:
                    return f"📈 **Gold Long**\nEntry: ${entry:.2f}\nSL: ${sl:.2f}\nTP1: ${tp1:.2f} (3:1)\nTP2: ${tp2:.2f} (4:1)"
            elif fvg['type'] == 'bearish':
                sl = sweep_levels[1] if bearish_sweep else df.iloc[-1]['high'] + 5
                tp1 = entry - 3 * (sl - entry)
                tp2 = entry - 4 * (sl - entry)
                if bearish_sweep:
                    return f"📉 **Gold Short**\nEntry: ${entry:.2f}\nSL: ${sl:.2f}\nTP1: ${tp1:.2f} (3:1)\nTP2: ${tp2:.2f} (4:1)"
        return "📊 **Gold:** No clear signals."
    except Exception as e:
        return f"📊 **Gold:** {str(e)[:60]}"

# ================== PORT BINDER (FOR RENDER) ==================
class MyHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-type", "text/plain")
        self.end_headers()
        self.wfile.write(b"Bot is running...")

def run_server():
    port = int(10000)
    server = HTTPServer(('0.0.0.0', port), MyHandler)
    print(f"Server running on port {port}")
    server.serve_forever()

# ================== TELEGRAM BOT ==================
bot = telebot.TeleBot(TELEGRAM_BOT_TOKEN)

@bot.message_handler(commands=["start"])
def start(message):
    bot.reply_to(message, "💹 **Trade Advisor Bot**\n\n/check - All signals\n/gold - Gold only\n/nq - NQ/ES only", parse_mode="Markdown")

@bot.message_handler(commands=["check"])
def check_signals(message):
    bot.reply_to(message, "⏳ Fetching signals...")
    time.sleep(1)
    nq = check_nq_es_signals()
    gold = check_gold_signals()
    bot.reply_to(message, nq + "\n\n" + gold)

@bot.message_handler(commands=["gold"])
def check_gold(message):
    bot.reply_to(message, "⏳ Checking Gold...")
    time.sleep(1)
    bot.reply_to(message, check_gold_signals())

@bot.message_handler(commands=["nq"])
def check_nq(message):
    bot.reply_to(message, "⏳ Checking NQ/ES...")
    time.sleep(1)
    bot.reply_to(message, check_nq_es_signals())

# ================== MAIN ==================
if __name__ == "__main__":
    print("🤖 Starting Trade Advisor Bot...")
    threading.Thread(target=run_server, daemon=True).start()
    bot.infinity_polling()
