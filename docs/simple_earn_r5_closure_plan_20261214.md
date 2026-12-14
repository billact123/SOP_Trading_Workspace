# 美股 Simple Earn 与开盘引擎第五轮收官归档与续做清单

**归档日期：2026-12-14 ｜ 当前代码基线：`4d08eb6b334956d24a071c88b8b969ca02e246d6`（基于四审基线 `0d47aa9`）**

---

## 一、对第五轮冻结验收基线的合理性评估与结论

审阅 [专项审计_美股Simple_Earn_第五轮验收基线_0d47aa9/01_SPEC.md](../专项审计_美股Simple_Earn_第五轮验收基线_0d47aa9/01_SPEC.md) 及同目录全部冻结件（`02_HANDOFF.md`、`03_AUDIT_R5_TEMPLATE.md`、`04_REPLAY.md`、`05_SHA256.txt`）后，结论为**高度认同、完全采用**：

1. **终结靶子漂移**：通过 10 条安全不变量（`I01–I10`）、70 条固定自动回放样例与 `05_SHA256.txt` 校验锁死第五轮验收门禁，并将固定项（B01–B27）与新增探索项（`E5-001` 起）物理分离，不再出现“修完旧项又归零”的无限续审。
2. **正反双对照严谨**：覆盖真实 40% 持仓回撤必触发 35% 熔断（`B01-C`）、无未决正常开仓（`B09-C`）、正常全平（`B11-C`）、正常提现 2,000 后本金 3,000 且净值保持 1.0（`B15-C`），杜绝以关风控或一刀切禁买伪装通过。
3. **一次性清零 B01–B27 性价比极高**：四审八项 P0 修复完成后，70 条样例已达 **57 通过 / 12 失败 / 1 待核 / 0 疑似回归**，剩余工作收敛为 7 个明确的小改动点 + 1 项文档校准（B26）；收官后仍保持生产配置 `simple_earn_auto_sweep.enabled: false`，先上美股主线小资金灰度。

> [!IMPORTANT]
> 严禁修改 `专项审计_美股Simple_Earn_第五轮验收基线_0d47aa9/` 内任何冻结件（`01_SPEC.md`、`04_REPLAY.md`、`05_SHA256.txt` 等），确保 SHA-256 校验始终原样通过。

---

## 二、当前已完成进度快照（提交 `4d08eb6`）

### 2.1 已落地的四审八项 P0 修复与单测结果

- **代码提交**：`4d08eb6b334956d24a071c88b8b969ca02e246d6` — `fix(us-earn): close all 8 round-4 P0 audit findings (B01/B03/B07/B08/B09/B11/B14/B15, 177/177 passed)`
- **改动文件（6 个）**：`bot/core/models.py`、`bot/storage/state_db.py`、`bot/exchange/binance_equity_spot.py`、`bot/core/capital_ledger.py`、`bot/runner.py`、`bot/tests/test_simple_earn_auto_sweep.py`
- **全套单测实测**：`bot\.venv\Scripts\python.exe -m pytest bot/tests -q` → **`177 passed in 83.09s`**（原有 169 项 + 新增 8 组四审 P0 回归测试，0 失败）。

### 2.2 第五轮冻结回放器（`04_REPLAY.md`）对 `4d08eb6` 的实测结果

| 统计维度 | 基线 `0d47aa9` | 当前 `4d08eb6` | 明细 |
|---|---:|---:|---|
| 保持通过 | 40 | **40** | 全部 40 条基线通过项与正对照零退化 |
| 转为通过 | 0 | **17** | `B01-01, B03-01, B03-02, B06-01, B07-01, B07-02, B08-01, B08-02, B08-03, B08-05, B09-01, B11-02, B14-01, B14-02, B15-01, B15-02, B19-01` |
| 疑似回归 | 0 | **0** | 无 |
| 待核 | 0 | **1** | `B11-01`（同步查单期间全平已披露 `pending_orders`/`failed`，晚到成交自动反手清零 `db.open == {}`，按规则 3 配 M01 人工证据复核） |
| 仍失败 | 30 | **12** | `B05-01/02/03, B10-01, B11-03, B12-01/02/04, B18-01, B20-01, B25-01/03`（外加文档人工项 `B26`） |

> **关键结论**：批次一与批次二的核心风控编号中，**B01、B03、B06、B07、B08、B09、B14、B15、B19** 的全部自动样例已 100% 转绿。

---

## 三、回家继续执行的精准收官清单（12 条剩余样例 + B26）

回家拉取仓库后，按以下 7 个明确改动点依次落地即可清零全部剩余失败项：

| 序号 | 对应编号与用例 | 目标文件 | 精准改动思路 |
|---|---|---|---|
| 1 | **B11**（`B11-03`） | `bot/runner.py` | `/flatten` 发现持仓或活动挂单/未决买单弹出二次确认前，记录原暂停态 `prev_paused` 并立即 `set_paused(True)`（立即阻止确认期间抢跑新开仓）；点击 `FLATTEN_CANCEL` 时按 `prev_paused` 恢复原状态（兼容现有 `test_telegram_flatten_two_step_confirmation_and_cancel`）。 |
| 2 | **B05**（`B05-01/02/03`） | `bot/runner.py`、`bot/exchange/binance_equity_spot.py` | `_reconcile_pending_earn_op` 已知 `biz_id` 查询同样透传 `expected_amount` 与 `expected_wallet="FUNDING"`；`get_simple_earn_op_status` 对成功（`SUCCESS`/`PAID`）与失败（`FAILED`）记录均执行同等金额/钱包/产品校验；无号匹配必须存在非空业务号（`purchaseId`/`redeemId`），缺号严禁结案。 |
| 3 | **B10**（`B10-01`） | `bot/runner.py` | 在 `run_pre_open_earn_redeem` 登记 `op_intent` 的 `with self._op_lock:` 临界区内，原子重新读取当日已赎回额度 `_get_daily_redeemed_amount(exec_date)` 并重新截断 `req_d`（若剩余额度 `< 0.01` 直接中止不登记、不发单），根治双线程并发透支当日额度。 |
| 4 | **B12**（`B12-01/02/04`） | `bot/runner.py` | `_get_core_shield_frac` 严格校验 `regime` 为真整数（拒绝 `isinstance(raw, bool)` 与非整数浮点如 `2.9`，非法时返回 `(-99, 0.0)`）；`_estimate_pre_open_cash_need` 同步拉取 `get_24h_quote_volumes()`，过滤低于 `min_24h_vol_usdt` 的卫星候选，避免为零流动性候选无效预赎。 |
| 5 | **B18**（`B18-01`） | `bot/runner.py` | `_sweep_idle_cash_to_simple_earn` 在调用 `subscribe_simple_earn_flexible(..., skip_precheck=True)` 之前，从产品详情读取 `minPurchaseAmount` 并与本地 `min_subscribe_usdt` 取较大值校验（不足则直接跳过不发单），与适配器直接路径保持完全一致。 |
| 6 | **B25**（`B25-01/03`） | `bot/exchange/binance_equity_spot.py` | `get_simple_earn_op_status` 翻页时锁定首页 `first_total`，若后续页 `total != first_total` 直接标记不完整返回 `UNKNOWN`；若同额候选行缺失/非法时间戳（如 `time=None`），同样标记不完整返回 `UNKNOWN`，严禁忽略残缺行后误判剩余失败行唯一匹配。 |
| 7 | **B20**（`B20-01`） | `bot/verify_simple_earn_micro.py` | 将 `adapter.subscribe_simple_earn_flexible(...)` 调用本身纳入 `try / except BaseException` 中断恢复指引保护：即便在申购回包前收到 `KeyboardInterrupt`，也先打印包含阶段（`发起活期申购`）、金额（`2.00 USDC`）、核查路径（`subscriptionRecord` 与 Funding/Earn 余额）及“禁止盲目补发”的完整指引后再重新抛出。 |
| 8 | **B26**（人工文档项） | `docs/daily_ops_playbook_zh.md`、`GEMINI.md`、`.agents/rules/sop-trading-context.md` | 按实测结果逐句校准文档中关于停机回执、未决查单、预检边界、单测通过数与独立验收结论的表述，保持默认 `simple_earn_auto_sweep.enabled: false` 与先上美股主线小资金灰度的口径一致。 |

---

## 四、回家终验与签发命令卡

完成上述改动、补齐单测并本地提交（得到新提交哈希 `<REV_R5>`）后，按顺序执行：

1. **全套单测**：
   ```powershell
   bot\.venv\Scripts\python.exe -m pytest bot/tests -v
   ```
2. **第五轮冻结回放器只读验证**（替换 `<REV_R5>`）：
   ```powershell
   $folder = '.\专项审计_美股Simple_Earn_第五轮验收基线_0d47aa9'
   $revision = '<REV_R5>'
   $replay = Join-Path $folder '04_REPLAY.md'
   & .\bot\.venv\Scripts\python.exe -I -B -X utf8 -c "import sys,pathlib;exec(pathlib.Path(sys.argv[1]).read_text(encoding='utf-8').split('~~~python',1)[1].split('~~~',1)[0])" $replay $revision
   Write-Output "验收退出码 $LASTEXITCODE"
   ```
3. **人工核验 M01–M04**：按 `03_AUDIT_R5_TEMPLATE.md` 新建副本填入实测输出与 `B11-01`（`db.open == {}`）等人工证据，确认后即可将主线部署至东京 VPS 开启小资金封顶实盘。
