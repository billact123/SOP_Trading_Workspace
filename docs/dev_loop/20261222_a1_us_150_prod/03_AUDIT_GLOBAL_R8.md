# 全局架构师审计与返工单（第 8 轮 → 第 9 轮最终收敛闭环）

- **任务编号**：`20261222_a1_us_150_prod`（分支 `feat/a1-us-150-prod`，基线 `719b40f`，当前提交 `f7be4b4`）
- **审计依据**：老法师第 8 轮独立审查报告 [03_GLOBAL_REVIEW_ELDER_R8.md](03_GLOBAL_REVIEW_ELDER_R8.md)
- **本轮边界（严格遵循方案 A 与最终收敛纪律）**：仅允许修改 `bot/exchange/binance_equity_spot.py`、`bot/runner.py`、`bot/tests/test_a1_us_150_trail_cap.py` 与 `docs/dev_loop/20261222_a1_us_150_prod/02_HANDOFF.md`。**严禁顺手修复 P2/P3、严禁重新引入重型回执重放状态机**，严禁修改加密文件、开仓信号、初始止损、`U1/U4`、`H1_US`、`core_sweep`、15 秒守护触发条件、`.env*` 或 `backups/`。

---

## 一、必须闭环的 4 项 `P1` 阻塞问题

### 1. `P1-01`　首档已确认成交后，二档准备/重报价异常不丢首档保护
- **位置**：`bot/exchange/binance_equity_spot.py:2314–2390`（`open_position`）
- **修改**：当 `idx > 0 and filled_total > 0` 时，将二档发单前的钱包差额复查、`get_book_ticker(symbol)` 重报价、预算/可交易校验、`pre_submit_check()` 与 `on_order_submitted(dict(intent))` 包裹在 `try/except Exception` 中；发生任何异常时记录告警并 `break`（中止二档，绝不向外抛出），正常返回含首档 `filled_total` 与 `avg_entry` 的 `ExecutionResult`（`unresolved_qty = 0.0`），复用现有 `apply_initial_buy_fill_atomic()` 立即建仓受 15s 守护。保持 `idx == 0` 异常行为不变。

### 2. `P1-02`　轮询确认部分成交后因异常返回 `UNKNOWN` 时仍即时入账正增量
- **位置**：`bot/runner.py:577–587`（`_reconcile_pending_buy_orders`）
- **修改**：将 `partial` 判定由 `st_u == "PARTIALLY_FILLED"` 放宽为所有非终态有效观测：`st_u not in ("FILLED", "CANCELED", "REJECTED", "EXPIRED") and math.isfinite(float(fq)) and float(fq) > recorded + 1e-8`；当 `_poll_order_detail()` 保留正成交量返回 `UNKNOWN` 且历史暂无记录时，立即原子入账增量受 15s 守护，同时保持未决挂单与禁买门禁，后续重复查单不重复入账。

### 3. `P1-03`　真实 `get_open_orders()` 透传成交字段 + 无量 `PARTIALLY_FILLED` 防误核销
- **位置**：`bot/exchange/binance_equity_spot.py:2015–2027`、`bot/runner.py:451–509`
- **修改**：
  1. `get_open_orders()` 在构造返回字典时，透传原始订单中存在且非空的 `filledQty`、`executedQty`、`avgFilledPrice`、`avgPrice`、`limitPrice`；
  2. `_pending_order_detail()` 保留原始 `raw_row` / `raw_hist` 的状态检查：若任一原始响应明确标记 `status == "PARTIALLY_FILLED"` 但缺失有效数量字段，则禁止仅凭零量终态（如 `CANCELED 0`）核销挂单（视为回退并维持未决）。

### 4. `P1-04`　适配器内部禁止拼接旧成交量与回退终态
- **位置**：`bot/exchange/binance_equity_spot.py:2138–2148`、`:2435–2439`
- **修改**：
  1. `_poll_order_detail()` 收到终态响应（`FILLED/CANCELED/REJECTED/EXPIRED`）时，先核验 `seen_qty >= filled_qty - 1e-8`（且 `FILLED` 时 `seen_qty > 1e-8`）；若终态自身累计量低于已观测最大值（如 `PARTIALLY_FILLED 2` 后遇 `486218` 回退历史返回 `CANCELED 0`），记录告警、**拒绝采用该终态且不 `break`**，将 `status` 维持为 `"PARTIALLY_FILLED"`（若 `filled_qty > 1e-8` 否则 `"UNKNOWN"`）继续轮询直至收敛或超时返回非终态。
  2. `open_position()` 撤单后复查合并：若 `st_after` 为终态且 `fq_after < fq - 1e-8`（或 `FILLED` 但 `fq_after <= 1e-8`），记录告警、拒绝采用该回退终态，将 `st_final = "PARTIALLY_FILLED" if fq > 1e-8 else "UNKNOWN"`，触发下方非终态分支保留未决敞口并 `break` 中止二档。

---

## 二、必补 6 项端到端回归测试（`bot/tests/test_a1_us_150_trail_cap.py`，覆盖真实适配器转换与离线原始响应）

1. **`R9-01`**：首档成交 `4` 股，二档重新报价超时或返回空报价 → 立即建立 `4` 股持仓，15s 守护可完整卖出；
2. **`R9-02`**：末档详情先报告 `PARTIALLY_FILLED 2` 股、随后超时且历史为空返回 `UNKNOWN` → 总持仓 `6` 股，保留挂单与禁买门禁，15s 守护覆盖全部 `6` 股；
3. **`R9-03`**：二档发送超时后通过真实 `get_open_orders()` 解析原始活动单找回 `PARTIALLY_FILLED 2` 股 → 成交字段完整透传，不被 `CANCELED 0` 误核销（另含无量 `PARTIALLY_FILLED` 活动单防零量终态核销断言）；
4. **`R9-04`**：详情 `PARTIALLY_FILLED 2` 股后出现 `486218` 回退历史 `CANCELED 0` 股 → 不拼接 `CANCELED 2`，保留 `2` 股已确认成交与未决门禁；
5. **`R9-05`**：首档 `PARTIALLY_FILLED 2` 股后撤单复查返回 `CANCELED 0` 股（数量倒退）→ 保留 `2` 股成交与未决敞口，**禁止继续发送第二档**；
6. **`R9-06`**：上述异常最终收敛至可信终态累计成交量 → 仅补差额，钱包、持仓与流水一致，正确解除门禁。

---

## 三、验收命令（完工后追加至 `02_HANDOFF.md`）

```powershell
$py = '..\SOP_Trading_Workspace\bot\.venv\Scripts\python.exe'
& $py -m pytest bot/tests/test_a1_us_150_trail_cap.py -q -rs
& $py -m pytest bot/tests -q -rs
git diff --check 719b40f
git status --short
```
