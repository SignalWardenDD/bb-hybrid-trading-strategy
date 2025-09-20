# BB Hybrid Backtest (1h) — realistic, Binance-like
"""
- Strategy: Mean-Reversion (MR) around Bollinger Bands + Breakout (BO) when volatility expands.
- Direction filter: Daily PDH/PDL bias (with reversal/continuation), optional 4H swing guard; BTC EMA200 filter.
- Execution: try post-only LIMIT at signal price with short TTL (simulated fill if touched within TTL window);
             fallback to MARKET at next bar open with slippage. Commission for maker/taker is applied accordingly.
- Sizing: fixed notional 21 USDT per trade, one open position per symbol (no pyramiding). Hard check to prevent 42 USDT.
- Costs: commission both sides, configurable slippage (in bps). Optional funding (8h) can be approximated off by default.
- Exits: trailing-only (no partials): BE @ +0.35R (+fees) then step 0.20R, never-worsen, Chandelier cap (3.5×ATR).
- Realism: next-bar execution (no lookahead), ATR-based SL (A group 1.8×ATR, B group 2.2×ATR).
- Data: expects 1h OHLCV; if given higher frequency, it will resample to 1h (UTC). CSV/Parquet supported.
- Output: trades_<profile>.csv, summary_<profile>.json
- Config: YAML file defining data paths, symbols, groups, fees, slippage, regime thresholds, etc.
"""
import os, json, math, yaml, warnings
from dataclasses import dataclass
from typing import Dict, Optional
from pathlib import Path

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore", category=FutureWarning)

# ---------------------------- Utilities ---------------------------- #

def parse_ts(ts):
    """Autodetect ms vs s integer or parse string into pd.Timestamp (UTC)."""
    if isinstance(ts, (int, float, np.integer, np.floating)):
        # Skip very large numbers that might be corrupted
        if ts > 10**15:  # Skip obviously wrong timestamps
            return pd.NaT
        if ts > 10**12:
            return pd.to_datetime(int(ts), unit="ms", utc=True)
        return pd.to_datetime(int(ts), unit="s", utc=True)
    return pd.to_datetime(ts, utc=True)

def ensure_1h(df: pd.DataFrame) -> pd.DataFrame:
    """Ensure 1h resample with OHLCV; index must be UTC timestamps."""
    if not isinstance(df.index, pd.DatetimeIndex):
        if "timestamp" in df.columns:
            # Try to parse timestamp column directly first
            try:
                df.index = pd.to_datetime(df["timestamp"], utc=True)
            except:
                # Fallback to our custom parser
                df.index = df["timestamp"].map(parse_ts)
        else:
            raise ValueError("DataFrame must have DatetimeIndex or 'timestamp' column.")
    
    # Remove any NaT entries
    df = df.dropna(subset=[df.index.name if df.index.name else 'index'])
    
    df = df.sort_index()
    if df.index.inferred_freq == "H":
        out = df.copy()
    else:
        agg = {
            "open": "first",
            "high": "max",
            "low": "min",
            "close": "last",
            "volume": "sum",
        }
        cols = set(df.columns)
        rename = {}
        for c in list(cols):
            lc = c.lower()
            if lc in ["o", "open"]:
                rename[c] = "open"
            elif lc in ["h", "high"]:
                rename[c] = "high"
            elif lc in ["l", "low"]:
                rename[c] = "low"
            elif lc in ["c", "close"]:
                rename[c] = "close"
            elif lc in ["v", "volume", "vol"]:
                rename[c] = "volume"
        df = df.rename(columns=rename)
        for n in ["open", "high", "low", "close"]:
            if n not in df.columns:
                raise ValueError(f"Missing OHLC column: {n}")
        if "volume" not in df.columns:
            df["volume"] = 0.0
        out = df.resample("1H").apply(agg).dropna()
    out = out[~out.index.duplicated(keep="last")]
    return out

# ---------------------------- Indicators ---------------------------- #

def ema(series: pd.Series, length: int) -> pd.Series:
    return series.ewm(span=length, adjust=False).mean()

def sma(series: pd.Series, length: int) -> pd.Series:
    return series.rolling(length, min_periods=length).mean()

def true_range(df: pd.DataFrame) -> pd.Series:
    prev_close = df["close"].shift(1)
    tr = pd.concat([
        df["high"] - df["low"],
        (df["high"] - prev_close).abs(),
        (df["low"] - prev_close).abs()
    ], axis=1).max(axis=1)
    return tr

def atr(df: pd.DataFrame, length: int = 14) -> pd.Series:
    return true_range(df).rolling(length, min_periods=length).mean()

def natr(df: pd.DataFrame, length: int = 14) -> pd.Series:
    a = atr(df, length)
    return (a / df["close"]) * 100.0

def rsi(series: pd.Series, length: int = 14) -> pd.Series:
    delta = series.diff()
    gain = (delta.where(delta > 0, 0)).rolling(length).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(length).mean()
    rs = gain / loss.replace(0, np.nan)
    out = 100 - (100 / (1 + rs))
    return out.fillna(50)

def adx(df: pd.DataFrame, length: int = 14) -> pd.Series:
    upmove = df["high"].diff()
    downmove = -df["low"].diff()
    plus_dm = np.where((upmove > downmove) & (upmove > 0), upmove, 0.0)
    minus_dm = np.where((downmove > upmove) & (downmove > 0), downmove, 0.0)
    tr = true_range(df)
    atr_ = tr.rolling(length).mean()
    plus_di = 100 * pd.Series(plus_dm, index=df.index).rolling(length).sum() / atr_
    minus_di = 100 * pd.Series(minus_dm, index=df.index).rolling(length).sum() / atr_
    dx = (100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan))
    return dx.rolling(length).mean().fillna(0)

def bollinger_bands(series: pd.Series, length: int = 20, std_mult: float = 2.0):
    mid = sma(series, length)
    std = series.rolling(length, min_periods=length).std()
    upper = mid + std_mult * std
    lower = mid - std_mult * std
    return mid, upper, lower

def donchian(df: pd.DataFrame, length: int = 10):
    hi = df["high"].rolling(length).max()
    lo = df["low"].rolling(length).min()
    return hi, lo

def nr7(df: pd.DataFrame, lookback: int = 7) -> pd.Series:
    rng = df["high"] - df["low"]
    min_rng = rng.rolling(lookback).min()
    return (rng <= min_rng).astype(int)

def percent_b(close: pd.Series, mid: pd.Series, up: pd.Series, lo: pd.Series) -> pd.Series:
    width = (up - lo).replace(0, np.nan)
    return (close - lo) / width  # <0 ниже нижней, >1 выше верхней

# ---------------------------- Bias / Direction ---------------------------- #

def daily_bias_from_pdh_pdl(df_1h: pd.DataFrame) -> pd.Series:
    """
    Compute daily bias per day, then forward-fill to 1h index:
    - Continuation Up: day makes new PDH and closes > PDH -> bias=+1
    - Continuation Down: day makes new PDL and closes < PDL -> bias=-1
    - Reversal Up: day takes out PDL but closes above it -> bias=+1
    - Reversal Down: day takes out PDH but closes below it -> bias=-1
    Tie-breaker: 0 if none triggered.
    """
    daily = df_1h.resample("1D").agg({
        "open": "first", "high": "max", "low": "min", "close": "last"
    })
    pdh = daily["high"].shift(1)
    pdl = daily["low"].shift(1)
    cond_up = ((daily["high"] > pdh) & (daily["close"] > pdh)) | ((daily["low"] < pdl) & (daily["close"] > pdl))
    cond_dn = ((daily["low"] < pdl) & (daily["close"] < pdl)) | ((daily["high"] > pdh) & (daily["close"] < pdh))
    bias_daily = pd.Series(0, index=daily.index, dtype=int)
    bias_daily[cond_up.fillna(False)] = 1
    bias_daily[cond_dn.fillna(False)] = -1
    bias_hourly = bias_daily.reindex(df_1h.index, method="ffill").fillna(0).astype(int)
    return bias_hourly

# ---------------------------- Config / Defaults ---------------------------- #

DEFAULT_CFG = {
    "profile": "txb_bb_hybrid_v1",
    "initial_balance": 150.0,
    "fixed_notional": 21.0,
    "symbols": ["ADAUSDT","LTCUSDT","HBARUSDT","WIFUSDT","ENAUSDT","DOGEUSDT","PNUTUSDT"],
    "symbol_groups": {
        "A": ["ADAUSDT","LTCUSDT","HBARUSDT"],
        "B": ["WIFUSDT","ENAUSDT","DOGEUSDT","PNUTUSDT"]
    },
    "fees": { "maker": 0.0002, "taker": 0.0005 },
    "slippage_bps": { "entry": 1.5, "exit": 1.5 },
    "postonly_ttl_bars": 1,
    "lot_step": 0.001,
    "tick_size": 0.0001,
    "symbol_tick_size": {
        "BTCUSDT": 0.1,
        "ADAUSDT": 0.0001,
        "LTCUSDT": 0.01,
        "HBARUSDT": 0.00001,
        "WIFUSDT": 0.0001,
        "ENAUSDT": 0.0001,
        "DOGEUSDT": 0.0001,
        "PNUTUSDT": 0.0001
    },
    "risk": {
        "atr_len": 14,
        "bb_len": 20, "bb_mult_A": 2.0, "bb_mult_B": 2.2,
        "rsi_len_mr": 2, "rsi_thr_long": 10, "rsi_thr_short": 90,
        "rsi_thr_long_touch": 15, "rsi_thr_short_touch": 85,
        "donchian_len_bo": 6,
        "adx_len": 14,
        "donchian_len": 10,
        "nr7_len": 7,
        "sl_A_atr": 1.8, "sl_B_atr": 2.2,
        "chandelier_mult": 3.5,
        "be_trigger_R": 0.30,   # было 0.35 — чуть раньше BE
        "trail_step_R": 0.15    # было 0.20 — чаще подтягивает, меньше затяжных возвратов
    },
    "regimes": {
        "natr_calm": 0.8, "natr_bo": 1.2, "natr_cap": 3.5,
        "adx_mr_max": 18, "adx_bo_min": 18,
        "bbwidth_z_mr_max": 0.8, "bbwidth_z_bo_min": 0.8,
        "spike_bar_atr_mult": 2.2,                 # для BO (оставим защитнее)
        "spike_bar_atr_mult_mr": 2.6,              # для MR (чтобы меньше блокировать входы)
    },
    "filters": { "btc_symbol": "BTCUSDT", "btc_ema_len": 200, "use_btc_filter": True },
    "data": { "folder": "./data", "csv_timestamp_col": "timestamp" },
    "output": { "folder": "./results" }
}

# ---------------------------- Execution / Costs ---------------------------- #

def round_to(x, step):
    return math.floor(x / step) * step

def apply_slippage(price, bps, side, direction):
    """Apply slippage in bps to price."""
    if bps <= 0: return price
    adj = price * (bps / 10000.0)
    if side == "LONG":
        return price + adj if direction == "entry" else price - adj
    else:
        return price - adj if direction == "entry" else price + adj

@dataclass
class Position:
    symbol: str
    side: str  # LONG/SHORT
    entry: float
    qty: float
    sl_price: float
    opened_at: pd.Timestamp
    peak_price: float
    mode: str = "MR"  # MR или BO
    be_armed: bool = False

class Portfolio:
    def __init__(self, cfg):
        self.balance = cfg["initial_balance"]
        self.fixed_notional = cfg["fixed_notional"]
        self.maker_fee = cfg["fees"]["maker"]
        self.taker_fee = cfg["fees"]["taker"]
        self.slip_in = cfg["slippage_bps"]["entry"]
        self.slip_out = cfg["slippage_bps"]["exit"]
        self.lot_step = cfg["lot_step"]
        self.tick_size = cfg["tick_size"]
        self.symbol_tick = cfg.get("symbol_tick_size", {})
        self.postonly_ttl = cfg["postonly_ttl_bars"]
        self.positions: Dict[str, Position] = {}
        self.trades = []
        
        # Дневной стоп-аут и cooldown
        self.day_start = None
        self.day_pnl = 0.0
        self.day_stop_R = cfg.get("day_stop_R", -5.0)  # портфельный стоп-аут в R
        self.cooldowns = {}  # symbol -> ts до которого нельзя входить
        self.R_cache = {}    # symbol -> текущий размер R
        self.funding_bps = cfg.get("funding_bps", 1.0)  # фандинг в bps за 8h
        self.last_funding_ts = None
        
        # Re-entry логика
        self.reentry_ok_until = {}  # symbol -> timestamp до которого один reentry разрешён

    def qty_for(self, symbol: str, price: float) -> float:
        if price <= 0: return 0.0
        qty = self.fixed_notional / price
        qty = round_to(qty, self.lot_step)
        return max(qty, 0.0)

    def rprice(self, price: float, symbol: str) -> float:
        step = self.symbol_tick.get(symbol, self.tick_size)
        return round(price / step) * step

    def has_position(self, symbol: str) -> bool:
        return symbol in self.positions and self.positions[symbol] is not None

    def open(self, symbol: str, side: str, entry_px: float, atr_val: float, sl_mult: float, ts: pd.Timestamp, fill_type: str, mode: str = "MR"):
        if self.has_position(symbol):
            return False, "already_open"
        qty = self.qty_for(symbol, entry_px)
        notional = qty * entry_px
        if not (0.99*self.fixed_notional <= notional <= 1.01*self.fixed_notional):
            return False, "bad_notional"
        sl = entry_px - sl_mult*atr_val if side=="LONG" else entry_px + sl_mult*atr_val
        sl = self.rprice(sl, symbol)
        pos = Position(symbol=symbol, side=side, entry=entry_px, qty=qty, sl_price=sl, opened_at=ts, peak_price=entry_px, mode=mode)
        self.positions[symbol] = pos
        
        # Кэшируем R для дневного стоп-аута
        R = abs(entry_px - sl)
        self.R_cache[symbol] = R
        
        fee_rate = self.maker_fee if fill_type=="maker" else self.taker_fee
        entry_cost = notional * fee_rate
        self.balance -= entry_cost
        return True, "opened"

    def close(self, symbol: str, exit_px: float, reason: str, ts: pd.Timestamp, fill_type: str):
        pos = self.positions.get(symbol)
        if not pos: return False
        exit_px = self.rprice(exit_px, symbol)
        pnl_gross = (exit_px - pos.entry)*pos.qty if pos.side=="LONG" else (pos.entry - exit_px)*pos.qty
        fee_rate = self.maker_fee if fill_type=="maker" else self.taker_fee
        exit_cost = (exit_px * pos.qty) * fee_rate
        net = pnl_gross - exit_cost
        self.balance += net
        
        # Обновляем дневной PnL
        day = pd.Timestamp(ts).floor('1D')
        if self.day_start is None or self.day_start != day:
            self.day_start = day
            self.day_pnl = 0.0
        self.day_pnl += net
        
        # Динамический cooldown и re-entry логика
        R = self.R_cache.get(symbol, 1.0)  # размер R для расчета
        if reason in ("SL/Trail", "EoP") and pnl_gross >= 0 and pnl_gross <= 0.2 * R:
            # Закрылись с BE или малой прибылью - разрешаем re-entry
            self.reentry_ok_until[symbol] = ts + pd.Timedelta(hours=12)
            cool_until = ts + pd.Timedelta(hours=1)  # короткий cooldown
        elif pnl_gross > 0:
            # Закрылись с прибылью - средний cooldown
            cool_until = ts + pd.Timedelta(hours=2)
        else:
            # Закрылись с убытком - длинный cooldown
            cool_until = ts + pd.Timedelta(hours=6)
        
        self.cooldowns[symbol] = max(self.cooldowns.get(symbol, ts), cool_until)
        
        self.trades.append({
            "symbol": symbol, "side": pos.side, "entry": pos.entry, "exit": exit_px,
            "qty": pos.qty, "pnl_net": net, "pnl_gross": pnl_gross,
            "exit_cost": exit_cost, "reason": reason, "mode": pos.mode,
            "opened_at": pos.opened_at.isoformat(), "closed_at": ts.isoformat()
        })
        self.positions.pop(symbol, None)
        return True

# ---------------------------- Strategy Logic ---------------------------- #

class BBHybridStrategy:
    def __init__(self, cfg, data_map: Dict[str, pd.DataFrame]):
        self.cfg = cfg
        self.data = data_map  # symbol -> 1h df
        self.portfolio = Portfolio(cfg)
        self.groups = cfg["symbol_groups"]
        self.group_of = {}
        for g, lst in self.groups.items():
            for s in lst:
                self.group_of[s] = g
        self._prepare_indicators()

    def _prepare_indicators(self):
        self.ind = {}
        filters = self.cfg["filters"]
        self.btc = None
        if filters["use_btc_filter"] and filters["btc_symbol"] in self.data:
            self.btc = self.data[filters["btc_symbol"]].copy()
            self.btc["ema200"] = ema(self.btc["close"], self.cfg["filters"]["btc_ema_len"])

        for sym, df in self.data.items():
            d = df.copy()
            r = self.cfg["risk"]
            d["atr"] = atr(d, r["atr_len"])
            d["natr"] = natr(d, r["atr_len"])
            g = self.group_of.get(sym, "A")
            bb_mult = r["bb_mult_A"] if g=="A" else r["bb_mult_B"]
            d["bb_mid"], d["bb_up"], d["bb_lo"] = bollinger_bands(d["close"], r["bb_len"], bb_mult)
            d["bb_perc"] = percent_b(d["close"], d["bb_mid"], d["bb_up"], d["bb_lo"])
            d["bb_width"] = (d["bb_up"] - d["bb_lo"]) / d["bb_mid"]
            d["bb_width_med"] = d["bb_width"].rolling(60, min_periods=60).median()
            d["bb_width_iqr"] = d["bb_width"].rolling(60, min_periods=60).quantile(0.75) - d["bb_width"].rolling(60, min_periods=60).quantile(0.25)
            d["bb_z"] = (d["bb_width"] - d["bb_width_med"]) / (d["bb_width_iqr"].replace(0, np.nan))
            d["rsi2"] = rsi(d["close"], r["rsi_len_mr"])
            d["adx"] = adx(d, r["adx_len"])
            d["nr7"] = nr7(d, self.cfg["risk"]["nr7_len"]).astype(bool)
            d["don_hi"], d["don_lo"] = donchian(d, self.cfg["risk"]["donchian_len"])
            d["bias"] = daily_bias_from_pdh_pdl(d)
            self.ind[sym] = d

    def btc_ok(self, ts: pd.Timestamp, direction: str, allow_neutral: bool = False) -> bool:
        f = self.cfg["filters"]
        if not f["use_btc_filter"] or self.btc is None: 
            return True
        row = self.btc.loc[:ts].tail(1)
        if row.empty: return True
        price = float(row["close"].iloc[0])
        ema200v = float(row["ema200"].iloc[0]) if not math.isnan(row["ema200"].iloc[0]) else price
        
        # Проверяем нейтральный режим (BTC около EMA200)
        if allow_neutral:
            neutral_pct = self.cfg["regimes"].get("btc_ema_neutral_pct", 0.005)
            btc_neutral = abs(price - ema200v) / ema200v <= neutral_pct
            if btc_neutral:
                return True
        
        return price >= ema200v if direction == "LONG" else price <= ema200v

    def step_bar(self, sym: str, ts: pd.Timestamp):
        d = self.ind[sym]
        if ts not in d.index: 
            return
        row = d.loc[ts]
        if any(math.isnan(row.get(k, np.nan)) for k in ["atr","natr","bb_mid","bb_up","bb_lo","bb_z","adx"]):
            return

        # Проверяем cooldown и re-entry
        cd = self.portfolio.cooldowns.get(sym)
        if cd is not None and ts < cd:
            return
        
        # Проверяем возможность re-entry
        allow_reentry = False
        if sym in self.portfolio.reentry_ok_until and ts <= self.portfolio.reentry_ok_until[sym]:
            allow_reentry = True

        # Проверяем дневной стоп-аут
        day = pd.Timestamp(ts).floor('1D')
        if self.portfolio.day_start is None or self.portfolio.day_start != day:
            self.portfolio.day_start = day
            self.portfolio.day_pnl = 0.0
        
        # Запрет новых входов при достижении дневного лимита
        if self.portfolio.day_pnl <= self.portfolio.day_stop_R * 1.0:  # простой стоп в долларах
            # только сопровождение открытых позиций
            if not self.portfolio.has_position(sym):
                return

        reg = self.cfg["regimes"]
        if row["natr"] < reg["natr_calm"]:
            return

        # было строже; делаем либеральнее
        is_mr = (
            (row["bb_z"] < reg["bbwidth_z_mr_max"])
            and (row["adx"] < reg["adx_mr_max"])
            and (row["natr"] >= reg["natr_calm"])
        )

        is_bo = (
            ((row["bb_z"] >= reg["bbwidth_z_bo_min"]) or (row["natr"] >= reg["natr_bo"]))
            and (row["adx"] >= reg["adx_bo_min"])
        )

        bias = int(row["bias"])
        # При bias=0 разрешаем только BO входы
        allow_mr = bias != 0
        allow_bo = True  # BO разрешены всегда

        if self.portfolio.has_position(sym):
            self._manage_position(sym, ts)
            if self.portfolio.has_position(sym):
                return

        # Определяем направление для входа
        if bias > 0:
            want_side = "LONG"
        elif bias < 0:
            want_side = "SHORT"
        else:
            # При bias=0 разрешаем BO в любом направлении, но только если есть пробой
            want_side = None  # будет определено в BO логике

        # MR
        if is_mr and allow_mr and (not self.portfolio.has_position(sym) or allow_reentry):
            g = self.group_of.get(sym, "A")
            spike_block = False
            if g == "B":
                last_rng = float((row["high"] - row["low"]))
                if row["atr"] > 0 and last_rng > self.cfg["regimes"]["spike_bar_atr_mult_mr"] * row["atr"]:
                    spike_block = True

            if not spike_block:
                if want_side == "LONG":
                    # Вариант 1 (touch): касание нижней полосы ИЛИ close ниже нижней + мягче RSI
                    cond_touch = (row["low"] <= row["bb_lo"]) or (row["close"] < row["bb_lo"])
                    cond_rsi   = (row["rsi2"] <= self.cfg["risk"]["rsi_thr_long_touch"])
                    # Вариант 2 (re-entry): %B под 0, а затем возврат внутрь (кросс bb_perc ↑ 0)
                    prev = d.loc[:ts].iloc[-2] if d.index.get_loc(ts) > 0 else None
                    cond_rein = prev is not None and (prev["bb_perc"] < 0) and (row["bb_perc"] >= 0)
                    # Вариант 3 (mid-BB bounce): кросс mid вверх при отриц. %B на бар назад — агрессивный возврат
                    cond_mid = prev is not None and (prev["bb_perc"] < 0.2) and (row["close"] >= row["bb_mid"])

                    if (cond_touch and cond_rsi) or cond_rein or cond_mid:
                        entry_px, fill_type = self._simulate_entry(sym, ts, want_side, mode="MR")
                        if entry_px is not None:
                            sl_mult = self.cfg["risk"]["sl_A_atr"] if g=="A" else self.cfg["risk"]["sl_B_atr"]
                            ok, _ = self.portfolio.open(sym, want_side, entry_px, row["atr"], sl_mult, ts, fill_type, "MR")
                            if ok: return

                else:  # SHORT
                    cond_touch = (row["high"] >= row["bb_up"]) or (row["close"] > row["bb_up"])
                    cond_rsi   = (row["rsi2"] >= self.cfg["risk"]["rsi_thr_short_touch"])
                    prev = d.loc[:ts].iloc[-2] if d.index.get_loc(ts) > 0 else None
                    cond_rein = prev is not None and (prev["bb_perc"] > 1) and (row["bb_perc"] <= 1)
                    cond_mid  = prev is not None and (prev["bb_perc"] > 0.8) and (row["close"] <= row["bb_mid"])
                    if (cond_touch and cond_rsi) or cond_rein or cond_mid:
                        entry_px, fill_type = self._simulate_entry(sym, ts, want_side, mode="MR")
                        if entry_px is not None:
                            sl_mult = self.cfg["risk"]["sl_A_atr"] if g=="A" else self.cfg["risk"]["sl_B_atr"]
                            ok, _ = self.portfolio.open(sym, want_side, entry_px, row["atr"], sl_mult, ts, fill_type, "MR")
                            if ok: return

        # BO
        if is_bo and allow_bo and (not self.portfolio.has_position(sym) or allow_reentry):
            # используем более короткий дончиан + NR4/NR7 и допускаем ретест
            don_len = self.cfg["risk"]["donchian_len_bo"]
            recent = d.loc[:ts].tail(max(don_len, 10))
            re = (row["high"] - row["low"]) >= (recent["high"] - recent["low"]).max()
            don_hi = recent["high"].max()
            don_lo = recent["low"].min()
            nr4hit = (recent["high"] - recent["low"]).iloc[-1] <= (recent["high"] - recent["low"]).rolling(4).min().iloc[-1]
            nr7hit = bool(row["nr7"])

            # Для bias=0 проверяем оба направления
            directions_to_check = []
            if want_side == "LONG":
                directions_to_check = [("LONG", True)]
            elif want_side == "SHORT":
                directions_to_check = [("SHORT", True)]
            else:  # bias=0
                directions_to_check = [("LONG", False), ("SHORT", False)]
            
            for check_side, check_btc in directions_to_check:
                if check_btc and not self.btc_ok(ts, check_side, allow_neutral=True):
                    continue
                
                if check_side == "LONG":
                    # первичный пробой
                    cond_break = (row["close"] > row["bb_up"]) and (re or nr4hit or nr7hit or (row["close"] > don_hi))
                    # «ретест»: предыдущий бар закрылся выше bb_up/Donchian, текущий дал короткий откат и снова ап-тик
                    prev = d.loc[:ts].iloc[-2] if d.index.get_loc(ts) > 0 else None
                    vol_med = d["volume"].rolling(20).median()
                    cond_retest = prev is not None and (
                        (prev["close"] > max(prev["bb_up"], prev["don_hi"]))
                        and (row["low"] > prev["bb_up"]*0.995)  # неглубокий откат
                        and (row["close"] > prev["close"])
                        and (row["volume"] >= vol_med.loc[ts])  # достаточный объем
                    )
                    if cond_break or cond_retest:
                        entry_px, fill_type = self._simulate_entry(sym, ts, check_side, mode="BO")
                        if entry_px is not None:
                            g = self.group_of.get(sym, "A")
                            sl_mult = self.cfg["risk"]["sl_A_atr"] if g=="A" else self.cfg["risk"]["sl_B_atr"]
                            ok, _ = self.portfolio.open(sym, check_side, entry_px, row["atr"], sl_mult, ts, fill_type, "BO")
                            if ok: return
                else:  # SHORT
                    cond_break = (row["close"] < row["bb_lo"]) and (re or nr4hit or nr7hit or (row["close"] < don_lo))
                    prev = d.loc[:ts].iloc[-2] if d.index.get_loc(ts) > 0 else None
                    vol_med = d["volume"].rolling(20).median()
                    cond_retest = prev is not None and (
                        (prev["close"] < min(prev["bb_lo"], prev["don_lo"]))
                        and (row["high"] < prev["bb_lo"]*1.005)
                        and (row["close"] < prev["close"])
                        and (row["volume"] >= vol_med.loc[ts])  # достаточный объем
                    )
                    if cond_break or cond_retest:
                        entry_px, fill_type = self._simulate_entry(sym, ts, check_side, mode="BO")
                        if entry_px is not None:
                            g = self.group_of.get(sym, "A")
                            sl_mult = self.cfg["risk"]["sl_A_atr"] if g=="A" else self.cfg["risk"]["sl_B_atr"]
                            ok, _ = self.portfolio.open(sym, check_side, entry_px, row["atr"], sl_mult, ts, fill_type, "BO")
                            if ok: return

    def _simulate_entry(self, sym: str, ts: pd.Timestamp, side: str, mode: str):
        """
        Post-only LIMIT attempt at current close (rounded to tick):
          - maker filled if within TTL (check next bar(s) touch).
        Else taker at next bar open with slippage.
        """
        d = self.ind[sym]
        row = d.loc[ts]
        price = float(row["close"])
        price = self.portfolio.rprice(price, sym)

        limit_px = price
        ttl = self.portfolio.postonly_ttl
        after = d.loc[ts:].iloc[1:1+ttl]
        maker_fill = False
        for _, r in after.iterrows():
            if side == "LONG":
                # цена проторговалась у лимита и закрылась не выше лимита (были шансы на очередь)
                if (r["low"] <= limit_px) and (r["close"] <= limit_px):
                    maker_fill = True
                    break
            else:
                if (r["high"] >= limit_px) and (r["close"] >= limit_px):
                    maker_fill = True
                    break
        if maker_fill:
            return limit_px, "maker"
        if len(after) == 0:
            return None, None
        next_open = float(after["open"].iloc[0])
        next_open = self.portfolio.rprice(next_open, sym)
        px = apply_slippage(next_open, self.portfolio.slip_in, side, "entry")
        return px, "taker"

    def _manage_position(self, sym: str, ts: pd.Timestamp):
        """Trailing-only exits: BE @ +0.35R; step 0.20R; Chandelier 3.5×ATR; never worsen."""
        pos = self.portfolio.positions.get(sym)
        if pos is None: return
        d = self.ind[sym]
        row = d.loc[ts]
        r = self.cfg["risk"]

        if pos.side == "LONG":
            pos.peak_price = max(pos.peak_price, float(row["high"]))
        else:
            pos.peak_price = min(pos.peak_price, float(row["low"]))

        atrv = float(row["atr"])
        g = self.group_of.get(sym, "A")
        sl_mult = r["sl_A_atr"] if g=="A" else r["sl_B_atr"]
        init_sl = pos.entry - sl_mult*atrv if pos.side=="LONG" else pos.entry + sl_mult*atrv
        R = abs(pos.entry - init_sl)

        if not pos.be_armed:
            if pos.side == "LONG":
                if (pos.peak_price - pos.entry) >= (r["be_trigger_R"] * R):
                    pos.be_armed = True
            else:
                if (pos.entry - pos.peak_price) >= (r["be_trigger_R"] * R):
                    pos.be_armed = True

        if pos.side == "LONG":
            steps = math.floor(((pos.peak_price - pos.entry) / R) / r["trail_step_R"])
            step_stop = pos.entry + max(0.0, steps * r["trail_step_R"] * R)
            chand = float(row["high"]) - r["chandelier_mult"] * atrv
            desired = max(init_sl, step_stop, chand)
            if pos.be_armed: desired = max(desired, pos.entry)
            desired = self.portfolio.rprice(desired, sym)
            pos.sl_price = max(pos.sl_price, desired)
            if row["low"] <= pos.sl_price:
                exit_px = apply_slippage(pos.sl_price, self.portfolio.slip_out, pos.side, "exit")
                self.portfolio.close(sym, exit_px, reason="SL/Trail", ts=ts, fill_type="taker")
        else:
            steps = math.floor(((pos.entry - pos.peak_price) / R) / r["trail_step_R"])
            step_stop = pos.entry - max(0.0, steps * r["trail_step_R"] * R)
            chand = float(row["low"]) + r["chandelier_mult"] * atrv
            desired = min(init_sl, step_stop, chand)
            if pos.be_armed: desired = min(desired, pos.entry)
            desired = self.portfolio.rprice(desired, sym)
            pos.sl_price = min(pos.sl_price, desired)
            if row["high"] >= pos.sl_price:
                exit_px = apply_slippage(pos.sl_price, self.portfolio.slip_out, pos.side, "exit")
                self.portfolio.close(sym, exit_px, reason="SL/Trail", ts=ts, fill_type="taker")

    def run(self) -> Dict:
        all_idx = None
        for df in self.data.values():
            all_idx = df.index if all_idx is None else all_idx.union(df.index)
        if all_idx is None:
            return {"error":"no data"}
        all_idx = all_idx.sort_values()

        for ts in all_idx:
            # Проверяем фандинг каждые 8 часов
            if self.portfolio.last_funding_ts is None:
                self.portfolio.last_funding_ts = ts
            if (ts - self.portfolio.last_funding_ts) >= pd.Timedelta(hours=8):
                for pos in list(self.portfolio.positions.values()):
                    if pos.symbol in self.ind:
                        current_price = float(self.ind[pos.symbol].loc[ts]["close"])
                        notional = pos.qty * current_price
                        # Фандинг: лонги платят, шорты получают (если ставка >0)
                        fee = notional * (self.portfolio.funding_bps / 10000.0) * (1 if pos.side=="LONG" else -1)
                        self.portfolio.balance -= fee  # вычитаем фандинг
                self.portfolio.last_funding_ts = ts
            
            for sym in self.cfg["symbols"]:
                if sym not in self.ind: 
                    continue
                self.step_bar(sym, ts)

        if len(all_idx) > 0:
            last_ts = all_idx[-1]
            for sym in list(self.portfolio.positions.keys()):
                pos = self.portfolio.positions.get(sym)
                if pos:
                    px = float(self.ind[sym].loc[last_ts]["close"])
                    px = apply_slippage(self.portfolio.rprice(px, sym), self.portfolio.slip_out, pos.side, "exit")
                    self.portfolio.close(sym, px, reason="EoP", ts=last_ts, fill_type="taker")

        pnl = sum(t["pnl_net"] for t in self.portfolio.trades)
        res = {
            "profile": self.cfg["profile"],
            "initial_balance": self.cfg["initial_balance"],
            "final_balance": self.portfolio.balance,
            "pnl_net": pnl,
            "num_trades": len(self.portfolio.trades),
            "win_rate": float(np.mean([t["pnl_net"]>0 for t in self.portfolio.trades])) if self.portfolio.trades else 0.0
        }
        
        # Анализ по режимам
        if self.portfolio.trades:
            df = pd.DataFrame(self.portfolio.trades)
            by_mode = df.groupby("mode")["pnl_net"].agg(["count", "sum", "mean"]).round(4)
            by_mode.columns = ["trades", "total_pnl", "avg_pnl"]
            res["by_mode"] = by_mode.to_dict()
            
            # Винрейт по режимам
            win_rates = df.groupby("mode").apply(lambda x: (x["pnl_net"] > 0).mean()).round(4)
            res["win_rates_by_mode"] = win_rates.to_dict()
        
        return res

# ---------------------------- IO / Runner ---------------------------- #

def load_symbol_file(folder: str, symbol: str, ts_col: str="timestamp") -> Optional[pd.DataFrame]:
    base = Path(folder)
    # Try different filename patterns
    patterns = [
        f"{symbol}_1h",
        f"{symbol}",
        f"{symbol}_1H"
    ]
    
    for pattern in patterns:
        for ext in [".parquet", ".pq", ".csv"]:
            p = base / f"{pattern}{ext}"
            if p.exists():
                if ext in [".parquet", ".pq"]:
                    df = pd.read_parquet(p)
                else:
                    df = pd.read_csv(p)
                    if "timestamp" in df.columns and df["timestamp"].dtype != "datetime64[ns, UTC]":
                        df["timestamp"] = df[ts_col]
                df = ensure_1h(df)
                return df
    return None

def run_backtest(cfg_path: str):
    with open(cfg_path, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    merged = DEFAULT_CFG.copy()
    for k in ["fees","slippage_bps","risk","regimes","filters","data","output","symbol_groups","symbol_tick_size"]:
        if k in cfg:
            merged[k] = {**merged.get(k, {}), **cfg.get(k, {})}
    for k,v in cfg.items():
        if k not in ["fees","slippage_bps","risk","regimes","filters","data","output","symbol_groups","symbol_tick_size"]:
            merged[k] = v

    data_map = {}
    data_folder = merged["data"]["folder"]
    for sym in set(merged["symbols"] + [merged["filters"]["btc_symbol"]]):
        df = load_symbol_file(data_folder, sym, merged["data"].get("csv_timestamp_col","timestamp"))
        if df is None:
            print(f"[WARN] No data for {sym}; excluding from run.")
            continue
        data_map[sym] = df

    if merged["filters"]["use_btc_filter"] and merged["filters"]["btc_symbol"] not in data_map:
        print("[WARN] BTC data missing; disabling BTC filter.")
        merged["filters"]["use_btc_filter"] = False

    strat = BBHybridStrategy(merged, data_map)
    summary = strat.run()

    outdir = Path(merged["output"]["folder"])
    outdir.mkdir(parents=True, exist_ok=True)
    prof = merged["profile"]
    trades_path = outdir / f"trades_{prof}.csv"
    summary_path = outdir / f"summary_{prof}.json"

    pd.DataFrame(strat.portfolio.trades).to_csv(trades_path, index=False)
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    print(json.dumps(summary, indent=2))
    print(f"Saved trades to: {trades_path}")
    print(f"Saved summary to: {summary_path}")

if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", type=str, default="bb_hybrid_config.yaml", help="Path to YAML config")
    args = ap.parse_args()
    run_backtest(args.config)
