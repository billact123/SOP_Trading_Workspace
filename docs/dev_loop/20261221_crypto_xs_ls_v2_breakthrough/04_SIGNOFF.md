# 终审签发单（`04_SIGNOFF`）

- **任务编号**：`20261221_crypto_xs_ls_v2_breakthrough`
- **签发日期**：`2026-12-21`
- **分支 / 提交**：`feat/crypto-xs-ls-v2`（基于 `main` `06d56cc`，被审提交 `eebb01c`）
- **工程审查结论**：**✅ 双审放行（`P0 = 0, P1 = 0`）**
- **策略认证结论**：**`No-Go`（`winner = None`，但双核合体与单币 `35%` 止损已揭示明确突破路径）**

## 1. 双审汇总表

| 审查角色 | 模型档位 | 会话 / 归档单 | `P0` | `P1` | `P2` | `P3` | 结论 |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| 架构师（Neon） | High | [03_GLOBAL_REVIEW_ARCHITECT.md](./03_GLOBAL_REVIEW_ARCHITECT.md) | 0 | 0 | 0 | 1 | **放行** |
| 老法师（Astra） | XHigh（独立只读） | [03_GLOBAL_REVIEW_ELDER.md](./03_GLOBAL_REVIEW_ELDER.md) | 0 | 0 | 2 | 2 | **放行** |

> 老法师非阻塞备注已登记：`P2-01`（等名义并列最大名义币 `argmax` 仅取首币，穷举并列后 `MC_3D` 多头最坏损失 `17.3402% → 17.3505%`、`MC_1D` `17.5500% → 17.5867%`，对 7 项门禁与最终裁决零影响）、`P2-02`（任意非冻结切片首柱若遇零量占位币时 `fees` 未初始化）、`P3-01`（2 条 `PytestUnknownMarkWarning`）、`P3-02`（实时对齐建议独立构造旧版面板；老法师已独立验证零误差）。上述条目列入 `v2.1` 必修清单，本轮冻结归档不再返工。

## 2. 宿主机官方虚拟环境验收留证

- 解释器：`C:\Users\billl\.gemini\antigravity\scratch\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe`（Python `3.12.15`）
- 全量测试：`pytest backtest/test_crypto_xs_ls_v2.py -v -p no:cacheprovider` → **`48 passed, 2 warnings in 31.41s`**（退出码 `0`）
- 全量重跑：`python -B backtest/run_crypto_xs_ls_v2.py` → 退出码 `0`（`49s`）
- 结果文件 `backtest/results_crypto_xs_ls_v2.json` SHA256：`25938FEA1BEB8B706C3ABFA6FDFD3839EAC912DEEE203D598685F5DC28101007`（与二次重跑及老法师独立复算完全一致）
- 白名单与红线：全部变更严格落在 `01_SPEC.md` §1.3 白名单内；`bot/`、`pine/`、`backups/`、`.env*`、`backtest/data/` 与既有回测零改动；未执行 `git push` 或生产部署。

## 3. 阶段五待用户拍板事项

- 是否将 `feat/crypto-xs-ls-v2` 合并归档回本地 `main` 并清理临时工作树 `..\wt_crypto_xs_ls_v2`（不 `git push`）。
- 下一步研究/落地方向（见最终汇报菜单）。
