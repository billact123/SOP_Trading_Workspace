"""统一交易所适配器抽象基类（支持 PAPER 纸面模拟与 LIVE 币安合约无缝切换）。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Dict, List, Optional, Tuple

from bot.core.models import AccountSnapshot, ContractSpec, ExecutionResult


class BrokerAdapter(ABC):
    """交易所统一接口。"""

    @property
    def supports_native_stop_loss(self) -> bool:
        """是否支持交易所原生服务端 STOP_MARKET 止损单（永续合约 True，普通美股现货 False）。"""
        return True

    @abstractmethod
    def get_contract_specs(self, symbols: Optional[List[str]] = None) -> Dict[str, ContractSpec]:
        """获取合约交易精度与最小下单量。"""

    @abstractmethod
    def get_24h_quote_volumes(self) -> Dict[str, float]:
        """获取全部合约 24H USDT 成交额。"""

    @abstractmethod
    def get_book_ticker(self, symbol: str) -> Tuple[float, float]:
        """获取实时买一/卖一价 (bid1, ask1)。"""

    @abstractmethod
    def get_last_price(self, symbol: str) -> float:
        """获取合约最新成交价。"""

    @abstractmethod
    def get_account_snapshot(self) -> AccountSnapshot:
        """获取账户实时保证金净值与持仓名义总额。"""

    @abstractmethod
    def get_exchange_positions(self) -> Dict[str, Dict]:
        """获取交易所当前真实非零持仓 {symbol: {qty, entryPrice, unRealizedProfit, notional}}。"""

    @abstractmethod
    def get_open_orders(self, symbol: Optional[str] = None) -> List[Dict]:
        """获取交易所当前活动挂单。"""

    @abstractmethod
    def ensure_account_settings(self, symbol: str, leverage: int = 5, margin_type: str = "CROSSED") -> None:
        """确保单向持仓、全仓模式与预设杠杆。"""

    @abstractmethod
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
        max_notional_budget: Optional[float] = None,
        max_cash_budget: Optional[float] = None,
    ) -> ExecutionResult:
        """保护性限价开仓 + 0.5 秒内挂交易所原生止损/止盈单（挂损3次失败立即市价自救平仓）。"""

    @abstractmethod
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
        max_notional_budget: Optional[float] = None,
        max_cash_budget: Optional[float] = None,
    ) -> ExecutionResult:
        """引擎 A 追踪止损原子上移：防 -2021 前置校验 + 严格先挂新单再撤旧单。"""

    @abstractmethod
    def close_position_protective(
        self,
        symbol: str,
        pos_qty: float,
        spec: ContractSpec,
        exit_slippage_pct: float = 0.0015,
        direction: int = 1,
    ) -> ExecutionResult:
        """引擎 C 条件平仓：先撤止损单 → 保护性限价平仓 → 残仓市价清零。"""

    @abstractmethod
    def cancel_all_orders(self, symbol: str) -> None:
        """撤销某合约全部活动挂单（用于引擎 B 单侧成交后清残单）。"""

    def get_capital_flows(self, start_time_ms: Optional[int] = None) -> List[Dict]:
        """拉取外部出入金/划转流水（可选实现，默认空列表以兼容模拟与测试适配器）。"""
        return []

    def get_funding_income(self, start_time_ms: Optional[int] = None) -> List[Dict]:
        """拉取交易所真实资金费率收支流水（可选实现，默认空列表）。"""
        return []

    def get_passive_yield_records(self, start_time_ms: Optional[int] = None) -> List[Dict]:
        """拉取交易所闲置生息流水（Simple Earn / BFUSD 奖励，可选实现，默认空列表）。"""
        return []

    def get_recent_exit_fill(
        self,
        symbol: str,
        since_ms: int,
        direction: int = 1,
        expected_qty: Optional[float] = None,
    ) -> Optional[Dict]:
        """查询交易所最近平仓真实成交均价与手续费（可选实现，查不到返回 None）。"""
        return None

    def place_take_profit_order(
        self,
        symbol: str,
        engine: str,
        qty: float,
        tp_price: float,
        spec: ContractSpec,
        sl_working_type: str = "CONTRACT_PRICE",
        sl_price_protect: bool = True,
        direction: int = 1,
    ) -> str:
        """补挂止盈单（可选实现，用于看门狗恢复缺失止盈）。"""
        return ""

    def check_api_restrictions(self) -> Dict:
        """校验币安 API 权限（禁止提现、IP 白名单等），默认模拟/测试适配器跳过。"""
        return {"checked": False}

    def get_funding_asset_free(self, asset: str = "USDC") -> float:
        """查询 Funding 资金钱包指定稳定币可用余额（仅美股现货适配器实现，默认 0.0）。"""
        return 0.0

    def get_simple_earn_product_info(
        self,
        asset: str = "USDC",
        product_id: Optional[str] = None,
        force_refresh: bool = False,
    ) -> Optional[Dict]:
        """查询 Simple Earn 活期产品元数据并校验资产与产品绑定关系。"""
        return None

    def get_simple_earn_flexible_balance(self, asset: str = "USDC") -> float:
        """查询同子账号 Simple Earn 活期稳定币余额（仅美股现货适配器实现，默认 0.0）。"""
        return 0.0

    def get_simple_earn_personal_left_quota(self, product_id: str) -> Optional[float]:
        """查询 Simple Earn 活期产品当前个人剩余可申购额度（可选实现，默认 None）。"""
        return None

    def get_simple_earn_op_status(
        self,
        op_type: str,
        biz_id: str,
        asset: str = "USDC",
        product_id: Optional[str] = None,
        start_time_ms: Optional[int] = None,
        expected_amount: Optional[float] = None,
        expected_wallet: Optional[str] = None,
        exclude_biz_ids: Optional[set] = None,
    ) -> Dict:
        """查询 Simple Earn 申购/赎回官方历史终态（SUCCESS / PAID / FAILED / PENDING / AMBIGUOUS / UNKNOWN）。"""
        return {"status": "UNKNOWN", "terminal": False}

    def subscribe_simple_earn_flexible(
        self,
        amount: float,
        asset: str = "USDC",
        product_id: Optional[str] = None,
    ) -> Dict:
        """从 Funding 资金钱包自动申购 Simple Earn 活期赚币（可选实现，默认跳过）。"""
        return {"success": False, "skipped": True, "reason": "unsupported"}

    def redeem_simple_earn_flexible(
        self,
        amount: float,
        asset: str = "USDC",
        product_id: Optional[str] = None,
        redeem_all: bool = False,
        allow_redeem_all: bool = False,
        wait_sec: float = 0.0,
    ) -> Dict:
        """从 Simple Earn 活期赚币实时赎回至 Funding 资金钱包（可选实现，默认跳过）。"""
        return {"success": False, "skipped": True, "reason": "unsupported"}
