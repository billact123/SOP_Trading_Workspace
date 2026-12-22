# 终审签发单（04_SIGNOFF）

- **任务编号**：`20261222_a1_us_150_prod`（分支 `feat/a1-us-150-prod`，基线 `719b40f`，最终代码提交 `0ee80ba`）
- **签发日期**：`2026-12-22`
- **双审结论**：**正式放行（`P0 = 0, P1 = 0`）**
  - 架构师终审复核：[03_GLOBAL_REVIEW_ARCHITECT.md](03_GLOBAL_REVIEW_ARCHITECT.md)
  - 老法师 R12 放行报告：[03_GLOBAL_REVIEW_ELDER_R12.md](03_GLOBAL_REVIEW_ELDER_R12.md)

## 一、核心交付与验收证据

| 验收项目 | 实测结果 |
|---|---|
| 专项单测 `bot/tests/test_a1_us_150_trail_cap.py` | **`165 passed`（0 失败）** |
| 全量单测 `bot/tests` | **`639 passed`（0 失败）** |
| 老法师 R12 单点复核 | **`P0 = 0, P1 = 0` 放行**（R10 原 6 场景 + R11 新 4 组合 `10/10` 全通，钱包零残留） |
| 策略数学与防前瞻验证（R8） | 固定样例 `99/99/106/92` 全通，37 标的 **185/185** 历史物理截断零差异、**370/370** 移损截断零差异 |
| 禁改红线 | 加密线、美股开仓信号、初始止损、`U1/U4`、`H1_US`、`core_sweep`、15s 守护触发条件、`.env*`、`backups/` 均零修改 |

## 二、上线与后续部署清单（须用户确认后执行）

1. 将 `feat/a1-us-150-prod` 合并进本地 `main`（并清理临时 Worktree `..\wt_a1_us_150_prod`）。
2. （由用户本人决定）执行 `git push origin main`。
3. （后续独立授权）东京 VPS 美股机器人正式 `settings.yaml` 添加 `strategy_us_v4.dc_trail_atr_cap_mult: 1.5` 并热重建 `sop-us-v4-bot`；在 TradingView 云端编译同步新版 `pine/SOP_US_v4_币安24H全自动版.pine`。
4. **回退方式**：若需停止后续封顶，将 `dc_trail_atr_cap_mult` 设为 `0.0` 即可（已单调上移的存量止损不会自动放宽）。

*注：当前尚未执行 `main` 合并、`git push`、VPS 修改或 TradingView 云端操作。*
