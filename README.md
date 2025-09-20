# BB Hybrid High-Throughput Trading Strategy

## Overview
A sophisticated Bollinger Bands hybrid trading strategy that combines mean reversion (MR) and breakout (BO) approaches with advanced risk management and execution simulation.

## Performance (2023 Backtest)
- **Total PnL**: +261.76 USDT (+174.5%)
- **Total Trades**: 1,027
- **Win Rate**: 69.4%
- **Initial Balance**: 150 USDT
- **Final Balance**: 404.23 USDT

## Strategy Features

### Core Components
- **Mean Reversion (MR)**: Bollinger Band touches with RSI confirmation
- **Breakout (BO)**: Donchian Channel breakouts with volume confirmation
- **Risk Management**: ATR-based stops, trailing stops, breakeven triggers
- **Execution Simulation**: Realistic maker/taker fills with slippage

### Advanced Features
- **Re-entry Logic**: Controlled second chances after BE/small profits
- **Dynamic Cooldowns**: Adaptive based on trade outcomes
- **BTC Filter**: Market regime filtering using BTC EMA200
- **Volume Confirmation**: Enhanced retest entries with volume filters
- **Daily Portfolio Stops**: -5 USDT daily loss limits
- **Funding Simulation**: Perpetual futures funding costs

## Files Structure

```
├── bb_hybrid_backtest.py          # Main backtesting engine
├── bb_hybrid_config.yaml          # Original configuration
├── bb_hybrid_config_ht.yaml       # High-throughput configuration
├── stress_test.py                 # Cost sensitivity testing
├── data/                          # Historical data directory
│   ├── historical/               # OHLCV data files
│   └── ml_ready/                 # Processed features
├── results/                       # Backtest results
└── reports/                       # Analysis reports
```

## Quick Start

1. **Install Dependencies**:
   ```bash
   pip install pandas numpy ta-lib yaml
   ```

2. **Run Backtest**:
   ```bash
   python3 bb_hybrid_backtest.py --config bb_hybrid_config_ht.yaml
   ```

3. **Stress Test**:
   ```bash
   python3 stress_test.py
   ```

## Configuration Profiles

### High-Throughput Profile (`bb_hybrid_config_ht.yaml`)
- Optimized for maximum trade frequency
- Enhanced entry conditions
- Advanced risk protections
- 1,027 trades with 69.4% win rate

### Key Parameters
- **Risk**: 21 USDT fixed notional, ATR-based stops
- **Regimes**: Adaptive MR/BO detection
- **Filters**: BTC EMA200 market regime filter
- **Execution**: Post-only orders with TTL simulation

## Performance Analysis

### By Trading Mode
| Mode | Trades | PnL | Win Rate | Contribution |
|------|--------|-----|----------|--------------|
| BO   | 766    | +213.18 USDT | 69.2% | 81.4% |
| MR   | 261    | +48.58 USDT  | 70.1% | 18.6% |

### Evolution
| Version | Trades | PnL | Win Rate |
|---------|--------|-----|----------|
| Original | 493 | +145.07 | 63.3% |
| Enhanced | 1,027 | +261.76 | 69.4% |

## Risk Management

- **Position Sizing**: Fixed 21 USDT notional per trade
- **Stop Loss**: ATR-based (2.0x for Group A, 2.5x for Group B)
- **Trailing Stops**: 0.15R steps after 0.30R profit
- **Daily Limits**: -5 USDT portfolio stop-out
- **Cooldowns**: Dynamic based on trade outcomes
- **BTC Filter**: Market regime awareness

## Cost Sensitivity

The strategy remains profitable under various cost scenarios:
- **Base Costs**: 0.1% fees + 1 bps slippage
- **2x Costs**: 0.2% fees + 2 bps slippage (-3.0% PnL impact)
- **3x Costs**: 0.3% fees + 3 bps slippage (still profitable)

## Live Trading Considerations

1. **Data Quality**: Ensure reliable OHLCV data feeds
2. **Execution**: Monitor actual maker/taker ratios
3. **Costs**: Track real trading costs vs assumptions
4. **Risk**: Implement proper position sizing and stops
5. **Monitoring**: Track MR vs BO performance separately

## License

This project is for educational and research purposes. Use at your own risk.

## Disclaimer

Past performance does not guarantee future results. Trading involves substantial risk of loss.
