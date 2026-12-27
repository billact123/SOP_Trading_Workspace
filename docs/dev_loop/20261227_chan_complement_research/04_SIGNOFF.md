# 终审签发单（04_SIGNOFF）：纯缠论“取长补短”互补研究 Phase 3（Route A + B + C）

- **任务编号**：`20261227_chan_complement_research`
- **签发日期**：`2026-12-27`
- **研发分支与提交**：`feat/chan-complement-phase3 @ 4428019`（Worktree `..\wt_chan_complement`，基线 `feat/pure-chan-phase2 @ fcdd5d5`，主仓 `main @ d86ed30` 零触碰）
- **工程交付裁决**：**放行（双审一致 `P0 = 0, P1 = 0`，`267/267` 单测通过，`--verify` 全量重放一致）**
- **研究策略裁决**：**`0 Complement-Go`（三条路线 / 五个正式中心全部维持 `No-Go`，`ABC_COMBO` 按规则跳过 `fewer_than_2_routes_passed`，现网 `BASE_A1` 零改动）**

---

## 1. 双审签发依据
- **架构师全局复核**：[03_GLOBAL_REVIEW_ARCHITECT.md](./03_GLOBAL_REVIEW_ARCHITECT.md)（`P0 = 0, P1 = 0`）
- **老法师独立复核（`Astra 6.3 XHigh`）**：[03_GLOBAL_REVIEW_ELDER.md](./03_GLOBAL_REVIEW_ELDER.md)（R1 一次性放行，`P0 = 0, P1 = 0, P2 = 2, P3 = 3`）
- **核心研究交付**：
  - 终审中文报告：`docs/chan_complement_phase3_cert_20261227.md`
  - 认证证据 JSON：`backtest/results_chan_complement_phase3_cert.json`（`chan_complement_phase3_v1`，SHA-256 `CBBF9EBBEC48118F6CD839EC2F1D822365DB697D3244A34EB892034B80F09550`，输入摘要 `20a4777a2f39d702b83285474d323e9ae80722ef34f168d66913cdc0dd374845`）

## 2. 五个正式中心最终裁决摘要（相对主基准 `BASE_A1`）
| 路线 / 中心 | 过关门禁 | 邻域票数 | 核心否决原因 | 终审裁决 |
| :--- | :---: | :---: | :--- | :---: |
| Route A · 闲资补位（`CHAN_US_BEAR_IDLE`） | `0/6` | `1/7` | 固定池两联合窗卡尔玛下降（`-0.1295 / -0.1248`）；动态池高摩擦各新增 `1` 次硬熔断；暴跌池/动态池原生赢家损失 `7.83% / 5.06%` | **No-Go** |
| Route B · 震荡补位（`CHAN_CR_CHOP_ADX`） | `1/6` | `2/11` | 虽在核心池低 ADX 呈负相关（`-0.0246`）且净贡献 `+2,972.93`，但样本外 `OOS6` 年化大降 `-5.182pp`、2021 单年互补亏 `-616.46`、双池抽样胜率 `62.70% / 63.62% < 65%` | **No-Go** |
| Route C1 · 反压过滤（`C1_US_OH_FILTER`） | `4/6` | `3/3` | 四联合窗全提收益降回撤（`ΔCalmar +0.0981 ~ +0.1682`），但历史池四危机等权平均回撤恶化 `+0.339pp`（2008 年 `+1.869pp`），且动态池短窗卡尔玛抽样胜率 `58.60% < 65%` | **No-Go** |
| Route C2 · 反压降权（`C2_US_OH_TILT`） | `3/6` | `5/5` | 唯一通过双池卡尔玛抽样（`66.06% / 66.16%`），但动态池短窗 `ΔCalmar` 仅 `+0.0049 < +0.02` 且不如统一固定缩放 `0.85×`；暴跌池原生赢家损失 `9.22%`（老法师 `P2-01` 修正动态池有效样本 `21 -> 20`，仍过样本线但不改裁决） | **No-Go** |
| Route C3 · 过滤加支撑止损（`C3_US_OH_PLUS_ZGSL`） | `2/6` | `3/11` | 动态池短窗 `+0.3033` 主要源自仓位放大（固定数量仅 `+0.0071`）；暴跌池原生赢家损失 `11.00%`；固定池逐笔剔除 2 次反号转负且 `57.04%` 集中于 2025 年 | **No-Go** |
| 条件组合 `ABC_COMBO` | — | — | 独立过关路线数为 `0`（需 `>= 2`），按规则跳过 `fewer_than_2_routes_passed` | **跳过** |

## 3. 第五阶段（归档与清理）待用户确认清单
在获得用户明确确认前，**严禁**执行以下任一操作：
1. 是否将三期只读研究分支链（`feat/fib-chan-phase1` → `feat/pure-chan-phase2` → `feat/chan-complement-phase3 @ 4428019`）合并归档至 `main`（零触碰生产 `bot/` 与 `pine/`）并推送远端；
2. 是否清理 3 个临时 Worktree（`..\wt_fib_chan_research`、`..\wt_pure_chan_research`、`..\wt_chan_complement`）与对应临时分支；
3. 或保持现状，三期研究代码与报告仅保留在独立 Worktree 分支中不合入 `main`。
