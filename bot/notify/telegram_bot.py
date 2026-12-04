"""Telegram Bot 中文战报推送、异常告警与远程指令控制（支持半自动审批按钮）。"""

from __future__ import annotations

import logging
import os
from typing import Dict, List, Optional

import requests

logger = logging.getLogger(__name__)


class TelegramNotifier:
    """轻量 Telegram Bot HTTP 客户端（未配置 Token 时自动降级为本地日志输出）。"""

    def __init__(
        self,
        bot_token: Optional[str] = None,
        chat_id: Optional[str] = None,
        proxy_url: str = "",
        timeout_sec: int = 15,
    ) -> None:
        self.bot_token = bot_token if bot_token is not None else os.getenv("TELEGRAM_BOT_TOKEN", "")
        self.chat_id = str(chat_id if chat_id is not None else os.getenv("TELEGRAM_CHAT_ID", ""))
        self.timeout_sec = timeout_sec
        self.enabled = bool(self.bot_token and self.chat_id)

        self.session = requests.Session()
        if proxy_url:
            self.session.proxies = {"http": proxy_url, "https": proxy_url}

    def send_message(self, text: str, reply_markup: Optional[Dict] = None) -> bool:
        """推送中文战报或告警；未配置时打印日志保证本地演练不中断。"""
        if not self.enabled:
            logger.info("[Telegram 未配置，降级日志输出]\n%s", text)
            return False

        url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
        payload: Dict = {
            "chat_id": self.chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        try:
            resp = self.session.post(url, json=payload, timeout=self.timeout_sec)
            resp.raise_for_status()
            return True
        except Exception as exc:
            logger.error("Telegram 推送失败: %s", exc)
            return False

    def send_semi_auto_approval(self, sig_id: int, symbol: str, cn_name: str, engine: str, detail: str) -> bool:
        """发送半自动开仓确认卡片（内联按钮，30 分钟内点击生效）。"""
        markup = {
            "inline_keyboard": [
                [
                    {"text": "✅ 确认下单", "callback_data": f"APPROVE:{sig_id}"},
                    {"text": "❌ 跳过本单", "callback_data": f"REJECT:{sig_id}"},
                ]
            ]
        }
        text = (
            f"🔔 <b>[半自动审批] {symbol} ({cn_name}) · 引擎 {engine}</b>\n"
            f"{detail}\n"
            f"请在 30 分钟内点击下方按钮确认，超时自动跳过。"
        )
        return self.send_message(text, reply_markup=markup)

    def poll_updates(self, offset: Optional[int] = None) -> List[Dict]:
        """拉取白名单用户发送的远程控制指令（/status /positions /pause /resume）或审批回调。"""
        if not self.enabled:
            return []
        url = f"https://api.telegram.org/bot{self.bot_token}/getUpdates"
        params: Dict = {"timeout": 1}
        if offset is not None:
            params["offset"] = offset
        try:
            resp = self.session.get(url, params=params, timeout=self.timeout_sec)
            resp.raise_for_status()
            rows = resp.json().get("result", [])
            allowed = []
            for r in rows:
                msg = r.get("message") or r.get("callback_query", {}).get("message") or {}
                cid = str(msg.get("chat", {}).get("id", ""))
                if cid == self.chat_id:
                    allowed.append(r)
            return allowed
        except Exception as exc:
            logger.warning("拉取 Telegram 指令失败: %s", exc)
            return []
