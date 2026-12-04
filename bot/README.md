# SOP_US_v3B 币安美股永续 24H 全自动交易机器人运维手册

## 1. 快速命令（Windows 本地虚拟环境）

```powershell
# 1) 运行全量自动化测试（含 10 年 37 标的 0.00% 回归验算 + 风控边界 + 故障注入）
bot\.venv\Scripts\python.exe -m pytest bot/tests -v

# 2) 阶段 0：只读核查币安 34 只美股永续实时精度、成交额、价差与 1,000U 兼容性
bot\.venv\Scripts\python.exe -m bot.runner --job inspect_binance

# 3) 阶段 1：纸面模拟单次演练（收盘扫描 / 次日开盘 / 看门狗）
bot\.venv\Scripts\python.exe -m bot.runner --mode paper --job post_close --dry-run
bot\.venv\Scripts\python.exe -m bot.runner --mode paper --job market_open --dry-run
bot\.venv\Scripts\python.exe -m bot.runner --mode paper --job watchdog

# 4) 启动 7x24H 常驻守护进程（按美东时间 16:05 / 09:32 / 每15分钟自动运行）
bot\.venv\Scripts\python.exe -m bot.runner --mode paper --daemon
```

## 2. 密钥配置（`bot/.env`，严禁提交 Git）

```env
BINANCE_API_KEY=你的币安独立子账号API_KEY
BINANCE_API_SECRET=你的币安独立子账号API_SECRET
TELEGRAM_BOT_TOKEN=你的Telegram_Bot_Token
TELEGRAM_CHAT_ID=你的个人Telegram_Chat_ID
```

## 3. 币安独立子账号安全红线
1. 仅开启「允许读取」+「允许合约交易」，**严禁勾选提现、万向划转、杠杆借贷**。
2. 迁至海外 Linux VPS（东京/新加坡）后，**必须绑定服务器固定公网 IP 白名单**。
3. 合约账户统一设为：**单向持仓 (`One-way Mode`) + 全仓 (`CROSSED`) + 5x 预设杠杆**（真实总风险由代码层锁死 `1R=1%` 与总名义杠杆 `≤ 2.5x`）。

## 4. 海外 Linux VPS Docker 一键部署（阶段 2 / 阶段 3）

```bash
cp bot/config/settings.example.yaml bot/config/settings.yaml
# 编辑 bot/config/settings.yaml：将 network.proxy_url 置空 ""，mode 改为 live（或 semi_auto），capital_cap_usdt 设为 1000.0（灰度）或 10000.0（正式）
chmod 600 bot/.env
cd bot/deploy && docker compose up -d --build
docker logs -f sop-us-v3b-bot
```
