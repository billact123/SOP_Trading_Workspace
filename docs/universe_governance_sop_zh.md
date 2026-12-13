# SOP 观察池月度 / 季度 / 年度治理与态势感知操作手册

> **核心原则**：**“低换手、量化为主、态势感知软参考、持仓只进不强砍”**。  
> 第五轮独立审计已经证实：高频自动换池会严重劣化收益；因此观察池更新必须由只读筛选程序 [universe_screener.py](file:///c:/Users/billl/.gemini/antigravity/worktrees/SOP_Trading_Workspace/SOP_Trading_Workspace-fork-20261210-2140-eb7ef054/bot/tools/universe_screener.py) 定期生成体检报告，**最终增删由人工 10 分钟拍板执行**。

---

## 一、30 秒治理节奏速查表

| 频率 | 耗时 | 美股 34 池动作 | 加密 6 币动作 | 单次变动上限 |
| :--- | :---: | :--- | :--- | :---: |
| **每月（1号复盘）** | 5 分钟 | **只体检不换血**：跑只读筛选看点差/成交额/是否沦为低波僵尸 | **不换池**：核对 `/monthly` 止损滑点是否 `> 30bp` | `0` 只 |
| **每季（财报季后）** | 15 分钟 | **小幅优胜劣汰**：更新态势感知备忘 → 跑筛选程序 → 淘汰 `🔴` 并补入 `🌟` 高分龙头 | 仅当某币连续 1 季跌出永续前 20 或出现暴雷风险时才微调 | 美股 `≤ 3–5` 只<br>加密 `0–1` 只 |
| **每年（年末结构检）** | 30 分钟 | 复盘全年标的盈利归因，约束单一行业（如半导体）占比 `≤ 35%` | 复核币安永续流动性前 15，确保 6 币稳居主流高流动性梯队 | 美股 `≤ 8` 只<br>加密 `≤ 1–2` 只 |

---

## 二、量化准入 / 淘汰硬标准（与现网 `ef3b079` 严格对齐）

### 2.1 美股正股（`universe_34.yaml`）
- **🔴 硬淘汰红线（满足任意一条即建议移出，态势感知加分不可豁免）**：
  1. 币安普通美股现货 `equity_spot` 已下架或暂停交易；
  2. 币安 24H 成交额持续 `< $3M`；
  3. **连续 2 季低波僵尸**：126 日 `ATR14/Close` 中位数 `< 2.0%`（长期过不了策略 `2.5%` 波动盾，纯占坑）；
  4. **长期弱势熊途**：近 126 日中 `≥ 70%` 交易日位于 `EMA200` 下方且 `RS126` 跑输 `SPY` 超过 `-15%`。
- **🟡 黄牌观察**：63 日 `ATR%` 中位数 `< 2.5%`、跌破 `EMA200`、`RS63` 跑输 `SPY` 超 `-10%` 或盘口点差 `> 0.25%`。
- **🌟 池外纳入标准**：币安现货在架（`24H ≥ $5M`、点差 `≤ 0.25%`）、美股日均成交额 `≥ $100M`、63 日 `ATR% ≥ 2.5%`、站上 `EMA200` 且 `RS63 > 0`、`RS126 > 0`，并优先补足非超配行业。
- **💯 27 年实证总冠军 `S7` 横截面排位评分体系 + “进 20 出 45”留任缓冲区 + 币安流动性双把关**：全市场按横截面排位百分位计算总分（`126` 日成交额中位数 `35%` + `126` 日波动率弹性 `25%` + `126` 日相对标普超额强弱 `25%` + 趋势平滑度 `15%`），并在 `live` 模式下自动同步 **SEC 官方公开季度财报** 作为「基本面加速器」软加减分（营收/利润同比增速 + 毛利率 + 自由现金流，硬封顶 `-4 ~ +8` 分）与 **币安美股实时盘口点差**（`/sapi/v1/equity/market/quote`，实测点差 `> 0.25%` 立即降黄牌/禁入且扣 `4` 分；加密端同步 24H 成交额与盘口点差）；**留任缓冲区**：现网池内 `🟡 黄牌` 只要仍稳居全盘前 `45` 名即标 `🛡️ 缓冲留任` 不折腾换出，跌出前 `45` 名才进候选替换队列；替补优先从冲进全盘前 `20` 名（`🚀 冲进前20`）的新龙头中匹配；同时报告新增「**8 大行业主线轮动温度计**」实时感知行业景气度切换。

### 2.2 加密 6 币（`crypto_universe_6.yaml`）
- **铁律**：绝不盲目扩池或塞入高波动低流动性山寨币。仅监控 24H 成交额是否跌破 `$20M` 或点差超过 `0.20%`。

---

## 三、财报 / 时政 / 热点态势感知的正确用法

1. 复制 [universe_awareness.example.yaml](file:///c:/Users/billl/.gemini/antigravity/worktrees/SOP_Trading_Workspace/SOP_Trading_Workspace-fork-20261210-2140-eb7ef054/bot/config/universe_awareness.example.yaml) 为 `bot/config/universe_awareness.yaml`（本地维护）。
2. 每季按真实宏观环境填写：
   - **主题景气度（`themes`）**：如 `AI 算力`、`电网能源`、`政策关税/出口限制承压` 等（每项 `-6 ~ +6` 分）；
   - **个股财报/事件（`stock_notes`）**：记录近期财报超预期加速或基本面承压情况（每项 `-6 ~ +6` 分）。
3. **绝对红线**：
   - 程序已将态势感知总加减分**硬封顶在 `±10 分`**（占 100 分体系的极小权重），且**不能覆盖量化硬淘汰红线**；
   - **严禁**把财报日避雷或政策新闻做成机器人每日交易硬开关（历史 1,092 条 SEC 财报实证已证明为 `No-Go`）。

---

## 四、一键运行全盘筛选体检命令（支持手机 Telegram `/screen` 与命令行 3 档 `--scope`）

- **手机端 Telegram 远程只读体检**：直接给美股机器人发送 `/screen`（默认 `binance_all`，34 池+币安全量在架美股+加密 6 核）、`/screen all`（标普 500 + 纳指 100 全盘）或 `/screen fast`（仅观察池+备选快速体检）；后台线程异步执行，**绝不阻塞 15s 实时止损守护**，完成后自动推送紧凑中文摘要卡片。
- `--scope binance_all`（`live` 默认）：自动拉取**币安 `/sapi/v1/equity/market/exchangeInfo` 全部在架美股**，并与「标普 500 + 纳指 100 + `extra_us_candidates` 精选备选」取交集（约 ~500 只高流动性在架龙头，100% 实盘可落地；若遇 SpaceX / Anthropic 等尚未进标普 500 的超级新 IPO，只需在币安上架后加入 `extra_us_candidates` 即可自动追踪，待其上市满 `≥ 210` 个交易日且量化达标即可入选）；
- `--scope us_broad`（美股全盘海选）：自动拉取**标普 500 + 纳指 100 + 币安全量美股（~520+ 只）**，带 24H 本地日线缓存；币安暂未上架的强势股会单独归入 `🔭 全盘强势（币安暂未上架）` 追踪榜，绝不混入可替换名单；
- `--scope watchlist`：仅扫现网 34 池 + 备选，适合每月 5 分钟快速体检。

```powershell
# 1. 季度美股全盘海选（S&P 500 + 纳指 100 + 币安上架交叉标注，带 24H 本地缓存）
bot\.venv\Scripts\python.exe -m bot.tools.universe_screener --source live --scope us_broad --us-db bot/data/sop_bot.db --out docs/reports/universe_review_broad.md

# 2. 币安全量在架美股海选（仅看币安可立即交易的新增美股 + 持仓锁）
bot\.venv\Scripts\python.exe -m bot.tools.universe_screener --source live --scope binance_all --us-db bot/data/sop_bot.db --out docs/reports/universe_review_binance.md --notify

# 3. 本地离线快速全量体检（使用本地历史库，秒出报告）
bot\.venv\Scripts\python.exe -m bot.tools.universe_screener --source offline --scope us_broad --out docs/reports/universe_review.md
```

---

## 五、批准换池后的 5 步无损上线闭环

> **🔴 持仓保护红线**：若被淘汰标的当前在 `bot/data/sop_bot.db` 中仍有 `OPEN` 持仓，**绝对不要手动删库或市价强砍老仓**！

1. **改配置**：编辑 [universe_34.yaml](file:///c:/Users/billl/.gemini/antigravity/worktrees/SOP_Trading_Workspace/SOP_Trading_Workspace-fork-20261210-2140-eb7ef054/bot/config/universe_34.yaml)（`QQQUSDT` / `SPYUSDT` 永久保留；若淘汰标的仍在持仓中，先保留至其追踪止损自然平仓后再删行，或确认空仓后直接替换）。
2. **同步 TradingView 观察池**：在 TradingView 左侧把自定义观察列表 `SOP 美股v4` 同步调整为相同的 34 只标的。
3. **重建 `[v4美股]` 预警**：在 `测试版4`（`Autosave = OFF`）删除旧的 `[v4美股]` 观察列表预警并按 `SOP 美股v4` 重建，刷新页面不保存布局。
4. **提交并推送 Git**：`git commit` 并 `git push origin main`。
5. **东京 VPS 生效**：在东京 VPS 执行 `git pull --ff-only origin main` 后重启美股容器：`sudo docker compose -f bot/deploy/docker-compose.yml restart sop-us-v4-bot`。

---

## 六、季度观察池变更审计日志

| 季度 | 换出标的 | 换出原因（量化/态势） | 换入标的 | 换入依据（ATR% / RS / 行业 / 流动性） | 生效日期 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `2026-Q4` | `ORCL` | 长期弱势熊途（37.1分，RS126=-50.5%） | `CRWD` | 83.9分，ATR%=5.34%，RS63=+22.3%，软件与网络安全 | `2026-12-11` |
| `2026-Q4` | `BABA` | 长期弱势熊途（39.9分，RS126=-24.0%） | `PDD` | 73.0分，平滑43，ATR%=2.60%，夜盘点差0.253%，消费与零售 | `2026-12-11` |
| `2026-Q4` | `COST` | 连续2季低波僵尸（126日ATR%=1.83%） | `CCL` | 82.8分，平滑61，ATR%=3.49%，RS63=+37.0%，消费与零售 | `2026-12-11` |
| `2026-Q4` | `BRK-B` | 连续2季低波僵尸（126日ATR%=1.38%） | `RKT` | 75.1分，平滑35，ATR%=4.79%，RS63=+21.3%，金融与投行 | `2026-12-11` |
| `2026-Q4` | `INTC` | 全池垫底（36.3分，RS126=-46.1%）且压降半导体占比至 `32.1% ≤ 35%` | `MRNA` | 90.9分，平滑54，ATR%=7.72%，RS63=+87.6%，医药与医疗 | `2026-12-11` |
