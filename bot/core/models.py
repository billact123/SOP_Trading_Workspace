"""SOP 自动化交易机器人核心数据模型与策略插件抽象基类。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass
class Bar:
    """标准日线 K 线数据结构（美股常规正盘 RTH 口径）。"""

    open_time_ms: int
    close_time_ms: int
    date_str: str
    year: int
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0


@dataclass
class SymbolConfig:
    """观察池单标的元数据。"""

    symbol: str
    yahoo: str
    stooq: str
    cn_name: str
    category: str  # tech_us | nontech_us | etf_pos
    sector: str = ""


@dataclass
class ContractSpec:
    """币安合约精度与风控元数据。"""

    symbol: str
    status: str
    contract_type: str
    tick_size: float
    step_size: float
    min_qty: float
    min_notional: float
    price_precision: int = 2
    quantity_precision: int = 3
    fractionable_eh: Optional[bool] = None
    overnight_supported: Optional[bool] = None


@dataclass
class AccountSnapshot:
    """交易所合约/现货账户实时权益快照。"""

    total_margin_balance: float
    available_balance: float
    unrealized_pnl: float
    total_notional: float
    open_positions_count: int
    valuation_fallback: bool = False
    funding_asset_free: Dict[str, float] = field(default_factory=dict)
    earn_balance_total: float = 0.0
    earn_degraded: bool = False
    unsettled_degraded: bool = False
    funding_asset_free_complete: bool = False
    unsettled_cash_total: float = 0.0
    earn_drop_suspicious: bool = False


@dataclass
class MacroState:
    """四态大盘宏观状态快照（QQQ + VIX）。"""

    date_str: str
    qqq_close: float
    qqq_ema50: float
    qqq_ema200: float
    vix_close: float
    regime: int  # 2=强牛顺风, 1=顶部早警, -1=深熊避险
    regime_text: str


@dataclass
class SignalCandidate:
    """收盘后产生的次日待执行开仓候选信号。"""

    signal_date: str
    symbol: str
    cn_name: str
    category: str
    engine: str  # "A" | "B" | "C"
    signal_close: float
    initial_sl: float
    atr14: float
    atr_pct: float
    rs63: float
    sma5: float = 0.0
    reason: str = ""
    direction: int = 1  # 1=LONG, -1=SHORT


@dataclass
class TrailingUpdatePlan:
    """引擎 A 追踪止损上移计划。"""

    symbol: str
    cn_name: str
    old_sl: float
    new_sl: float
    new_peak_fav: float
    locked_profit: bool
    sl_order_id: str


@dataclass
class ExitPlan:
    """引擎 C 条件平仓计划（站上 SMA5 或满 10 交易日）。"""

    symbol: str
    cn_name: str
    engine: str
    reason: str


@dataclass
class PositionRecord:
    """本地数据库持久化持仓记录。"""

    symbol: str
    cn_name: str
    engine: str  # "A" | "B" | "C"
    qty: float
    entry_price: float
    initial_sl: float
    cur_sl: float
    tp_price: Optional[float]
    peak_fav: float
    sl_order_id: str
    tp_order_id: str
    entry_date: str
    hold_days: int = 0
    pending_exit: bool = False
    pending_exit_reason: str = ""
    status: str = "OPEN"
    direction: int = 1  # 1=LONG, -1=SHORT
    created_at: str = ""
    entry_atr: float = 0.0
    trail_date: str = ""


@dataclass
class OrderPlan:
    """经 6 步算仓与四重风控截断后的最终开仓计划。"""

    accepted: bool
    symbol: str
    engine: str
    qty: float = 0.0
    entry_est: float = 0.0
    initial_sl: float = 0.0
    target_notional: float = 0.0
    actual_risk_usd: float = 0.0
    actual_risk_pct: float = 0.0
    reject_reason: str = ""
    direction: int = 1  # 1=LONG, -1=SHORT


@dataclass
class ExecutionResult:
    """交易所下单/改单/平仓统一返回结果。"""

    success: bool
    symbol: str
    action: str
    filled_qty: float = 0.0
    avg_price: float = 0.0
    order_id: str = ""
    sl_order_id: str = ""
    tp_order_id: str = ""
    message: str = ""
    emergency_flattened: bool = False
    is_partial: bool = False
    requested_qty: float = 0.0
    order_status: str = ""
    unresolved_qty: float = 0.0
    unresolved_notional: float = 0.0
    client_order_id: str = ""
    last_order_filled_qty: Optional[float] = None


@dataclass
class PostCloseEvaluation:
    """收盘评估总输出。"""

    signal_date: str
    macro: MacroState
    trailing_updates: List[TrailingUpdatePlan] = field(default_factory=list)
    exit_plans: List[ExitPlan] = field(default_factory=list)
    new_candidates: List[SignalCandidate] = field(default_factory=list)
    diagnostics: Dict[str, str] = field(default_factory=dict)
    raw_signal_symbols: List[str] = field(default_factory=list)
    peak_updates: Dict[str, float] = field(default_factory=dict)


class BaseStrategy(ABC):
    """多策略插件抽象基类（首期实现 SOP_US_v3B，预留后续接入 SOP v6 等策略）。"""

    @property
    @abstractmethod
    def name(self) -> str:
        """策略唯一名称。"""

    @abstractmethod
    def evaluate_post_close(
        self,
        bars_by_symbol: Dict[str, List[Bar]],
        qqq_bars: List[Bar],
        spy_bars: List[Bar],
        vix_bars: List[Bar],
        universe: List[SymbolConfig],
        active_positions: Dict[str, PositionRecord],
        last_signal_dates: Optional[Dict[str, str]] = None,
    ) -> PostCloseEvaluation:
        """收盘后统一评估所有持仓更新与新信号。"""
