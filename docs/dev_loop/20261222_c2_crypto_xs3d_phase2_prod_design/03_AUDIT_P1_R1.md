# 阶段验收审计单（`03_AUDIT_P1_R1`）

- **任务编号**：`20261222_c2_crypto_xs3d_phase2_prod_design`
- **审查阶段**：Stage 1（Phase 2A）Round 1
- **审查结论**：**打回返工（`P0 = 0, P1 = 1, P2 = 2`）**
- **审查基线**：`feat/c2-crypto-xs3d-phase2` @ `c1a6e05`（本轮新增 5 个白名单文件）

---

## 一、架构师零信任实测复核

| 核查项目 | 实测命令 / 依据 | 结果 |
| :--- | :--- | :--- |
| 文件白名单核查 | `git status --short --untracked-files=all` 与 `git diff --name-status main` | 通过（仅新增规格白名单 5 文件，无越界修改生产代码或既有文件） |
| 单元测试复跑 | `pytest -p no:cacheprovider backtest/test_c2_crypto_xs3d_phase2.py -v -rs` | **`37 passed in 14.54s`**（0 失败，0 跳过） |
| 只读独立重算 | `python backtest/run_c2_crypto_xs3d_phase2.py --verify` | **`只读复核通过 No-Go None`**（50s，退出码 `0`） |
| 真实历史偏离量化 | 统计 `rebalance()` 中 `\|old\| > 0.15 * unit` 触发次数 | `K=10` 触发 `11` 次（未入选 `4` / 同向 `7`）、`K=15` 触发 `15` 次（未入选 `6` / 同向 `9`）、`K=20` 触发 `9` 次（未入选 `4` / 同向 `5`） |

---

## 二、发现问题与返工要求

### P1（阻断，必改）

#### `P1-1`：`rebalance()` 在存量未到期仓已超 `15%` 时向到期桶注入反向虚拟仓

- **代码位置**：`backtest/run_c2_crypto_xs3d_phase2.py:164-171`
- **问题说明**：当前实现遍历 `sorted(weights.keys() | keep.keys())`，对所有币统一计算 `inc = max(-0.15 * unit, min(0.15 * unit, proposed)) - old`。当未到期两桶因价格波动已使 `|old| > 0.15 * unit`，且到期桶目标权重 `weights.get(s, 0.0)` 为 `0` 或与 `old` 同向时，该公式会在到期桶 `book[due]` 中强行写入一笔**反向虚拟仓位**并在 3 日后平掉。
- **违反契约**：违背 `01_SPEC.md §3.3` 第 5 步“**仅裁剪该币来自到期桶的增量**使 `|w_net[s]| <= 0.15`，若冻结仓/存量已超上限仅禁止加仓、不动未到期桶”的规则。
- **定向修复要求**：
  1. 仅遍历 `sorted(weights)`，计算 `raw_inc = weights[s] * mult * unit`：
     - 当 `raw_inc > 0` 时：`inc = min(raw_inc, max(0.0, 0.15 * unit - old))`；
     - 当 `raw_inc < 0` 时：`inc = max(raw_inc, min(0.0, -0.15 * unit - old))`；
     - 其余情况 `inc = 0.0`（仅 `inc != 0.0` 时写入 `book[s]`）。
  2. 不得对未入选到期桶的存量超限币注入任何反向仓。
- **必补回归单测**（写入 `backtest/test_c2_crypto_xs3d_phase2.py`）：
  - 覆盖 `|old| > 0.15 * unit` 的三种场景：
    1. `s` 不在到期桶 `weights` 中 → 不向 `books[due]` 注入反向仓，`keep` 保持不变；
    2. 到期桶同向加仓 → 增量被裁剪为 `0.0`，不写反向仓；
    3. 到期桶反向减仓 → 允许按到期桶正常减仓且不超过反向 `-0.15 * unit` 边界。
- **重跑要求**：
  - 定向修复后重新执行 `pytest -p no:cacheprovider backtest/test_c2_crypto_xs3d_phase2.py -v -rs`、`run_c2_crypto_xs3d_phase2.py`、`run_c2_crypto_xs3d_phase2.py --verify`，并更新 `02_HANDOFF.md`（记录 R2 改动、新旧结果对比与最新 SHA-256）。
  - 严禁顺手重构无关代码，严禁修改 `01_DESIGN_REVIEW_R2.md` 等既有白名单外文件。

---

### P2（备忘，不阻断）

- **`P2-1`**：`M2_SHARED_LEDGER` 统一按 `7.5 bps` 计费（`v7` 原生口径为 `5 bps`），结果偏保守且已在报告/交接单中披露，本轮不要求修改。
- **`P2-2`**：既有归档文件 `01_DESIGN_REVIEW_R2.md:3` 含 Markdown 硬换行双空格，导致 `git diff --check e7c0939` 返回 `2`。该文件不在本轮白名单内，严禁改动；后续验收以 `git diff --check main` + 新增 5 文件逐文件空白核查为准。
