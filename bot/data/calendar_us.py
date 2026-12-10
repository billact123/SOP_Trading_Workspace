"""美股 NYSE 官方交易日历与美东夏/冬令时转换（纯 Python 零编译依赖）。"""

from __future__ import annotations

from datetime import date, datetime, time as dtime, timedelta
from typing import Optional, Set
from zoneinfo import ZoneInfo

ET_TZ = ZoneInfo("America/New_York")
BJT_TZ = ZoneInfo("Asia/Shanghai")
_CLOCK_OFFSET_MS: int = 0


def set_clock_offset_ms(offset_ms: int) -> None:
    """P3-3: 同步交易所服务器时钟偏移（毫秒），消除容器 NTP 漂移对 RTH / 23x5 判定的影响。"""
    global _CLOCK_OFFSET_MS
    _CLOCK_OFFSET_MS = int(offset_ms or 0)


def _easter_sunday(year: int) -> date:
    """Meeus/Jones/Butcher 算法计算公历复活节周日（用于推导耶稣受难日 Good Friday）。"""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _observed(d: date) -> date:
    """美股法定节假日顺延规则：周六休周五，周日休周一。"""
    if d.weekday() == 5:  # Saturday
        return d - timedelta(days=1)
    if d.weekday() == 6:  # Sunday
        return d + timedelta(days=1)
    return d


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """某月第 n 个星期几（weekday: 0=Mon..6=Sun）。"""
    first = date(year, month, 1)
    diff = (weekday - first.weekday()) % 7
    return first + timedelta(days=diff + (n - 1) * 7)


def _last_weekday(year: int, month: int, weekday: int) -> date:
    """某月最后一个星期几。"""
    if month == 12:
        last = date(year, 12, 31)
    else:
        last = date(year, month + 1, 1) - timedelta(days=1)
    diff = (last.weekday() - weekday) % 7
    return last - timedelta(days=diff)


def nyse_holidays(year: int) -> Set[date]:
    """返回指定年份的 NYSE 法定全天休市日集合。"""
    hols: Set[date] = set()
    # 元旦（若次年 1 月 1 日是周六，则在当年 12 月 31 日观察，此处按当年处理）
    hols.add(_observed(date(year, 1, 1)))
    if date(year + 1, 1, 1).weekday() == 5:
        hols.add(date(year, 12, 31))
    # 马丁路德金日：1 月第 3 个周一
    hols.add(_nth_weekday(year, 1, 0, 3))
    # 总统日：2 月第 3 个周一
    hols.add(_nth_weekday(year, 2, 0, 3))
    # 耶稣受难日：复活节前 2 天（周五）
    hols.add(_easter_sunday(year) - timedelta(days=2))
    # 阵亡将士纪念日：5 月最后一个周一
    hols.add(_last_weekday(year, 5, 0))
    # 六月节（2022 年起正式成为 NYSE 假日）
    if year >= 2022:
        hols.add(_observed(date(year, 6, 19)))
    # 独立日：7 月 4 日
    hols.add(_observed(date(year, 7, 4)))
    # 劳动节：9 月第 1 个周一
    hols.add(_nth_weekday(year, 9, 0, 1))
    # 感恩节：11 月第 4 个周四
    hols.add(_nth_weekday(year, 11, 3, 4))
    # 圣诞节：12 月 25 日
    hols.add(_observed(date(year, 12, 25)))
    return hols


def is_nyse_trading_day(d: date) -> bool:
    """判断给定美东日期是否为 NYSE 常规交易日。"""
    if d.weekday() >= 5:
        return False
    return d not in nyse_holidays(d.year)


def is_nyse_early_close(d: date) -> bool:
    """判断是否为美股 13:00 ET 早收盘日（感恩节次日、独立日前一日、圣诞节前一日）。"""
    if not is_nyse_trading_day(d):
        return False
    thanksgiving = _nth_weekday(d.year, 11, 3, 4)
    if d == thanksgiving + timedelta(days=1):
        return True
    if d == date(d.year, 7, 3) and d.weekday() < 5:
        return True
    if d == date(d.year, 12, 24) and d.weekday() < 5:
        return True
    return False


def next_trading_day(d: date) -> date:
    """返回 d 之后的下一个 NYSE 交易日。"""
    cur = d + timedelta(days=1)
    while not is_nyse_trading_day(cur):
        cur += timedelta(days=1)
    return cur


def prev_trading_day(d: date) -> date:
    """返回 d 之前的上一个 NYSE 交易日。"""
    cur = d - timedelta(days=1)
    while not is_nyse_trading_day(cur):
        cur -= timedelta(days=1)
    return cur


def now_et() -> datetime:
    """当前美东时间（自动适配夏令时/冬令时，含交易所对时偏移）。"""
    if _CLOCK_OFFSET_MS:
        return datetime.now(tz=ET_TZ) + timedelta(milliseconds=_CLOCK_OFFSET_MS)
    return datetime.now(tz=ET_TZ)


def now_bjt() -> datetime:
    """当前北京时间。"""
    return datetime.now(tz=BJT_TZ)


def is_nyse_rth_now(dt_et: Optional[datetime] = None) -> bool:
    """判断美东时间是否处于 NYSE 常规正盘（09:30-16:00 ET，早收盘日 09:30-13:00 ET）。"""
    cur = dt_et or now_et()
    d = cur.date()
    if not is_nyse_trading_day(d):
        return False
    close_t = dtime(13, 0) if is_nyse_early_close(d) else dtime(16, 0)
    t = cur.time().replace(tzinfo=None)
    return dtime(9, 30) <= t < close_t


def is_us_equity_23x5_open(dt_et: Optional[datetime] = None) -> bool:
    """判断美东时间是否处于美股 23/5 活跃交易窗口（周日 20:00 ET 至周五 20:00 ET，排除 19:00-20:00 清算与全天休市日）。"""
    cur = dt_et or now_et()
    wd = cur.weekday()  # 0=Mon .. 5=Sat, 6=Sun
    t = cur.time().replace(tzinfo=None)
    if wd == 5:  # Saturday closed
        return False
    if wd == 4 and t >= dtime(20, 0):  # Friday >= 20:00 ET closed
        return False
    if wd == 6 and t < dtime(20, 0):  # Sunday < 20:00 ET closed
        return False
    if dtime(19, 0) <= t < dtime(20, 0):  # Daily ATS settlement/maintenance break
        return False
    session_date = cur.date() + timedelta(days=1) if t >= dtime(20, 0) else cur.date()
    return is_nyse_trading_day(session_date)


def is_us_settlement_blackout_now(dt_et: Optional[datetime] = None) -> bool:
    """4.5: 判断美东时间是否处于每日 19:00-20:00 ET 清算维护空窗（仅允许平仓止损，禁止新开仓）。"""
    cur = dt_et or now_et()
    t = cur.time().replace(tzinfo=None)
    return dtime(19, 0) <= t < dtime(20, 0)
