# 2026-12-23 跨机更新与合并上线交接单

> **交接时间**：2026-12-23 00:55（北京时间）  
> **状态说明**：今晚全部研发、复核与签发文档已提交至本地 4 个 Git 分支（**未执行 `main` 合并、未 `git push`、未触碰生产 VPS 或 TradingView 云端**）。推送至私有仓库后，明天拉取即可直接执行合入与 `A1_US_150` 上线。

---

## 一、四分支最新快照

| 分支名 | 最新提交（本地） | 验收与审查结论 | 明天待办 |
| :--- | :--- | :--- | :--- |
| **`feat/a1-us-150-prod`** | `dda04b2`（代码 `0ee80ba`，起自 `719b40f`） | ✅ **双审正式放行（`P0=0, P1=0`）**：宿主机专项 **`165/165`**、全量 **`639/639`** 通过；老法师 R12 单点复核 `10/10` 全通、钱包零残留；`git merge-tree` 零冲突 | **优先合入 `main` + 清理 Worktree + 部署东京 VPS 开启 `dc_trail_atr_cap_mult: 1.5` + 同步 TV `SOP_US_v4`** |
| **`feat/dir-b-us-alpha-expansion`** | `56538a6`（代码 `7568bf3`，起自 `5871c24`） | ✅ **双审正式放行（`P0=0, P1=0`）**：宿主机 **`107/107`** 通过、`--verify` 零误差；老法师 R2 `Fraction` 独立复算 77,112/77,112 一致；4 中心维持 `No-Go`（`B2` 进攻 4/7 备选） | **顺手合入 `main` 归档 + 清理 Worktree** |
| **`feat/dir-c-crypto-pit-expansion`** | 含 R2 审查归档（代码 `88eb084`，起自 `5871c24`） | ⏸️ R1 开盘前视已闭环（宿主机 **`29/29`** + `--verify` 通过）；老法师 R2 新报 `P0=0, P1=1`（`2020-12-21 BTCUSDT` 正量短柱止损漏触发，`C1A/C1B/C2` 仍未过 7 条红线） | **待裁决**：推荐补跑 R3 靶向修复（正量短柱止损）+ 老法师 R3 后再合入 `main` |
| **`main`** | `5590dcb`（+ 本交接单与 `3A` 文档提交） | 已无冲突合并 12-21 + 12-22 全部记录；`3A` 初稿 `01_SPEC.md` 与 Astra R1 审核 `01_DESIGN_REVIEW.md`（`5 P0 / 8 P1 / 7 P2`）已归档 | **接收 `A1_US_150` 与 `Dir B` 合并**；待 `Dir C` R3 闭环后修订冻结 `3A` `01_SPEC.md` 启动 Phase 2A |

---

## 二、明天开工执行清单

### 1. 另一台电脑拉取与恢复（如在公司电脑操作）
```powershell
git fetch --all --prune
git checkout main
git pull --ff-only origin main
# 如需继续处理 Dir C R3，可恢复 Worktree：
git worktree add "..\wt_dir_c_crypto_pit_expansion" -b "feat/dir-c-crypto-pit-expansion" origin/feat/dir-c-crypto-pit-expansion
```

### 2. 合入已放行的两条分支并清理临时 Worktree
```powershell
git checkout main
git merge --no-edit origin/feat/a1-us-150-prod
git merge --no-edit origin/feat/dir-b-us-alpha-expansion
git worktree remove "..\wt_a1_us_150_prod"
git worktree remove "..\wt_dir_b_us_alpha_expansion"
```
> 注：合入 `main` 后建议在主仓运行一次 `bot\.venv\Scripts\python.exe -m pytest bot/tests -q -rs` 核验全绿。

### 3. `A1_US_150` 东京 VPS 与 TradingView 上线步骤（须现场确认）
1. 推送合入后的 `main` 至私有仓库；
2. 登录东京 VPS，在 `sop-us-v4` 生产配置文件 `bot/config/settings.yaml` 的 `strategy_us_v4:` 段下新增：
   ```yaml
   dc_trail_atr_cap_mult: 1.5
   ```
3. 拉取代码并零真空热重建 `sop-us-v4-bot`（**无需动 `sop-crypto-v7`**），核验容器 `healthy`、`:8080/health` 与 Telegram `/status` 正常；
4. 在 TradingView `测试版4`（`Autosave = OFF`）同步编译新版 `pine/SOP_US_v4_币安24H全自动版.pine`（含 `dc_trail_atr_cap_mult=1.5` 与 `pos_entry_atr` 状态机），视需要重建 `[v4美股]` 预警并**不保存布局直接刷新复原**；
5. **一键回退预案**：若需停止后续封顶，将 `dc_trail_atr_cap_mult` 改为 `0.0` 并重启 `sop-us-v4-bot`（已单调上移的存量止损不会自动放宽）。

---

## 三、明天一键续跑提示词（直接复制发给 Antigravity）

```text
请先读取 docs/dev_loop/20261223_morning_update_handoff.md。我已把昨晚云端最新分支拉到本地，请按顺序执行：
1. 将已双审放行（P0=0, P1=0）的 feat/a1-us-150-prod（dda04b2）与 feat/dir-b-us-alpha-expansion（56538a6）合并进本地 main，并在主仓跑通全量 pytest 验证（严禁未经我再次确认擅自 git push 或触碰生产 VPS）。
2. 给我列出东京 VPS 开启 strategy_us_v4.dc_trail_atr_cap_mult: 1.5 的精确上线命令清单（回退方式同步写清）。
3. 在 ..\wt_dir_c_crypto_pit_expansion 启动 R3 靶向修复（仅修 R2 P1-1 正量短柱止损检查）并跑老法师 R3 收口。
```
