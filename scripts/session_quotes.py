"""Fetch closing snapshots for Sina's continuous futures contracts."""

from __future__ import annotations

import datetime as dt
import json
import math
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor

TZ = dt.timezone(dt.timedelta(hours=8))
TREASURY_FUTURES = {"T", "TF", "TS", "TL"}


def _calendar(ts_call, start, end):
    frame = ts_call(
        "trade_cal",
        {
            "exchange": "SHFE",
            "start_date": start.strftime("%Y%m%d"),
            "end_date": end.strftime("%Y%m%d"),
        },
        "cal_date,is_open",
    )
    days = set()
    for _, row in frame.iterrows():
        if int(row["is_open"]) == 1:
            day = dt.datetime.strptime(str(row["cal_date"]), "%Y%m%d").date()
            if start <= day <= end:
                days.add(day)
    return sorted(days)


def _bars(code):
    symbol = f"{code}0"
    url = (
        f"https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_{symbol}=/"
        f"InnerFuturesNewService.getFewMinLine?symbol={symbol}&type=5"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=8) as response:
                raw = response.read().decode("utf-8")
            match = re.search(r"\((\[.*\])\)\s*;?\s*$", raw, re.S)
            if not match:
                raise ValueError("invalid Sina JSONP")
            return json.loads(match.group(1))
        except (OSError, ValueError):
            if attempt == 1:
                raise


def _price_at(rows, target):
    for row in rows:
        if not isinstance(row, dict) or row.get("d") != target:
            continue
        close = row.get("c")
        if not isinstance(close, (str, int, float)) or isinstance(close, bool):
            continue
        try:
            price = float(close)
        except (ValueError, OverflowError):
            continue
        if math.isfinite(price) and price > 0:
            return price
    return None


def _quote(rows, code, day, night_trade_date):
    if not isinstance(rows, list):
        return None

    day_close = "15:15" if code in TREASURY_FUTURES else "15:00"
    snapshots = []
    if night_trade_date:
        snapshots.append(("night", f"{day} 23:00", night_trade_date))
    snapshots.append(("day", f"{day} {day_close}", day))

    for kind, stamp, trade_date in snapshots:
        price = _price_at(rows, f"{stamp}:00")
        if price is not None:
            return {
                "kind": kind,
                "price": price,
                "at": stamp,
                "trade_date": trade_date.isoformat(),
                "source": "新浪主连",
            }
    return None


def build_quotes(codes, ts_call, now=None):
    """Return the most recent eligible closing snapshot for each supplied code."""
    now = now or dt.datetime.now(TZ)
    if now.tzinfo is None:
        now = now.replace(tzinfo=TZ)
    now = now.astimezone(TZ)

    today = now.date()
    window = dt.timedelta(days=45)
    try:
        days = _calendar(ts_call, today - window, today + window)
    except Exception:
        return {}

    cutoff = today if now.time() >= dt.time(15, 20) else today - dt.timedelta(days=1)
    day = next((day for day in reversed(days) if day <= cutoff), None)
    if day is None:
        return {}

    night_trade_date = None
    if now >= dt.datetime.combine(day, dt.time(23, 5), TZ):
        next_open = next((date for date in days if date > day), None)
        # Friday night belongs to Monday. A holiday closure suspends the
        # preceding night's session.
        next_weekday = day + dt.timedelta(days=3 if day.weekday() == 4 else 1)
        if next_open == next_weekday:
            night_trade_date = next_open

    result = {}
    symbols = dict.fromkeys(code.upper() for code in codes)
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = {code: pool.submit(_bars, code) for code in symbols}
        for code, future in futures.items():
            try:
                rows = future.result()
            except Exception:
                continue
            quote = _quote(rows, code, day, night_trade_date)
            if quote is not None:
                result[code] = quote
    return result
