"""纸面模拟交易所适配器（复用币安真实公开盘口与精度，虚拟账本存本地 SQLite）。"""

from __future__ import annotations

import uuid
from typing import Dict, List, Optional, Tuple

from bot.core.models import AccountSnapshot, ContractSpec, ExecutionResult
from bot.exchange.base import BrokerAdapter
from bot.storage.state_db import StateDB


class PaperBrokerAdapter(BrokerAdapter):
    """第 1 阶段纸面模拟撮合器：真实行情盘口 + 本地虚拟成交账本。"""

    def __init__(self, db: StateDB, public_client: BrokerAdapter, initial_equity: float = 1000.0) -> None:
        self.db = db
        self.public = public_client
        self.initial_equity = initial_equity
        if not self.db.get_state("paper_wallet_balance"):
            self.db.set_state("paper_wallet_balance", f"{initial_equity:.6f}")

    @property
    def supports_native_stop_loss(self) -> bool:
        return self.public.supports_native_stop_loss

    def _wallet_balance(self) -> float:
        return float(self.db.get_state("paper_wallet_balance", str(self.initial_equity)))

    def _add_wallet_pnl(self, delta: float) -> None:
        bal = self._wallet_balance() + delta
        self.db.set_state("paper_wallet_balance", f"{bal:.6f}")

    def adjust_wallet_balance(self, signed_amount: float) -> float:
        """手动增减模拟盘钱包余额（用于 /deposit /withdraw 模拟外部出入金）。"""
        bal = self._wallet_balance() + float(signed_amount)
        self.db.set_state("paper_wallet_balance", f"{bal:.6f}")
        return bal

    def get_contract_specs(self, symbols: Optional[List[str]] = None) -> Dict[str, ContractSpec]:
        return self.public.get_contract_specs(symbols)

    def get_24h_quote_volumes(self) -> Dict[str, float]:
        return self.public.get_24h_quote_volumes()

    def get_book_ticker(self, symbol: str) -> Tuple[float, float]:
        return self.public.get_book_ticker(symbol)

    def get_last_price(self, symbol: str) -> float:
        return self.public.get_last_price(symbol)

    def get_klines(self, symbol: str, interval: str = "4h", limit: int = 500) -> List[Dict]:
        return self.public.get_klines(symbol, interval=interval, limit=limit)

    def register_tracked_positions(self, open_positions: Dict[str, object]) -> None:
        if hasattr(self.public, "register_tracked_positions"):
            self.public.register_tracked_positions(open_positions)

    def get_account_snapshot(self) -> AccountSnapshot:
        open_pos = self.db.get_open_positions()
        self.register_tracked_positions(open_pos)
        total_notional = 0.0
        upnl = 0.0
        used_fallback = False
        for sym, p in open_pos.items():
            try:
                px = self.get_last_price(sym)
            except Exception:
                ref_fn = getattr(self.public, "get_closed_market_ref_price", None)
                ref_px = ref_fn(sym) if callable(ref_fn) else None
                px = float(ref_px) if (ref_px and float(ref_px) > 0) else p.entry_price
                used_fallback = True
            total_notional += p.qty * px
            d = 1 if getattr(p, "direction", 1) >= 0 else -1
            upnl += d * (px - p.entry_price) * p.qty
        bal = self._wallet_balance()
        if self.supports_native_stop_loss:
            avail = max(0.0, bal + upnl - total_notional / 5.0)
        else:
            cost_basis = sum(p.entry_price * p.qty for p in open_pos.values())
            avail = max(0.0, bal - cost_basis)
        return AccountSnapshot(
            total_margin_balance=bal + upnl,
            available_balance=avail,
            unrealized_pnl=upnl,
            total_notional=total_notional,
            open_positions_count=len(open_pos),
            valuation_fallback=used_fallback,
        )

    def get_exchange_positions(self) -> Dict[str, Dict]:
        open_pos = self.db.get_open_positions()
        out: Dict[str, Dict] = {}
        for sym, p in open_pos.items():
            try:
                px = self.get_last_price(sym)
            except Exception:
                px = p.entry_price
            d = 1 if getattr(p, "direction", 1) >= 0 else -1
            out[sym] = {
                "qty": d * p.qty,
                "entryPrice": p.entry_price,
                "unRealizedProfit": d * (px - p.entry_price) * p.qty,
                "notional": p.qty * px,
                "markPrice": px,
            }
        return out

    def get_open_orders(self, symbol: Optional[str] = None) -> List[Dict]:
        open_pos = self.db.get_open_positions()
        orders: List[Dict] = []
        for sym, p in open_pos.items():
            if symbol and sym != symbol:
                continue
            if p.sl_order_id:
                orders.append({"symbol": sym, "orderId": p.sl_order_id, "type": "STOP_MARKET", "stopPrice": p.cur_sl})
            if p.tp_order_id and p.tp_price:
                orders.append({"symbol": sym, "orderId": p.tp_order_id, "type": "LIMIT", "price": p.tp_price})
        return orders

    def ensure_account_settings(self, symbol: str, leverage: int = 5, margin_type: str = "CROSSED") -> None:
        return None

    def open_position_with_protection(
        self,
        symbol: str,
        engine: str,
        qty: float,
        initial_sl: float,
        spec: ContractSpec,
        entry_slippage_pct: float = 0.0015,
        retry_slippage_pct: float = 0.0025,
        pull_tp_r: float = 2.5,
        sl_working_type: str = "CONTRACT_PRICE",
        sl_price_protect: bool = True,
        direction: int = 1,
    ) -> ExecutionResult:
        is_long = direction >= 0
        bid1, ask1 = self.get_book_ticker(symbol)
        fill_px = ask1 if is_long else bid1
        fee = fill_px * qty * 0.0005
        self._add_wallet_pnl(-fee)
        oid = f"PAPER_ENT_{uuid.uuid4().hex[:8]}"
        sl_oid = f"PAPER_SL_{uuid.uuid4().hex[:8]}" if self.supports_native_stop_loss else "CLIENT_GUARD"
        tp_oid = f"PAPER_TP_{uuid.uuid4().hex[:8]}" if engine in ("B", "V6") else ""
        return ExecutionResult(
            success=True,
            symbol=symbol,
            action="PAPER_OPEN",
            filled_qty=qty,
            avg_price=fill_px,
            order_id=oid,
            sl_order_id=sl_oid,
            tp_order_id=tp_oid,
            message=f"[纸面模拟] {'做多' if is_long else '做空'}按实时{'卖一价' if is_long else '买一价'} {fill_px:.4f} 成交并启用{'原生止损' if self.supports_native_stop_loss else '客户端止损守护'} {initial_sl:.4f}",
        )

    def replace_stop_loss_atomic(
        self,
        symbol: str,
        pos_qty: float,
        old_sl_order_id: str,
        new_sl: float,
        spec: ContractSpec,
        sl_working_type: str = "CONTRACT_PRICE",
        sl_price_protect: bool = True,
        direction: int = 1,
    ) -> ExecutionResult:
        new_oid = f"PAPER_SL_{uuid.uuid4().hex[:8]}" if self.supports_native_stop_loss else "CLIENT_GUARD"
        return ExecutionResult(
            success=True,
            symbol=symbol,
            action="PAPER_TRAIL_UPDATE",
            sl_order_id=new_oid,
            message=f"[纸面模拟] {'原子移损' if self.supports_native_stop_loss else '客户端止损线更新'}成功: 新SL={new_sl:.4f}",
        )

    def close_position_protective(
        self,
        symbol: str,
        pos_qty: float,
        spec: ContractSpec,
        exit_slippage_pct: float = 0.0015,
        direction: int = 1,
    ) -> ExecutionResult:
        bid1, ask1 = self.get_book_ticker(symbol)
        pos = self.db.get_open_positions().get(symbol)
        d = (1 if getattr(pos, "direction", direction) >= 0 else -1) if pos else (1 if direction >= 0 else -1)
        exit_px = bid1 if d >= 0 else ask1
        if pos:
            pnl = d * (exit_px - pos.entry_price) * pos_qty - exit_px * pos_qty * 0.0005
            self._add_wallet_pnl(pnl)
        return ExecutionResult(
            success=True,
            symbol=symbol,
            action="PAPER_CLOSE",
            filled_qty=pos_qty,
            avg_price=exit_px,
            message=f"[纸面模拟] 按实时{'买一价' if d >= 0 else '卖一价'} {exit_px:.4f} 平仓",
        )

    def cancel_all_orders(self, symbol: str) -> None:
        return None
