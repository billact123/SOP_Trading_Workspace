# 第四阶段全局独立复核单（架构师 · Neon）

- **任务编号**：`20261227_fib_chan_research`
- **复核基线**：`main @ d86ed30` → 分支 `feat/fib-chan-phase1`（Worktree `..\wt_fib_chan_research`）
- **架构师结论**：**放行（`P0 = 0, P1 = 0`）**

## 1. 全量改动边界与安全红线核验

| 核验项 | 核验结论 |
| :--- | :--- |
| 禁改红线（`bot/`、`pine/`、`cleanroom_core.py`、`backups/`、`.env*`） | **零修改** |
| 仅新增授权研究与交接文件 | `backtest/chan_fib_core.py`、`backtest/test_chan_fib_core.py`、`backtest/run_fib_chan_phase1_cert.py`、`backtest/test_fib_chan_phase1_cert.py`、`backtest/results_fib_chan_phase1_cert.json`、`docs/fib_chan_phase1_cert_20261227.md`、`docs/dev_loop/20261227_fib_chan_research/*.md` |
| 主仓 `main` 与实盘安全 | 主仓保持 `main @ d86ed30`，未执行 `git push`、未触碰 VPS 或实盘脚本 |

## 2. 独立全量验收实测

- 核心状态机病理单测（8 大类 + 防重绘 + 不可变快照）：**`74 passed in 0.10s`**；
- 洁净室认证专项对抗单测（双基线 0.0 误差、5 截点含加密日内 4H 物理截断、风险硬上限、跳空与 `FIXED_QTY` 拆分、`CHAN_3BUY` 原生优先与 `source` 隔离、19/20 样本门禁、损坏 JSON 拒绝）：**`62 passed in 75.16s`**（总计 **`136/136`**）；
- 全量生成（242 组回放 + 5,000 路径耦合抽样 + 125 份输入 SHA-256）与独立 `--verify` 复核均退出码 **`0`**。

## 3. 研究结论独立复核

- **裁决一致性**：`BASE_A1` 下 10 项正式实验中 4 项 `No-Go`（`D_V6_FIB_TILT` 及 `A_ZS_TILT` 三市场）、6 项 `证据不足`（`A_ZS_SL` 与 `C_TRAIL_GUARD` 各三市场），2 项 `B_FIB_3BUY` 探索均为 `证据不足`，**0 项可签发 `Go`**，不支持接入现网实盘。
- **科学归因清晰**：① 斐波那契特异性对照实证 `[0.382, 0.618]` 未优于等宽非斐波那契对照区间 `[0.514, 0.750]`；② `A_ZS_TILT` 严重误伤原生前 5% 肥尾大赢家（美股损伤 `35.00%`、加密 `17.56%`）；③ `A_ZS_SL` 在 `FIXED_QTY` 固定股数对照下仍损失 `-4.75pp / -4.71pp`，证明损失来自收紧止损过早扫出而非单纯放大仓位；④ 严格因果 `C_TRAIL_GUARD` 与 `B_FIB_3BUY` 触发过于稀疏且未带来正向净值改善。

架构师侧判定 **`P0 = 0, P1 = 0`，放行**，等待老法师（Astra 6.3 XHigh）并行独立审查单交叉确认。
