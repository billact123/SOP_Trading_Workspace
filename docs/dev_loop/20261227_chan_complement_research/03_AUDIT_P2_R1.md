# Stage 2 阶段验收审计单（03_AUDIT_P2_R1）

- **任务编号**：`20261227_chan_complement_research`
- **验收阶段**：Stage 2（全量认证矩阵 `run_chan_complement_phase3_cert.py` + `results_chan_complement_phase3_cert.json` + 原始行情重放 `--verify`）
- **Worktree / 分支**：`..\wt_chan_complement` / `feat/chan-complement-phase3`（基线 `fcdd5d5`）
- **验收结论**：**通过（PASS，`P0 = 0, P1 = 0`）**，放行进入 Stage 3

## 1. 改动范围与红线核验
- 本阶段仅新增 `backtest/run_chan_complement_phase3_cert.py`、`backtest/results_chan_complement_phase3_cert.json` 并追加 `02_HANDOFF.md`；
- `git diff --name-status fcdd5d5 HEAD` 与 `git diff --check` 均为空输出，零触碰任何红线目录或文件，未修改 P1 源码与单测。

## 2. 独立复跑实测结果
1. **原始行情全量重放 `--verify`**：退出码 `0`（`全量原始行情与资金费重放核验通过`，`schema_version: chan_complement_phase3_v1`，`125` 项原始数据指纹，`84` 个双基线网格实例，输入摘要 `20a4777a2f39d702b83285474d323e9ae80722ef34f168d66913cdc0dd374845`）；
   - `BASE_A1` / `BASE` 六单腿与四联合窗逐日最大误差均为 `0.0`；
   - 5 截点物理截断（`2012-12-31`, `2022-06-30`, `2023-06-30 23:59`, `2024-12-31 23:59`, `2024-06-15 12:00`）误差均为 `0.0`；
   - 5 正式中心机械裁决：`CHAN_US_BEAR_IDLE`（`0/6`, 邻点 `1/7`）、`CHAN_CR_CHOP_ADX`（`1/6`, 邻点 `2/11`）、`C1_US_OH_FILTER`（`4/6`, 邻点 `3/3`）、`C2_US_OH_TILT`（`3/6`, 邻点 `5/5`）、`C3_US_OH_PLUS_ZGSL`（`2/6`, 邻点 `3/11`），均未通过全部 6 门禁，`ABC_COMBO` 按规则跳过（`fewer_than_2_routes_passed`）。
2. **全套回归与专项单测**：`267 passed in 222.63s (0:03:42)`（退出码 `0`）。

## 3. 放行决定
无 `P0/P1` 阻断项，正式放行进入 **Stage 3（全中文终审研究报告 `docs/chan_complement_phase3_cert_20261227.md` 与 `02_HANDOFF.md` 完工交付）**。
