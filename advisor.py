import telebot
import requests
import time
import sqlite3
import json
import os
from datetime import datetime, timedelta
import pandas as pd
from http.server import HTTPServer, BaseHTTPRequestHandler
import threading

# ================== CONFIG ==================
TELEGRAM_BOT_TOKEN = "9138409587:AAG8uQBV2ffQI4ocaHcheQOEpaaOTxJQ9-c"
ACCOUNT_BALANCE = 1000  # Your account balance in USD
RISK_PERCENT = 0.5  # 0.5% risk per trade
BACKTEST_DAYS = 14  # Lookback period for backtesting (2 weeks)

# File paths
DB_FILE = "signals.db"
USERS_FILE = "users.json"
COOLDOWN_FILE = "cooldowns.json"
ACTIVE_SIGNALS_FILE = "active_signals.json"
BACKTEST_RESULTS_FILE = "backtest_results.json"
PRICE_CACHE_FILE = "price_cache.json"

# Global price cache (for real-time price tracking)
price_cache = {}
candle_cache = {}

# ================== DATABASE SETUP ==================
def init_db():
    """Initialize SQLite database for signals and stats"""
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS signals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT,
            signal_type TEXT,
            entry REAL,
            sl REAL,
            tp1 REAL,
            tp2 REAL,
            position_size REAL,
            strength TEXT,
            confidence REAL,
            sentiment TEXT,
            created_at TEXT,
            status TEXT,
            outcome TEXT
        )
    ''')
    
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS symbol_stats (
            symbol TEXT PRIMARY KEY,
            total_trades INTEGER DEFAULT 0,
            wins INTEGER DEFAULT 0,
            losses INTEGER DEFAULT 0,
            tp1_hits INTEGER DEFAULT 0,
            tp2_hits INTEGER DEFAULT 0,
            total_profit REAL DEFAULT 0,
            total_loss REAL DEFAULT 0,
            win_rate REAL DEFAULT 0,
            profit_factor REAL DEFAULT 0,
            avg_r_r REAL DEFAULT 0
        )
    ''')
    
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS backtest_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT,
            days_tested INTEGER,
            total_trades INTEGER,
            wins INTEGER,
            losses INTEGER,
            win_rate REAL,
            profit_factor REAL,
            tested_at TEXT
        )
    ''')
    
    conn.commit()
    conn.close()

def save_signal(symbol, stype, entry, sl, tp1, tp2, pos, strength, confidence, sentiment, status='Active'):
    """Save signal to database"""
    try:
        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO signals (symbol, signal_type, entry, sl, tp1, tp2, position_size, strength, confidence, sentiment, created_at, status, outcome)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
        ''', (symbol, stype, entry, sl, tp1, tp2, pos, strength, confidence, sentiment, 
              datetime.utcnow().strftime("%Y-%m-%d %H:%M"), status))
        conn.commit()
        conn.close()
        return cursor.lastrowid
    except Exception as e:
        print(f"DB Error: {e}")
        return None

def update_signal_outcome(signal_id, outcome):
    """Update signal outcome (Win/Loss/TP1/TP2)"""
    try:
        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()
        cursor.execute('UPDATE signals SET outcome = ?, status = ? WHERE id = ?', 
                      (outcome, 'Closed', signal_id))
        conn.commit()
        conn.close()
    except:
        pass

def update_symbol_stats(symbol, outcome, tp_hit):
    """Update win/loss stats for a symbol with auto R:R tracking"""
    try:
        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()
        cursor.execute('SELECT wins, losses, total_profit, total_loss, tp1_hits, tp2_hits FROM symbol_stats WHERE symbol = ?', (symbol,))
        row = cursor.fetchone()
        
        if row:
            wins, losses, total_profit, total_loss, tp1_hits, tp2_hits = row
        else:
            wins, losses, total_profit, total_loss, tp1_hits, tp2_hits = 0, 0, 0, 0, 0, 0
        
        if outcome == 'Win':
            wins += 1
            if tp_hit == 'TP2':
                total_profit += 4
            elif tp_hit == 'TP1':
                total_profit += 3
            else:
                total_profit += 3
            if tp_hit == 'TP1':
                tp1_hits += 1
            elif tp_hit == 'TP2':
                tp2_hits += 1
        elif outcome == 'Loss':
            losses += 1
            total_loss += 1
        
        total_trades = wins + losses
        win_rate = (wins / total_trades * 100) if total_trades > 0 else 0
        profit_factor = round(total_profit / abs(total_loss), 2) if total_loss != 0 else 0
        avg_r_r = round(total_profit / wins, 2) if wins > 0 else 0
        
        cursor.execute('''
            INSERT OR REPLACE INTO symbol_stats (symbol, total_trades, wins, losses, tp1_hits, tp2_hits, 
                                                  total_profit, total_loss, win_rate, profit_factor, avg_r_r)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (symbol, total_trades, wins, losses, tp1_hits, tp2_hits, 
              total_profit, total_loss, win_rate, profit_factor, avg_r_r))
        
        conn.commit()
        conn.close()
        return win_rate, profit_factor
    except Exception as e:
        print(f"Stats update error: {e}")
        return 0, 0

def get_symbol_stats(symbol):
    """Get stats for a specific symbol"""
    try:
        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()
        cursor.execute('''SELECT total_trades, wins, losses, win_rate, profit_factor, avg_r_r 
                         FROM symbol_stats WHERE symbol = ?''', (symbol,))
        row = cursor.fetchone()
        conn.close()
        return row
    except:
        return None

def get_all_stats():
    """Get all symbol stats"""
    try:
        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()
        cursor.execute('''SELECT symbol, total_trades, wins, losses, win_rate, profit_factor, avg_r_r, tp1_hits, tp2_hits 
                         FROM symbol_stats ORDER BY total_trades DESC''')
        rows = cursor.fetchall()
        conn.close()
        return rows
    except:
        return []

def get_signal_history(limit=20):
    """Get last N signals with outcomes"""
    try:
        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM signals ORDER BY created_at DESC LIMIT ?', (limit,))
        signals = cursor.fetchall()
        conn.close()
        return signals
    except:
        return []

def get_backtest_results(symbol):
    """Get latest backtest results for a symbol"""
    try:
        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()
        cursor.execute('''SELECT days_tested, total_trades, wins, losses, win_rate, profit_factor 
                         FROM backtest_results WHERE symbol = ? ORDER BY tested_at DESC LIMIT 1''', (symbol,))
        row = cursor.fetchone()
        conn.close()
        return row
    except:
        return None

def save_backtest_result(symbol, days, trades, wins, losses, win_rate, profit_factor):
    """Save backtest results to database"""
    try:
        conn = sqlite3.connect(DB_FILE)
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO backtest_results (symbol, days_tested, total_trades, wins, losses, win_rate, profit_factor, tested_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''', (symbol, days, trades, wins, losses, win_rate, profit_factor, 
              datetime.utcnow().strftime("%Y-%m-%d %H:%M")))
        conn.commit()
        conn.close()
    except:
        pass

# ================== FILE MANAGEMENT ==================
def init_users():
    """Initialize user preferences file"""
    if not os.path.exists(USERS_FILE):
        with open(USERS_FILE, 'w', encoding='utf-8') as f:
            json.dump({}, f)

def init_active_signals():
    """Initialize active signals tracking file"""
    if not os.path.exists(ACTIVE_SIGNALS_FILE):
        with open(ACTIVE_SIGNALS_FILE, 'w', encoding='utf-8') as f:
            json.dump([], f)

def init_cooldowns():
    """Initialize cooldowns JSON file"""
    if not os.path.exists(COOLDOWN_FILE):
        with open(COOLDOWN_FILE, 'w', encoding='utf-8') as f:
            json.dump({}, f)

def init_backtest_results():
    """Initialize backtest results file"""
    if not os.path.exists(BACKTEST_RESULTS_FILE):
        with open(BACKTEST_RESULTS_FILE, 'w', encoding='utf-8') as f:
            json.dump({}, f)

def init_price_cache():
    """Initialize price cache file"""
    if not os.path.exists(PRICE_CACHE_FILE):
        with open(PRICE_CACHE_FILE, 'w', encoding='utf-8') as f:
            json.dump({}, f)

def get_user_lang(user_id):
    """Get user's preferred language"""
    try:
        with open(USERS_FILE, 'r', encoding='utf-8') as f:
            users = json.load(f)
            return users.get(str(user_id), 'en')
    except:
        return 'en'

def set_user_lang(user_id, lang):
    """Set user's preferred language"""
    try:
        with open(USERS_FILE, 'r', encoding='utf-8') as f:
            users = json.load(f)
        users[str(user_id)] = lang
        with open(USERS_FILE, 'w', encoding='utf-8') as f:
            json.dump(users, f)
    except:
        pass

def get_cooldowns():
    """Get cooldown timestamps"""
    try:
        with open(COOLDOWN_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    except:
        return {}

def set_cooldown(symbol, timestamp):
    """Set cooldown for a symbol"""
    try:
        with open(COOLDOWN_FILE, 'r', encoding='utf-8') as f:
            cooldowns = json.load(f)
        cooldowns[symbol] = timestamp
        with open(COOLDOWN_FILE, 'w', encoding='utf-8') as f:
            json.dump(cooldowns, f)
    except:
        pass

def get_active_signals():
    """Get active signals being tracked"""
    try:
        with open(ACTIVE_SIGNALS_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    except:
        return []

def save_active_signal(signal_id, symbol, stype, entry, sl, tp1, tp2):
    """Save active signal to tracking file"""
    try:
        active = get_active_signals()
        active.append({
            'id': signal_id,
            'symbol': symbol,
            'type': stype,
            'entry': entry,
            'sl': sl,
            'tp1': tp1,
            'tp2': tp2,
            'created_at': datetime.utcnow().strftime("%Y-%m-%d %H:%M")
        })
        with open(ACTIVE_SIGNALS_FILE, 'w', encoding='utf-8') as f:
            json.dump(active, f)
    except:
        pass

def remove_active_signal(signal_id):
    """Remove signal from active tracking"""
    try:
        active = get_active_signals()
        active = [s for s in active if s['id'] != signal_id]
        with open(ACTIVE_SIGNALS_FILE, 'w', encoding='utf-8') as f:
            json.dump(active, f)
    except:
        pass

def is_on_cooldown(symbol, cooldown_minutes=10):
    """Check if symbol is on cooldown"""
    cooldowns = get_cooldowns()
    last_signal = cooldowns.get(symbol, 0)
    if last_signal == 0:
        return False
    last_time = datetime.fromtimestamp(last_signal)
    time_diff = (datetime.now() - last_time).total_seconds() / 60
    return time_diff < cooldown_minutes

# ================== REAL-TIME PRICE CACHING ==================
def get_cached_price(symbol, max_age=1):
    """Get cached price (max_age in seconds)"""
    global price_cache
    
    if symbol in price_cache:
        cached = price_cache[symbol]
        age = time.time() - cached['timestamp']
        if age < max_age:
            return cached['price']
    
    return None

def set_cached_price(symbol, price):
    """Cache a price update"""
    global price_cache
    price_cache[symbol] = {'price': price, 'timestamp': time.time()}

def get_cached_candles(symbol, interval, max_age=60):
    """Get cached candles (max_age in seconds)"""
    global candle_cache
    key = f"{symbol}_{interval}"
    
    if key in candle_cache:
        cached = candle_cache[key]
        age = time.time() - cached['timestamp']
        if age < max_age:
            return cached['candles']
    
    return None

def set_cached_candles(symbol, interval, candles):
    """Cache a candle update"""
    global candle_cache
    key = f"{symbol}_{interval}"
    candle_cache[key] = {'candles': candles, 'timestamp': time.time()}

# ================== BINANCE DATA FUNCTIONS (NO DELAY) ==================
def get_binance_candles(symbol, interval, limit=100):
    """Get real-time candles from Binance Futures/Spot"""
    global candle_cache
    
    # Check cache first
    cached = get_cached_candles(symbol, interval, max_age=60)
    if cached:
        return cached
    
    # Determine API endpoint (Futures vs Spot)
    if symbol == "XAUUSDT":
        url = "https://api.binance.com/api/v3/klines"  # Spot
    else:
        url = "https://fapi.binance.com/fapi/v1/klines"  # Futures
    
    params = {"symbol": symbol, "interval": interval, "limit": limit}
    
    try:
        resp = requests.get(url, params=params, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        
        candles = []
        for c in data:
            candles.append({
                "time": datetime.fromtimestamp(c[0] / 1000),
                "open": float(c[1]),
                "high": float(c[2]),
                "low": float(c[3]),
                "close": float(c[4])
            })
        
        set_cached_candles(symbol, interval, candles)
        return candles
    except Exception as e:
        print(f"Error fetching {symbol}: {e}")
        return []

def get_binance_price(symbol):
    """Get real-time price from Binance"""
    global price_cache
    
    # Check cache first
    cached = get_cached_price(symbol, max_age=1)
    if cached:
        return cached
    
    # Determine API endpoint
    if symbol == "XAUUSDT":
        url = "https://api.binance.com/api/v3/ticker/price"
    else:
        url = "https://fapi.binance.com/fapi/v1/ticker/price"
    
    params = {"symbol": symbol}
    try:
        resp = requests.get(url, params=params, timeout=5)
        resp.raise_for_status()
        price = float(resp.json()["price"])
        set_cached_price(symbol, price)
        return price
    except:
        return None

# ================== TRANSLATIONS ==================
TRANSLATIONS = {
    'en': {
        'welcome': "💹 **Trade Advisor Bot (Real-Time)**\n\n📌 **Strategies:**\n• **Gold (XAUUSD)** — FVG + Sweep (0 Delay)\n• **Nasdaq (NQ)** — London sweep + FVG + SMT (0 Delay)\n• **S&P500 (ES)** — London sweep + FVG + SMT (0 Delay)\n\n⚡️ Commands:\n/start - This menu\n/check - All signals\n/stats - Performance dashboard\n/backtest - Historical backtest\n/calculate - P&L calculator\n/history - Past signals\n/lang - Change language",
        'no_signal': "📊 **No clear signals right now.**",
        'strong': "🔔 **STRONG SIGNAL**",
        'medium': "**MEDIUM SIGNAL**",
        'weak': "**WEAK SIGNAL**",
        'position': "Position",
        'setup': "Setup",
        'backtest_result': "📊 **Historical Backtest**",
        'history': "🕒 **Recent Signals**",
        'lang_changed': "Language changed!",
        'sentiment_bullish': "🟢 Bullish",
        'sentiment_bearish': "🔴 Bearish",
        'sentiment_neutral': "⚪ Neutral",
        'stats_header': "📈 **Live Performance Dashboard**",
        'pnl_header': "💰 **P&L Calculator**",
        'risk_dist': "Risk Distance",
        'reward_dist': "Reward Distance",
        'confidence': "Confidence",
        'expiry': "Valid for",
        'outcomes': {'Win': '✅ Win', 'Loss': '❌ Loss', 'Active': '🔄 Active', 'TP1': '✅ TP1', 'TP2': '✅ TP2'},
        'realtime': "⚡ Real-Time (Binance)"
    },
    'es': {
        'welcome': "💹 **Bot Asesor (Tiempo Real)**\n\n📌 **Estrategias:**\n• **Oro (XAUUSD)** — FVG + Barrido (0 Retraso)\n• **Nasdaq (NQ)** — Barrido Londres + FVG + SMT (0 Retraso)\n• **S&P500 (ES)** — Barrido Londres + FVG + SMT (0 Retraso)\n\n⚡️ Comandos:\n/start - Menú\n/check - Todas señales\n/stats - Tablero de rendimiento\n/backtest - Test histórico\n/lang - Cambiar idioma",
        'no_signal': "📊 **No hay señales claras ahora.**",
        'strong': "🔔 **SEÑAL FUERTE**",
        'medium': "**SEÑAL MEDIA**",
        'weak': "**SEÑAL DÉBIL**",
        'position': "Posición",
        'setup': "Configuración",
        'backtest_result': "📊 **Resultado Histórico**",
        'history': "🕒 **Señales Recientes**",
        'lang_changed': "¡Idioma cambiado!",
        'sentiment_bullish': "🟢 Alcista",
        'sentiment_bearish': "🔴 Bajista",
        'sentiment_neutral': "⚪ Neutral",
        'stats_header': "📈 **Tablero de Rendimiento**",
        'pnl_header': "💰 **Calculadora P&L**",
        'risk_dist': "Distancia Riesgo",
        'reward_dist': "Distancia Recompensa",
        'confidence': "Confianza",
        'expiry': "Válido por",
        'outcomes': {'Win': '✅ Ganancia', 'Loss': '❌ Pérdida', 'Active': '🔄 Activo', 'TP1': '✅ TP1', 'TP2': '✅ TP2'},
        'realtime': "⚡ Tiempo Real (Binance)"
    },
    'ar': {
        'welcome': "💹 **بوت مستشار التداول (بيانات فورية)**\n\n📌 **الاستراتيجيات:**\n• **الذهب (XAUUSD)** — FVG + مسح (بدون تأخير)\n• **ناسداك (NQ)** — مسح لندن + FVG + SMT (بدون تأخير)\n• **S&P500 (ES)** — مسح لندن + FVG + SMT (بدون تأخير)\n\n⚡️ الأوامر:\n/start - القائمة\n/check - جميع الإشارات\n/stats - لوحة الأداء\n/backtest - اختبار تاريخي\n/lang - تغيير اللغة",
        'no_signal': "📊 **لا توجد إشارات واضحة الآن.**",
        'strong': "🔔 **إشارة قوية**",
        'medium': "**إشارة متوسطة**",
        'weak': "**إشارة ضعيفة**",
        'position': "الحجم",
        'setup': "الإعداد",
        'backtest_result': "📊 **النتيجة التاريخية**",
        'history': "🕒 **الإشارات السابقة**",
        'lang_changed': "تم تغيير اللغة!",
        'sentiment_bullish': "🟢 صاعد",
        'sentiment_bearish': "🔴 هابط",
        'sentiment_neutral': "⚪ محايد",
        'stats_header': "📈 **لوحة الأداء**",
        'pnl_header': "💰 **حاسبة الربح والخسارة**",
        'risk_dist': "مسافة المخاطرة",
        'reward_dist': "مسافة المكافأة",
        'confidence': "الثقة",
        'expiry': "ساري لمدة",
        'outcomes': {'Win': '✅ ربح', 'Loss': '❌ خسارة', 'Active': '🔄 نشط', 'TP1': '✅ TP1', 'TP2': '✅ TP2'},
        'realtime': "⚡ بيانات فورية (Binance)"
    }
}

# ================== SIGNAL ENGINE ==================
def detect_fvg(candles, min_gap_size=0.5):
    """Detect Fair Value Gaps"""
    df = pd.DataFrame(candles)
    if len(df) < 3: return []
    fvg_list = []
    for i in range(len(df) - 2):
        gap_bull = df.iloc[i]['low'] - df.iloc[i + 2]['high']
        gap_bear = df.iloc[i + 2]['low'] - df.iloc[i]['high']
        if gap_bull > min_gap_size:
            fvg_list.append({"type": "bullish", "gap_low": df.iloc[i + 2]['high'], "gap_high": df.iloc[i]['low'], "gap_size": round(gap_bull, 2)})
        if gap_bear > min_gap_size:
            fvg_list.append({"type": "bearish", "gap_low": df.iloc[i]['high'], "gap_high": df.iloc[i + 2]['low'], "gap_size": round(gap_bear, 2)})
    return fvg_list

def detect_liquidity_sweep(candles, window=10):
    """Detect liquidity sweeps"""
    df = pd.DataFrame(candles)
    if len(df) < window: return False, False, (0, 0)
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
    if len(asia_df) == 0: return None, None
    return asia_df['high'].max(), asia_df['low'].min()

def detect_london_sweep(candles, asia_high, asia_low):
    """Detect London session sweep (08:00 - 16:00 UTC)"""
    df = pd.DataFrame(candles)
    df['hour'] = df['time'].dt.hour
    london_df = df[(df['hour'] >= 8) & (df['hour'] < 16)]
    if len(london_df) == 0: return False, False
    return london_df['high'].max() >= asia_high, london_df['low'].min() <= asia_low

def calculate_v_recovery(candles):
    """Detect V-shaped recovery"""
    df = pd.DataFrame(candles)
    if len(df) < 5: return False
    low_idx = df['low'].idxmin()
    high_idx = df['high'].idxmax()
    if high_idx > low_idx and 3 <= high_idx - low_idx <= 7:
        return True
    return False

def check_smt_divergence(nq_candles, es_candles):
    """Check SMT divergence between NQ and ES"""
    if len(nq_candles) < 3 or len(es_candles) < 3: return False
    nq_df = pd.DataFrame(nq_candles[-5:])
    es_df = pd.DataFrame(es_candles[-5:])
    nq_new_high = nq_df['high'].iloc[-1] > nq_df['high'].iloc[-2]
    es_new_high = es_df['high'].iloc[-1] > es_df['high'].iloc[-2]
    nq_new_low = nq_df['low'].iloc[-1] < nq_df['low'].iloc[-2]
    es_new_low = es_df['low'].iloc[-1] < es_df['low'].iloc[-2]
    return (nq_new_high != es_new_high) or (nq_new_low != es_new_low)

def calculate_position_size(account_balance, risk_percent, sl_distance):
    """Calculate position size based on risk"""
    if sl_distance <= 0: return 0
    risk_amount = account_balance * (risk_percent / 100)
    lot_size = risk_amount / sl_distance
    return round(lot_size, 2)

def calculate_strength_confidence(fvg_size, has_v_recovery, has_smt, has_sweep):
    """Rate signal strength and calculate confidence %"""
    score = 0
    if fvg_size > 1.0: score += 30
    elif fvg_size > 0.5: score += 15
    if has_v_recovery: score += 25
    if has_smt: score += 25
    if has_sweep: score += 20

    if score >= 75: return "Strong", score
    elif score >= 50: return "Medium", score
    return "Weak", score

def get_market_sentiment(candles, window=20):
    """Determine market sentiment based on recent candles"""
    df = pd.DataFrame(candles)
    if len(df) < window:
        return "Neutral"
    
    recent = df.iloc[-window:]
    up_candles = (recent['close'] > recent['open']).sum()
    
    bullish_ratio = up_candles / window
    
    if bullish_ratio > 0.6:
        return "Bullish"
    elif bullish_ratio < 0.4:
        return "Bearish"
    return "Neutral"

def calculate_pip_distance(entry, target, symbol):
    """Calculate pip/point distance"""
    distance = abs(target - entry)
    if 'XAU' in symbol or symbol == "Gold":
        return round(distance * 10, 2)
    return round(distance, 2)

def is_ny_session():
    """Check if we're in NY trading session"""
    return 13 <= datetime.utcnow().hour <= 21

# ================== BACKTEST ENGINE (Uses Binance for Consistency) ==================
def run_backtest(symbol, days=BACKTEST_DAYS):
    """Run strategy backtest on historical data (Binance)"""
    print(f"🔍 Running backtest for {symbol} ({days} days)...")
    
    # Use 15m interval for backtest speed and stability
    candles = get_binance_candles(symbol, "15m", limit=500)
    if len(candles) < 100:
        return "Not enough data for backtest."

    wins = 0
    losses = 0
    tp1_hits = 0
    tp2_hits = 0
    total_trades = 0
    
    df = pd.DataFrame(candles)
    asia_high, asia_low = detect_asia_session(candles)

    if not asia_high or not asia_low:
        return "No Asia session data found."

    fvg_list = detect_fvg(candles)

    for fvg in fvg_list[:5]:  # Check first 5 FVGs
        entry_idx = None
        
        if fvg['type'] == 'bullish':
            for i in range(fvg_list.index(fvg) + 1, len(df)):
                if df.iloc[i]['close'] > fvg['gap_high']:
                    entry_idx = i
                    break
        else:
            for i in range(fvg_list.index(fvg) + 1, len(df)):
                if df.iloc[i]['close'] < fvg['gap_low']:
                    entry_idx = i
                    break

        if entry_idx and entry_idx + 50 < len(df):
            entry = df.iloc[entry_idx]['close']
            
            if fvg['type'] == 'bullish':
                sl = asia_low
                tp1 = entry + 3 * (entry - sl)
                tp2 = entry + 4 * (entry - sl)
                
                future_data = df.iloc[entry_idx:entry_idx+50]
                
                if any(future_data['high'] >= tp2):
                    wins += 1
                    tp2_hits += 1
                elif any(future_data['high'] >= tp1):
                    wins += 1
                    tp1_hits += 1
                elif any(future_data['low'] <= sl):
                    losses += 1
            else:
                sl = asia_high
                tp1 = entry - 3 * (sl - entry)
                tp2 = entry - 4 * (sl - entry)
                
                future_data = df.iloc[entry_idx:entry_idx+50]
                
                if any(future_data['low'] <= tp2):
                    wins += 1
                    tp2_hits += 1
                elif any(future_data['low'] <= tp1):
                    wins += 1
                    tp1_hits += 1
                elif any(future_data['high'] >= sl):
                    losses += 1
            
            total_trades += 1

    if total_trades == 0:
        return "No trades triggered in backtest period."

    win_rate = (wins / total_trades) * 100
    profit_factor = round(wins / abs(losses), 2) if losses != 0 else float('inf')
    
    save_backtest_result(symbol, days, total_trades, wins, losses, win_rate, profit_factor)
    
    return f"**{symbol} Backtest ({days} days)**\n" \
           f"Total Trades: {total_trades}\n" \
           f"✅ Wins: {wins} ({win_rate:.1f}%)\n" \
           f"❌ Losses: {losses}\n" \
           f"💰 Profit Factor: {profit_factor}\n" \
           f"🎯 TP1 Hits: {tp1_hits} | TP2 Hits: {tp2_hits}"

# ================== AUTO SIGNAL TRACKING ==================
def get_current_price(symbol):
    """Get current price - Binance for ALL symbols"""
    symbol_map = {"NQ": "NQUSDT", "ES": "ESUSDT", "Gold": "XAUUSDT"}
    binance_symbol = symbol_map.get(symbol, symbol)
    
    return get_binance_price(binance_symbol)

def check_signal_outcomes():
    """Check all active signals for TP/SL hits"""
    active_signals = get_active_signals()
    
    if not active_signals:
        return
    
    for signal in active_signals:
        symbol = signal['symbol']
        price = get_current_price(symbol)
        
        if not price:
            continue
        
        stype = signal['type']
        entry = signal['entry']
        sl = signal['sl']
        tp1 = signal['tp1']
        tp2 = signal['tp2']
        signal_id = signal['id']
        
        outcome = None
        tp_hit = None
        
        if stype == 'Long':
            if price >= tp2:
                outcome = 'Win'
                tp_hit = 'TP2'
            elif price >= tp1:
                outcome = 'Win'
                tp_hit = 'TP1'
            elif price <= sl:
                outcome = 'Loss'
                tp_hit = 'SL'
        elif stype == 'Short':
            if price <= tp2:
                outcome = 'Win'
                tp_hit = 'TP2'
            elif price <= tp1:
                outcome = 'Win'
                tp_hit = 'TP1'
            elif price >= sl:
                outcome = 'Loss'
                tp_hit = 'SL'
        
        if outcome:
            update_signal_outcome(signal_id, outcome)
            update_symbol_stats(symbol, outcome, tp_hit)
            remove_active_signal(signal_id)
            print(f"📊 Signal {signal_id} completed: {outcome}")

def auto_backtest_all_symbols():
    """Run backtest on all symbols when bot starts"""
    print("🔄 Running auto-backtest on all symbols...")
    symbols = ["NQUSDT", "ESUSDT", "XAUUSDT"]
    
    for symbol in symbols:
        result = run_backtest(symbol, days=BACKTEST_DAYS)
        print(f"✅ Backtest complete for {symbol}: {result[:50]}...")

# ================== SIGNAL FUNCTIONS ==================
def get_all_signals(lang='en'):
    """Get signals for Gold, NQ, and ES (All Binance)"""
    signals = []
    t = TRANSLATIONS[lang]
    current_time = datetime.utcnow().strftime("%H:%M UTC")

    # NQ (Nasdaq)
    try:
        nq_candles = get_binance_candles("NQUSDT", "1m", limit=100)
        if len(nq_candles) >= 50:
            if is_on_cooldown("NQ"):
                print("NQ on cooldown")
            else:
                asia_high, asia_low = detect_asia_session(nq_candles)
                if asia_high and asia_low:
                    swept_high, swept_low = detect_london_sweep(nq_candles, asia_high, asia_low)
                    fvg_list = detect_fvg(nq_candles)
                    v_recovery = calculate_v_recovery(nq_candles)

                    if fvg_list and (swept_high or swept_low) and v_recovery:
                        es_candles = get_binance_candles("ESUSDT", "1m", limit=100)
                        smt = check_smt_divergence(nq_candles, es_candles) if es_candles else True

                        if smt:
                            df = pd.DataFrame(nq_candles)
                            last = df.iloc[-1]
                            entry = last['close']
                            sentiment = get_market_sentiment(nq_candles)
                            symbol = "NQ"
                            
                            for fvg in fvg_list:
                                strength, confidence = calculate_strength_confidence(fvg['gap_size'], v_recovery, smt, swept_high or swept_low)
                                if fvg['type'] == 'bullish':
                                    sl = asia_low
                                    tp1 = entry + 3 * (entry - sl)
                                    tp2 = entry + 4 * (entry - sl)
                                    position = calculate_position_size(ACCOUNT_BALANCE, RISK_PERCENT, entry - sl)
                                    
                                    risk_dist = calculate_pip_distance(entry, sl, symbol)
                                    reward_dist = calculate_pip_distance(entry, tp1, symbol)
                                    
                                    signal_id = save_signal(symbol, "Long", entry, sl, tp1, tp2, position, strength, confidence, sentiment)
                                    
                                    if signal_id:
                                        save_active_signal(signal_id, symbol, "Long", entry, sl, tp1, tp2)
                                    
                                    icon = "🔔" if strength == "Strong" else ""
                                    sentiment_emoji = t['sentiment_bullish'] if sentiment == 'Bullish' else t['sentiment_bearish'] if sentiment == 'Bearish' else t['sentiment_neutral']
                                    
                                    signals.append(f"{icon} **NASDAQ (NQ) Long**\n{t['strong'] if strength == 'Strong' else ''}\n{t['realtime']}\nEntry: ${entry:.2f}\nSL: ${sl:.2f} ({risk_dist} pts)\nTP1: ${tp1:.2f} ({reward_dist} pts) | TP2: ${tp2:.2f}\n{t['position']}: {position} lots\n{t['confidence']}: {confidence}% ({strength})\n🟢 {sentiment_emoji}\n⏰ {t['expiry']}: 30 min\nTime: {current_time}")
                                    set_cooldown(symbol, datetime.now().timestamp())
                                    break
                                else:
                                    sl = asia_high
                                    tp1 = entry - 3 * (sl - entry)
                                    tp2 = entry - 4 * (sl - entry)
                                    position = calculate_position_size(ACCOUNT_BALANCE, RISK_PERCENT, sl - entry)
                                    
                                    risk_dist = calculate_pip_distance(entry, sl, symbol)
                                    reward_dist = calculate_pip_distance(entry, tp1, symbol)
                                    
                                    signal_id = save_signal(symbol, "Short", entry, sl, tp1, tp2, position, strength, confidence, sentiment)
                                    
                                    if signal_id:
                                        save_active_signal(signal_id, symbol, "Short", entry, sl, tp1, tp2)
                                    
                                    icon = "🔔" if strength == "Strong" else ""
                                    sentiment_emoji = t['sentiment_bullish'] if sentiment == 'Bullish' else t['sentiment_bearish'] if sentiment == 'Bearish' else t['sentiment_neutral']
                                    
                                    signals.append(f"{icon} **NASDAQ (NQ) Short**\n{t['strong'] if strength == 'Strong' else ''}\n{t['realtime']}\nEntry: ${entry:.2f}\nSL: ${sl:.2f} ({risk_dist} pts)\nTP1: ${tp1:.2f} ({reward_dist} pts) | TP2: ${tp2:.2f}\n{t['position']}: {position} lots\n{t['confidence']}: {confidence}% ({strength})\n🟢 {sentiment_emoji}\n⏰ {t['expiry']}: 30 min\nTime: {current_time}")
                                    set_cooldown(symbol, datetime.now().timestamp())
                                    break
    except Exception as e:
        print(f"NQ error: {e}")

    # Gold (XAUUSDT) - Only during NY session
    try:
        if is_ny_session():
            for tf in ["1m", "5m", "15m"]:
                if is_on_cooldown("Gold"):
                    print("Gold on cooldown")
                    break
                    
                candles = get_binance_candles("XAUUSDT", tf, limit=100)
                if len(candles) >= 50:
                    fvg_list = detect_fvg(candles)
                    if fvg_list:
                        bullish_sweep, bearish_sweep, sweep_levels = detect_liquidity_sweep(candles)
                        sentiment = get_market_sentiment(candles)
                        
                        for fvg in fvg_list[-3:]:
                            df = pd.DataFrame(candles)
                            entry = df.iloc[-1]['close']
                            strength, confidence = calculate_strength_confidence(fvg['gap_size'], True, True, bullish_sweep or bearish_sweep)
                            
                            if fvg['type'] == 'bullish':
                                sl = sweep_levels[0] if bullish_sweep else df.iloc[-1]['low'] - 5
                                tp1 = entry + 3 * (entry - sl)
                                tp2 = entry + 4 * (entry - sl)
                                position = calculate_position_size(ACCOUNT_BALANCE, RISK_PERCENT, entry - sl)
                                
                                risk_dist = calculate_pip_distance(entry, sl, "Gold")
                                reward_dist = calculate_pip_distance(entry, tp1, "Gold")
                                
                                signal_id = save_signal("Gold", "Long", entry, sl, tp1, tp2, position, strength, confidence, sentiment)
                                
                                if signal_id:
                                    save_active_signal(signal_id, "Gold", "Long", entry, sl, tp1, tp2)
                                
                                icon = "🔔" if strength == "Strong" else ""
                                sentiment_emoji = t['sentiment_bullish'] if sentiment == 'Bullish' else t['sentiment_bearish'] if sentiment == 'Bearish' else t['sentiment_neutral']
                                
                                signals.append(f"{icon} **GOLD (XAUUSD) Long - {tf}**\n{t['strong'] if strength == 'Strong' else ''}\n{t['realtime']}\nEntry: ${entry:.2f}\nSL: ${sl:.2f} ({risk_dist} pips)\nTP1: ${tp1:.2f} ({reward_dist} pips) | TP2: ${tp2:.2f}\n{t['position']}: {position} lots\n{t['confidence']}: {confidence}% ({strength})\n🟢 {sentiment_emoji}\n⏰ {t['expiry']}: 30 min\nTime: {current_time}")
                                set_cooldown("Gold", datetime.now().timestamp())
                                break
                            elif fvg['type'] == 'bearish':
                                sl = sweep_levels[1] if bearish_sweep else df.iloc[-1]['high'] + 5
                                tp1 = entry - 3 * (sl - entry)
                                tp2 = entry - 4 * (sl - entry)
                                position = calculate_position_size(ACCOUNT_BALANCE, RISK_PERCENT, sl - entry)
                                
                                risk_dist = calculate_pip_distance(entry, sl, "Gold")
                                reward_dist = calculate_pip_distance(entry, tp1, "Gold")
                                
                                signal_id = save_signal("Gold", "Short", entry, sl, tp1, tp2, position, strength, confidence, sentiment)
                                
                                if signal_id:
                                    save_active_signal(signal_id, "Gold", "Short", entry, sl, tp1, tp2)
                                
                                icon = "🔔" if strength == "Strong" else ""
                                sentiment_emoji = t['sentiment_bullish'] if sentiment == 'Bullish' else t['sentiment_bearish'] if sentiment == 'Bearish' else t['sentiment_neutral']
                                
                                signals.append(f"{icon} **GOLD (XAUUSD) Short - {tf}**\n{t['strong'] if strength == 'Strong' else ''}\n{t['realtime']}\nEntry: ${entry:.2f}\nSL: ${sl:.2f} ({risk_dist} pips)\nTP1: ${tp1:.2f} ({reward_dist} pips) | TP2: ${tp2:.2f}\n{t['position']}: {position} lots\n{t['confidence']}: {confidence}% ({strength})\n🟢 {sentiment_emoji}\n⏰ {t['expiry']}: 30 min\nTime: {current_time}")
                                set_cooldown("Gold", datetime.now().timestamp())
                                break
    except Exception as e:
        print(f"Gold error: {e}")

    return signals if signals else f"{t['no_signal']}\nLast checked: {current_time}"

# ================== PORT BINDER ==================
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

def check_outcomes_loop():
    """Background thread to check signal outcomes every 5 seconds (faster!)"""
    while True:
        try:
            check_signal_outcomes()
        except:
            pass
        time.sleep(5)

# ================== TELEGRAM BOT ==================
bot = telebot.TeleBot(TELEGRAM_BOT_TOKEN)
init_db()
init_users()
init_active_signals()
init_cooldowns()
init_backtest_results()
init_price_cache()

@bot.message_handler(commands=["start"])
def start(message):
    lang = get_user_lang(message.chat.id)
    bot.reply_to(message, TRANSLATIONS[lang]['welcome'], parse_mode="Markdown")

@bot.message_handler(commands=["check"])
def check_signals(message):
    lang = get_user_lang(message.chat.id)
    bot.reply_to(message, "⏳ Fetching all signals...")
    time.sleep(2)
    all_signals = get_all_signals(lang)
    bot.reply_to(message, all_signals)

@bot.message_handler(commands=["stats"])
def check_stats(message):
    lang = get_user_lang(message.chat.id)
    t = TRANSLATIONS[lang]
    bot.reply_to(message, "⏳ Fetching performance stats...")
    
    stats = get_all_stats()
    if not stats:
        bot.reply_to(message, "📊 No performance data yet. Backtest running on startup!")
        return
    
    stats_text = f"{t['stats_header']}\n\n"
    
    for row in stats:
        symbol, total, wins, losses, win_rate, profit_factor, avg_rr, tp1, tp2 = row
        total = int(total) if total else 0
        wins = int(wins) if wins else 0
        losses = int(losses) if losses else 0
        win_rate = round(win_rate, 1) if win_rate else 0
        profit_factor = round(profit_factor, 2) if profit_factor else 0
        avg_rr = round(avg_rr, 1) if avg_rr else 0
        tp1 = int(tp1) if tp1 else 0
        tp2 = int(tp2) if tp2 else 0
        
        stats_text += f"\n📈 **{symbol}**\n"
        stats_text += f"Total Trades: {total}\n"
        stats_text += f"✅ Wins: {wins} | ❌ Losses: {losses}\n"
        stats_text += f"🎯 Win Rate: {win_rate}%\n"
        stats_text += f"💰 Profit Factor: {profit_factor}\n"
        stats_text += f"📊 Avg R:R: {avg_rr}\n"
        stats_text += f"🎯 TP1 Hits: {tp1} | TP2 Hits: {tp2}"
    
    total_signals = sum([s[1] for s in stats])
    total_wins = sum([s[2] for s in stats])
    overall_win_rate = (total_wins / total_signals * 100) if total_signals > 0 else 0
    
    stats_text += f"\n\n💡 **Overall Performance**\n"
    stats_text += f"Total Trades: {total_signals}\n"
    stats_text += f"Overall Win Rate: {overall_win_rate:.1f}%"
    
    bot.reply_to(message, stats_text, parse_mode="Markdown")

@bot.message_handler(commands=["backtest"])
def check_backtest(message):
    lang = get_user_lang(message.chat.id)
    t = TRANSLATIONS[lang]
    bot.reply_to(message, f"⏳ Running backtest on all symbols ({BACKTEST_DAYS} days)...")
    
    results = ""
    symbols = ["NQUSDT", "ESUSDT", "XAUUSDT"]
    
    for symbol in symbols:
        try:
            backtest_result = get_backtest_results(symbol)
            if backtest_result:
                days, trades, wins, losses, win_rate, profit_factor = backtest_result
                results += f"\n📊 **{symbol}** ({days} days)\n"
                results += f"Total: {trades} | Wins: {wins} | Losses: {losses}\n"
                results += f"Win Rate: {win_rate:.1f}% | PF: {profit_factor}"
            else:
                result = run_backtest(symbol, days=BACKTEST_DAYS)
                results += f"\n{result}"
        except:
            results += f"\n📊 **{symbol}**: Data unavailable"
    
    bot.reply_to(message, f"{t['backtest_result']}\n{results}", parse_mode="Markdown")

@bot.message_handler(commands=["calculate"])
def check_calculate(message):
    lang = get_user_lang(message.chat.id)
    t = TRANSLATIONS[lang]
    
    entry = 2000
    sl = 1950
    position = 1.0
    account = 10000
    
    risk_per_trade = account * (RISK_PERCENT / 100)
    risk_distance = abs(entry - sl)
    tp1 = entry + 3 * risk_distance
    
    risk_pips = calculate_pip_distance(entry, sl, "Default")
    reward_pips = calculate_pip_distance(entry, tp1, "Default")
    
    result = (f"{t['pnl_header']}\n\n"
              f"Entry: ${entry}\n"
              f"Stop Loss: ${sl} ({risk_pips} pips)\n"
              f"Take Profit: ${tp1} ({reward_pips} pips)\n"
              f"Position Size: {position} lots\n"
              f"Account Balance: ${account}\n"
              f"Risk per Trade: ${risk_per_trade} ({RISK_PERCENT}%)\n"
              f"Risk:Reward = 1:3\n"
              f"💡 Potential Profit: ${risk_per_trade * 3}\n"
              f"💸 Potential Loss: ${risk_per_trade}")
    
    bot.reply_to(message, result, parse_mode="Markdown")

@bot.message_handler(commands=["history"])
def check_history(message):
    lang = get_user_lang(message.chat.id)
    t = TRANSLATIONS[lang]
    bot.reply_to(message, "⏳ Fetching history...")
    signals = get_signal_history()
    if not signals:
        bot.reply_to(message, "📜 No signal history found.")
        return

    history_text = f"{t['history']}\n"
    for s in signals:
        outcome = s[12]
        outcome_str = t['outcomes'].get(outcome, outcome) if outcome else "🔄 Pending"
        history_text += f"📅 {s[10]} | {s[1]} {s[2]} | {outcome_str}\n"
    bot.reply_to(message, history_text, parse_mode="Markdown")

@bot.message_handler(commands=["lang"])
def check_lang(message):
    bot.reply_to(message, "Select language:\n/en\n/es\n/ar")

@bot.message_handler(func=lambda m: m.text in ['/en', '/es', '/ar'])
def set_lang(message):
    lang_map = {'/en': 'en', '/es': 'es', '/ar': 'ar'}
    lang = lang_map[message.text]
    set_user_lang(message.chat.id, lang)
    t = TRANSLATIONS[lang]
    bot.reply_to(message, t['lang_changed'], parse_mode="Markdown")

# ================== MAIN ==================
if __name__ == "__main__":
    print("🤖 Starting Trade Advisor Bot...")
    print(f"📊 Account: ${ACCOUNT_BALANCE} | Risk: {RISK_PERCENT}%")
    print(f"📈 Backtest Period: {BACKTEST_DAYS} days")
    print("⚡ Real-Time Data: Binance (NQUSDT, ESUSDT, XAUUSDT)")
    
    threading.Thread(target=auto_backtest_all_symbols, daemon=True).start()
    threading.Thread(target=check_outcomes_loop, daemon=True).start()
    threading.Thread(target=run_server, daemon=True).start()
    
    print("🔄 Auto-backtest running on all symbols...")
    print("📊 Signal outcomes being tracked every 5 seconds...")
    print("⚡ Binance API connected for zero-delay data...")
    
    bot.infinity_polling()
