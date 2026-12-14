# 立项规格书（01_SPEC）

- **任务编号**：`20261214_simple_earn_r5_closure`
- **立项日期**：`2026-12-14`
- **目标分支**：`feat/simple-earn-r5-closure`（基线 `main` `6b893a4`，四审基线 `0d47aa9`，前序修复 `4d08eb6`）
- **负责分工**：Neon（立项/设计/独立洁净室审计） ↔ Codex（终端落地/自测/返工）

## 1. 背景与目标

- **要解决的问题**：
  - 基于第五轮冻结验收基线 `专项审计_美股Simple_Earn_第五轮验收基线_0d47aa9/`（70 条固定自动回放样例 + `B26` 文档核验 + `M01–M04` 人工证据），当前提交 `4d08eb6` 已实现 **57 通过 / 12 失败 / 1 待核（`B11-01`）/ 0 疑似回归**。
  - 需一次性精准清零全部 **12 条剩余失败样例**（`B05-01/02/03`、`B10-01`、`B11-03`、`B12-01/02/04`、`B18-01`、`B20-01`、`B25-01/03`）及 **文档校准项 `B26`**，同时补齐对应回归单测，保持 0 回归。
- **最终交付目标**：
  1. 全套本地单元测试 `bot/tests` 100% 通过（0 失败），且新增覆盖本次全部 7 个代码修复点的回归测试。
  2. 在 `feat/simple-earn-r5-closure` 上生成干净的本地提交（严禁 `git push`），使用冻结回放器 `04_REPLAY.md` 验证该提交达到：**69 通过 / 0 失败 / 1 待核（`B11-01`）/ 0 疑似回归**（即 `保持通过 40`、`转为通过 29`、`仍失败 0`、`疑似回归 0`、`待核 1 B11-01`）。
  3. **严禁篡改 `B11-01` 安全语义**：`B11-01` 为 `待核` 是因为 `flatten_all_positions()` 按 `I04` 规范如实披露了 `pending_orders`/`failed`（触发冻结回放器 `require(False, '已披露待处理，需复核后续清仓')`），同时晚到成交已自动反手清零 `db.open == {}`。**严禁为追求退出码 0 而隐瞒 `pending_orders`/`failed`！** 请保留 `B11-01` 的安全披露与晚到成交清零行为，并在单测与 `02_HANDOFF.md` 中记录 `B11-01` 的 `M01` 实证。

## 2. 非目标与禁改红线（Non-Goals）

- **明确不做**：
  - 不修改交易策略信号、止损/止盈规则、仓位乘数（`C1/C3/U1/U4/H1/H5b`）、标的池与 Pine 脚本。
  - 不开启生产默认自动扫钱开关（`bot/config/settings.example.yaml` 必须保持 `simple_earn_auto_sweep.enabled: false`）。
  - 不连接真实币安账户、不运行实盘下单或真实微额申赎、不操作东京 VPS。
- **禁止修改的文件/目录**：
  - `专项审计_美股Simple_Earn_第五轮验收基线_0d47aa9/` 内任何文件（严格保持 SHA-256 冻结校验不变）。
  - `专项审计_美股Simple_Earn_20261214_*/` 内任何历史审计归档。
  - `bot/config/settings.example.yaml`、`bot/config/universe_34.yaml`、`pine/`、`backups/`、`bot/.env*`、`bot/config/settings.yaml`、`bot/config/crypto_settings.yaml`。
- **安全与运行红线**：禁止读取/提交密钥凭据、禁止执行 `git push`、禁止强推或远程部署。

## 3. 技术方案与精准改动清单（7 项代码修复 + B26 文档校准）

### 3.1 七项代码修复明细

1. **B11（`B11-03`）— `bot/runner.py`（`/flatten` 确认窗立即暂停防抢跑 + 取消恢复原暂停态）**
   - 在 `_handle_telegram_update_locked` 的 `cmd == "/flatten"` 分支中，当检测到存在持仓、活动挂单、未决买单或查单异常（即不返回 `FLATTEN_EMPTY`、进入二次确认提示）时：
     - 在 `with self._op_lock:` 内检查已有未过期的 `pending_flatten_json` 是否已保存布尔值 `prev_paused`（若已有则沿用，否则记录 `prev_paused = bool(self.db.is_paused())`）；
     - 立即调用 `self.db.set_paused(True)`（立即阻止 5 分钟确认窗内任何新买入/扫钱抢跑）；
     - 将 `{"token": tok, "expires_at": time.time() + 300.0, "prev_paused": prev_paused}` 写入 `pending_flatten_json`。
   - 在 `action == "FLATTEN_CANCEL"` 分支中：
     - 解析先前的 `raw_pf`；仅当 `pf.get("prev_paused") is False`（且 token 匹配或无伪造）时，在 `with self._op_lock:` 内恢复 `self.db.set_paused(False)`（兼容既有单测 `test_telegram_flatten_two_step_confirmation_and_cancel`）；若原已暂停则维持暂停。
     - `FLATTEN_EXPIRED` 保持暂停安全态不自动解冻。

2. **B05（`B05-01/02/03`）— `bot/runner.py`、`bot/exchange/binance_equity_spot.py`（已知/未知业务号全字段严校验 + 缺号禁结案）**
   - `bot/runner.py`：
     - `_reconcile_pending_earn_op` 中当 `biz_id` 非空时，同样将 `expected_amount=exp_amt`、`expected_wallet="FUNDING"` 传入 `self.broker.get_simple_earn_op_status(...)`（保留 `TypeError` 兼容回退，适配极简测试替身）。
     - `_sweep_idle_cash_to_simple_earn` 在申购受理后立即查询 `get_simple_earn_op_status("SUBSCRIBE", purchase_id, ...)` 时，同样透传 `expected_amount=excess_d, expected_wallet="FUNDING"`（带 `TypeError` 回退）。
     - `_reconcile_pending_earn_op` 无论是 `st.get("ok")` 为 `True`（`SUCCESS`/`PAID`）还是 `False`（`FAILED`），若 `found_bid` 为空，严禁结案或清理在途锁（直接 `return False`）。
   - `bot/exchange/binance_equity_spot.py`：
     - `get_simple_earn_op_status` 内 `_row_matches_strict` 对钱包校验按精确语义：`allowed_wallets = ("FUND", "FUNDING") if exp_w in ("FUND", "FUNDING") else (exp_w,)`，确保 `SUCCESS`/`PAID` 与 `FAILED` 记录接受完全同等的资产、产品号、金额、钱包与时间校验。
     - 无号查询（`not bid`）遇到缺少业务号（`not rid`）的同资产/同产品记录时，绝不加入 `matches`，并将其标记为 `incomplete = True`。
     - 在返回 `terminal=True` 前二次兜底：若 `not found_id`，返回 `{"status": "UNKNOWN", "terminal": False, "ok": False, "reason": "missing_biz_id", "record": r}`。

3. **B10（`B10-01`）— `bot/runner.py`（并发预赎回当日累计额度临界区原子复核）**
   - 在 `run_pre_open_earn_redeem` 初始 `with self._op_lock:` 临界区记录 `pre_earn_epoch = int(self.db.get_state("simple_earn_op_epoch", "0") or 0)`。
   - 在登记 `op_intent` 的最终 `with self._op_lock:` 临界区内（调用 `self._set_pending_earn_op(op_intent)` 之前）：
     - 若 `int(self.db.get_state("simple_earn_op_epoch", "0") or 0) != pre_earn_epoch`，说明预检期间已有其他 Simple Earn 操作完成/变更，取消本轮预赎回（`return None`）；
     - 同时在锁内原子重读 `already_red_locked = self._get_daily_redeemed_amount(exec_date)`，按 `max_manage`（未开 `allow_redeem_above` 时）重新计算 `rem_red_cap_locked = max(Decimal("0"), self._dec_money(max_manage, ROUND_DOWN) - already_red_locked)` 并截断 `req_d = min(req_d, rem_red_cap_locked)`；若 `req_d < Decimal("0.01")` 直接 `return None`，否则同步更新 `op_intent["amount"]` 与 `op_intent["amount_str"]` 后再写入 `op_intent`。

4. **B12（`B12-01/02/04`）— `bot/runner.py`（严格整数宏观枚举 + 预赎回过滤低流动性卫星）**
   - `_get_core_shield_frac`：严格校验 `raw_regime = parsed["regime"]`，若 `isinstance(raw_regime, bool)` 或 `not isinstance(raw_regime, int)` 或 `raw_regime not in (-1, 0, 1, 2)`，一律返回 `(-99, 0.0)`（拒绝 `2.9`、`true`、字符串及越界整数）。
   - `_estimate_pre_open_cash_need`：当存在待开卫星候选 `ordered` 且 `min_24h_vol_usdt > 0` 且 `hasattr(self.broker, "get_24h_quote_volumes")` 时，安全拉取 `vols_24h = self.broker.get_24h_quote_volumes()`；若返回字典，在候选循环中跳过 `float(vols_24h.get(sym, 0.0) or 0.0) < min_24h_vol` 的标的，避免为零成交额候选触发无效预赎回。

5. **B18（`B18-01`）— `bot/runner.py`、`bot/exchange/binance_equity_spot.py`（自动路径与直接路径统一校验产品最低申购额）**
   - `_sweep_idle_cash_to_simple_earn` 在通过 `pinfo` 资格预检后、调用 `subscribe_simple_earn_flexible(..., skip_precheck=True)` 之前：
     - 解析并校验 `pinfo.get("minPurchaseAmount")` 为有限正 `Decimal`（缺失或非法时记录日志并安全跳过，不发单）；
     - 取 `eff_min_sub = max(min_sub_d, min_p)`，若 `excess_d < eff_min_sub` 直接记录日志并 `return None`（零 POST）。
   - `subscribe_simple_earn_flexible` 中同样对 `minPurchaseAmount` 做有限正数异常处理（非法时返回 `skipped=True` 而非未捕获异常），保持双路径一致。

6. **B25（`B25-01/03`）— `bot/exchange/binance_equity_spot.py`（翻页总数漂移检测 + 残缺候选行标不完整）**
   - `get_simple_earn_op_status` 翻页循环中引入 `first_total: Optional[int] = None`：
     - 首页读取到 `data.get("total")` 时锁定 `first_total` 与 `expected_total`；若后续页 `total` 解析失败或 `page_total != first_total`，立即置 `incomplete = True`（不得用变小的 `total` 覆盖 `expected_total` 掩盖缺页）。
   - 在无号匹配（`not bid`）遍历每行时，若某行属于目标资产（`r_asset == a` 且 `not exp_pid or r_pid == exp_pid`）且未在排除集合中，但因结构残缺（如缺 `id_key`、`missing_time`、无效时间 `r_ts < 0`、`missing_amount`、`invalid_amount`、`non_positive_amount`）未通过 `_row_matches_strict`，必须置 `incomplete = True`，禁止忽略残缺行后误把另一条 `FAILED` 行当作唯一匹配结案。

7. **B20（`B20-01`）— `bot/verify_simple_earn_micro.py`（中断恢复指引覆盖申购调用本身）**
   - 在 `run_micro_verification` 调用 `ex.subscribe_simple_earn_flexible(...)` 之前初始化 `purchase_id = ""`、`redeem_id = ""`、`phase = "发起活期申购"`，并将整个第 4 步（`subscribe_simple_earn_flexible` 调用及其回执检查）纳入同一个 `try: ... except BaseException as exc:` 保护块。
   - 捕获 `KeyboardInterrupt` 时，先向 stdout 打印完整中文 `[中断恢复指引]`（包含阶段 `phase`、产品 `pid`、金额 `{amt:.2f} {a}`、`purchaseId={purchase_id or '未返回'}`、`redeemId={redeem_id or '未生成'}`、核查路径 `请先查询 subscriptionRecord / redemptionRecord 与 Funding/Earn 余额核对实际状态` 及 `严禁盲目重试或补发`），随后重新抛出（`raise`）；捕获普通异常时保持原 `raise RuntimeError("[中断恢复指引] ...") from exc` 兼容既有单测 `test_simple_earn_auto_sweep.py:1350`。

### 3.2 B26 运维手册与项目状态文档校准
- `docs/daily_ops_playbook_zh.md`（第 4 章三.1 与第 5 章应急表 `/flatten` 行）：
  - 明确说明：预检前置与并发当日累计赎回额度锁内原子复核边界；`/flatten` 触发确认窗即立即暂停新开仓（仅取消时按原暂停态恢复），并检查活动挂单与未决买单，若存在未确认撤单终态的在途单将显式列为待处理而非声称空仓；`/pause` 拦截尚未发送的请求，已发在途单与 `SENT_UNKNOWN` / `HIST_DONE_WAIT_BALANCE` / 微额脚本中断均须先查官方历史与双侧余额、严禁盲目重试。
- `GEMINI.md`（第 9 行）与 `.agents/rules/sop-trading-context.md`（第 20 行）：
  - 如实同步 R4（`4d08eb6`）与 R5 收官进展，**将本地单测通过数与独立风险验收结论分开列示**（绝不把单测数表述为实盘上线许可），明确说明默认保持 `simple_earn_auto_sweep.enabled: false`，上线仍需独立终审签发与分阶段小资金灰度。

### 3.3 预计涉及文件
| 文件路径 | 操作类型 | 改动要点 |
| :--- | :--- | :--- |
| `bot/runner.py` | 修改 | 修复 `B11-03`、`B05` 调用透传与无号防结案、`B10-01` 锁内重读日额度与 epoch 校验、`B12-01/02/04` 严格宏观整数与 24H 成交额预过滤、`B18-01` 产品最低申购额校验 |
| `bot/exchange/binance_equity_spot.py` | 修改 | 修复 `B05` 精确钱包/无号缺 ID 拦截、`B18` 非法最低额保护、`B25-01/03` 翻页总数漂移与残缺候选行标不完整 |
| `bot/verify_simple_earn_micro.py` | 修改 | 修复 `B20-01` 将申购调用纳入 `BaseException` 中断恢复指引保护 |
| `bot/tests/test_simple_earn_auto_sweep.py` | 修改 | 为全部 7 项修复及 `B11-01`（晚到成交披露与清零 M01 证据）补齐针对性回归单测 |
| `docs/daily_ops_playbook_zh.md` | 修改 | `B26` 校准停机回执、预检边界、未决查单与中断处置表述 |
| `GEMINI.md` | 修改 | `B26` 分离单测通过数与独立验收状态，同步 R5 收官口径 |
| `.agents/rules/sop-trading-context.md` | 修改 | `B26` 同步 R5 收官与上线许可边界口径 |

## 4. 验收命令与通过标准

1. **全套本地单元测试**：
   ```powershell
   bot\.venv\Scripts\python.exe -m pytest bot/tests -v
   ```
2. **本地提交（仅本地分支提交，严禁 `git push`）**：
   - 将上述修改提交到当前分支 `feat/simple-earn-r5-closure`，记下完整 40 位提交哈希 `<REV_R5>`。
3. **第五轮冻结回放器只读验证**：
   ```powershell
   $folder = '.\专项审计_美股Simple_Earn_第五轮验收基线_0d47aa9'
   $revision = (git rev-parse HEAD).Trim()
   $replay = Join-Path $folder '04_REPLAY.md'
   & .\bot\.venv\Scripts\python.exe -I -B -X utf8 -c "import sys,pathlib;exec(pathlib.Path(sys.argv[1]).read_text(encoding='utf-8').split('~~~python',1)[1].split('~~~',1)[0])" $replay $revision
   Write-Output "验收退出码 $LASTEXITCODE"
   ```

- **通过判据**：
  1. `pytest bot/tests -v` 全部通过（`0 failed`）。
  2. 冻结回放器输出：`保持通过 40`、`转为通过 29`、`仍失败 0`、`疑似回归 0`、`待核 1 B11-01`（退出码 `2` 仅因 `B11-01` 安全披露 `pending_orders` 触发人工核对门禁）。
  3. `专项审计_美股Simple_Earn_第五轮验收基线_0d47aa9/` 零改动，SHA-256 校验通过。
  4. 完工后完整填写 `docs/dev_loop/20261214_simple_earn_r5_closure/02_HANDOFF.md`（含本地提交哈希、改动清单、实测命令与真实输出、`B11-01` M01 证据与遗留假设）。
