#!/usr/bin/env python3
"""
Стресс-тест стратегии с разными параметрами издержек
"""
import yaml
import json
import pandas as pd
from bb_hybrid_backtest import run_backtest
import tempfile
import os

def create_test_config(base_config, fees_mult, slippage_bps):
    """Создает тестовую конфигурацию с измененными издержками"""
    config = base_config.copy()
    config["fees"]["maker"] = base_config["fees"]["maker"] * fees_mult
    config["fees"]["taker"] = base_config["fees"]["taker"] * fees_mult
    config["slippage_bps"]["entry"] = slippage_bps
    config["slippage_bps"]["exit"] = slippage_bps
    config["profile"] = f"stress_{fees_mult}x_{slippage_bps}bps"
    return config

def run_stress_tests():
    """Запускает серию стресс-тестов"""
    
    # Загружаем базовую конфигурацию
    with open("bb_hybrid_config_ht.yaml", "r") as f:
        base_config = yaml.safe_load(f)
    
    # Параметры для тестирования
    fees_multipliers = [0.5, 1.0, 2.0, 3.0]  # 0.5x, 1x, 2x, 3x от базовых комиссий
    slippage_values = [1.0, 1.5, 3.0, 5.0]   # 1, 1.5, 3, 5 bps
    
    results = []
    
    print("=== СТРЕСС-ТЕСТ ИЗДЕРЖЕК ===")
    print(f"Базовые комиссии: maker={base_config['fees']['maker']:.4f}, taker={base_config['fees']['taker']:.4f}")
    print(f"Базовый слиппаж: {base_config['slippage_bps']['entry']} bps")
    print()
    
    for fees_mult in fees_multipliers:
        for slippage_bps in slippage_values:
            print(f"Тестируем: комиссии {fees_mult}x, слиппаж {slippage_bps} bps...")
            
            # Создаем тестовую конфигурацию
            test_config = create_test_config(base_config, fees_mult, slippage_bps)
            
            # Сохраняем во временный файл
            with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
                yaml.dump(test_config, f)
                temp_config_path = f.name
            
            try:
                # Запускаем бектест
                from bb_hybrid_backtest import BBHybridStrategy, load_symbol_file, DEFAULT_CFG
                
                # Загружаем данные
                data_map = {}
                data_folder = test_config["data"]["folder"]
                for sym in set(test_config["symbols"] + [test_config["filters"]["btc_symbol"]]):
                    df = load_symbol_file(data_folder, sym, test_config["data"].get("csv_timestamp_col","timestamp"))
                    if df is None:
                        continue
                    data_map[sym] = df
                
                # Создаем стратегию и запускаем
                merged = DEFAULT_CFG.copy()
                for k in ["fees","slippage_bps","risk","regimes","filters","data","output","symbol_groups","symbol_tick_size"]:
                    if k in test_config:
                        merged[k] = {**merged.get(k, {}), **test_config.get(k, {})}
                for k,v in test_config.items():
                    if k not in ["fees","slippage_bps","risk","regimes","filters","data","output","symbol_groups","symbol_tick_size"]:
                        merged[k] = v
                
                strat = BBHybridStrategy(merged, data_map)
                summary = strat.run()
                
                # Сохраняем результат
                result = {
                    "fees_mult": fees_mult,
                    "slippage_bps": slippage_bps,
                    "maker_fee": test_config["fees"]["maker"],
                    "taker_fee": test_config["fees"]["taker"],
                    "num_trades": summary["num_trades"],
                    "pnl_net": summary["pnl_net"],
                    "win_rate": summary["win_rate"],
                    "final_balance": summary["final_balance"]
                }
                
                if "by_mode" in summary:
                    result["mr_trades"] = summary["by_mode"]["trades"].get("MR", 0)
                    result["bo_trades"] = summary["by_mode"]["trades"].get("BO", 0)
                    result["mr_pnl"] = summary["by_mode"]["total_pnl"].get("MR", 0)
                    result["bo_pnl"] = summary["by_mode"]["total_pnl"].get("BO", 0)
                
                results.append(result)
                print(f"  Результат: {summary['num_trades']} сделок, PnL={summary['pnl_net']:.2f}, WR={summary['win_rate']:.1%}")
                
            except Exception as e:
                print(f"  ОШИБКА: {e}")
                results.append({
                    "fees_mult": fees_mult,
                    "slippage_bps": slippage_bps,
                    "error": str(e)
                })
            finally:
                # Удаляем временный файл
                os.unlink(temp_config_path)
    
    # Сохраняем результаты
    df_results = pd.DataFrame(results)
    df_results.to_csv("results/stress_test_results.csv", index=False)
    
    print("\n=== СВОДКА СТРЕСС-ТЕСТОВ ===")
    print(df_results.to_string(index=False))
    
    # Анализ устойчивости
    print("\n=== АНАЛИЗ УСТОЙЧИВОСТИ ===")
    baseline = df_results[(df_results["fees_mult"] == 1.0) & (df_results["slippage_bps"] == 1.5)]
    if not baseline.empty:
        baseline_pnl = baseline["pnl_net"].iloc[0]
        baseline_wr = baseline["win_rate"].iloc[0]
        
        print(f"Базовый результат: PnL={baseline_pnl:.2f}, WR={baseline_wr:.1%}")
        
        # Проверяем, при каких условиях результат остается положительным
        positive_pnl = df_results[df_results["pnl_net"] > 0]
        print(f"Положительный PnL в {len(positive_pnl)}/{len(df_results)} тестах")
        
        # Находим максимальные издержки при которых остается прибыль
        max_fees_positive = positive_pnl["fees_mult"].max() if not positive_pnl.empty else 0
        max_slippage_positive = positive_pnl["slippage_bps"].max() if not positive_pnl.empty else 0
        print(f"Максимальные издержки с прибылью: комиссии {max_fees_positive}x, слиппаж {max_slippage_positive} bps")
        
        # Проверяем деградацию при 2x издержках
        double_costs = df_results[(df_results["fees_mult"] == 2.0) & (df_results["slippage_bps"] == 3.0)]
        if not double_costs.empty:
            degraded_pnl = double_costs["pnl_net"].iloc[0]
            degraded_wr = double_costs["win_rate"].iloc[0]
            pnl_degradation = (degraded_pnl / baseline_pnl - 1) * 100 if baseline_pnl != 0 else 0
            wr_degradation = (degraded_wr / baseline_wr - 1) * 100 if baseline_wr != 0 else 0
            print(f"При 2x издержках: PnL={degraded_pnl:.2f} ({pnl_degradation:+.1f}%), WR={degraded_wr:.1%} ({wr_degradation:+.1f}%)")

if __name__ == "__main__":
    run_stress_tests()
