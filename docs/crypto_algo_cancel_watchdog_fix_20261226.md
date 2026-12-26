# `SOP_Crypto_v7` 条件单撤单异步延迟与看门狗防抖误暂停修补报告（2026-12-26）

---

## 1. 修订版信息

| 项目 | 内容 |
| :--- | :--- |
| **报告日期** | `2026-12-26`（UTC+8） |
| **修复前基线 / 修复提交** | `main` `1de7852` → `5f0eb2b` |
| **适用范围** | 加密实盘线 `SOP_Crypto_v7`（币安 U 本位永续 `BinanceFuturesAdapter` 与 `CryptoBotEngine`） |
| **改动文件** | `bot/exchange/binance_futures.py`、`bot/crypto_runner.py`、`bot/tests/test_pre_live_batch2_crypto.py`、`docs/crypto_algo_cancel_watchdog_fix_20261226.md` |
| **变更规模** | 源码 `+67 / -11` 行，单测 `+135 / -3` 行 |
| **红线核验** | **零改动**交易信号、止损/止盈公式、仓位风控系数（`C1/C3/H1`）、配置文件、美股线代码与 TradingView 脚本 |
| **当前落地状态** | **全链路闭环上线**：代码修改、644/644 全量单测、GitHub 云端推送（`5f0eb2b`）与东京 VPS `sop-crypto-v7` 双容器热升级重建均已验收通过（四容器 `healthy`，美股双容器零扰动） |

---

## 2. 实盘故障现场与时间线还原

### 2.1 账户安全与现状核验
- **资金与仓位完全安全**：`2026-12-24 16:00 UTC` 开出的 3 笔 `V6` 做空仓位（`BTCUSDT`、`BNBUSDT`、`ETHUSDT`）在行情反弹时均由币安原生止损单正常触发平仓，残余止盈条件单已全部撤净，槽位 `0/3` 归零，**无丢单、无孤儿仓、未触发回撤熔断**。
- **Telegram `/status` 实盘账目恒等式核验**：
  - 累计净投入本金 `6276.10U` + 纯交易盈亏 `-376.29U` + BFUSD 生息 `+3.93U` = **`5903.74U`**（与子账号总资产完全一致）。
  - 单位净值 `NAV = 0.9407`（高点 `1.0016`，真实回撤 `6.09%`，远低于 `18%` 降档线与 `40%` 熔断线）。
  - 本轮 `BTC` 日 `ATR% = 6.01%` 触发 `C1` 高波降权 `0.70x` + `C3` 空头 `0.85x`，自动将单笔止损风险从 `1.43%` 压缩至 `0.85%`。

### 2.2 逐轮看门狗时间线（北京时间 UTC+8）

| 时间 | 交易所状态 | 机器人行为与推送 | 对账异常计数 |
| :--- | :--- | :--- | :---: |
| 12/25 04:00 | 开出 `BTC/BNB/ETH` 3 笔 `V6` 做空（各挂 SL + TP 两张 Algo 条件单） | `3/3` 槽位正常持仓 | `0/3` |
| 12/25 约 17:59 | `BTCUSDT` 原生止损触发平仓，仍挂残余止盈条件单 `ALGO:1000002960464806` | 看门狗第 1 轮发现无仓，进入 2-tick 防抖等待（静默） | `1/3`（`BTCUSDT`） |
| 12/25 18:14 | `BTCUSDT` 残余止盈单待撤 | 第 2 轮调用 `cancel_verified` 撤单，**币安已撤但零等待立刻回查未见终态**，告警：`⚠️ BTCUSDT 归零清理待重试 撤单终态未知 ALGO:1000002960464806` | `2/3`（`BTCUSDT`） |
| 12/25 18:29 | `BTCUSDT` 挂单已消失；期间 `ETH/BNB` 亦触发原生止损 | `BTCUSDT` 正常核销（`-4.43%`）；同时 `BNBUSDT/ETHUSDT` 进入第 1 轮防抖等待，**接力推满 3 次计数**，触发：`🚨 连续3次持仓对账不一致，已自动 /pause` | **`3/3` → 自动暂停** |
| 12/25 18:44 | `ETH/BNB` 残余止盈单待撤 | 两者撤单再次撞上相同异步延迟，告警 `ALGO:1000002960464840` / `ALGO:1000002960464821` 终态未知 | 暂停维持 |
| 12/25 18:59 | `ETH/BNB` 挂单已消失 | `ETHUSDT`（`-4.81%`）与 `BNBUSDT`（`-3.63%`）全部核销归零，槽位 `0/3` 完全一致 | 计数归零，但 `/pause` 需人工 `/resume` |
| 12/26 00:00 | 4H 收盘扫描产出 4 个候选信号 | 因仍处于 `/pause` 状态，全部跳过新开仓 | 等待人工 `/resume` |

---

## 3. 根因结论与“为何此前交易未触发”复盘

### 3.1 两大工程根因

1. **直接导火索（条件单撤单零等待立刻回查）** — `bot/exchange/binance_futures.py` `BinanceFuturesAdapter.cancel_verified()`
   - 币安官方 `DELETE /fapi/v1/algoOrder` 撤单成功时仅返回 `{"algoId": ..., "clientAlgoId": ..., "code": "200", "msg": "success"}`，**不包含 `algoStatus` 字段**。
   - 旧代码未见 `algoStatus` 便零间隔立刻发一次 `GET /fapi/v1/algoOrder` 校验终态；币安条件单后端存在毫秒至秒级异步同步延迟，立刻 `GET` 仍读到旧状态 `NEW`，导致 3/3 笔残余止盈单第一遍全部误报 `撤单终态未知`（实际已在币安撤掉，15 分钟后下轮查无挂单即顺利核销）。
   - **顺带发现的关联暗雷**：币安官方文档规定，无成交且创建时间超过 3 天的已撤/过期条件单会被归档清除，`GET /fapi/v1/algoOrder` 会直接返回 `-2013 (Order does not exist)`。旧实现未做 `-2013` 结合实时挂单表的交叉校验，若持仓超过 3 天后止损清理同样会报错卡住一轮。

2. **连锁放大器（正常防抖等待被计入连续对账异常）** — `bot/crypto_runner.py` `CryptoBotEngine.run_watchdog()`
   - 原生止损触发后，看门狗刻意设置 `2-tick + 60s` 防抖窗口以防瞬时接口抖动误平；但旧代码把处于正常首轮防抖等待（`ticks < 2`）的标的直接纳入 `mismatch_syms` 参与连续异常计数。
   - 即便没有任何撤单报错，只要 3 个持仓恰好每隔 15 分钟错峰触发正常原生止损，旧代码也会把 3 轮正常的防抖过渡态接力累加到 `3/3` 而误触发 `/pause`。

### 3.2 为什么此前交易没有触发该问题？

- **情况 1：`DC` 引擎单子不挂止盈单**：`DC` 引擎仅有止损条件单，原生止损触发平仓后交易所挂单自动归零，`cancel_flat_orders` 循环 0 次，**根本不会调用 `cancel_verified`**。
- **情况 2：单笔 `V6` 仓位独立止损/止盈不会凑满 3 次**：单笔 `V6` 即使遇到撤单延迟，也仅走“第 1 轮防抖（`1/3`）→ 第 2 轮撤单误报（`2/3`）→ 第 3 轮核销归零（清零回 `0/3`）”，**不会触发 `/pause`**；若刚好撞上 4H 整点扫描前置 `fast_verify_fills=True`，还会跳过首轮防抖，计数最高仅 `1/3`。
- **本次触发条件**：3 笔 `V6` 空单错峰接力止损，前 1 笔吃满 `1/3` 与 `2/3` 后，刚好在第 3 轮由后 2 笔的首轮防抖接力推到 `3/3`。

---

## 4. 修复方案明细

### 4.1 `bot/exchange/binance_futures.py`
- 新增类级轮询退避序列 `_cancel_poll_delays: Tuple[float, ...] = (0.3, 0.6, 1.2, 2.0)`（与既有 `_ack_poll_delays` / `_intent_poll_delays` 风格一致）。
- 重构 `cancel_verified(order)`：
  1. 校验终态集合同时兼容 `CANCELED` 与 `CANCELLED`（及 `EXPIRED/FINISHED/FILLED/REJECTED/EXPIRED_IN_MATCH`），并校验 `algoId/orderId` 与 `symbol` 严格匹配；若 `DELETE` 响应本身已是有效终态（如普通委托单）则零等待直接返回。
  2. 记录 `delete_confirmed_or_absent`（仅当 `DELETE` 返回 `code == "200"` 且编号匹配，或返回 `-2011/-2013` 时置 `True`）。
  3. 当 `DELETE` 未直接返回终态时，按 `_cancel_poll_delays` 最多退避轮询 4 次 `GET` 查终态，收敛即放行；全部轮询后仍未见终态则严格 `fail-closed` 抛出 `RuntimeError("撤单终态未知 ...")`。
  4. 若 `GET` 返回 `-2013`（>3 天已撤条件单归档清除），**仅在 `delete_confirmed_or_absent is True` 且调用 `get_open_orders(symbol)` 交叉确认标准化 `ALGO:<id>` / 原始 `<id>` 均已不在实时挂单表中时才放行**；若 `DELETE` 超时未知或挂单表仍存在该单，坚决不放行。

### 4.2 `bot/crypto_runner.py`
- 在 `run_watchdog()` 开头清理已不在 `local_pos` 中的过期 `_missing_pos_ticks` / `_missing_pos_first_ts` 残留键（防止外部平仓留存幽灵计数）。
- 用 `debouncing_missing_syms` 显式标记正处于正常防抖等待窗口（`ticks < 2 or elapsed_s < min_confirm_sec`）的标的，在计算 `mismatch_syms` 时从 `_missing_pos_ticks` 中剔除 `debouncing_missing_syms`。
- **安全护栏零削弱**：真实孤儿仓（`orphan_syms`）、方向/数量分歧（`qty_div_syms`）、撤单或核销持续失败（`protection_errors`）及未收敛在途意图（`pending`）仍严格保持连续 3 次自动 `/pause`。

### 4.3 `bot/tests/test_pre_live_batch2_crypto.py`
- 更新 `test_algo_cancel_must_prove_terminal` 验证多轮轮询仍持续 `NEW` 时严格 `fail-closed`。
- 新增 5 项回归测试：
  1. `test_algo_cancel_polls_past_transient_new_lag`（`DELETE code=200` → `GET NEW` → `GET CANCELED` 退避收敛）
  2. `test_algo_cancel_accepts_cancelled_double_l_spelling`（兼容双 `L` 拼写）
  3. `test_algo_cancel_purged_2013_passes_only_when_delete_confirmed_and_absent`（>3 天 `-2013` 正反三分支安全边界）
  4. `test_watchdog_staggered_stopouts_do_not_false_pause_and_real_failures_still_pause`（完整复现 12/25 三笔 `V6` 错峰止损 0 误暂停 + 真实持续撤单失败 3 次仍准确 `/pause`）
  5. `test_watchdog_prunes_stale_missing_pos_ticks_when_closed_externally`（外部平仓自动清理残留防抖键）

---

## 5. 实测验证结果

| 验证范围 | 执行命令 | 实测结果 |
| :--- | :--- | :--- |
| 专项回归测试 | `bot/.venv/bin/python -m pytest bot/tests/test_pre_live_batch2_crypto.py -v -k "cancel or watchdog"` | **`12 passed`**（3.13s） |
| 全量测试套件 | `bot/.venv/bin/python -m pytest bot/tests -q` | **`644 passed, 0 failed, 0 skipped`**（201.78s） |

---

## 6. 落地状态与东京 VPS 上线验收

- **GitHub 云端落地**：代码修复、5 组新增回归单测、`644/644` 全量验通与本修补报告已推送至 `origin/main`（`5f0eb2b`）。
- **东京 VPS 热升级验收通关（2026-12-26）**：
  - `git pull --ff-only` 干净快进 `c1a6e05..5f0eb2b`；
  - `sudo docker compose -p sop-crypto-v7 -f bot/deploy/docker-compose.crypto.yml up -d --build` 3.3s 完成双镜像重建并拉起新容器；
  - `sudo docker ps` 现场核验四容器全绿：
    - `sop-crypto-v7-bot`：`Up 2 minutes (healthy)`（心跳探针通过）
    - `sop-crypto-v7-web`：`Up 2 minutes (healthy)`（内置 `:8081/health` 探针通过）
    - `sop-us-v4-bot` / `sop-us-v4-web`：`Up 2 days (healthy)`（美股双容器全程零扰动）
- **回滚方式**：如需回退至本次修补前版本，执行 `git checkout 1de7852` 并按原命令重建 `sop-crypto-v7` 双容器即可。
