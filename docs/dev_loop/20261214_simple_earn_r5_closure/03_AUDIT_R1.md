# Neon 洁净室审计单（03_AUDIT_R1）

- **审计轮次**：`R1`
- **审阅区间**：`3609b86..b14d972f7a694ddf119ae0c8eb5be2085767e8d8`
- **结论**：**通过放行**（`P0 = 0`，`P1 = 0`，`P2 = 0`，`P3 = 1`；全套单测 `188/188` 通过，第五轮冻结回放器实测 `69 通过 / 0 失败 / 1 待核 (B11-01) / 0 疑似回归`）

## 1. Neon 独立复跑验证结果

| 验证项 | 执行命令 | 实测结果 | 备注 |
| :--- | :--- | :--- | :--- |
| 全套单元测试 | `bot\.venv\Scripts\python.exe -m pytest bot/tests -v` | 通过（`188 passed in 151.86s`） | 0 失败、0 跳过；含 11 项 R5 新增回归 + 1 项加强 `B11-01` 晚到成交测试 |
| 第五轮冻结回放器 | `& .\bot\.venv\Scripts\python.exe -I -B -X utf8 -c "..." .\专项审计_美股Simple_Earn_第五轮验收基线_0d47aa9\04_REPLAY.md b14d972f7a694ddf119ae0c8eb5be2085767e8d8` | 通过门禁（退出码 `2`） | `05_SHA256.txt` 校验通过；`保持通过 40`、`转为通过 29`、`仍失败 0`、`疑似回归 0`、`待核 1 B11-01` |
| 冻结基线只读检查 | `git diff --name-only main..HEAD` | 通过 | `专项审计_美股Simple_Earn_第五轮验收基线_0d47aa9/` 及历史审计目录均 0 改动 |

## 2. 缺陷与优化分级清单

| 编号 | 级别 | 位置（文件:行号） | 问题描述与风险 | 期望修改要求 |
| :--- | :--- | :--- | :--- | :--- |
| `R1-1` | `P3` | `bot/tests/test_simple_earn_auto_sweep.py` (`test_b08_b09_sl_guard_executes_during_slow_market_open_and_tier2_respects_hard_cap`) | Codex 交接单记录在后台并跑全套时曾出现 1 次既有计时断言 `2.97s < 0.4s` 偶发抖动；本侧在默认沙箱独立复跑全套 `188/188` 全绿未复现。 | 记入技术债，后续可择机用线程同步事件替代墙钟阈值，不阻断本轮放行。 |

> 分级说明：`P0/P1` 必须打回修复；`P2` 为建议优化项；`P3` 记入技术债不阻断放行。

## 3. 人工核验要点（M01–M04）

| 核验编号 | 核验范围 | 洁净室核查实证 | 判定 |
| :--- | :--- | :--- | :--- |
| `M01` | 订单占用、退出及停机（含 `B11-01`、`B11-03`） | `B11-01` 保持 `I04` 安全语义：查单期间全平真实披露 `pending_orders`/`failed`（`paused=True, closed=[]`），晚到成交触发自动反手全平后 `db.open == {}` 与钱包清零；`/flatten` 进入 5 分钟确认窗即原子 `set_paused(True)`，仅有效取消恢复原 `prev_paused`，窗内显式 `/pause` 优先级高于取消恢复，超时保持暂停。 | 通过 |
| `M02` | 资金、锁、重启与存储（`B10-01` 等） | `run_pre_open_earn_redeem` 登记 `op_intent` 前在 `_op_lock` 内复核 `simple_earn_op_epoch` 与当日已赎回额并同步截断 `req_d`；慢读取、轮询与 `/status`、`/flatten` 维持锁外执行。 | 通过 |
| `M03` | 对账、准入、最低额与微额中断（`B05`、`B12`、`B18`、`B20`、`B25`） | 已知/未知业务号统一严校金额与钱包且缺号禁结案；`get_simple_earn_op_status` 锁定首页 `total` 且残缺候选标 `incomplete`；`_get_core_shield_frac` 拒绝布尔与非整数；预赎回过滤低于 `min_24h_vol_usdt` 卫星；自动与直接申购共用 `parse_min_purchase_amount`；`verify_simple_earn_micro.py` 从申购调用前开始保护，中断打印完整中文指引。 | 通过 |
| `M04` | 文档与配置范围（`B26`） | `docs/daily_ops_playbook_zh.md`、`GEMINI.md`、`.agents/rules/sop-trading-context.md` 已同步真实口径并分列单测数与风险验收状态；`bot/config/settings.example.yaml` 保持 `simple_earn_auto_sweep.enabled: false`，未连接真实账户或部署 VPS。 | 通过 |
