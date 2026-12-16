# 实盘 `-4067` 故障复盘与双线写接口靶向自查方案（2026-12-17）

---

## 1. 实盘 `-4067` 故障复盘与修复闭环

### 1.1 报错现场
- **时间与环境**：`2026-12-16 12:00 UTC`，`SOP_Crypto_v7` 实盘模式（`live`），当前持仓 `1/3 槽`、净值 `6279.45U`、回撤 `0.01%`。
- **异常现象**：4H 扫描触发 `SOLUSDT` 开仓信号时被跳过，推送告警：
  `⏭️ [跳过] SOLUSDT: 执行异常: BinanceAPIError(-4067): Position side cannot be changed if there exists open orders.`

### 1.2 根因定位
1. `bot/crypto_runner.py` 的 `_submit_entry()` 在每次开仓前都会调用 `BinanceFuturesAdapter.ensure_account_settings()`（位于 `bot/exchange/binance_futures.py`）。
2. 修复前的实现**没有先查询**账户当前持仓模式，而是每次开仓都直接盲发 `POST /fapi/v1/positionSide/dual`（参数 `{"dualSidePosition": "false"}`），仅吞掉 `-4059`（无需更改持仓方向）。
3. **币安服务端校验顺序**：`/fapi/v1/positionSide/dual` 属于全账户级接口，服务端会**先校验全账户是否存在任意未成交挂单或持仓，再校验目标模式是否与当前一致**。
   - `0/3 槽` 空仓开第 1 笔时，账户无挂单无持仓，接口放行（或返回 `-4059` 被吞掉）；
   - `1/3 槽` 时第 1 笔仓位正挂着止损/止盈单，此时再开第 2 笔 `SOLUSDT` 盲发 `POST /fapi/v1/positionSide/dual`，立刻触发 `-4067` 拦截。
4. **安全兜底效果**：触发 `-4067` 后，本次开仓安全跳过，未产生裸仓，也未影响第 1 槽既有持仓和保护单。

### 1.3 修复方案与上线验证
- **代码改动（`main` 提交 `bc58f8e`）**：
  1. 在 `bot/exchange/binance_futures.py` 新增 `get_dual_side_position()`，先调用 `GET /fapi/v1/positionSide/dual` 并严格校验 `dualSidePosition` 为布尔值（异常结构直接 `raise ValueError`，fail-closed）。
  2. `ensure_account_settings()` 改为**先查后改**：仅当确实为双向持仓（`True`）时才发送 `POST /fapi/v1/positionSide/dual`；已是单向持仓（`False`）时直接跳过。
  3. 顺手加固联合保证金模式下的 `marginType`：当 `margin_type` 为 `CROSSED` 且 `get_multi_assets_margin()` 返回 `True` 时跳过 `POST /fapi/v1/marginType`；若查询失败仍走 `POST`，额外放行 `CROSSED` 下的 `-4168` 错误码，其余错误码继续抛出。
  4. 新增单元测试 `bot/tests/test_futures_account_settings.py`（15 项用例，全部本地 mock，覆盖单向跳过、双向切换/`-4059`/`-4067`、非法响应阻断、联合保证金跳过及 `marginType` 错误码分流）。
- **测试结果**：
  - `bot\.venv\Scripts\python.exe -m pytest bot/tests/test_futures_account_settings.py -v`：**15 passed**
  - `bot\.venv\Scripts\python.exe -m pytest bot/tests -v`：**385 passed**（`0 failed`）
- **现网热升级**：东京 VPS 已执行 `git pull --ff-only` 更新至 `bc58f8e`，并通过 `sudo docker compose -p sop-crypto-v7 -f bot/deploy/docker-compose.crypto.yml up -d --build` 重建 `sop-crypto-v7-bot` 与 `sop-crypto-v7-web` 上线验证通过。

---

## 2. 审计盲区复盘：静态审计与 Mock 单测的边界

近期连续两次实盘前置/初期报错，均指向同一类共性盲区：

| 踩坑事件 | 暴露场景 | 为什么既有审计与单测未能提前拦截 | 既有审计守住的底线 |
|---|---|---|---|
| 美股 `Simple Earn` 报 `-6040` | `$2` 微额实测直连申购 | 币安文档参数看似支持 `FUNDING`，但美股子账号服务端只认 `SPOT` | 被 `$2` 微额验证器挡在开关启用前，0 资金变动 |
| 加密合约报 `-4067` | 已有 `1/3 槽` 持仓+挂单时开第 2 槽 `SOLUSDT` | 单测将 `ensure_account_settings()` Mock 为空函数；测试网只验了空仓开 1 笔的闭环 | 异常被安全捕获跳过，未产生裸仓或破坏既有止损与账本 |

**核心结论**：代码审计与 Mock 单测只能验证“我们对交易所规则的理解”，无法替代“真实交易所多状态组合下的服务端校验”。既有 6 轮审计已有效守住防裸仓、防双卖、防幽灵熔断、防串号等资金安全红线；当前实盘初期的排查重心，应转向**真实账户多状态并发下的写接口（`POST`/`DELETE`）边界**。

---

## 3. 现网尚待首轮闭环验证的 4 条实盘路径

| 序号 | 实盘路径 | 当前状态 | 重点观察指标 |
|---|---|---|---|
| 1 | 加密第 2/3 槽并发开仓与各自移损 | 代码修复已上线（`bc58f8e`），待下一次多槽信号实盘跑通 | 无 `-4067` / `-4168`，各槽保护止损/止盈挂单独立准确 |
| 2 | 加密首笔真实平仓闭环 | 待首笔触发止损或止盈 | `userTrades` 真实均价回填、滑点统计、`BFUSD` 净值与派息对账 |
| 3 | 美股首笔真实建仓 / 卖 `QQQ` 腾挪 / 15s 止损触发 | 微额仅验过 `$10 QQQ` 买卖，待真实持仓腾挪与实时止损闭环 | 卖 `QQQ` 腾现金不卡单、`15s` 止损成交通知与 `get_recent_exit_fill` 回填 |
| 4 | 首次真实出入金或跨赛道调仓 `/rebalance` | 尚未触发真实跨期划转 | 出入金前后 `NAV` 连续不跳变、未误触回撤降档或熔断 |

---

## 4. 明日双线写接口（`POST`/`DELETE`）靶向排雷自查方案

### 4.1 审查范围
- 适配器层：`bot/exchange/binance_futures.py`、`bot/exchange/binance_equity_spot.py`
- 执行调度层：`bot/crypto_runner.py`、`bot/runner.py`

### 4.2 四项靶向审查清单

| 审查维度 | 排查重点 |
|---|---|
| 1. 盲写设置接口 | 梳理全部 `POST` 配置类接口，检查是否存在未先 `GET` 查询当前状态就盲发 `POST` 的情况（如模式、杠杆、保证金、开关类参数） |
| 2. 加密多仓并发 + 联合保证金 | 检查在 `2~3` 槽并存、已有 `Algo` 止损/止盈挂单、开启 `multiAssetsMargin=True`（持有 `BFUSD`/`LDUSDT`）时，移损改单、平仓撤单、批量平仓的错误码处理与幂等重试 |
| 3. 美股持仓与腾挪边界 | 检查在 `QQQ` 与卫星仓并存、卖 `QQQ` 腾现买卫星、部分成交、`15s` 客户端止损并发与清算空窗恢复时，是否存在币安现货/Funding 接口前置拦截隐患 |
| 4. 单测 Mock 掩盖区 | 检查 `bot/tests/` 中将适配器写方法整体 Mock 为空函数的用例，对真实调用链补齐契约级回归测试 |

### 4.3 明日启动指令（拉仓后直接发送）

> 已拉取最新 `main`，请按 `docs/live_write_api_selfcheck_plan_20261217.md` 第 4 节执行双线写接口（`POST`/`DELETE`）只读靶向排雷自查：先盘点 `binance_futures.py`、`binance_equity_spot.py` 及调用链路输出风险清单表格，先不要直接改代码，等我确认后再定修复项。
