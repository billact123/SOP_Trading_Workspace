# 2026-12-22 晚间跨机续跑交接手册（`1B` + `2B` + `3A`）

> **交接时间**：2026-12-22 17:15（北京时间）  
> **适用场景**：公司在 `d:\WORKING\SOP_Trading_Workspace` 收工前推全部分支至私有仓库 → 晚上回家在另一台电脑拉取后无缝接力执行已拍板的 **`1B` + `2B` + `3A`**。

---

## 一、全部分支当前快照（全部工作均已提交至本地 Git）

| 分支名 | 最新提交 | 当前进度与宿主机独立验收 | 晚间待办 |
|---|---|---|---|
| `main` | `5871c24`（+ 本交接单提交） | 今日已合并归档：① `4faa861` 三赛道增长前沿双审认证（`71/71`）；② `06a7e44` Track 1B 熊市黄金 `No-Go`（`73/73`，老法师 R1 核验 1,215 项一致）；③ `5871c24` 方向 B & 方向 C 冻结规格与 R1 设计审核 | 接收 `1B`/`2B` 合并并推进 `3A` 立项 |
| `feat/a1-us-150-prod` | `0d89d9f`（起自 `719b40f`） | 宿主机 **`607/607`** 全通（专项 `133/133`）；老法师 R6 `P0=0, P1=3`；**R7 靶向返工单 `03_AUDIT_GLOBAL_R6.md` 已写好并提交** | **`1B`**：直接跑 R7 修复 → 宿主机 `pytest` → 老法师 R7（`-BaseRef 719b40f`）→ 签发 `04_SIGNOFF.md` 并合入 `main` |
| `feat/dir-b-us-alpha-expansion` | `03fc02b`（起自 `5871c24`） | Stage 2 完工，宿主机 **`101/101`** 通过、`--verify` 原始重算一致；`B1A/B1B/B3` 证伪，**`B2_US_EP_GAP` 进攻过 4/7 潜力备选** | **`2B`**：跑老法师 R1（`-BaseRef 5871c24`）→ 若有 P0/P1 闭环 → `04_SIGNOFF.md` 合入 `main` 并删 Worktree |
| `feat/dir-c-crypto-pit-expansion` | `fc8d66b`（起自 `5871c24`） | Stage 1 完工，宿主机 **`22/22`** 通过、`--verify` 原始重算一致；`C1A/C1B` 证伪，**`C2_CRYPTO_V7_XS3D` 头号正交突破**（主段 `+4.08pp / -3.63pp MDD`、5,000 次压测回撤降 `-1.75~-2.65pp`、熔断降 `-1.4pp`、相关系数 `0.015~0.11`） | **`2B`**：跑老法师 R1（`-BaseRef 5871c24`）→ 若有 P0/P1 闭环 → `04_SIGNOFF.md` 合入 `main` 并删 Worktree |

---

## 二、公司电脑下班前（手动执行 1 条推送命令）

> 按安全红线，AI 禁止代跑 `git push`，请您在公司终端亲自执行：

```powershell
Set-Location "d:\WORKING\SOP_Trading_Workspace"
git push origin main feat/a1-us-150-prod feat/dir-b-us-alpha-expansion feat/dir-c-crypto-pit-expansion
```

---

## 三、家里电脑开工前（同步并恢复 3 个并行 Worktree）

在家里电脑的工作区根目录执行（假设同级目录创建兄弟 Worktree）：

```powershell
git fetch --all --prune
git checkout main
git pull --ff-only origin main

# 恢复 3 个已同步的特性分支 Worktree（如已存在同名分支可先对齐 origin）
git worktree add "..\wt_a1_us_150_prod" -b "feat/a1-us-150-prod" origin/feat/a1-us-150-prod
git worktree add "..\wt_dir_b_us_alpha_expansion" -b "feat/dir-b-us-alpha-expansion" origin/feat/dir-b-us-alpha-expansion
git worktree add "..\wt_dir_c_crypto_pit_expansion" -b "feat/dir-c-crypto-pit-expansion" origin/feat/dir-c-crypto-pit-expansion
```

---

## 四、`3A` 新立项研究与工程指引（`20261222_c2_crypto_xs3d_phase2_prod_design`）

针对已验证的头号正交增长引擎 **`C2_CRYPTO_V7_XS3D`（加密 35% 预算内 `70% v7 + 30% 3D PIT-15` 横截面多空 `MOM_VOLADJ_14D`）**，晚间立项分为两个强衔接子目标：

1. **子目标 A：实盘化深度压力测试与细节排雷（Phase 2 只读精研）**
   - **近期衰减审计（2025–2026 逐季切片）**：核验 `MOM_VOLADJ_14D` 在 2025–2026 加密震荡市的真实 Alpha 稳定性与换手损耗；
   - **真实撮合滑点 & 挂单执行建模**：对照 `15bp` Taker 与 `0–5bp` Post-Only Maker（错峰 3 日调仓天然不急于追价，极适合 Maker 限价单！），量化执行层把成本压到 `5–10bp` 后的净年化提升；
   - **池宽与退市极端压力测试**：验证 `Top 10 / 15 / 20` 敏感性、多空权重 `w_xs ∈ {0.20, 0.25, 0.30}` 对 `Q4_59` 回撤（冲击 `< +0.20pp` 进攻硬线）的敏感性，以及极端暴涨空头强平与模拟退市（如 `LUNA/FTX` 式单日 `-90%` 冲击）下的组合存活率；
   - **资金费与联合保证金核算**：核验多空双向持仓在币安 U 本位永续单/联合保证金（`BFUSD`）下的实际保证金占用与极端正/负资金费偏斜影响。
2. **子目标 B：物理隔离模拟盘架构设计（零侵入现网实盘）**
   - 设计独立容器 `sop-crypto-xs-bot` + 独立 SQLite（`bot/data_crypto_xs/`）+ 独立配置（`bot/config/crypto_xs_settings.example.yaml`），与现网东京 VPS 的 `sop-us-v4` 和 `sop-crypto-v7` **100% 物理隔离**；
   - 明确 3 日错峰批次状态机、每日 `00:05 UTC` 调仓调度、止损/极端波动熔断（沿用 40% 锁存或独立 25% 熔断）、Telegram 监控指令与模拟盘实测准入门槛。

---

## 五、今晚回家一键续跑提示词（直接复制发给 Antigravity）

```text
我已回到家里电脑并完成 git fetch / pull 与 3 个特性 Worktree 恢复。请先读取 docs/dev_loop/20261222_evening_handoff_playbook.md，严格按照 Neon + Astra 6.3 双系统闭环（neon-codex-loop）并行推进今日已拍板的 3 项任务（严禁 git push 或触碰生产 VPS）：

1. 【1B】在 ..\wt_a1_us_150_prod（feat/a1-us-150-prod）依据已写好的 03_AUDIT_GLOBAL_R6.md 启动 Astra R7 靶向修复，宿主机全量 pytest 通过后提交并跑老法师 R7（-BaseRef 719b40f）；若达 P0=0、P1=0 则签发 04_SIGNOFF.md 并汇报等我确认合入 main。
2. 【2B】并行对 ..\wt_dir_b_us_alpha_expansion 与 ..\wt_dir_c_crypto_pit_expansion（均使用 -BaseRef 5871c24）启动老法师 R1 全局独立审查；若无阻塞项则签发 04_SIGNOFF.md 并准备合并归档进 main，若有 P0/P1 则一并闭环。
3. 【3A】按交接手册第四节为 C2_CRYPTO_V7_XS3D（加密 3 日 PIT-15 横截面多空正交子引擎）起草 20261222_c2_crypto_xs3d_phase2_prod_design/01_SPEC.md 并启动 Astra R1 只读设计审核（先跑 Phase 2 实盘化压力测试与独立模拟盘架构设计，零改动现网美股与 v7 实盘代码）。
```
