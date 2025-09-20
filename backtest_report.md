# BB Hybrid Backtest Results - 2023

## Summary
- **Strategy**: BB Hybrid (Mean Reversion + Breakout)
- **Period**: 2023 (full year)
- **Initial Balance**: 150 USDT
- **Final Balance**: 292.98 USDT
- **Total PnL**: +145.07 USDT (+96.7%)
- **Total Trades**: 493
- **Win Rate**: 63.3%

## Key Performance Metrics
- **Average Trade**: +0.2943 USDT
- **Best Trade**: +4.4245 USDT
- **Worst Trade**: -0.0167 USDT
- **Risk Management**: ATR-based stops with trailing exits

## Symbol Performance
| Symbol  | Trades | Total PnL | Avg PnL |
|---------|--------|-----------|---------|
| WIFUSDT | 119    | +50.95    | +0.428  |
| ENAUSDT | 88     | +32.27    | +0.367  |
| PNUTUSDT| 13     | +10.73    | +0.825  |
| ADAUSDT | 74     | +16.48    | +0.223  |
| LTCUSDT | 53     | +11.00    | +0.208  |
| HBARUSDT| 83     | +14.21    | +0.171  |
| DOGEUSDT| 63     | +9.43     | +0.150  |

## Direction Analysis
- **LONG trades**: 289 trades, +81.53 USDT (+0.282 avg)
- **SHORT trades**: 204 trades, +63.54 USDT (+0.311 avg)

## Strategy Components
1. **Mean Reversion (MR)**: Bollinger Bands + RSI extremes
2. **Breakout (BO)**: Volatility expansion + Donchian/NR7
3. **Direction Filter**: Daily PDH/PDL bias
4. **Risk Management**: ATR-based stops, trailing exits
5. **Execution**: Post-only limits with market fallback

## Files Generated
- `results/trades_txb_bb_hybrid_v1.csv` - Detailed trade log
- `results/summary_txb_bb_hybrid_v1.json` - Summary statistics

## Configuration
- Fixed notional: 21 USDT per trade
- Fees: 2 bps maker, 5 bps taker
- Slippage: 1.5 bps entry/exit
- Groups: A (ADA, LTC, HBAR), B (WIF, ENA, DOGE, PNUT)
