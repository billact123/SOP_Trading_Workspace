# Stage 1 阶段验收审计单（03_AUDIT_P1_R1）

- **任务编号**：`20261227_chan_complement_research`
- **验收阶段**：Stage 1（互补引擎 + 纯未舍入指标/卡尔玛抽样/6 门禁裁决器 + 专项单测）
- **Worktree / 分支**：`..\wt_chan_complement` / `feat/chan-complement-phase3`（基线 `fcdd5d5`）
- **验收结论**：**通过（PASS，`P0 = 0, P1 = 0`）**，放行进入 Stage 2

## 1. 改动范围与红线核验
- 仅新增 3 个研发源码与单测文件：`backtest/chan_complement_engine.py`、`backtest/chan_complement_gates.py`、`backtest/test_chan_complement_phase3.py` 及交接单 `02_HANDOFF.md`；
- `git diff --name-status fcdd5d5 HEAD` 与 `git diff --check` 均为空输出，零触碰 `bot/`、`pine/`、`cleanroom_core.py`、`chan_fib_core.py`、`pure_chan_signals.py`、`backups/`、`.env*` 与主仓 `main @ d86ed30`。

## 2. 独立复跑实测结果
- 命令：`..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe -m pytest backtest/test_chan_fib_core.py backtest/test_pure_chan_signals.py backtest/test_pure_chan_phase2_cert.py backtest/test_chan_complement_phase3.py -v`
- 实测结果：**`267 passed in 225.13s (0:03:45)`**（退出码 `0`，含原有 190 项核心与 Phase 2 回归 + 本阶段新增 77 项专项单测）；
- 覆盖核验：双基线六单腿与四联合窗逐日精确复现（`== 0.0`）、5 截点原始输入物理截断零前瞻、Route A 跨日不挤占/绝不卖 QQQ/杠杆 `<=1.0×`/第 20 有效日 `SL→TP→TIME_STOP`、Route B 跨 UTC 日双检/`ADX==25.0`/非有限 ADX/独立冷却隔离/原生 `DC40` 优先/第 48 根 4H 柱与资金费截止时刻、Route C `C3` 互斥与 `FIXED_QTY` 四项归因、`Q4_59`/`PIT_59` 5,000 次卡尔玛耦合抽样、零回撤/非法 JSON 及 `ABC_COMBO` 四种组合形态。

## 3. 放行决定
无 `P0/P1` 阻断项，正式放行进入 **Stage 2（全量认证矩阵 `run_chan_complement_phase3_cert.py` + `results_chan_complement_phase3_cert.json` + 全量原始行情重放 `--verify`）**。
