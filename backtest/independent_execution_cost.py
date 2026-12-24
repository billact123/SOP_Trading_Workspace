"""脱敏的离线成交对账，不访问网络、账户或生产数据库。"""
import argparse
import json
import math
import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import fmean, median
from zoneinfo import ZoneInfo

CONTEXT = set("""exec_trace_id market symbol engine direction batch_signal_count queue_rank
target_qty target_notional_usd filled_notional_usd is_partial tier_count canceled
t_signal_bar_close_ms t_next_bar_open_ms t_job_start_ms t_data_ready_ms t_book_quote_ms
t_order_submit_ms t_exchange_ack_ms t_first_fill_ms t_last_fill_ms clock_offset_ms
p_ref p_0932 bid1 ask1 mid fills p_opportunity""".split())
FILL_FIELDS = {"price", "qty", "fee_usd", "t_ms"}
STAGES = ("t_job_start_ms", "t_data_ready_ms", "t_book_quote_ms", "t_order_submit_ms")
PARTS = ("delay_bp", "spread_bp", "impact_bp", "total_bp", "fee_bp")


def check(ok, message):
    if not ok:
        raise ValueError(message)


def num(x, positive=True):
    check(type(x) in (float, int) and math.isfinite(x) and (not positive or x > 0), "金额或价格无效")
    return x


def stamp(x):
    check(type(x) is int and 10**12 <= x < 10**13, "需要 UTC 毫秒时间戳")
    return x


def close(a, b):
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-8)


def decompose(row):
    """仅返回分组、耗时与基点，原始订单字段不回显。"""
    check(isinstance(row, dict) and set(row) == CONTEXT, "缺字段或有未授权字段")
    r = row
    check(isinstance(r["exec_trace_id"], str) and re.fullmatch("[a-f0-9]{64}", r["exec_trace_id"]),
          "需要脱敏关联键")
    check(isinstance(r["symbol"], str) and re.fullmatch("[A-Z0-9._-]{1,22}", r["symbol"]), "标的格式异常")
    d = r["direction"]
    check(type(d) is int and d in (-1, 1), "方向错误")
    is_us = r["market"] == "US"
    check((is_us and r["engine"] == "A" and d == 1) or
          (r["market"] == "CRYPTO" and r["engine"] in ("DC40", "V6")), "市场或引擎错误")
    check(all(type(r[k]) is int for k in ("queue_rank", "batch_signal_count", "tier_count", "clock_offset_ms"))
          and 1 <= r["queue_rank"] <= r["batch_signal_count"] and r["tier_count"] >= 0, "排队字段错误")
    check(all(type(r[k]) is bool for k in ("is_partial", "canceled")), "状态字段错误")
    ref = num(r["p_ref"])
    bid, ask, mid = [num(r[k]) for k in ("bid1", "ask1", "mid")]
    check(ask >= bid and close((ask+bid)/2, mid), "盘口不一致")
    start = stamp(r["t_next_bar_open_ms"])
    check(stamp(r["t_signal_bar_close_ms"]) <= start, "信号晚于开盘")
    if is_us:
        et = datetime.fromtimestamp(start/1000, timezone.utc).astimezone(ZoneInfo("America/New_York"))
        check(et.weekday() < 5 and (et.hour, et.minute, et.second, et.microsecond) == (9, 30, 0, 0),
              "美股参考时间错误")
        num(r["p_0932"])
    else:
        check(start % 14400000 == 0 and r["p_0932"] is None, "加密参考时间错误")
    # 偏差定义为本地时钟减交易所时钟。仅本地四个阶段作校准。
    submitted = r["t_order_submit_ms"] is not None
    local = [stamp(r[k])-r["clock_offset_ms"] for k in (STAGES if submitted else STAGES[:-1])]
    check(start <= local[0] and sorted(local) == local, "本地时序反转")
    ack = r["t_exchange_ack_ms"]
    if ack is not None:
        check(submitted and stamp(ack) >= local[-1], "确认先于发单")
    check(isinstance(r["fills"], list), "成交明细错误")
    q = num(r["target_qty"])
    check(close(num(r["target_notional_usd"]), q*ref), "目标名义额不符")
    fills = r["fills"]
    for f in fills:
        check(isinstance(f, dict) and set(f) == FILL_FIELDS, "成交明细字段不符")
        num(f["qty"])
        num(f["price"])
        num(f["fee_usd"], False)
        stamp(f["t_ms"])
    ts = [f["t_ms"] for f in fills]
    if ts:
        check(submitted and r["tier_count"] >= 1 and ack is not None and
              local[-1] <= min(ts) and r["t_first_fill_ms"] == min(ts) and
              r["t_last_fill_ms"] == max(ts), "成交时间不符")
    else:
        check(r["t_first_fill_ms"] is r["t_last_fill_ms"] is None, "无成交却有成交时间")
    filled = math.fsum(f["qty"] for f in fills)
    value = math.fsum(f["price"]*f["qty"] for f in fills)
    check(close(num(r["filled_notional_usd"], False), value), "成交额不符")
    partial = bool(fills) and filled < q*(1-1e-9)
    check(filled <= q*(1+1e-9) and partial == r["is_partial"], "超量或部分成交状态不符")
    def bp(x):
        return d*x/ref*10000
    opp = r["p_opportunity"]
    unfilled = max(0., 1-filled/q)
    record = dict(group=f'{r["market"]}_{r["engine"]}_{d}', partial=partial, filled=bool(fills),
                  queue_rank=r["queue_rank"], canceled=r["canceled"], fill_ratio=filled/q,
                  job_ms=local[0]-start, prep_ms=local[1]-local[0], quote_ms=local[2]-local[1],
                  submit_ms=local[-1]-local[2] if submitted else None,
                  ack_ms=ack-local[-1] if ack is not None else None,
                  first_ms=min(ts)-start if ts else None, last_ms=max(ts)-start if ts else None,
                  tail_ms=max(ts)-min(ts) if ts else None,
                  opp_bp_target=unfilled*bp(num(opp)-ref) if unfilled and opp is not None else None,
                  **dict.fromkeys(PARTS), open_to_0932_bp=None, from_0932_to_mid_bp=None)
    if not fills:
        return record
    touch = ask if d == 1 else bid
    vwap = value/filled
    record.update(delay_bp=bp(mid-ref), spread_bp=bp(touch-mid), impact_bp=bp(vwap-touch),
                  total_bp=bp(vwap-ref), fee_bp=math.fsum(f["fee_usd"] for f in fills)*10000/(ref*filled))
    check(close(sum(record[k] for k in PARTS[:3]), record["total_bp"]), "三段价差未闭合")
    if is_us:
        record.update(open_to_0932_bp=bp(r["p_0932"]-ref), from_0932_to_mid_bp=bp(mid-r["p_0932"]))
    return record


def summarize(rows):
    grouped, seen = defaultdict(list), set()
    for r in rows:
        rec = decompose(r)
        check(r["exec_trace_id"] not in seen, "重复关联键")
        seen.add(r["exec_trace_id"])
        grouped[rec["group"]].append(rec)
    result = {}
    for k, events in grouped.items():
        filled = [v for v in events if v["filled"]]
        fields = PARTS + ("opp_bp_target", "job_ms", "prep_ms", "quote_ms", "submit_ms",
                          "ack_ms", "first_ms", "last_ms", "tail_ms", "open_to_0932_bp", "from_0932_to_mid_bp")
        out = result[k] = dict(attempts=len(events), filled=len(filled), partial=sum(x["partial"] for x in filled),
                               canceled=sum(x["canceled"] for x in events), reached_30=len(filled) >= 30)
        for field in fields:
            values = [e[field] for e in events if e[field] is not None]
            out[field] = (dict(n=len(values), mean=fmean(values), median=median(values),
                               p95=sorted(values)[math.ceil(.95*len(values))-1]) if values else None)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="只读取脱敏的逐笔 JSONL 并输出分组统计")
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    with args.file.open(encoding="utf-8-sig") as stream:
        summary = summarize(json.loads(line) for line in stream if line.strip())
    print(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False))
