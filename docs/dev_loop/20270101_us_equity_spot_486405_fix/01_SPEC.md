# 美股现货 `486405` 精度错位拒单与核卫清仓静默失败修复规格书（`01_SPEC.md` · v2.3 冻结版）

- **任务编号**：`20270101_us_equity_spot_486405_fix`
- **立项日期**：`2027-01-01`
- **目标分支**：`feat/us-equity-spot-486405-fix`（基于 `main` `08341f2`）
- **负责分工**：Neon（立项/仲裁/冻结/签发） ↔ Codex `gpt-6.3-astra`（`design-review` R1 只读评审 / `dev` 落地与自测 / `global-review` 洁净室终审）
- **当前状态**：**v2.3 冻结版（已全量采纳 `01_DESIGN_REVIEW.md` R1 全部 13 项、`03_GLOBAL_REVIEW_ELDER.md` R1 仲裁、`03_GLOBAL_REVIEW_ELDER_R2.md` R2 仲裁与 Elder R3 首轮深度边界实测；增补第 7 节零表结构 `bot/storage/state_db.py` 授权）**

---

## 1. 实盘事故现场与已证实根因

### 1.1 东京 VPS 生产实证数据（2026-12-28 ~ 2026-12-31，只读取证）

| 环节 | 官方原始值 / 日志 | 问题说明 |
| :--- | :--- | :--- |
| `2026-12-28 14:32:01Z` `CORE_BUY QQQUSDT` | 请求 `qty = 8.617219126`（9 位小数）；`orderId = 70460967-2d52-4280-b046-75b4c3f49265` | [`get_contract_specs`](file:///home/antigravity/billact123/SOP_Trading_Workspace/bot/exchange/binance_equity_spot.py#L483-L496) 默认 `step_size = 1e-9`、`quantity_precision = 9` |
| 币安 Funding 钱包实持余额 | `EQ_QQQ`: `free = "8.617219126"`, `locked = "0"`, `freeze = "0"`, `withdrawing = "0"` | `open_orders = []`、`unsettled = []`，钱包真实持有 9 位小数股份 |
| 币安订单查询接口回报 | `/sapi/v1/equity/order/detail` 与 `/order/history` 返回 `qty = "8.61721913"`, `filledQty = "8.61721913"`, `avgFilledPrice = "676.14"`, `filledTotal = "5826.45"`, `fee = "2.91"` | 币安订单接口将数量四舍五入至 **8 位小数**，向上多进位 **`+0.000000004` 股（`+4e-9`）** |
| 本地 SQLite `positions` 表 | `('QQQUSDT', 'CORE', 8.61721913, 676.14, 'OPEN')` | 原样持久化了被向上进位的 8 位小数 `filledQty` |
| `2026-12-30 14:32:00Z` & `2026-12-31 14:32:00Z` `CORE_SELL QQQUSDT` | 宏观切换深熊（目标 `0%`）后两次开盘均发送 `qty = 8.61721913` → 均被拒：`BinanceAPIError(486405): Insufficient balance. Please deposit and try again.` | 请求卖出量比钱包真实 `free` 多 `4e-9` 股，连续两天被币安同步拒单（`EQUITY_CLOSE_REJECTED`） |

### 1.2 三重放大机制（含 R1 P2-3 口径收紧）

1. **全卖出链路共用高危路径**：`CORE` 核卫清零/降档、卫星个股 `15s` 客户端实时止损守护、收盘移损击穿、引擎 C 平仓与 `/flatten` 紧急全平均共用 [`close_position_protective`](file:///home/antigravity/billact123/SOP_Trading_Workspace/bot/exchange/binance_equity_spot.py#L2632-L2745)；在“第 9 位小数均匀分布、全仓卖出且钱包无额外可用股数”的理论假设下，约 50% 的买单会因 8 位四舍五入向上进位而在卖出时撞上 `486405` 拒单。同时看门狗数量偏差判定要求同时满足相对偏差 `> 5%` 且绝对差 `> 1e-4`（`Runner:3380-3385`），不会捕获 `4e-9` 级数量虚高。
2. **深熊/降档卖单失败静默无告警**：[`_rebalance_core_sweep`](file:///home/antigravity/billact123/SOP_Trading_Workspace/bot/runner.py#L2323-L2338) 在 `LIQUIDATE_BEAR_FAILED`、`SKIP_UNAVAILABLE`、`SELL_SKIPPED` 分支下未推送任何 Telegram 告警；[`_run_market_open_locked`](file:///home/antigravity/billact123/SOP_Trading_Workspace/bot/runner.py#L4466-L4494) 亦仅对 `BUY`/`SELL` 发战报，导致连续两天清仓失败手机端零通知。
3. **未清仓时误清待办并误发活期建议卡**：[`run_market_open`](file:///home/antigravity/billact123/SOP_Trading_Workspace/bot/runner.py#L3883-L3917) 在通知发出前（`L3897`）便清空 `pending_manual_earn_advice_json`，并在 `QQQ` 未完成清仓时误发活期转入建议卡（实盘顶部出现 `5,819.73 USDC` 转入建议而另一半仍在 `QQQUSDT` 中）。

---

## 2. 允许改动范围、非目标与禁改红线

- **唯一允许修改的生产源码文件**：
  1. `bot/exchange/binance_equity_spot.py`
  2. `bot/runner.py`
- **唯一允许新增/修改的测试文件**（`P1-5` 扩充）：
  1. 新增 `bot/tests/test_equity_spot_486405_fix.py`
  2. 最小兼容性适配：`bot/tests/test_equity_spot_adapter.py`、`bot/tests/test_write_api_hardening.py`、`bot/tests/test_simple_earn_auto_sweep.py`、`bot/tests/test_pre_live_batch1_us.py`、`bot/tests/test_a1_us_150_trail_cap.py`、`bot/tests/test_audit_round3_remediation.py`（严禁削弱原有断言；`test_write_api_hardening.py:475-482` 必须继续验证真实 `1+2+3=6` 钱包汇总）。
- **明确不做 / 严禁修改**：
  - 零改动交易信号、技术指标、止损/止盈价格公式、仓位风险系数、核卫宏观系数、调仓死区与回撤降档（`U1/U4/H1/A1_US_150`）；
  - 严禁修改 `bot/core/portfolio.py`、`bot/core/strategy_*.py`、`bot/storage/state_db.py`、`bot/crypto_runner.py`、`bot/exchange/binance_futures.py`、`pine/`、`backtest/`、`bot/config/*.yaml`、`backups/`、`.env*`、`.agents/`、`GEMINI.md`；
  - **基线既知披露**：严禁修改 `bot/tests/test_slippage_and_yield_attribution.py`。该文件在干净 `main`（`08341f2`）上因 UTC 跨年进入 `2027-01-01` 而存在 2 处既有日期硬编码失败（`L602` 与 `L669`，与本修复无关）。
- **安全与运行红线**：严禁提交密钥/凭据；严禁执行 `git commit`、`git push`、强推、修改生产 VPS 或触发实盘/测试网真实下单脚本。
- **中文规范**：`01_SPEC.md`、`01_DESIGN_REVIEW.md`、`02_HANDOFF.md`、`04_SIGNOFF.md` 及所有面向人的 Markdown 表格必须使用中文（标的代码、代码标识符与原始文件名除外）。

---

## 3. 技术方案与必达验收标准（`U486-1` ~ `U486-4`）

### 3.1 `U486-1` 八位小数精度全路径收敛与买单回报进位保护（`P1-1`、`P1-2`）

1. **统一有效步长辅助函数 `_effective_order_step(spec: ContractSpec) -> Decimal`**（`bot/exchange/binance_equity_spot.py`）：
   - `get_contract_specs()`（`L483-L499`）：默认与下限步长抬升至 8 位小数（`1e-8`），`quantity_precision = 8`，`min_qty = max(Decimal(minQty or step), step)`；保留交易所返回更粗粒度 `stepSize`。
   - 对任意 `spec.step_size`：若 `step_size <= 0` 或非有限值则抛出 `ValueError`；以 `Decimal("1e-8")` 为八位下限网格，算出同时满足 `>= 1e-8`（小数位数 `<= 8`）且为 `spec.step_size` 整数倍的最小合法步长（例如 `1e-9 -> 1e-8`；`1e-8 -> 1e-8`；`1e-6 -> 1e-6`；`1 -> 1`；`1.5e-8 -> 3e-8` 整数倍兼容），确保非十进制整倍数步长也严格合法。
2. **全委托数量路径统一使用 `_effective_order_step` 与 `Decimal` `ROUND_DOWN`（`P1-1`）**：
   - `open_position_with_protection()`：全量覆盖初始 `target_qty`（`L2331`）、买入前钱包额外成交 `extra`（`L2350`）、二档剩余量 `rem`（`L2359`）、名义预算限制 `max_q_not`（`L2369-2376`）、现金预算限制 `max_q_cash`（`L2383-2386`）、钱包差额补记 `fq`（`L2494`）、以及引擎 B 原生止盈单委托数量（`L2562-2570`，**严禁改变止盈价格公式**）。
   - `close_position_protective()`：全量覆盖 `orig_target_qty`、`target_qty`、`rem` 及 `486405` 重试量。
   - `_fmt_qty(val)`（`L346-348`）：改用 `Decimal(str(val)).quantize(Decimal("0.00000001"), rounding=ROUND_DOWN)`（禁用浮点 `.9f` 四舍五入），去除尾随零；最终下单前校验序列化后的 `Decimal` 数量满足 `> 0` 且符合有效步长（`% eff_step_d == 0`）。
   - `bot/core/portfolio.py` 保持零修改。
3. **买单回报 `fq > leg_rem` 严格 `Decimal` 进位截断与重启恢复闭环（`P1-2`）**：
   - 仅比较**本档最终委托数量 `leg_rem`** 与**本档累计回报 `fq`**，全部使用 `Decimal` 计算 `over_d = Decimal(str(fq)) - Decimal(str(leg_rem))`；
   - **仅当** `Decimal("0") < over_d <= Decimal("5e-9")`（精确的 9 位→8 位四舍五入理论半步上界）时，在撤单复查完成后、累加 `filled_total` / `weighted_notional` 之前将本档 `fq` 截断为 `float(Decimal(str(leg_rem)))` 并记 `WARNING` 日志（含原始回报与截断值）；
   - 当 `over_d > Decimal("5e-9")` 时，**禁止静默截断**，记录 `WARNING` 异常日志并保留原始 `fq` 供核查；
   - 截断 `fq` **绝不得**将非终态改为终态或提前清除未决买单防重保护；
   - `pending_buy` 持久化意图（`intent`）中保留本档原始委托量 `qty`（即 `leg_rem`）；`Runner._reconcile_pending_buy_orders()`（`Runner:594-622`）恢复对账时复用同一 `Decimal("5e-9")` 规则截断本档 `fq`（与 `prior_filled_qty` 严格隔离，避免重启恢复重新写入向上进位的超额数量，同时保留原始回报诊断日志）。

### 3.2 `U486-2` 严格 Funding 余额门禁、单次卖前快查与 `486405` 有界自愈（`P0-1`、`P0-3`、`P1-3`、`P1-4`、`P2-1`、`P2-3`）

1. **严格钱包解析与快查 helper `_get_funding_symbol_balance(self, symbol: str, *, fast: bool = False) -> Optional[Tuple[Decimal, Decimal, bool]]`**（`P1-3`、`P2-1`）：
   - 返回 `(free_d, locked_freeze_d, found_row)`，其中 `free_d`、`locked_freeze_d` 为精确 `Decimal`；
   - `fast=True` 时调用 `_signed_request("POST", "/sapi/v1/asset/get-funding-asset", timeout_override=3.0, max_attempts_override=1)`（仅当替身签名不接受 kwargs 时做向后兼容回退）；
   - 响应非列表、异常、或任意匹配标的行的 `free` 缺失/为空/`None`/非有限值/负值（或 `locked`/`freeze` 出现非有限值/负值）时，记 `WARNING` 并返回 `None`（安全降级，绝不因畸形响应或接口抖动阻断紧急止损）；
   - 匹配行不存在（或空列表）时返回 `(Decimal("0"), Decimal("0"), False)`；
   - 保留 `_get_funding_symbol_qty(symbol) -> Optional[float]` 兼容接口（委托 `_get_funding_symbol_balance(symbol, fast=False)`，非 `None` 时返回 `float(free_d + locked_freeze_d)`；注意兼容仅替换旧方法或单测真实汇总 `test_write_api_hardening.py:475-482`）。
2. **`close_position_protective()` 单次卖前可用股数核对与字段契约（`P1-3`、`P1-4`、`P1-5`）**：
   - 在 `cancel_all_orders(symbol)` 之后**仅调用 1 次** `bal = self._get_funding_symbol_balance(symbol, fast=True)`（替代原 `_get_funding_symbol_qty`，避免破坏按读取次数构造的既有有状态测试替身）；
   - 若 `cancel_all_orders` 留下未确认撤单或后续发现 `locked_freeze_d > 0`，保留诊断日志（绝不宣称已全部解锁或已清仓）；
   - 独立保存 `orig_target_qty = float(_floor_decimal(Decimal(str(pos_qty)), eff_step_d))`，与动态缩量后的 `target_qty` 分离；
   - 初始钱包差额基线：`baseline_qty: Optional[Decimal] = (bal[0] + bal[1]) if bal is not None else None`、`baseline_filled = Decimal("0")`；
   - 当 `bal is not None` 且 `found_row is True` 时：
     - 若 `free_d <= 0`：直接返回 `EQUITY_CLOSE_REJECTED`（`order_status="REJECTED"`, `unresolved_qty=0.0`），明确区分 `locked_freeze_d > 0`（「资金钱包可用股数为 0，仍有锁定股数 ...」）与普通零可用（「资金钱包可用股数为 0」）；
     - 若 `Decimal("0") < free_d < Decimal(str(target_qty))`：按 `eff_step_d` 向下截断为 `clamped_d`，记 `WARNING`（保留 9 位小数展示 `orig_target` / `free_d` / `clamped_d` / `locked_freeze_d`），令 `target_qty = float(clamped_d)`；若截断后 `target_qty < spec.min_qty`，返回 `EQUITY_CLOSE_REJECTED` 并写明原因。
   - 当 `bal is None` 或 `found_row is False` 时：不提前阻断紧急止损（防止短暂钱包索引滞后误拒止损）；若交易所确无余额，后续 `/order/place` 返回确定性 HTTP 400 `486405` 时再干净收敛为 `EQUITY_CLOSE_REJECTED`。
   - **字段契约（`P1-4`）**：
     - `requested_qty`：保留 `orig_target_qty`（原始业务目标量）；
     - `filled_qty`：所有档位（含补发）已确认累计成交总量；
     - `last_order_filled_qty`：仅最后一笔实际委托订单自身的累计成交量；
     - `unresolved_qty`：仅最后一笔未确定终态订单的未成交余量；
     - `is_partial`：`pending or (filled > 0 and self._is_tradable_rem(orig_rem, bid, spec))`，其中 `orig_rem = max(0.0, float(Decimal(str(orig_target_qty)) - Decimal(str(filled))))`；
     - 循环内 `rem = max(0.0, float(Decimal(str(target_qty)) - Decimal(str(filled))))` 并按 `eff_step_d` 向下取整；
     - 返回消息中的数量展示至少保留 9 位小数（如 `:.9f` / `_fmt_qty` 可读精度，满足 `P2-2`）。
3. **严格 `486405` 判定、隔离 `disclaimer` 异常与每档最多 1 次有界自愈（`P0-1`、`P0-3`、`P1-4`）**：
   - 在 `_place_equity_order()` 中，`POST /sapi/v1/equity/account/disclaimer` 抛出的任何异常显式标记 `_from_disclaimer = True`（防止协议接口自身的 `486405` 误触发下单余额自愈）；
   - 余额拒绝严格判定：
     ```python
     is_balance_rejection = (
         isinstance(exc, BinanceAPIError)
         and 400 <= int(exc.http_status or 0) < 500
         and int(exc.code) == 486405
         and not self._is_unknown_outcome_api_error(exc)
         and not getattr(exc, "_from_disclaimer", False)
     )
     ```
     HTTP `502` 携带 `486405` 或 `http_status=None` 携带 `486405` 一律归入 `EQUITY_CLOSE_PENDING_UNKNOWN`（**严禁重试**）；
   - **每档**独立计数器 `leg_balance_retried = False`（最多 1 次余额自愈，两档合计最多 2 次，严禁递归调用 `close_position_protective`）：
     1. 重查 `retry_bal = self._get_funding_symbol_balance(symbol, fast=True)`；
     2. 仅当 `retry_bal is not None and retry_bal[2] and retry_bal[0] > 0` 时：
        - 按 `eff_step_d` 对 `min(Decimal(str(rem)), retry_bal[0])` 执行 `ROUND_DOWN`；
        - 若非 RTH 且 `spec.fractionable_eh is False`，**先**向下取整到整数股（`math.floor`）；
        - **再**校验 `self._is_tradable_rem(retry_qty, bid, spec)`（含 `min_qty` 与 `min_notional`）且 `Decimal(str(retry_qty)) < Decimal(str(rem))`；
     3. 条件全部满足时：
        - **重锚钱包基线（`P0-1`）**：`baseline_qty = retry_bal[0] + retry_bal[1]`，`baseline_filled = Decimal(str(filled))`；
        - **更新缩量目标并重置本档状态（`P1-4`）**：`rem = retry_qty`、`target_qty = float(Decimal(str(filled)) + Decimal(str(rem)))`、重置 `oid = ""` 与 `last_fill = 0.0`、生成**全新 `cid = uuid.uuid4().hex`**，保留前档累计 `filled` 与 `cost`，补发 1 次；
        - 补发超时 / 5xx → 使用补发新 `cid` 返 `EQUITY_CLOSE_PENDING_UNKNOWN` 并保留前档 `filled`；
        - 补发确定性拒单（含再次 `486405`）→ 返 `EQUITY_CLOSE_REJECTED`（`unresolved_qty=0.0`）并保留前档 `filled`。
   - **卖后钱包差额公式（`P0-1`，全 `Decimal`）**：
     ```python
     sold_d = min(
         Decimal(str(rem)),
         max(Decimal("0"), baseline_qty - Decimal(str(current)) - (Decimal(str(filled)) - baseline_filled)),
     )
     ```
     严禁将重查前发生的余额下降计入补发订单成交量。
4. **现网存量 `QQQUSDT` 自愈验收标准（`P2-3`）**：
   - 本地 `OPEN` `8.61721913` + 钱包 `free = "8.617219126"` → 自动截断卖出 `8.61721912` 股 → 钱包仅剩 `0.000000006` 股残尘（低于识别门槛 `1e-7` / `$0.50`）→ 本地无 `OPEN` 持仓 → `trade_history` / `execution_fills` 严格记录 `8.61721912` 股 → 零二次残尘下单、零孤儿仓告警。

### 3.3 `U486-3` 调用级核卫诊断、部分成交分离与活期待办正条件保护（`P0-2`、`P1-6`、`P1-7`、`P2-2`）

1. **禁止共享可变错误字段，改用调用级 `failure_info`（`P1-6`）**：
   - `_sell_core_position(self, sell_qty, exec_date, reason, spec, *, failure_info: Optional[Dict[str, Any]] = None) -> Optional[Dict]`；
   - `_try_begin_symbol_exit(core_sym)` 失败时，在短 `_op_lock` 内精确区分 `code`：`pending_sell`（已登记未决卖单）/ `corrupt_pending_sell`（未决记录损坏）/ `concurrent_exit`（并发退出中）/ `already_closed`（已被其他线程清仓），填入 `failure_info`；
   - 成交量 `filled > 0` 时，保持原键并新增 `fully_closed: bool`、`pending: bool`、`remaining_qty: float`、`target_met: bool`（其中 `target_met` 为 `fully_closed` 或相对 `actual_qty` 的剩余缺口低于 `spec.min_qty` 或低于 `spec.min_notional`）；
   - 成交量 `filled == 0` 时仍返回 `None`，并填充 `failure_info`（`code`、`pending`、`reason`、`requested_qty`）。
   - 不增加覆盖网络/行情/钱包/通知的长锁。
2. **明确异常分类与三态告警（`P0-2`、`P2-2`）**：
   - `_rebalance_core_sweep()` 当 `shield_frac <= 0` 且持有 `CORE` 时，捕获 `get_contract_specs` / `get_book_ticker` / `get_account_snapshot` 异常并按步骤分类，先脱敏截断再 `html.escape` 后发送 `🚨 <b>[紧急告警 · 核卫深熊清仓失败]</b>`（仅 `not dry_run`），返回 `LIQUIDATE_BEAR_FAILED`；
   - 深熊清零路径（`shield_frac <= 0` 且 `core_pos.qty > 0`）：
     - `fully_closed=True` 且 `pending=False` → 推送 `🛡️ <b>[核卫深熊避险] 已清零 ...</b>`；
     - `sold` 非空但 `not fully_closed` 且 `not pending`（部分成交仍有仓位）→ 推送 `⚠️ <b>[紧急告警 · 核卫深熊清仓未完成]</b>`（显示已卖、剩余，严禁发“已清零”）；
     - `sold` 非空但 `pending=True` → 依赖既有未决告警，不发“已清零”；
     - `sold is None`（`LIQUIDATE_BEAR_FAILED`）或 `SKIP_UNAVAILABLE` 且 `not failure_info.get("pending")` 且 `failure_info.get("code") != "already_closed"`（且 `not dry_run`）→ 推送 `🚨 <b>[紧急告警 · 核卫深熊清仓失败]</b>`（数量至少展示 9 位有效小数，原因先脱敏截断再 `html.escape`）。
   - 宏观降档减仓路径（`diff < 0` 且 `core_pos.qty > 0` 且 `sell_qty >= spec.min_qty`）：若 `sold is None` 或（`not sold.get("target_met")` 且 `not sold.get("pending")`），且 `not failure_info.get("pending")` 且 `failure_info.get("code") != "already_closed"` 且 `not dry_run` → 推送 `🚨 <b>[紧急告警 · 核卫降档减仓失败]</b>`；
   - 熔断清仓路径（`Runner:2472-2481`）：仅当 `not res.get("pending")` 且（`res.get("fully_closed")` 当 `target_mult <= 0.001` 否则 `res.get("target_met")`）时才推送 `_notify_manual_earn_advice` 并置 `_manual_earn_advice_sent = True`。
3. **活期待办正条件完成判据 + 发送后短锁 CAS 清除（`P0-2`、`P1-7`）**：
   - 在 `run_market_open()`（`Runner:3877-3917`）中，用短 `_op_lock` 读取 `pending_sw_raw`、`core_pos_after`、`pending_sells_after`；
   - 若 `core_res.get("_manual_earn_advice_sent")` 为真：仅在短锁内按原始值匹配清除 `pending_manual_earn_advice_json`，**严禁重复发送卡片**；
   - 否则计算正条件 `can_send_advice`：
     - 若 `core_sym in pending_sells_after` 或 `core_res.get("pending")` 为真 → `False`（保留待办）；
     - 若 `res.get("halted_untrusted")` → `False`（保留待办）；
     - 若 `core_res.get("action") == "SELL"`：仅当 `not core_res.get("pending")` 且（`core_res.get("fully_closed")` 当当前 `shield_frac <= 0` 否则 `core_res.get("target_met")`）时才为 `True`；
     - 若未发生本次卖出且 `pending_sw_raw` 非空：仅当 `core_res.get("action") == "HOLD_ZERO_BEAR"` 且 `core_pos_after` 为空（`qty <= 0`）时才为 `True`（全面拦截 `recon_errors`、`core_rebal_res is None`、`SKIP_UNTRUSTED_SNAPSHOT`、`SKIP_ZERO_EQUITY`、`SKIP_MACRO_UNINITIALIZED`、`LIQUIDATE_BEAR_FAILED`、`SELL_SKIPPED`、`SKIP_UNAVAILABLE` 及 `halted` 未清零）；
   - 仅在 `_notify_manual_earn_advice(...)` 返回非 `None` 且 `adv_open.get("action") != "DEGRADED"` **之后**，才在短 `_op_lock` 内执行比较清除（`if self.db.get_state("pending_manual_earn_advice_json", "") == pending_sw_raw: self.db.set_state("pending_manual_earn_advice_json", "")`）。

### 3.4 `U486-4` 强制验收测试矩阵（`bot/tests/test_equity_spot_486405_fix.py`）

必须完整覆盖实盘事故 `1:1` 复盘以及 R1 评审指定的全部 **18 项对抗场景**：

| 编号 | 测试场景 | 必达断言 |
|---|---|---|
| 实盘复盘 | DB `8.61721913` + 钱包 `free="8.617219126"` 深熊清仓 | 卖出严格为 `8.61721912`，无 `OPEN` 仓位，钱包残尘 `6e-9` 无二次下单与孤儿告警，流水精确记录 `8.61721912` |
| R1-01 | 第一档（及第二档）余额重查下降但补发实际零成交 | 重锚 `baseline_qty/baseline_filled`，绝不补记重查前差额 |
| R1-02 | 第一档成交 4，第二档 `486405` 缩量补发 3 成交 | `filled_qty=7`、`last_order_filled_qty=3`、`requested_qty=10`、`is_partial` 正确 |
| R1-03 | 第二档缩量补发后提交超时/5xx | 保留首档 4 股成交，使用补发**新 `client_order_id`** 登记未决 |
| R1-04 | 真实 HTTP 502 携带 `code=486405`（及 `http_status=None`） | 仅下单 1 次，直接进入未决追踪，绝不补发 |
| R1-05 | 真实 HTTP 400 `486405` 连续明确拒绝 | 每档最多补发 1 次，最终 `EQUITY_CLOSE_REJECTED`、`unresolved_qty=0`，无脏未决 |
| R1-06 | `disclaimer` 协议接口自身返回 `486405` | 标记 `_from_disclaimer`，绝不触发下单余额自愈 |
| R1-07 | 非 RTH 且 `fractionable_eh=False`，取整后低于最低名义金额 | 零非法委托，返回 `EQUITY_CLOSE_REJECTED` |
| R1-08 | `free=4、locked=6`，原仓位 10 | 卖出 4 股，剩余 6 股保持 `OPEN`，严禁发“已清零”通知，保留活期待办 |
| R1-09 | 第一档成交，第二档明确拒单 | 正确登记首档，保留剩余仓位与活期待办 |
| R1-10 | 第一档成交，第二档仍为 `NEW` 未决 | 保留未决防重，禁止重复卖出及误发活期建议 |
| R1-11 | 买单二档预算（名义/现金/TP/钱包差额）与旧 `1e-9` 步长、非标准步长 `1.5e-8` | 最终数量字符串最多 8 位且符合步长，预算不超限 |
| R1-12 | 买单 `fq > leg_rem`（`<= 5e-9` 进位 vs `> 5e-9` 真超额）、`prior_filled_qty` 与重启恢复对账 | `Decimal` 精确截断且不清除非终态防重；真超额不静默吞掉；重启恢复不重复写入超额数量 |
| R1-13 | 钱包 `free` 缺失/空串/`NaN`/负值/接口异常 | 返回 `None` 安全降级，不误拒紧急止损卖出；空列表不阻断下单 |
| R1-14 | 开盘与看门狗并发触发核卫卖出 | 局部 `failure_info` 互不覆盖，同标的无双卖 |
| R1-15 | `halted_untrusted`、`core_rebal_res is None`、`SKIP_UNTRUSTED_SNAPSHOT`、`SKIP_ZERO_EQUITY`、`SKIP_MACRO_UNINITIALIZED`、`recon_errors`、`LIQUIDATE_BEAR_FAILED`、`SELL_SKIPPED`、`SKIP_UNAVAILABLE` | 未完成清仓目标时全部保留待办、不误发建议 |
| R1-16 | 熔断已发送活期建议且仍有待办 | 仅 CAS 清除待办，绝不重复发卡 |
| R1-17 | 清仓成功但建议快照降级（`DEGRADED`）或异常 | 保留待办等待可信快照 |
| R1-18 | 收盘移损击穿、15 秒卫星止损守护、`/flatten` 三条路径 | 均在 DB 虚高 `4e-9` 下正确截断成交并保留真实成交量/未决状态 |

此外须最小化适配第 2 节列出的 6 个既有测试文件（`P1-5`）：
- `bot/tests/test_equity_spot_adapter.py`（有状态钱包 mock：`0.015513293 -> 0.000000003`）
- `bot/tests/test_write_api_hardening.py`（公共夹具隔离新余额方法；`L475-482` 恢复真实方法验 `1+2+3=6`）
- `bot/tests/test_simple_earn_auto_sweep.py`（`L1564-1581` 补充返回 `(Decimal("5.0"), Decimal("0.0"), True)` 替身）
- `bot/tests/test_pre_live_batch1_us.py`（离线适配器补齐新方法）
- `bot/tests/test_a1_us_150_trail_cap.py`（对齐卖前余额/卖后总量调用顺序与十进制补记断言）
- `bot/tests/test_audit_round3_remediation.py`（确保卖前仅读 1 次钱包不破 `side_effect` 序列）

---

## 4. 验收命令与通过标准

```bash
bot/.venv/bin/python -m pytest \
  bot/tests/test_equity_spot_486405_fix.py \
  bot/tests/test_equity_spot_adapter.py \
  bot/tests/test_manual_earn_advice.py \
  bot/tests/test_write_api_hardening.py \
  bot/tests/test_simple_earn_auto_sweep.py \
  bot/tests/test_pre_live_batch1_us.py \
  bot/tests/test_a1_us_150_trail_cap.py \
  bot/tests/test_audit_round3_remediation.py -v

bot/.venv/bin/python -m pytest bot/tests --ignore=bot/tests/test_slippage_and_yield_attribution.py -q
```

- **通过判据**：
  1. 上述两条 pytest 命令退出码均为 `0`、`0 failed`；
  2. `git status` / `git diff` 严守第 2 节允许改动范围与非目标红线；
  3. 完工后完整填写中文 `docs/dev_loop/20270101_us_equity_spot_486405_fix/02_HANDOFF.md`（改动文件清单、`U486-1..4` + `P0-1..3` / `P1-1..7` / `P2-1..3` / `R1-01..18` 逐项销项表、实测命令与真实输出、遗留假设）。

---

## 5. 终审返工增补（v2.1 · 基于 Elder R1 仲裁）

经 Neon 仲裁 `03_GLOBAL_REVIEW_ELDER.md`（R1：`P0=2, P1=7, P2=3`），自 **v2.1** 起正式授权对 `bot/storage/state_db.py` 做**零表结构变化**的最小化事务修改，且**仅限**以下 3 项：

1. **`P0-02`**：`apply_initial_buy_fill_atomic()` 的 `execution_fills.category` 对 `pos.engine == "CORE"` 写入 `"CORE"`，否则 `"ENTRY"`（供 `CORE` 两档买入复用既有首次原子入账事务）；
2. **`P1-01`**：`apply_pending_buy_fill_atomic()` 改为精确 `Decimal` 计算 `delta_d = prior_qty + cumulative_qty - recorded`，正增量门槛由 `1e-8` 下调至 `Decimal("1e-12")`；
3. **`P1-07`**：`apply_us_trail_atomic()` 剩余量计算改为精确 `Decimal` 减法 `max(0.0, float(Decimal(str(pos.qty)) - Decimal(str(filled))))`；且当 `not initial_sell and not pending and filled <= 1e-8` 面对残尘仓位时原子置 `CLOSED`（不新增重复 `trade_history`）。

除上述 3 处外，其余禁改红线（含 `bot/notify/telegram_bot.py` 延期 `P2-01`、`bot/core/portfolio.py`、`bot/core/strategy_*.py`、`bot/crypto_runner.py`、`bot/exchange/binance_futures.py`、`bot/tests/test_slippage_and_yield_attribution.py`、`pine/`、`bot/config/`）保持不变。全部 11 项返工细节见 `03_AUDIT_GLOBAL_R1.md`。

---

## 6. 终审返工增补（v2.2 · 基于 Elder R2 仲裁）

经 Neon 仲裁 `03_GLOBAL_REVIEW_ELDER_R2.md`（R2：`P0=2, P1=3, P2=1`），自 **v2.2** 起在保留第 5 节（v2.1）全部 3 项授权的基础上，正式增补授权对 `bot/storage/state_db.py` 做以下**零表结构变化**的最小化事务修改，且**仅限**以下 2 组：

1. **`P0-02`（`_credit_flatten_in_tx` 与 `apply_initial_buy_fill_atomic`）**：
   - `_credit_flatten_in_tx()` 移除 `and rec.get("engine") == "A"` 限制，使并发 `/flatten` 超出本地持仓的成交按时间顺序抵扣同标的任意引擎（`A`/`B`/`C`/`CORE`）未决买单，并在单条容量计算中取 `max(float(rec.get("qty") or 0.0), float(rec.get("leg_qty") or 0.0))`；
   - `apply_initial_buy_fill_atomic()` 增加可选参数 `reverse_sell: Optional[Dict[str, Any]] = None`，当 `_close_late_buy` 产生保护性反手平仓成交时，在同一 `BEGIN IMMEDIATE` 事务内（`idem` 判重之后）原子写入对应 `CLOSE` / `MANUAL_EXIT` 成交记录（幂等键 `US_LATE_CLOSE:{pos.symbol}:{pos.entry_date}:{pending_key or order_ref}`）。
2. **`P1-04`（`apply_manual_flatten_atomic` 与 `apply_us_trail_atomic`）**：
   - `apply_manual_flatten_atomic()` 增加可选关键字参数 `protect_remainder: bool = False`（同时读取 `(terminal_sell or {}).get("protect_remainder")`），使用 `Decimal` 计算 `remaining`，当 `protect` 为真时仅允许 `remaining <= 1e-8` 关仓，禁止将低于名义金额的锁定残仓当残尘核销；
   - `apply_us_trail_atomic()` 增加可选关键字参数 `protect_remainder: bool = False`（同时读取 `(sell or {}).get("protect_remainder")`），当 `protect` 为真时，在 `filled > 1e-8` 与 `filled <= 1e-8` 两个分支均仅允许 `remaining <= 1e-8`（或 `pos.qty <= 1e-8`）关仓，禁止关闭低于名义金额的锁定残仓。

除第 5 节与本节明确授权外，其余全部禁改红线维持不变：`bot/core/models.py`、`bot/core/portfolio.py`、`bot/core/strategy_*.py`、`bot/crypto_runner.py`、`bot/exchange/binance_futures.py`、`bot/notify/telegram_bot.py`（延期 `P2-01`）、`bot/tests/test_slippage_and_yield_attribution.py`、`pine/`、`backtest/`、`bot/config/*.yaml`、`backups/`、`.env*`、`.agents/`、`GEMINI.md` 均严禁改动。全部 6 项返工细节见 `03_AUDIT_GLOBAL_R2.md`。

---

## 7. 终审预检收口增补（v2.3 · 基于 Elder R3 深度边界实测）

基于 Elder R3 首轮独立对抗内存实测日志（`logs/elder_r3.jsonl`）新发现的深度边界，自 **v2.3** 起在保留第 5、6 节授权的基础上，正式增补授权对 `bot/storage/state_db.py` 做以下**零表结构变化**的最小化事务修改，且**仅限**以下 2 项：

1. **`S4-03`（`apply_close_position_atomic`）**：
   - 将引擎 A 写锁内剩余股数扣减由浮点 `float(row["qty"]) - qty` 改为精确十进制 `max(0.0, float(Decimal(str(row["qty"])) - Decimal(str(qty))))`，同步消除 15s 止损守护与全平/移损在 `$5` 临界名义额上的浮点下偏；并可移除 `apply_manual_flatten_atomic()`、`apply_us_trail_atomic()` 中已冗余的二次 `UPDATE positions SET qty=? WHERE symbol=? AND status='OPEN'` 补丁。
2. **`S4-04`（`apply_initial_buy_fill_atomic` 与 `apply_pending_buy_fill_atomic`）**：
   - 支持从 `pending_buy_orders_json` 原子弹出并消费 `"pending_reverse_sell"`（写入 `CLOSE` / `MANUAL_EXIT` 流水，幂等键 `US_LATE_CLOSE:{symbol}:{entry_date}:{pending_key}`），兼容直接传入 `reverse_sell` 参数且绝不重复记账；确保 `_close_late_buy` 卖后若首次入账事务崩溃，重启对账能同事务恢复买入与保护性反手卖出两笔流水。

除第 5、6、7 节明确授权外，其余全部禁改红线维持不变：`bot/core/models.py`、`bot/core/portfolio.py`、`bot/core/strategy_*.py`、`bot/crypto_runner.py`、`bot/exchange/binance_futures.py`、`bot/notify/telegram_bot.py`（延期 `P2-01`）、`bot/tests/test_slippage_and_yield_attribution.py`、`pine/`、`backtest/`、`bot/config/*.yaml`、`backups/`、`.env*`、`.agents/`、`GEMINI.md` 均严禁改动。全部 5 项靶向加固细节见 `03_AUDIT_S4_HARDENING.md`。
