import telebot
import requests
import time
from datetime import datetime, timedelta
import pandas as pd
from http.server import HTTPServer, BaseHTTPRequestHandler
import threading
import os

# Set timezone to UTC
os.environ['TZ'] = 'UTC'
time.tzset()

# ================== CONFIG ==================
TELEGRAM_BOT_TOKEN = "9138409587:AAG8uQBV2ffQI4ocaHcheQOEpaaOTxJQ9-c"

# ================== DATA FUNCTIONS ==================
def get_yahoo_candles(symbol, interval="1m", days=2):
    """Get candles from Yahoo Finance (free, no API key)"""
    url = "https://query1.finance.yahoo.com/v8/finance/chart"
    start = datetime.utcnow() - timedelta(days=days)
    end = datetime.utcnow()
    params = {
        "symbol": symbol,
        "interval": interval,
        "period1": int(start.timestamp()),
        "period2": int(end.timestamp())
    }
    try:
        resp = requests.get(url, params=params, timeout=20)
        data = resp.json()
        
        quotes = data.get("chart", {}).get("result", [{}])[0].get("indicators", {}).get("quote", [{}])[0]
        candles = []
        times = quotes.get("timestamp", [])
        opens = quotes.get("open", [])
        highs = quotes.get("high", [])
        lows = quotes.get("low", [])
        closes = quotes.get("close", [])
        
        for i, ts_val in enumerate(times):
            if i >= len(opens) or i >= len(highs) or i >= len(lows) or i >= len(closes):
                break
            candles.append({
                "time": datetime.fromtimestamp(ts_val, tz=datetime.utcnow().astimezone().tzinfo),
                "open": opens[i] if opens else 0,
                "high": highs[i] if highs else 0,
                "low": lows[i] if lows else 0,
                "close": closes[i] if closes else 0
            })
        return candles
    except Exception as e:
        print(f"Error fetching {symbol}: {e}")
        return []

# ================== SIGNAL ENGINE ==================
def detect_fvg(candles):
    """Detect Fair Value Gaps"""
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
    """Detect liquidity sweeps"""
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
    """Identify Asia session high/low (00:00 - 08:00 UTC)"""
    df = pd.DataFrame(candles)
    df['hour'] = df['time'].dt.hour
    asia_df = df[(df['hour'] >= 0) & (df['hour'] < 8)]
    if len(asia_df) == 0:
        return None, None
    return asia_df['high'].max(), asia_df['low'].min()

def detect_london_sweep(candles, asia_high, asia_low):
    """Detect London session sweep (08:00 - 16:00 UTC)"""
    df = pd.DataFrame(candles)
    df['hour'] = df['time'].dt.hour
    london_df = df[(df['hour'] >= 8) & (df['hour'] < 16)]
    if len(london_df) == 0:
        return False, False
    return london_df['high'].max() >= asia_high, london_df['low'].min() <= asia_low

def calculate_v_recovery(candles):
    """Detect V-shaped recovery"""
    df = pd.DataFrame(candles)
    if len(df) < 5:
        return False
    low_idx = df['low'].idxmin()
    high_idx = df['high'].idxmax()
    if high_idx > low_idx:
        if 3 <= high_idx - low_idx <= 7:
            return True
    return False

# ================== SIGNAL FUNCTIONS ==================
def get_all_signals():
    """Get signals for Gold, NQ, and ES"""
    signals = []
    
    # Gold (GC=F)
    try:
        candles = get_yahoo_candles("GC=F", "1m", days=2)
        if len(candles) >= 50:
            fvg_list = detect_fvg(candles)
            if fvg_list:
                bullish_sweep, bearish_sweep, sweep_levels = detect_liquidity_sweep(candles)
                for fvg in fvg_list[-3:]:
                    df = pd.DataFrame(candles)
                    entry = df.iloc[-1]['close']
                    if fvg['type'] == 'bullish':
                        sl = sweep_levels[0] if bullish_sweep else df.iloc[-1]['low'] - 5
                        tp1 = entry + 3 * (entry - sl)
                        tp2 = entry + 4 * (entry - sl)
                        if bullish_sweep:
                            signals.append(f"📈 **GOLD (XAUUSD) Long**\nEntry: ${entry:.2f}\nSL: ${sl:.2f}\nTP1: ${tp1:.2f} (3:1)\nTP2: ${tp2:.2f} (4:1)\nSetup: FVG + Sweep")
                            break
                    elif fvg['type'] == 'bearish':
                        sl = sweep_levels[1] if bearish_sweep else df.iloc[-1]['high'] + 5
                        tp1 = entry - 3 * (sl - entry)
                        tp2 = entry - 4 * (sl - entry)
                        if bearish_sweep:
                            signals.append(f"📉 **GOLD (XAUUSD) Short**\nEntry: ${entry:.2f}\nSL: ${sl:.2f}\nTP1: ${tp1:.2f} (3:1)\nTP2: ${tp2:.2f} (4:1)\nSetup: FVG + Sweep")
                            break
    except Exception as e:
        print(f"Gold error: {e}")
    
    # NQ (Nasdaq)
    try:
        candles = get_yahoo_candles("NQ=F", "1m", days=2)
        if len(candles) >= 50:
            asia_high, asia_low = detect_asia_session(candles)
            if asia_high and asia_low:
                swept_high, swept_low = detect_london_sweep(candles, asia_high, asia_low)
                fvg_list = detect_fvg(candles)
                if fvg_list and (swept_high or swept_low):
                    for fvg in fvg_list:
                        df = pd.DataFrame(candles)
                        last = df.iloc[-1]
                        entry = last['close']
                        if fvg['type'] == 'bullish':
                            sl = asia_low
                            tp1 = entry + 3 * (entry - sl)
                            tp2 = entry + 4 * (entry - sl)
                            signals.append(f"📈 **Nasdaq (NQ) Long**\nEntry: ${entry:.2f}\nSL: ${sl:.2f}\nTP1: ${tp1:.2f} (3:1)\nTP2: ${tp2:.2f} (4:1)\nSetup: London sweep + FVG")
                            break
                        else:
                            sl = asia_high
                            tp1 = entry - 3 * (sl - entry)
                            tp2 = entry - 4 * (sl - entry)
                            signals.append(f"📉 **Nasdaq (NQ) Short**\nEntry: ${entry:.2f}\nSL: ${sl:.2f}\nTP1: ${tp1:.2f} (3:1)\nTP2: ${tp2:.2f} (4:1)\nSetup: London sweep + FVG")
                            break
    except Exception as e:
        print(f"NQ error: {e}")
    
    # ES (S&P 500)
    try:
        candles = get_yahoo_candles("ES=F", "1m", days=2)
        if len(candles) >= 50:
            asia_high, asia_low = detect_asia_session(candles)
            if asia_high and asia_low:
                swept_high, swept_low = detect_london_sweep(candles, asia_high, asia_low)
                fvg_list = detect_fvg(candles)
                if fvg_list and (swept_high or swept_low):
                    for fvg in fvg_list:
                        df = pd.DataFrame(candles)
                        last = df.iloc[-1]
                        entry = last['close']
                        if fvg['type'] == 'bullish':
                            sl = asia_low
                            tp1 = entry + 3 * (entry - sl)
                            tp2 = entry + 4 * (entry - sl)
                            signals.append(f"📈 **S&P500 (ES) Long**\nEntry: ${entry:.2f}\nSL: ${sl:.2f}\nTP1: ${tp1:.2f} (3:1)\nTP2: ${tp2:.2f} (4:1)\nSetup: London sweep + FVG")
                            break
                        else:
                            sl = asia_high
                            tp1 = entry - 3 * (sl - entry)
                            tp2 = entry - 4 * (sl - entry)
                            signals.append(f"📉 **S&P500 (ES) Short**\nEntry: ${entry:.2f}\nSL: ${sl:.2f}\nTP1: ${tp1:.2f} (3:1)\nTP2: ${tp2:.2f} (4:1)\nSetup: London sweep + FVG")
                            break
    except Exception as e:
        print(f"ES error: {e}")
    
    return signals if signals else "📊 **No clear signals right now.**"

# ================== PORT BINDER (FOR RENDER/RAILWAY) ==================
class MyHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-type", "text/plain")
        self.end_headers()
        self.wfile.write(b"Bot is running...")

def run_server():
    port = int(os.environ.get('PORT', 10000))
    server = HTTPServer(('0.0.0.0', port), MyHandler)
    print(f"Server running on port {port}")
    server.serve_forever()

# ================== TELEGRAM BOT ==================
bot = telebot.TeleBot(TELEGRAM_BOT_TOKEN)

@bot.message_handler(commands=["start"])
def start(message):
    bot.reply_to(message, """
💹 **Trade Advisor Bot**

📌 **Strategies:**
• **Gold (XAUUSD)** — FVG + Sweep
• **Nasdaq (NQ)** — London sweep + FVG
• **S&P500 (ES)** — London sweep + FVG

⚡️ Commands:
/start - This menu
/check - All signals (Gold, NQ, ES)
/gold - Gold only
/nq - Nasdaq only
/es - S&P500 only

💰 Cost: $0 | 🚀 Data: Yahoo Finance

📢 **Available to everyone!**
""", parse_mode="Markdown")

@bot.message_handler(commands=["check"])
def check_signals(message):
    bot.reply_to(message, "⏳ Fetching all signals...")
    time.sleep(2)
    all_signals = get_all_signals()
    bot.reply_to(message, all_signals)

@bot.message_handler(commands=["gold"])
def check_gold(message):
    bot.reply_to(message, "⏳ Checking Gold...")
    time.sleep(2)
    try:
        candles = get_yahoo_candles("GC=F", "1m", days=2)
        if len(candles) < 50:
            bot.reply_to(message, "📊 **Gold:** Not enough data.")
        else:
            fvg_list = detect_fvg(candles)
            if not fvg_list:
                bot.reply_to(message, "📊 **Gold:** No FVG detected.")
            else:
                bullish_sweep, bearish_sweep, sweep_levels = detect_liquidity_sweep(candles)
                for fvg in fvg_list[-3:]:
                    df = pd.DataFrame(candles)
                    entry = df.iloc[-1]['close']
                    if fvg['type'] == 'bullish':
                        sl = sweep_levels[0] if bullish_sweep else df.iloc[-1]['low'] - 5
                        tp1 = entry + 3 * (entry - sl)
                        tp2 = entry + 4 * (entry - sl)
                        if bullish_sweep:
                            bot.reply_to(message, f"📈 **Gold Long**\nEntry: ${entry:.2f}\nSL: ${sl:.2f}\nTP1: ${tp1:.2f} (3:1)\nTP2: ${tp2:.2f} (4:1)")
                            return
                        bot.reply_to(message, "📊 **Gold:** FVG detected, no sweep.")
                        return
                    elif fvg['type'] == 'bearish':
                        sl = sweep_levels[1] if bearish_sweep else df.iloc[-1]['high'] + 5
                        tp1 = entry - 3 * (sl - entry)
                        tp2 = entry - 4 * (sl - entry)
                        if bearish_sweep:
                            bot.reply_to(message, f"📉 **Gold Short**\nEntry: ${entry:.2f}\nSL: ${sl:.2f}\nTP1: ${tp1:.2f} (3:1)\nTP2: ${tp2:.2f} (4:1)")
                            return
                        bot.reply_to(message, "📊 **Gold:** FVG detected, no sweep.")
                        return
    except Exception as e:
        bot.reply_to(message, f"📊 **Gold:** {str(e)[:60]}")

@bot.message_handler(commands=["nq"])
def check_nq(message):
    bot.reply_to(message, "⏳ Checking NQ...")
    time.sleep(2)
    try:
        candles = get_yahoo_candles("NQ=F", "1m", days=2)
        if len(candles) < 50:
            bot.reply_to(message, "📊 **NQ:** Not enough data.")
            return
        asia_high, asia_low = detect_asia_session(candles)
        if not asia_high or not asia_low:
            bot.reply_to(message, "📊 **NQ:** Asia session data unavailable.")
            return
        swept_high, swept_low = detect_london_sweep(candles, asia_high, asia_low)
        fvg_list = detect_fvg(candles)
        if not fvg_list:
            bot.reply_to(message, "📊 **NQ:** No FVG detected.")
            return
        if not (swept_high or swept_low):
            bot.reply_to(message, "📊 **NQ:** FVG detected, no London sweep.")
            return
        for fvg in fvg_list:
            df = pd.DataFrame(candles)
            last = df.iloc[-1]
            entry = last['close']
            if fvg['type'] == 'bullish':
                sl = asia_low
                tp1 = entry + 3 * (entry - sl)
                tp2 = entry + 4 * (entry - sl)
                bot.reply_to(message, f"📈 **Nasdaq Long**\nEntry: ${entry:.2f}\nSL: ${sl:.2f}\nTP1: ${tp1:.2f} (3:1)\nTP2: ${tp2:.2f} (4:1)")
                return
            else:
                sl = asia_high
                tp1 = entry - 3 * (sl - entry)
                tp2 = entry - 4 * (sl - entry)
                bot.reply_to(message, f"📉 **Nasdaq Short**\nEntry: ${entry:.2f}\nSL: ${sl:.2f}\nTP1: ${tp1:.2f} (3:1)\nTP2: ${tp2:.2f} (4:1)")
                return
    except Exception as e:
        bot.reply_to(message, f"📊 **NQ:** {str(e)[:60]}")

@bot.message_handler(commands=["es"])
def check_es(message):
    bot.reply_to(message, "⏳ Checking ES...")
    time.sleep(2)
    try:
        candles = get_yahoo_candles("ES=F", "1m", days=2)
        if len(candles) < 50:
            bot.reply_to(message, "📊 **ES:** Not enough data.")
            return
        asia_high, asia_low = detect_asia_session(candles)
        if not asia_high or not asia_low:
            bot.reply_to(message, "📊 **ES:** Asia session data unavailable.")
            return
        swept_high, swept_low = detect_london_sweep(candles, asia_high, asia_low)
        fvg_list = detect_fvg(candles)
        if not fvg_list:
            bot.reply_to(message, "📊 **ES:** No FVG detected.")
            return
        if not (swept_high or swept_low):
            bot.reply_to(message, "📊 **ES:** FVG detected, no London sweep.")
            return
        for fvg in fvg_list:
            df = pd.DataFrame(candles)
            last = df.iloc[-1]
            entry = last['close']
            if fvg['type'] == 'bullish':
                sl = asia_low
                tp1 = entry + 3 * (entry - sl)
                tp2 = entry + 4 * (entry - sl)
                bot.reply_to(message, f"📈 **S&P500 Long**\nEntry: ${entry:.2f}\nSL: ${sl:.2f}\nTP1: ${tp1:.2f} (3:1)\nTP2: ${tp2:.2f} (4:1)")
                return
            else:
                sl = asia_high
                tp1 = entry - 3 * (sl - entry)
                tp2 = entry - 4 * (sl - entry)
                bot.reply_to(message, f"📉 **S&P500 Short**\nEntry: ${entry:.2f}\nSL: ${sl:.2f}\nTP1: ${tp1:.2f} (3:1)\nTP2: ${tp2:.2f} (4:1)")
                return
    except Exception as e:
        bot.reply_to(message, f"📊 **ES:** {str(e)[:60]}")

# ================== MAIN ==================
if __name__ == "__main__":
    print("🤖 Starting Trade Advisor Bot...")
    threading.Thread(target=run_server, daemon=True).start()
    bot.infinity_polling()
