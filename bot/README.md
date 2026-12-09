# `SOP_US_v4` 币安美股核卫全自动交易机器人运维手册（`B 1.5%` 档）

## 1. 快速命令（本地虚拟环境 / Docker）

```powershell
# 1) 运行全量自动化测试（含 V3B & V4 10 年 37 标的 0.00% 回归验算 + 风控边界 + Telegram/Web 单测）
bot\.venv\Scripts\python.exe -m pytest bot/tests -v

# 2) 阶段 0：只读核查币安 34 只美股永续实时精度、成交额、价差与 1,000U 兼容性
bot\.venv\Scripts\python.exe -m bot.runner --job inspect_binance

# 3) 阶段 1：纸面模拟单次演练（收盘扫描 / 次日开盘 / 看门狗）
bot\.venv\Scripts\python.exe -m bot.runner --mode paper --job post_close --dry-run
bot\.venv\Scripts\python.exe -m bot.runner --mode paper --job market_open --dry-run
bot\.venv\Scripts\python.exe -m bot.runner --mode paper --job watchdog

# 4) 启动 7x24H 常驻守护进程（美东 16:05 / 09:32 / 15m看门狗 / 5s Telegram 双向轮询）
bot\.venv\Scripts\python.exe -m bot.runner --mode paper --daemon
```

## 2. 密钥配置（严禁提交 Git）

- `bot/.env`（美股主交易容器专用）：`BINANCE_API_KEY`、`BINANCE_API_SECRET`、`TELEGRAM_BOT_TOKEN`、`TELEGRAM_CHAT_ID`、`TELEGRAM_ALLOWED_USER_IDS`
- `bot/.env.crypto`（加密主交易容器专用）：`BINANCE_CRYPTO_API_KEY`、`BINANCE_CRYPTO_API_SECRET`、`TELEGRAM_CRYPTO_BOT_TOKEN`、`TELEGRAM_CRYPTO_CHAT_ID`、`TELEGRAM_ALLOWED_USER_IDS`
- `bot/.env.web`（物理隔离只读 Web 看板容器专用，**不含币安密钥**）：`WEB_DASHBOARD_USER`、`WEB_DASHBOARD_PASS`（至少 6 位强密码且禁止使用默认占位符，绑定 `127.0.0.1:8080` / `127.0.0.1:8081`）

## 3. 海外 Linux VPS 一键部署

完整保姆级选购、币安子账号 IP 白名单配置与灰度上线清单请见 [cloud_vps_deployment_guide_20261206.md](file:///c:/Users/billl/.gemini/antigravity/scratch/SOP_Trading_Workspace/docs/cloud_vps_deployment_guide_20261206.md)。

```bash
chmod +x bot/deploy/init_vps.sh && sudo bash bot/deploy/init_vps.sh
cd bot/deploy && docker compose up -d --build
# 加密双引擎容器需显式传入 --env-file ../.env.crypto：
docker compose --env-file ../.env.crypto -f docker-compose.crypto.yml up -d --build
# 本地通过 SSH 隧道安全打开只读看板（公网 UFW 8080/8081 默认关闭）：
# ssh -N -L 8080:127.0.0.1:8080 -L 8081:127.0.0.1:8081 <user>@<VPS_IP>
```


## 4. 东京 VPS 日常热更新标准脚本

> ⚠️ **注意**：因 `bot/data/` 同时存放 `calendar_us.py` 等源码与 `10001:10001` 容器数据卷，更新前须先用 `sudo sqlite3` 热备并临时切回当前用户属主再拉取；此外美股与加密 Compose 共用 `bot/deploy` 目录，**严禁携带 `--remove-orphans`**，以免误停另一侧容器。

```bash
cd ~/SOP_Trading_Workspace
TS=$(date +%Y%m%d_%H%M%S)
sudo mkdir -p bot/data/backups bot/data_crypto/backups
[ -f bot/data/sop_bot.db ] && sudo sqlite3 bot/data/sop_bot.db ".backup 'bot/data/backups/sop_bot_${TS}.db'"
[ -f bot/data_crypto/sop_crypto.db ] && sudo sqlite3 bot/data_crypto/sop_crypto.db ".backup 'bot/data_crypto/backups/sop_crypto_${TS}.db'"
sudo chown -R "$(id -u):$(id -g)" bot/data
git pull --ff-only origin main
sudo chown -R 10001:10001 bot/data bot/logs bot/data_crypto bot/logs_crypto
cd bot/deploy
sudo docker compose up -d --build
sudo docker compose --env-file ../.env.crypto -f docker-compose.crypto.yml up -d --build
```
