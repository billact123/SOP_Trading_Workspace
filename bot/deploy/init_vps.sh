#!/usr/bin/env bash
# SOP_US_v4 海外轻量云 VPS（阿里云/腾讯云 东京或新加坡 · Ubuntu 24.04）一键初始化脚本
# 用法: chmod +x bot/deploy/init_vps.sh && sudo bash bot/deploy/init_vps.sh
set -euo pipefail

echo "=== [1/6] 配置 2GB Swap 防内存溢出 ==="
if [ ! -f /swapfile ]; then
  fallocate -l 2G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

echo "=== [2/6] 安装 Docker 与 Docker Compose 插件 ==="
apt-get update -y
apt-get install -y ca-certificates curl gnupg ufw sqlite3
if ! command -v docker >/dev/null 2>&1; then
  curl -fsSL https://get.docker.com | sh
fi
systemctl enable docker
systemctl start docker

echo "=== [3/6] 配置 UFW 防火墙（仅放行 SSH 22；看板已改绑 127.0.0.1，请通过 SSH 隧道/Tailscale/Caddy HTTPS 访问） ==="
ufw allow 22/tcp
ufw --force enable

echo "=== [4/6] 初始化安全配置文件模板（chmod 600） ==="
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
mkdir -p "${REPO_ROOT}/bot/data/backups" "${REPO_ROOT}/bot/logs" "${REPO_ROOT}/bot/data_crypto/backups" "${REPO_ROOT}/bot/logs_crypto"
chown -R 10001:10001 "${REPO_ROOT}/bot/data" "${REPO_ROOT}/bot/logs" "${REPO_ROOT}/bot/data_crypto" "${REPO_ROOT}/bot/logs_crypto"

if [ ! -f "${REPO_ROOT}/bot/config/settings.yaml" ]; then
  cp "${REPO_ROOT}/bot/config/settings.example.yaml" "${REPO_ROOT}/bot/config/settings.yaml"
  sed -i 's|proxy_url: "http://127.0.0.1:7897"|proxy_url: ""|' "${REPO_ROOT}/bot/config/settings.yaml"
fi

if [ ! -f "${REPO_ROOT}/bot/.env" ]; then
  cat > "${REPO_ROOT}/bot/.env" <<'EOF'
BINANCE_API_KEY=请填入币安独立子账号API_KEY
BINANCE_API_SECRET=请填入币安独立子账号API_SECRET
TWELVEDATA_API_KEY=请填入免费TwelveData_API_Key
TELEGRAM_BOT_TOKEN=请填入你的Telegram_Bot_Token
TELEGRAM_CHAT_ID=请填入你的Telegram_Chat_ID
TELEGRAM_ALLOWED_USER_IDS=请填入你的Telegram数字User_ID
EOF
  chmod 600 "${REPO_ROOT}/bot/.env"
fi

if [ ! -f "${REPO_ROOT}/bot/.env.web" ]; then
  cat > "${REPO_ROOT}/bot/.env.web" <<'EOF'
WEB_DASHBOARD_USER=admin
WEB_DASHBOARD_PASS=请改为至少12位强密码
WEB_DASHBOARD_HOST=127.0.0.1
WEB_DASHBOARD_PORT=8080
SOP_DB_PATH=bot/data/sop_bot.db
SOP_LOG_DIR=bot/logs
EOF
  chmod 600 "${REPO_ROOT}/bot/.env.web"
fi

echo "=== [5/6] 配置每日 SQLite 自动热备份（同时覆盖美股库与加密库，保留 14 天） ==="
CRON_US="15 5 * * * [ -f ${REPO_ROOT}/bot/data/sop_bot.db ] && sqlite3 ${REPO_ROOT}/bot/data/sop_bot.db \".backup '${REPO_ROOT}/bot/data/backups/sop_bot_\$(date +\\%Y\\%m\\%d).db'\" && find ${REPO_ROOT}/bot/data/backups -name 'sop_bot_*.db' -mtime +14 -delete"
CRON_CR="20 5 * * * [ -f ${REPO_ROOT}/bot/data_crypto/sop_crypto.db ] && sqlite3 ${REPO_ROOT}/bot/data_crypto/sop_crypto.db \".backup '${REPO_ROOT}/bot/data_crypto/backups/sop_crypto_\$(date +\\%Y\\%m\\%d).db'\" && find ${REPO_ROOT}/bot/data_crypto/backups -name 'sop_crypto_*.db' -mtime +14 -delete"
(crontab -l 2>/dev/null | grep -v "sop_bot_" | grep -v "sop_crypto_"; echo "${CRON_US}"; echo "${CRON_CR}") | crontab -

echo "=== [6/6] 输出本机固定公网 IP（请复制到币安 API IP 白名单） ==="
PUB_IP="$(curl -s https://api.ipify.org || echo '获取失败请手动查询')"
echo "✅ 初始化完成！本机公网 IP: ${PUB_IP}"
echo "下一步："
echo "  1) 编辑 ${REPO_ROOT}/bot/.env、${REPO_ROOT}/bot/.env.web（以及加密线 bot/.env.crypto）填入密钥与看板强密码"
echo "  2) 美股线：cd ${REPO_ROOT}/bot/deploy && docker compose run --rm sop-us-v4-bot python -m bot.runner --job inspect_equity && docker compose up -d --build"
echo "  3) 加密线：cd ${REPO_ROOT}/bot/deploy && docker compose --env-file ../.env.crypto -f docker-compose.crypto.yml up -d --build"
echo "  4) 看板仅绑定 127.0.0.1:8080 / 127.0.0.1:8081，请使用 ssh -L 8080:127.0.0.1:8080 -L 8081:127.0.0.1:8081 本地安全访问"
