"""Telegram Bot 中文战报推送、异常告警与远程指令控制（支持半自动审批按钮）。"""

from __future__ import annotations

import html
import logging
import os
import queue
import re
import threading
import time
from typing import Dict, List, Optional, Set

import requests

logger = logging.getLogger(__name__)


def _strip_html_tags(text: str) -> str:
    """去除 Telegram HTML 标签并还原实体，供 400 降级纯文本重发使用。"""
    return html.unescape(re.sub(r"<[^>]+>", "", text))


def _is_critical_message(text: str) -> bool:
    """判断是否为关键风控告警，异步队列满时优先保留关键消息。"""
    markers = ("🚨", "🛑", "CRITICAL", "熔断", "止损", "裸仓", "孤儿", "全平")
    return any(m in text for m in markers)


class TelegramNotifier:
    """轻量 Telegram Bot HTTP 客户端（未配置 Token 时自动降级为本地日志输出）。"""

    def __init__(
        self,
        bot_token: Optional[str] = None,
        chat_id: Optional[str] = None,
        proxy_url: str = "",
        timeout_sec: int = 10,
        allowed_user_ids: Optional[List[str]] = None,
        async_queue: bool = False,
    ) -> None:
        self.bot_token = bot_token if bot_token is not None else os.getenv("TELEGRAM_BOT_TOKEN", "")
        self.chat_id = str(chat_id if chat_id is not None else os.getenv("TELEGRAM_CHAT_ID", ""))
        self.timeout_sec = min(int(timeout_sec), 10)
        self.enabled = bool(self.bot_token and self.chat_id)
        if allowed_user_ids is not None:
            self.allowed_user_ids: Set[str] = {str(x).strip() for x in allowed_user_ids if str(x).strip()}
        else:
            raw_uids = os.getenv("TELEGRAM_ALLOWED_USER_IDS", "")
            self.allowed_user_ids = {x.strip() for x in raw_uids.split(",") if x.strip()}
        self.last_seen_update_id: Optional[int] = None
        self.last_poll_succeeded: bool = True
        self._async_queue = bool(async_queue)
        self._send_q: "queue.Queue[tuple[str, Optional[Dict]]]" = queue.Queue(maxsize=200)
        self._q_lock = threading.Lock()
        self._worker_started = False

        self.session = requests.Session()
        if proxy_url:
            self.session.proxies = {"http": proxy_url, "https": proxy_url}
        if self._async_queue and self.enabled:
            self._start_worker()

    def _start_worker(self) -> None:
        if self._worker_started:
            return
        self._worker_started = True
        t = threading.Thread(target=self._worker_loop, name="tg-sender", daemon=True)
        t.start()

    def _worker_loop(self) -> None:
        while True:
            text, markup = self._send_q.get()
            try:
                for attempt in range(1, 4):
                    if self._send_sync(text, markup):
                        break
                    time.sleep(min(2.0 ** attempt, 8.0))
            finally:
                self._send_q.task_done()

    def flush(self, timeout: float = 5.0) -> None:
        if self._worker_started:
            deadline = time.time() + timeout
            with self._send_q.all_tasks_done:
                while self._send_q.unfinished_tasks > 0:
                    rem = deadline - time.time()
                    if rem <= 0:
                        break
                    self._send_q.all_tasks_done.wait(timeout=min(0.1, rem))

    def _redact(self, text: str) -> str:
        """脱敏日志中的 Bot Token，避免异常输出泄露密钥。"""
        if self.bot_token:
            return text.replace(self.bot_token, "***")
        return text

    def send_message(self, text: str, reply_markup: Optional[Dict] = None) -> bool:
        """推送中文战报或告警；开启异步队列时不阻塞交易主线程，未配置时降级日志。"""
        if not self.enabled:
            logger.info("[Telegram 未配置，降级日志输出]\n%s", text)
            return False
        if self._async_queue:
            self._start_worker()
            with self._q_lock:
                try:
                    self._send_q.put_nowait((text, reply_markup))
                    return True
                except queue.Full:
                    # L-8: 队列满时绝不退化同步发送（防阻塞 15s 止损守护），丢弃最旧非关键消息
                    drained: List[tuple[str, Optional[Dict]]] = []
                    while True:
                        try:
                            drained.append(self._send_q.get_nowait())
                            self._send_q.task_done()
                        except queue.Empty:
                            break
                    incoming_crit = _is_critical_message(text)
                    drop_idx = next((idx for idx, (msg_t, _) in enumerate(drained) if not _is_critical_message(msg_t)), None)
                    if drop_idx is not None:
                        drained.pop(drop_idx)
                        drained.append((text, reply_markup))
                        logger.warning("Telegram 异步队列已满，已丢弃 1 条最旧非关键消息并入队新消息")
                    elif incoming_crit and drained:
                        drained.pop(0)
                        drained.append((text, reply_markup))
                        logger.warning("Telegram 异步队列已满，已丢弃 1 条最旧消息并保留关键告警")
                    else:
                        logger.warning("Telegram 异步队列已满且全为关键告警，丢弃当前非关键消息")
                    for item in drained:
                        try:
                            self._send_q.put_nowait(item)
                        except queue.Full:
                            break
                    return True
        return self._send_sync(text, reply_markup)

    def _send_sync(self, text: str, reply_markup: Optional[Dict] = None) -> bool:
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
            if resp.status_code == 400:
                logger.warning(
                    "Telegram HTML 推送返回 400，降级纯文本重试: %s",
                    self._redact((resp.text or "")[:200]),
                )
                plain_payload: Dict = {
                    "chat_id": self.chat_id,
                    "text": _strip_html_tags(text),
                    "disable_web_page_preview": True,
                }
                if reply_markup:
                    plain_payload["reply_markup"] = reply_markup
                resp2 = self.session.post(url, json=plain_payload, timeout=self.timeout_sec)
                resp2.raise_for_status()
                return True
            resp.raise_for_status()
            return True
        except Exception as exc:
            logger.error("Telegram 推送失败: %s", self._redact(str(exc)))
            return False

    def send_semi_auto_approval(
        self,
        sig_id: int,
        symbol: str,
        cn_name: str,
        engine: str,
        detail: str,
        expiry_hint: str = "请在 30 分钟内点击下方按钮确认，超时自动跳过。",
    ) -> bool:
        """发送半自动开仓确认卡片（内联按钮，支持美股开盘前/加密 30 分钟自定义时效提示）。"""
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
            f"{expiry_hint}"
        )
        return self.send_message(text, reply_markup=markup)

    def send_flatten_confirmation(self, token: str, summary_lines: List[str]) -> bool:
        """发送紧急一键全平二次确认卡片（5 分钟内有效，防手滑误触）。"""
        markup = {
            "inline_keyboard": [
                [
                    {"text": "🚨 确认市价全平并暂停", "callback_data": f"FLATTEN_CONFIRM:{token}"},
                    {"text": "❎ 取消操作", "callback_data": f"FLATTEN_CANCEL:{token}"},
                ]
            ]
        }
        detail = "\n".join(summary_lines)
        text = (
            "🚨 <b>[紧急全平二次确认]</b>\n"
            f"{detail}\n"
            "⚠️ 确认后将立刻撤销挂单、市价清空全部持仓，并自动暂停新开仓（5 分钟内点击有效）。"
        )
        return self.send_message(text, reply_markup=markup)

    def poll_updates(self, offset: Optional[int] = None) -> List[Dict]:
        """拉取白名单用户发送的远程控制指令（/status /positions /pause /resume）或审批回调。"""
        if not self.enabled:
            self.last_poll_succeeded = True
            return []
        url = f"https://api.telegram.org/bot{self.bot_token}/getUpdates"
        params: Dict = {"timeout": 1}
        if offset is not None:
            params["offset"] = offset
        try:
            resp = self.session.get(url, params=params, timeout=self.timeout_sec)
            resp.raise_for_status()
            rows = resp.json().get("result", [])
            self.last_poll_succeeded = True
            allowed = []
            for r in rows:
                uid = r.get("update_id")
                if isinstance(uid, int):
                    if self.last_seen_update_id is None or uid > self.last_seen_update_id:
                        self.last_seen_update_id = uid
                cb = r.get("callback_query")
                msg = (cb.get("message") if isinstance(cb, dict) else r.get("message")) or {}
                cid = str(msg.get("chat", {}).get("id", ""))
                if cid != self.chat_id:
                    continue
                sender = (cb.get("from") if isinstance(cb, dict) else (r.get("message") or {}).get("from")) or {}
                from_id = str(sender.get("id", "")).strip()
                if self.allowed_user_ids:
                    if from_id not in self.allowed_user_ids:
                        logger.warning("拦截非白名单用户 Telegram 操作: from.id=%s", from_id)
                        continue
                else:
                    # L-6: 未配置 TELEGRAM_ALLOWED_USER_IDS 时仅放行私聊正数 chat_id，严禁群聊放行所有人
                    try:
                        cid_num = int(cid)
                    except Exception:
                        cid_num = -1
                    if cid_num <= 0:
                        logger.warning("安全拦截：未配置 TELEGRAM_ALLOWED_USER_IDS，拒绝群聊/频道控制指令 (chat_id=%s)", cid)
                        continue
                    if (not from_id) or from_id != cid:
                        logger.warning("安全拦截：私聊发信人 from.id=%s 与 chat_id=%s 不一致", from_id, cid)
                        continue
                allowed.append(r)
            return allowed
        except Exception as exc:
            self.last_poll_succeeded = False
            logger.warning("拉取 Telegram 指令失败: %s", self._redact(str(exc)))
            return []

    def answer_callback_query(self, callback_query_id: str, text: str = "已收到") -> bool:
        """响应 Telegram 内联按钮回调，消除手机端按钮转圈。"""
        if not self.enabled or not callback_query_id:
            return False
        url = f"https://api.telegram.org/bot{self.bot_token}/answerCallbackQuery"
        try:
            resp = self.session.post(
                url,
                json={"callback_query_id": callback_query_id, "text": text},
                timeout=self.timeout_sec,
            )
            resp.raise_for_status()
            return True
        except Exception as exc:
            logger.warning("answerCallbackQuery 失败: %s", self._redact(str(exc)))
            return False

    def clear_inline_buttons(self, message_id: int) -> bool:
        """审批完成后清除按钮，防止重复点击。"""
        if not self.enabled or not message_id:
            return False
        url = f"https://api.telegram.org/bot{self.bot_token}/editMessageReplyMarkup"
        try:
            resp = self.session.post(
                url,
                json={"chat_id": self.chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}},
                timeout=self.timeout_sec,
            )
            resp.raise_for_status()
            return True
        except Exception as exc:
            logger.warning("clear_inline_buttons 失败: %s", self._redact(str(exc)))
            return False
