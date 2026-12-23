# 阶段验收审计单（`03_AUDIT_P1_R2`）

- **任务编号**：`20261222_c2_crypto_xs3d_phase2_prod_design`
- **审查阶段**：Stage 1（Phase 2A）Round 2
- **审查结论**：**放行进入第四阶段全局双审（`P0 = 0, P1 = 0`）**
- **审查基线**：`feat/c2-crypto-xs3d-phase2` @ `c1a6e05`

---

## 一、`P1-1` 销项核验

- **源码核查**：`backtest/run_c2_crypto_xs3d_phase2.py:164-177` 的 `rebalance()` 已改为仅遍历 `sorted(weights)`，计算 `raw_inc = weights[s] * mult * unit`，多空方向各自受剩余 `0.15 * unit` 额度约束：
  - `raw_inc > 0`：`inc = min(raw_inc, max(0.0, 0.15 * unit - old))`；
  - `raw_inc < 0`：`inc = max(raw_inc, min(0.0, -0.15 * unit - old))`；
  - 未入选到期桶或零权重的存量超限币不再注入任何反向虚拟仓。
- **回归测试**：`backtest/test_c2_crypto_xs3d_phase2.py:185-202` 新增 `test_over_cap_keep_only_clips_due_increment` 10 项参数化用例（多空 × 未入选/零权重/同向加仓/小额反向减仓/越过反向上限），逐桶断言未到期存量未变、到期桶内容与合并净仓精确吻合。

## 二、架构师独立实测复核

| 核查项目 | 实测命令 | 结果 |
| :--- | :--- | :--- |
| 文件白名单与空白检查 | `git status --short --untracked-files=all; git diff --check main` | 通过（仅白名单 5 文件 + 审计单，无越界修改，无行尾空白） |
| 宿主机全量单测 | `pytest -p no:cacheprovider backtest/test_c2_crypto_xs3d_phase2.py -q -rs` | **`47 passed in 14.66s`**（0 失败，0 跳过） |
| 只读独立重算 | `python backtest/run_c2_crypto_xs3d_phase2.py --verify` | **`只读复核通过 No-Go None`**（退出码 `0`） |

## 三、最新裁决快照（与 R1 对比）

- **策略裁决**：维持 **`No-Go`**（`winner = None`，工程验收退出码 `0`）。
- **核心数值变化**：`XS_K15_N3_W30` 中心档 `Q4_59` 历史回撤增幅由 **`+0.2921pp`** 降至 **`+0.2505pp`**，仍超过 `G3` 的 `0.20pp` 硬上限；九档失败门禁集合逐档不变。
- **P2 备忘沿用**：`P2-1`（`M2_SHARED_LEDGER` 统一 `7.5 bps` 偏保守）、`P2-2`（既有 `01_DESIGN_REVIEW_R2.md:3` 空格，不在白名单内不改）保持不变。

**放行意见**：准予提交 Stage 1 快照并进入第四阶段并行全局双审（架构师 + 老法师 `Astra 6.3 XHigh`）。
