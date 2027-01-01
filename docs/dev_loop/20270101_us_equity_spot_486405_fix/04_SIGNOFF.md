# 终审签发单（`04_SIGNOFF.md`）

- **任务编号**：`20270101_us_equity_spot_486405_fix`
- **签发日期**：`2027-01-01`
- **目标分支**：`feat/us-equity-spot-486405-fix`（基线提交 `08341f2`，**未执行** `git commit` / `git push` / 生产 VPS 变更）
- **冻结规格**：`01_SPEC.md` **v2.3 冻结版**
- **独立洁净室终审裁决**：🟢 **`放行可签发`（`P0 = 0, P1 = 0, P2 = 0`）**（见 `03_GLOBAL_REVIEW_ELDER_R5.md`）
- **已知延期（单独披露）**：`P2-01`（`bot/notify/telegram_bot.py` 异步队列满 200 条关键告警时可能丢弃普通建议并返 `True`，未计入阻断/P2，后续独立立项）

---

## 一、实盘事故根因与自愈机制

| 维度 | 事实与修复方案 |
|---|---|
| 事故现象 | `2026-12-28` 买入 `QQQUSDT` 后，宏观切深熊（目标 `0%`），`2026-12-30` 与 `2026-12-31` 两次开盘清仓均被币安同步拒单 `BinanceAPIError(486405): Insufficient balance.`，且手机端零告警、反而在未清仓时误清待办并推送活期转入建议卡 |
| 已证实根因 | ① `get_contract_specs()` 默认 9 位小数（`1e-9`）发出 `8.617219126` 股买单；② 币安 Funding 钱包实持 `8.617219126` 股，但订单接口四舍五入至 **8 位小数**回报 `"8.61721913"`（向上多 `+4e-9`）；③ 卖出沿用虚高量 `8.61721913 > 8.617219126` 触发 `486405`；④ `_rebalance_core_sweep()` 静默吞失败；⑤ `run_market_open()` 在核实清仓前就清除待办并发活期建议卡 |
| 核心修复 | ① 全委托路径与 `_fmt_qty()` 统一收敛至 `_effective_order_step` + `Decimal ROUND_DOWN` 八位精度，并对买单回报做精确 `Decimal("5e-9")` 半步进位截断（即时与重启对账一致）；② 卖前单次快查 Funding 可用股数截断（遇 `486405` 明确 4xx 拒单每档最多 1 次缩量新 `cid` 补发，重锚钱包基线）；③ 调用级 `failure_info` 三态告警与脱敏转义、活期建议正条件完成判据 + 发送后短锁 CAS 清除 |
| 存量自愈能力 | 无需手工改库：现网本地 `OPEN 8.61721913` + 钱包 `free=8.617219126` 下周一 `2027-01-04 09:32 ET` 自动截断卖出 `8.61721912` 股（或在首查缺行 `486405` 后自愈缩量补发 `8.61721912`），钱包仅余 `6e-9` 精度残尘（低于识别门槛，零孤儿仓、零重复卖单），双表精确记录 `8.61721912` 股，清零成功后仅发 1 张活期建议卡 |

---

## 二、五阶段双模型闭环总览（`design-review` R1 → `dev` S1–S6 → `global-review` R1–R5）

| 阶段 / 轮次 | 核心动作与产出 | 裁决 / 计数 |
|---|---|---|
| `design-review` R1 | 审查草案 v1（`01_DESIGN_REVIEW.md`），Neon 全量采纳 13 项并冻结 `01_SPEC.md` v2 | `3 P0, 7 P1, 3 P2` → 全部采纳 |
| `dev` S1 R1 + `global-review` R1 | 首版落地 `U486-1..4`；老法师 R1（`03_GLOBAL_REVIEW_ELDER.md`）发现 11 项待返工 + 延期 `P2-01` | `退回返工`（`P0=2, P1=7, P2=3`） |
| `dev` S2 R1 + `global-review` R2 | v2.1 授权 3 处零表结构 `state_db.py` 修改；R2（`03_GLOBAL_REVIEW_ELDER_R2.md`）确认 QQQ 三路径、`P1-01/02/03/05/07`、`P2-03` 全过 | `退回返工`（`P0=2, P1=3, P2=1`） |
| `dev` S3 R1（`03_AUDIT_GLOBAL_R2.md`） | v2.2 增补授权；闭环 `P0-01`（买前缺行禁造假成交）、`P0-02`（跨引擎 `/flatten` 抵扣与 `US_LATE_CLOSE` 原子流水）、`P1-04`（锁仓保护跨未决终态）、`P1-06`（非零熔断固定绝对目标）、`R2 新增 P1`（二档明确拒单持久化防死锁预留）、`P2-02`（大额引擎 B 止盈 `Decimal` 序列化） | 沙盒外 `ACCEPT1=564 passed`、`ACCEPT2=845 passed` |
| `dev` S4 R1 + `global-review` R3 | 主动收口首轮 R3 超时日志暴露的 5 项深度边界（`S4-01..05`：99.9% 卖后锁仓复核、`< $0.50` 锁仓保留、引擎 A 十进制扣减、晚到有界等待与 `pending_reverse_sell` 恢复、半仓熔断并发锁）；洁净室 R3（`03_GLOBAL_REVIEW_ELDER_R3.md`）实现 `P0=0` 并再挖出 3 项交叉边界 | `退回返工`（`P0=0, P1=2, P2=1`） |
| `dev` S5 R1 + `global-review` R4 | 闭环 `R3-P1-01`（分离卖后锁仓读取与差额补记）、`R3-P1-02`（`Decimal` 跨行汇总后再过滤残尘）、`R3-P2-01`（半仓熔断低名义缺口即时/恢复统一判据）；洁净室 R4（`03_GLOBAL_REVIEW_ELDER_R4.md`）仅剩 1 项临界名义清仓扩大问题 | `退回返工`（`P0=0, P1=1, P2=0`） |
| `dev` S6 R1 + `global-review` R5 | 仅改 `bot/runner.py` 约 12 行（`allow_dust_sweep` 开关 + 全 `Decimal` 比较 + 无效报价保护）闭环 `R4-P1-01`；洁净室 R5（`03_GLOBAL_REVIEW_ELDER_R5.md`）独立复测 17/17 全过、SHA-256 9/9 锁定一致 | 🟢 **`放行可签发`（`P0=0, P1=0, P2=0`）** |

---

## 三、沙盒外最终验收成绩（主 VM，完整本地回环 TCP）

| 验收命令 | 实测结果 | 退出码 | 日志证据 |
|---|---|---:|---|
| 四文件精准回归（Codex S6 沙盒内） | `510 passed in 150.94s` | `0` | `02_HANDOFF.md` S6 章节 |
| `ACCEPT1`（8 专项文件） | **`621 passed in 200.20s (0:03:20)`** | `0` | `logs/accept1_s6.log` |
| `ACCEPT2`（`bot/tests --ignore=bot/tests/test_slippage_and_yield_attribution.py -q`） | **`902 passed in 277.81s (0:04:37)`** | `0` | `logs/accept2_s6.log` |

- `git diff --check`：退出码 `0`，无格式/冲突问题；暂存区为空。
- **禁改红线核查**：`bot/core/*`、`bot/crypto_runner.py`、`bot/exchange/binance_futures.py`、`bot/notify/telegram_bot.py`、`bot/tests/test_slippage_and_yield_attribution.py`、`pine/`、`backtest/`、`backups/`、`bot/config/*`、`.env*`、`.agents/`、`GEMINI.md` 相对 `08341f2` 均 **零差异**。

---

## 四、最终变动文件清单（相对基线 `08341f2`）

| 文件 | 行数变动 | 说明 |
|---|---|---|
| `bot/exchange/binance_equity_spot.py` | `+327 / -148`（共 `475` 行） | 8 位有效步长、`Decimal ROUND_DOWN`、`_fmt_qty`、`5e-9` 半步进位截断、Funding 单次快查、`486405` 有界自愈、外部锁仓区分、卖后锁仓独立复核、跨行 `Decimal` 汇总、`filled_qty_d` 精确缓存 |
| `bot/runner.py` | `+542 / -292`（共 `834` 行） | 调用级 `failure_info` 三态告警与脱敏、活期建议正条件完成判据与 CAS 清除、二档明确拒单终态恢复、晚到买入有界等待与 `pending_reverse_sell` 恢复、半仓熔断固定目标与并发锁、`allow_dust_sweep` 与全 `Decimal` 比较 |
| `bot/storage/state_db.py` | `+57 / -16`（零表结构变化，`_init_schema` AST 完全一致） | 严守 `01_SPEC.md` v2.1–v2.3 第 5/6/7 节授权，仅改 7 个事务方法（跨引擎全平抵扣、锁仓保护、精确十进制扣减、`CORE`/`ENTRY` 分类、反手流水原子恢复、移损残尘核销） |
| `bot/tests/test_equity_spot_486405_fix.py` | 新增未跟踪 `1804` 行 | 完整实盘事故 `1:1` 复盘与 R1–R5、`test_s3_*`、`test_s4_*`、`test_s5_*`、`test_s6_*` 对抗单测矩阵 |
| 六个既有测试文件（兼容适配，AST 断言 `1008 → 1010`，零削弱） | `test_a1_us_150_trail_cap.py` (`+9/-4`)、`test_audit_round3_remediation.py` (`+2/-0`)、`test_equity_spot_adapter.py` (`+2/-2`)、`test_pre_live_batch1_us.py` (`+2/-1`)、`test_simple_earn_auto_sweep.py` (`+14/-13`)、`test_write_api_hardening.py` (`+3/-0`) | 补齐新余额接口替身、恢复真实 `1+2+3=6` 汇总校验、十进制类型兼容与读取次数约束 |

---

## 五、已知延期与审计边界披露

1. **已知延期 `P2-01`**：`bot/notify/telegram_bot.py:103-135` 保持零修改。当异步队列被 200 条关键告警占满时，普通活期建议可能被丢弃而 `send_message()` 仍返回 `True` 导致待办被清除。后续可单独开任务治理。
2. **既有跨年基线文件披露**：`bot/tests/test_slippage_and_yield_attribution.py` 保持零修改。在干净 `main`（`08341f2`）上因 UTC 跨年进入 `2027-01-01`，其 `L602` 与 `L669` 两处硬编码 `'2026-12'` 测试与当前默认月份查询冲突，与本次修复无关，建议后续单独修复。
3. **既有架构边界**：完整钱包查询连续多轮缺行时看门狗按估算价关仓为既有逻辑；晚到反手流水恢复依赖成交快照已持久化；熔断锁覆盖同进程引擎实例内线程；R4 提及的引擎 B 共享内存 SQLite 表锁属测试夹具争用（沙盒外真实磁盘 SQLite `ACCEPT1`/`ACCEPT2` 均 100% 通过）；`R4-P1-01` 修复后无效买一价（`<=0`/`NaN`/`inf`）与低名义缺口共用 `below_minimum` 错误码，若非零熔断保留目标下出现无效报价会暂按达标处理（默认 `0.0` 不受影响）。
4. **未改动策略语义**：零改动任何交易信号、技术指标、止损/止盈价格公式、仓位风控乘数（`U1/U4/H1/A1_US_150`）、宏观三态系数或调仓死区。

---

## 六、东京 VPS 上线部署与周一 `2027-01-04 09:32 ET` 核验清单（待用户指示后执行）

1. **代码提交与推送**（本任务严格未执行）：待用户确认后提交 `feat/us-equity-spot-486405-fix`、合入 `main` 并推送。
2. **东京 VPS 仅热升级美股容器**（加密双容器零扰动）：
   - 拉取新提交后仅重建 `sop-us-v4` Compose 项目（`sop-us-v4-bot` 与 `sop-us-v4-web`）；
   - 核验容器 `healthy`、`:8080/health` 返回 `{"ok":true,"readonly":true,"db":"ok"}`；
   - 在容器内只读跑一次专项冒烟：`test_equity_spot_486405_fix.py`（无需连网、零下单）；
   - 核验 `/status` 显示现有 `QQQUSDT` `8.6172` 股保持 `OPEN`、未决队列为空、运行状态正常。
3. **周一 `2027-01-04 09:32 ET`（北京时间 `22:32` / 东京时间 `23:32`）开盘观察**：
   - 确认日志出现卖前可用截断告警（`8.61721913 -> 8.61721912`）或 `486405` 缩量补发自愈；
   - 确认 `CORE_SELL` 成交 `8.61721912` 股、本地 `OPEN` 持仓清零、`trade_history` 与 `execution_fills` 各仅 1 笔 `8.61721912`；
   - 确认 Telegram 收到「已清零 QQQUSDT 底仓」通知与 **1 张** 准确金额的活期建议卡，后续两轮看门狗无孤儿仓或重复下单告警。
4. **顺手建议（另案处理，非本单阻塞）**：
   - 日志中可见 `VIX` Yahoo `429` 回退 FRED 滞后 1 日、`2026-12-31 16:05` TwelveData 超时由 `16:25` 补跑成功、以及 `20:15` 左右 Telegram `getUpdates` 偶发 `429/502` 限流波动，均属外部 API 常规抖动，后续如有需要可另立观测/降噪小单。
