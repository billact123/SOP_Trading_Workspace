# S7 选池与弱突破研究归档

2026 年 12 月 30 日 · [第二阶段基准](../20261229_s7_phase2/) · [第七阶段完整报告](../20261230_s7_recovery/03_FINDINGS.md) · [账户对照](../../../backtest/results_s7_recovery/performance.csv)

本次归档包括第三至第七阶段，基于 `08341f23b3ec8e6fbcde63a6932e17921cf49e3f`。各交接单中的“未提交”“仅本地”是完成该阶段时的状态。本次经授权统一归档在独立研究分支 `codex/s7-research-20261230`，不变更生产规则或部署。研究脚本和输出使用同一提交中的前序依赖。

## 结论

保留原 S7，优先并行观察每季最多换两对与弱突破次日复核，暂不增加自动补买。美股条件回放从 2000 年 1 月 3 日到 2026 年 12 月 7 日，主对照对 DELL 的交易历史重新预热。原库口径及严格核验路径见第三至五阶段。

| 美股方案 | 换股对数 | 年化 | 最大回撤 | 夏普 |
|---|---:|---:|---:|---:|
| 原 S7 | 258 | 14.26% | 31.66% | 0.81 |
| 每季最多两对 | 155 | 14.55% | 31.94% | 0.83 |
| 两对加次日复核，0.25 ATR | 155 | 16.02% | 31.87% | 0.89 |
| 两对加次日复核，0.20 ATR | 155 | 16.05% | 31.11% | 0.88 |
| 两对加次日复核，0.25 ATR，失败再等五日内回踩 | 155 | 16.25% | 31.87% | 0.90 |

最后一项相对单独复核的增量全部依赖 2020 年一次 SNAP 补买及后续交易变化。0.20 ATR 为第五阶段看到结果后追加的门槛。固定母池存在幸存者偏差，缺少历史同日场内资格、成交额及点差记录。多轮重复查看同一批数据，以上为历史模拟，尚未获得独立样本验证。

## 分阶段入口

| 阶段 | 研究与结果 | 复算步骤 |
|---|---|---|
| 三 | [历史核验和逐对换股归因](../20261230_s7_attribution/03_FINDINGS.md) · [数据](../../../backtest/results_s7_attribution/) | [三阶段交接](../20261230_s7_attribution/02_HANDOFF.md) |
| 四 | [减少无效换股和独立开仓](../20261230_s7_opportunity/03_FINDINGS.md) · [数据](../../../backtest/results_s7_opportunity/) | [四阶段交接](../20261230_s7_opportunity/02_HANDOFF.md) |
| 五 | [突破质量和失败识别](../20261230_s7_breakout_quality/03_FINDINGS.md) · [数据](../../../backtest/results_s7_breakout_quality/) | [五阶段交接](../20261230_s7_breakout_quality/02_HANDOFF.md) |
| 六 | [弱突破二次确认](../20261230_s7_confirmation/03_FINDINGS.md) · [数据](../../../backtest/results_s7_confirmation/) | [六阶段交接](../20261230_s7_confirmation/02_HANDOFF.md) |
| 七 | [次日复核与五日回踩互补](../20261230_s7_recovery/03_FINDINGS.md) · [数据](../../../backtest/results_s7_recovery/) | [七阶段交接](../20261230_s7_recovery/02_HANDOFF.md) |

## 归档核验

22 份研究和测试脚本、67 份结果目录文件、15 份阶段文档及本索引，共 105 个新增文件。仅包括离线研究，未纳入其他日期草稿、实盘运行记录、凭据或备份。归档前将五阶段专项测试合并执行。复算环境与逐阶段校验值见上表交接单。

```powershell
$testDir = Join-Path '.pytest_cache' ('s7-archive-' + [guid]::NewGuid().ToString('N'))
bot\.venv\Scripts\python.exe -B -X utf8 -m pytest backtest/test_s7_attribution.py backtest/test_s7_opportunity.py backtest/test_s7_breakout_quality.py backtest/test_s7_confirmation.py backtest/test_s7_recovery.py -q -p no:cacheprovider --tb=short --basetemp $testDir
```

```text
46 passed in 141.42s (0:02:21)
```
