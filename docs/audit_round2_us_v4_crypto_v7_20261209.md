# 2026-12-09 第二轮全面审查报告（针对今日 P0–P3 整改 + Algo API + 3A/3B 闭环后的代码）

- 审查范围：`git b8c51fe..HEAD`（`9eda60d` → `5803348`，26 个 bot 文件，+2890/−470 行）
- 基线：`git pull origin main` → Already up to date；单测 **67/67 通过**（沙箱内 3 个 Web 测试因禁止绑定本地端口失败，非代码问题，解除沙箱后全部通过）
- 方法：主审逐行审美股线（`runner.py` / `binance_equity_spot.py` / `strategy_us_v3b.py` / `portfolio.py` / `paper_broker.py` / `capital_ledger.py`），并行 2 个只读子审计分别审加密线（`crypto_runner.py` / `binance_futures.py` / `strategy_crypto_v7.py`）与账本/存储/Telegram/看板/Docker；所有 P0/P1 项均已由主审回到源码二次核对
- 密钥核查：`settings.yaml` / `.env*` / `crypto_settings.yaml` 从未进入 git 历史，`.dockerignore` 生效 ✅

> [!CAUTION]
> 发现 **1 个 P0**（实盘首启 48h 内必触发假回撤 → 熔断锁存 + 清零 QQQ）。在修复前**严禁**把任一 VPS 从 `paper` 切到 `semi_auto/live`，也严禁 `--reset-ledger`。

---

## 一、P0（上实盘必炸）

| 编号 | 位置 | 问题 | 后果 | 修复建议 |
|---|---|---|---|---|
| P0-1 | [capital_ledger.py](file:///d:/WORKING/SOP_Trading_Workspace/bot/core/capital_ledger.py#L62-L119) + [state_db.py](file:///d:/WORKING/SOP_Trading_Workspace/bot/storage/state_db.py#L273-L303) | 首次建账 `ensure_nav_initialized` 用当前净值（已含刚入金）作为份额，`last_sync_ms=now`；同一次调用又按 `now-48h` 回看拉取同一笔入金，库里无记录 → 再次份额化。`eq_before = cur_eq − D` 趋近 0 → `nav_before` 极小或回退 1.0 → 份额暴增 | 例：全新账户入金 1 万 → 份额 2 万、NAV 0.5、回撤 50% → 看门狗锁存熔断并按 `breaker_core_target_mult=0.0` **市价清零 QQQ**；加密线同样锁存。触发条件就是正常上线流程（入金后 48h 内首次 live 启动 / 任何 `--reset-ledger`） | 建账时把 `ts ≤ 建账时刻` 的流水全部以 `shares_delta=0`、备注 `BASELINE` 入库（或记录 `nav_init_ms` 并跳过更早流水）；补一条“首同步窗口内有入金”的单测 |

---

## 二、P1（可导致裸仓 / 误熔断 / 账本错乱）

### 2.1 美股线（主审发现）

| 编号 | 位置 | 问题 | 后果 | 修复建议 |
|---|---|---|---|---|
| U-1 | [runner.py](file:///d:/WORKING/SOP_Trading_Workspace/bot/runner.py#L696-L702) | 收盘追踪移损返回 `TRAIL_BREACHED_CLOSE` 但平仓**失败/零成交**时，直接 `mark_position_closed` | 16:05 ET 走延长时段激进限价，未成交很常见 → 本地删仓、股票仍在 → **客户端止损守护不再保护该仓**，只剩每 15 分钟孤儿告警 | 失败分支保持 OPEN 并把 `cur_sl` 更新为新止损，交给 15 秒守护继续平；绝不在未成交时删仓 |
| U-2 | [binance_equity_spot.py](file:///d:/WORKING/SOP_Trading_Workspace/bot/exchange/binance_equity_spot.py#L221-L243) | `_fetch_wallet_rows` 只在**两个钱包都失败**时才抛错；资金钱包单独失败时照常返回 | 现金都在资金钱包（Funding）→ 净值瞬间少掉现金部分 → **假回撤触发 35% 熔断 + 清零 QQQ**；持仓侧若连续 2 次缺失 → 看门狗按“已平仓”估算落库并删仓 → 裸仓 | 快照/持仓两个接口任一失败就整体抛错（中止本轮），与 E3 的“异常中止防误判”原则一致 |
| U-3 | [runner.py](file:///d:/WORKING/SOP_Trading_Workspace/bot/runner.py#L822-L849) | 宏观深熊清零 QQQ 的条件是 `not is_paused()`；暂停时开盘任务在第 3 步提前返回，第 5 步 50% 降档减仓也不执行 | 人工 `/pause` 或熔断锁存期间，宏观转深熊**不会减仓 QQQ**（暂停本应只禁止买入，不该禁止降风险卖出） | 降风险卖出（深熊清零 / 降档减仓）不受暂停限制，只拦 `diff>0` 的买入 |
| U-4 | [runner.py](file:///d:/WORKING/SOP_Trading_Workspace/bot/runner.py#L633-L641) | 熔断联动清 QQQ 只在“首次锁存”时执行一次；若那次在休市/无报价时抛异常，此后 `breaker_latched=1` 不再重试；开盘任务只在**当下仍** `tripped` 时补执行（NAV 稍有回升即不执行） | 锁存后 QQQ 可能一直满仓持有，与“35% 熔断 + 同步清零 QQQ”的认证假设不一致 | 增加 `breaker_core_done` 状态，锁存期间每次开盘检查并补执行直到完成；联动卖出放在 try/except 中并告警 |
| U-5 | [binance_equity_spot.py](file:///d:/WORKING/SOP_Trading_Workspace/bot/exchange/binance_equity_spot.py#L550-L636) | 下单后 `_poll_order_detail` 若 3.5s 内一直 `486218` 查不到，返回 `filled=0`；撤单后只再查 0.8s | 实测成交仅 4–5ms，但索引是异步的 → 可能已成交却判为未成交 → 第二档**重复买入**或整笔变成未登记的孤儿仓（无止损守护） | 查不到时延长轮询（≥10s，history 回退）；仍未知时以“钱包持仓差额”为准登记；第二档前先用钱包核对 |
| U-6 | [runner.py](file:///d:/WORKING/SOP_Trading_Workspace/bot/runner.py#L650-L1161) | 只有看门狗/止损守护持有 `_op_lock`；`run_post_close` / `run_market_open` / `flatten_all_positions` / Telegram 处理都**不加锁**，而 APScheduler 是 10 线程池，与 15 秒守护并发 | 同一仓位可能被两线程同时平仓；用旧对象 `upsert_position` 会把刚 CLOSED 的仓位**覆写回 OPEN**（`ON CONFLICT` 覆盖 status）→ 之后看门狗再记一笔估算平仓，盈亏重复计入 | 四个入口统一 `with self._op_lock`；`upsert_position` 禁止 CLOSED→OPEN（`WHERE positions.status='OPEN'`） |
| U-7 | [runner.py](file:///d:/WORKING/SOP_Trading_Workspace/bot/runner.py#L437-L450) | 15 秒守护每次都拉 `exchangeInfo`，报价异常直接 `continue`，任何连续失败都**无 Telegram 告警** | 接口长时间故障时止损守护形同失效，却无人知晓 | 合约规格缓存（如 1 小时）；连续 N 次（如 20 次 ≈ 5 分钟）失败推送告警；写心跳键供健康检查 |

### 2.2 加密线（子审计发现，主审已核对 C-1、C-4）

| 编号 | 位置 | 问题 | 后果 | 修复建议 |
|---|---|---|---|---|
| C-1 | [binance_futures.py](file:///d:/WORKING/SOP_Trading_Workspace/bot/exchange/binance_futures.py#L794-L850) | `close_position_protective` **先** `cancel_all_orders`（连 Algo 止损/止盈一起撤），**再**发 IOC/市价平仓；平仓请求抛错时函数内无捕获 | 网络/429/5xx 时仓位留在场上且已无止损，最长裸奔 15 分钟；`flatten_all` 循环无 try，一只失败会中断其余已被撤单的币 | 先发 `reduceOnly` 平仓，成交后再撤残余挂单；或失败时按 `cur_sl` 立即补挂；`flatten_all` 逐币 try |
| C-2 | [binance_futures.py](file:///d:/WORKING/SOP_Trading_Workspace/bot/exchange/binance_futures.py#L139-L154) / L668-675 | 开仓写请求超时后 `_query_order_by_cid` 把“订单不存在 -2013”和“查询失败”都返回 None → 判定未成交 | 迟到成交的仓位无止损、不落库，之后被看门狗当孤儿接管，只给通用 ±3% 止损，策略止损/止盈丢失 | 3–5 次 / 约 3 秒重试并区分两种情况；仍未知时用 positionRisk 前后差额挂止损 |
| C-3 | [binance_futures.py](file:///d:/WORKING/SOP_Trading_Workspace/bot/exchange/binance_futures.py#L705-L707) | 止损 3 次失败后的 `_emergency_market_flatten` 自身无异常处理 | 抛错会中断整个 4H 周期，留下裸仓且无记录 | try + 短重试 + 严重告警 + 写 ORPHAN 记录交给看门狗 |
| C-4 | [crypto_runner.py](file:///d:/WORKING/SOP_Trading_Workspace/bot/crypto_runner.py#L539-L542) | 追踪止损击穿平仓分支不检查 `res.success / filled_qty / is_partial`，一律按 `pos.qty` 记账并删仓（E4 修复漏了这条路径） | 部分成交时剩余仓位已无止损，本地也已删除 | 复用美股的 `_apply_close_fill_to_position` 逻辑 |
| C-5 | [crypto_runner.py](file:///d:/WORKING/SOP_Trading_Workspace/bot/crypto_runner.py#L216) / L731 | `/flatten` 与模拟盘止盈止损守护不持 `_op_lock`，与 4H 周期并发；追踪分支用旧对象 upsert 会把已平仓位复活 | `/flatten` 完成后 4H 周期仍可能开新仓；盈亏重复记账 | 同 U-6 |

### 2.3 账本 / 存储 / 部署（子审计发现）

| 编号 | 位置 | 问题 | 后果 | 修复建议 |
|---|---|---|---|---|
| L-1 | [capital_ledger.py](file:///d:/WORKING/SOP_Trading_Workspace/bot/core/capital_ledger.py#L66-L215) | “单事务原子 NAV”只把**写入**放进事务；读份额和 `has_capital_flow` 去重都在事务外，多线程并发会丢失份额增量 | 提现被当作亏损（可能触发熔断），入金被当作盈利 | 整个 `sync_capital_and_nav` / `apply_manual_capital_flow` 持有进程级锁 |
| L-2 | [binance_equity_spot.py](file:///d:/WORKING/SOP_Trading_Workspace/bot/exchange/binance_equity_spot.py#L396-L456) | 只抓 `status=1` 的充值和 `status=6`（已完成）的提现；快照在拉流水**之前**取；拉取异常只打 `debug` 日志 | 余额先变、流水后到：大额提现在途期间显示为亏损（≥35% 即熔断）；大额入金先抬高 `peak_nav` | 提现按 applyTime 纳入在途状态，充值纳入 status 6；先拉流水再快照；异常提升为 WARNING（Binance 状态码语义需实测确认） |
| L-3 | [capital_ledger.py](file:///d:/WORKING/SOP_Trading_Workspace/bot/core/capital_ledger.py#L266-L343) | `MANUAL` 去重只单向（官方流水晚于手动登记时才跳过），且窗口是 24h，不是 48h | 官方流水已自动入账后再发 `/deposit` → 重复份额化 → NAV 下跌约 D/E | 实盘下发现相似官方流水时拒绝手动登记；MANUAL 与官方流水一对一绑定；窗口与 48h 回看一致 |
| L-4 | [state_db.py](file:///d:/WORKING/SOP_Trading_Workspace/bot/storage/state_db.py#L396-L421) | `semi_auto → live`（同一真实账户）也被判为身份变更，强制 `--reset-ledger`；reset 会 `DELETE` 持仓/流水/快照，备份失败也被 `except: pass` 吞掉 | 按 `paper → semi_auto → live` 灰度上线时，真实持仓（含 QQQ）元数据全部丢失并变成孤儿 | `{semi_auto, live}` 视为同一账本身份；有持仓时拒绝 reset；用 `sqlite3.backup()`，失败即中止 |
| L-5 | [dashboard.py](file:///d:/WORKING/SOP_Trading_Workspace/bot/web/dashboard.py#L41-L42) + compose `:ro` | WAL 数据库在 bot 空闲、`-wal/-shm` 被清理后，只读目录内无法再创建它们 → 看板 “unable to open database file”；`/health` 不读库，容器仍显示健康 | 看板间歇性空白 | 请到 VPS 实测；可选方案：bot 保持一个长连接 / 看板挂载改 rw + `mode=ro` / 定期导出只读副本；读库失败返回 503 |

---

## 三、P2（策略一致性 / 健壮性）

| 编号 | 位置 | 问题 | 修复建议 |
|---|---|---|---|
| U-8 | [strategy_us_v3b.py](file:///d:/WORKING/SOP_Trading_Workspace/bot/core/strategy_us_v3b.py#L209-L216) | **引擎 C 时间止损差一天**：回测为入场柱后第 k 根时 `k ≥ 10` 才平；实盘入场当日收盘也会 `increment_hold_days`，第 k 天判断时 `hold_days+1 = k+1`，**第 9 天就触发** | 判断改为 `pos.hold_days >= c_max_hold`（或入场当日不累加） |
| U-9 | 同上 L194-L208 | 引擎 A 入场当日收盘即上移追踪止损；回测只在 `i > 入场柱` 时才上移 → 实盘止损偏紧 | 加 `pos.entry_date != sig_date` 守卫，与 C 的改动一致 |
| U-10 | [runner.py](file:///d:/WORKING/SOP_Trading_Workspace/bot/runner.py#L1109-L1148) | `flatten_all_positions` 没有沿用 E4 的 `filled_qty/is_partial`，部分成交也删仓；也没有逐币 try | 复用 `_apply_close_fill_to_position` + 逐币 try |
| U-11 | [runner.py](file:///d:/WORKING/SOP_Trading_Workspace/bot/runner.py#L680-L708) | 追踪移损循环中任一只抛异常（如无报价）会中断整个 `post_close`：当天信号不落库、`last_post_close_date` 不写，只有重启自检才会补跑 | 逐只 try；失败时告警并继续 |
| C-6 | [crypto_runner.py](file:///d:/WORKING/SOP_Trading_Workspace/bot/crypto_runner.py) L591/L686 | **冷却期与回测不一致**：回测对每个产生信号的币都写 `last_sig`；实盘只在成功开仓时写 → 因满槽、流动性或算仓被拒的信号不进冷却，实盘会多做回测里不存在的交易 | 在槽位截断前，对所有原始信号写 `last_sig_map` |
| C-7 | `binance_futures.py` L471-517 / L580-606 | 止损重试每次生成新 `clientAlgoId`（超时后可能出现重复止损）；撤旧止损只捕获 `BinanceAPIError`，网络错误会让新止损成为“未跟踪的第二张” | 同一 clientAlgoId 复用 + 先查再重试；撤单 try 后仍返回成功并告警 |
| C-8 | `crypto_runner.py` L491 / L638-655 / L1136 | 看门狗异常直接中断 4H 周期；单个候选开仓异常会中断其余候选与状态保存；启动权限检查 `except RuntimeError: raise` 会把所有 SAPI 错误（-2015、-1021）当红线 → `unless-stopped` 下**崩溃重启循环** | 各段 try；为提现红线单独定义 `SecurityViolation` 异常 |
| C-9 | `crypto_runner.py` L300-308 | “连续 2 次确认平仓”在 :00 看门狗与 :00:15 周期内看门狗之间 15 秒即可满足；平仓成交只回看 2 小时 / 50 条 | 两次确认至少间隔 60 秒；用入场时间作为 `startTime` |
| L-6 | `telegram_bot.py` L191 | `TELEGRAM_ALLOWED_USER_IDS` 为空时白名单**放行所有人**（群聊下任何成员都可 `/flatten`、`/resume`）；`init_vps.sh` 模板未包含此变量 | 为空时默认只放行 `chat_id>0` 的私聊本人，否则拒绝控制类指令 |
| L-7 | `runner.py` L1418-1436 | Telegram offset 在整批处理完才保存，重启会重放；全新库（新 VPS / 新加密库）会执行 24h 内积压的旧 `/deposit`、`/resume` | 每条处理前先保存 offset；首启跳过积压；`/deposit` 用 `message_id` 做幂等键 |
| L-8 | `telegram_bot.py` L63-98 | 异步队列满（Telegram 宕机）后退化为调用线程**同步发送**（每条最多 3 次重试、2/4/8 秒退避 + 10 秒超时）→ 会拖慢 15 秒止损守护 | 队列满时丢弃最旧的非关键消息，交易线程永不同步发送 |
| L-9 | `state_db.py` L873-889 | 月报以“当月第一张快照”为起点，跨月边界的流水和盈亏会归错月份 | 起点改为上月最后一张快照 |
| L-10 | Dockerfile / init_vps.sh | 改为非 root `10001` 后，旧 root 属主的数据文件需要重新 `chown`，升级手册未写明 | 升级手册加 chown 步骤，或在 entrypoint 检测并直接报错 |

## 四、P3（优化项）

- 美股 `market_open` 调用 `compute_order_plan` 时 `capital_cap_usdt` 缺省值是 1000，其他地方是 0，键缺失时口径不一致（[runner.py L918](file:///d:/WORKING/SOP_Trading_Workspace/bot/runner.py#L918)）
- 美股现货 `get_account_snapshot` 在周末/休市无报价时会抛错 → 整个周末 NAV 快照都跳过（需实测 `/equity/market/quote` 休市时的返回）
- 美股现货 `_signed_request` 遇网络异常会重试 POST 下单（同一 clientOrderId）；需确认币安会对重复 clientOrderId 去重，否则可能重复下单
- 加密 yaml 中 `bb_len / rsi_len / dc_len` 没有被读取（代码写死为 20/7/40）；`recv_window`、`use_algo_conditional` 无法通过 yaml 配置；启动时未主动对时
- 加密 `_fmt` 价格统一向下取整，空单止损会紧 1 个 tick（影响可忽略）
- 加密看板日志匹配 `sop_bot_*.log`，加密日志实际叫 `sop_crypto_*.log`，日志面板永远为空
- `/api/overview` 返回全部 `bot_state`，包含待确认的 resume/flatten token（风险低）
- Docker 健康检查只判断目录是否存在，调度器卡死检测不到 → 建议加调度器心跳
- `requirements.txt` 只锁定顶层依赖；生产镜像中带有 pytest
- `trade_history` / `execution_fills` 没有幂等键

## 五、已核对确认正确的部分（今日整改有效）

- Algo 条件单参数（`algoType=CONDITIONAL`、`triggerPrice`、`reduceOnly`、`clientAlgoId ≤32`）、撤单 `DELETE /fapi/v1/algoOrder` 只传 algoId、`cancel_all` 同时撤普通单与 Algo 单 ✅
- 看门狗的挂单检测已合并 `openAlgoOrders`，不会重复补挂止损 ✅
- 移损顺序是先挂新止损、再撤旧止损；多空方向、追踪止损公式与回测对齐 ✅
- 开仓部分成交时，止损/止盈用 `filled_qty`；`floor_to_step` 用 Decimal 向下取整 ✅
- 4H 只用已收盘 K 线、日线严格因果、周末禁开仓与 4 根冷却计算公式与回测一致 ✅
- 美股 Yahoo 日线已剔除未收盘柱 ✅；看板全部 `html.escape`，无 XSS/注入 ✅
- 熔断锁存 + `/resume` 5 分钟令牌 + 峰值重锚；半自动审批在暂停时拒绝 ✅

## 六、建议修复顺序

1. **P0-1**（建账基线流水）→ 上线前必须修复并补测试
2. **U-1 / U-2 / C-1 / C-4**（四条直接导致裸仓的路径）
3. **U-6 / C-5 + 禁止 CLOSED→OPEN**（加锁与防复活）
4. **L-1 / L-2 / L-3 / L-4**（账本并发、在途流水、手动去重、semi_auto→live 身份）
5. **U-3 / U-4 / U-5 / U-7 / C-2 / C-3**
6. P2 一致性项（**U-8 引擎 C 差一天、C-6 冷却**会直接影响实盘与回测的一致性，建议与第 5 步一起做）
