# 全局终审 R4 仲裁与 S6 R1 单点终局收口派单（`03_AUDIT_GLOBAL_R4.md`）

- **任务编号**：`20270101_us_equity_spot_486405_fix`
- **仲裁日期**：`2027-01-01`
- **依据报告**：`03_GLOBAL_REVIEW_ELDER_R4.md`（独立洁净室老法师 R4 裁决：`退回返工`，`P0=0, P1=1, P2=0`；已知延期 `P2-01` 单独披露）
- **对应规格**：`01_SPEC.md` v2.3 冻结版（本轮仅改 `bot/runner.py` 与 `bot/tests/test_equity_spot_486405_fix.py`，其余文件零变动）

---

## 1. 唯一阻断项与精确修复指令

| 编号 | 级别 | 问题摘要 | 涉及文件 |
|---|---|---|---|
| `R4-P1-01` | P1 | 非零熔断目标（如 `breaker_core_target_mult=0.5`）下，`_sell_core_position()` 的浮点残仓整笔清仓逻辑会将低名义待卖缺口扩大为全部剩余持仓 | `bot/runner.py` |

### 精确改动要求（`bot/runner.py`）

1. **`_sell_core_position()` 签名**：新增可选关键字参数 `allow_dust_sweep: bool = True`（默认保持 `True`，不影响普通深熊清零、宏观降档和卫星腾挪）。
2. **`_sell_core_position()` `L2148-2154`**：改用精确 `Decimal` 计算 `actual_d`、`rem_after_d`、`rem_after_d * bid_d` 与 `actual_d * bid_d`（防 `NaN`/`inf`），并受 `allow_dust_sweep` 开关控制：
   ```python
   if not math.isfinite(bid1) or bid1 <= 0:
       return fail("below_minimum", "买一价无效，低于最小名义金额")
   step_d = Decimal(str(spec.step_size))
   pos_d = Decimal(str(pos.qty))
   req_d = min(pos_d, Decimal(str(sell_qty)))
   actual_d = (req_d / step_d).to_integral_value(rounding=ROUND_DOWN) * step_d
   bid_d = Decimal(str(bid1))
   min_qty_d = Decimal(str(spec.min_qty))
   min_not_d = Decimal(str(spec.min_notional))
   rem_after_d = pos_d - actual_d
   if allow_dust_sweep and rem_after_d > 0 and rem_after_d * bid_d < min_not_d:
       actual_d = (pos_d / step_d).to_integral_value(rounding=ROUND_DOWN) * step_d
   actual_qty = float(actual_d)
   if actual_d < min_qty_d or actual_d * bid_d < min_not_d:
       return fail("below_minimum", "低于最小数量或名义金额")
   ```
3. **`_apply_breaker_core_action()` `L2583`**：调用 `self._sell_core_position(...)` 时显式传入 `allow_dust_sweep=(target_mult <= 0.001)`：
   - 当 `target_mult > 0.001` 时禁用整笔清仓扩大卖量，低名义缺口触发 `below_minimum` 后统一返回 `BREAKER_CORE_TARGET_MET`；
   - 默认清零 `target_mult <= 0.001` 保持 `allow_dust_sweep=True` 且仍严格要求 `remaining <= 0`。

---

## 2. 必补单测（`bot/tests/test_equity_spot_486405_fix.py`）

新增 `test_s6_breaker_half_never_sweeps_retained_core`：
1. 覆盖 Elder R4 全部 3 组即时与 `NEW 0 → 重启 → CANCELED` 对照（均 `breaker_core_target_mult=0.5`, `min_notional=5`）：
   - `0.04 @ $250`（首笔成交 `0.01`，剩余 `0.03`，目标 `0.02`，缺口 `0.01 = $2.50 < $5`）→ 最终持仓精确 `0.03`、`breaker_core_done == "1"`、零额外卖出；
   - `0.10 @ $100`（首笔成交 `0.029`，剩余 `0.071`，目标 `0.05`，缺口 `0.021 = $2.10 < $5`）→ 最终持仓精确 `0.071`、`breaker_core_done == "1"`、零额外卖出；
   - `0.04 @ $251`（首笔成交 `0.01`，剩余 `0.03`）→ 最终持仓精确 `0.03`、`breaker_core_done == "1"`、零额外卖出。
2. 覆盖初始 `0.08 @ $100`、`target_mult=0.5`（初始待卖缺口 `0.04 = $4 < $5`）：零卖出委托、最终持仓 `0.08`、`breaker_core_done == "1"`、`breaker_core_target_qty == ""`。
3. 对照默认 `target_mult=0.0`：`0.02` 锁仓 `below_minimum` 仍保持 `breaker_core_done == "0"`，且普通宏观降档在精确 `$5` 剩余价值（如 `(0.03 - 0.01) * 250 == 5.0`）下不因浮点下偏误触发整笔清仓。

---

## 3. 允许改动范围与禁改红线

- **唯一允许修改生产源码**：`bot/runner.py`
- **唯一允许修改测试**：`bot/tests/test_equity_spot_486405_fix.py`
- **本轮严禁触碰**：`bot/exchange/binance_equity_spot.py`、`bot/storage/state_db.py`、`01_SPEC.md`、六个既有测试文件及全部既有禁改红线；严禁 `git commit` / `git push` / 修改 VPS。
