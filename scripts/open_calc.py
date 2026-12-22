#!/usr/bin/env python3
"""开仓体感计算器。

用主力连续的历史日线，回答：这个品种、这个方向、这么多手，
过去一段时间里，日内和拿一周，账户上曾经浮亏、浮盈到过多少钱。

不预测后面涨跌。每个历史交易日都当成「当天开盘按这个方向开仓」。

用法:
  python3 期货/scripts/open_calc.py --web
  python3 期货/scripts/open_calc.py 白银 --lots 1 --side 多
  python3 期货/scripts/open_calc.py 白银 --lots 1 --price 10038 --side 空
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import threading
import time
import urllib.request
import warnings
import webbrowser
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore", category=UserWarning)
warnings.filterwarnings("ignore", category=FutureWarning)

# 每跳一个报价点的盈亏（元/手）。来源：交易所标准合约。
# 鸡蛋报价是元/500千克，5吨/手，所以 1 个点 = 10 元，不是 5。
YUAN_PER_POINT = {
    "AG": 15, "AU": 1000, "CU": 5, "AL": 5, "ZN": 5, "PB": 5, "NI": 1, "SN": 1,
    "RB": 10, "HC": 10, "SS": 5, "WR": 10, "BU": 10, "RU": 10, "FU": 10, "SP": 10,
    "AO": 20, "BR": 5, "AD": 10, "OP": 40,
    "SC": 1000, "NR": 10, "LU": 10, "BC": 5, "EC": 50,
    "A": 10, "B": 10, "M": 10, "Y": 10, "P": 10, "C": 10, "CS": 10, "JD": 10,
    "RR": 10, "L": 5, "V": 5, "PP": 5, "EB": 5, "EG": 10, "PG": 20,
    "I": 100, "J": 100, "JM": 60, "FB": 10, "BB": 500, "LH": 16, "LG": 90,
    "SI": 5, "LC": 1, "PS": 3, "PT": 1000, "PD": 1000,
    "WH": 20, "PM": 50, "RI": 20, "LR": 20, "JR": 20, "AP": 10, "CJ": 5,
    "CF": 5, "CY": 5, "SR": 10, "RS": 10, "OI": 10, "RM": 10, "ZC": 100,
    "FG": 20, "SA": 20, "MA": 10, "PR": 15, "TA": 5, "UR": 20, "SM": 5, "SF": 5,
    "PF": 5, "PX": 5, "SH": 30, "PK": 5,
    "IF": 300, "IH": 300, "IC": 200, "IM": 200,
    "T": 10000, "TF": 10000, "TS": 20000, "TL": 10000,
}

# 最小变动价位（报价单位）。来源：Tushare fut_basic 的 quote_unit_desc，取最新合约。
TICK = {
    "AG": 1, "AU": 0.02, "CU": 10, "AL": 5, "ZN": 5, "PB": 5, "NI": 10, "SN": 10,
    "RB": 1, "HC": 1, "SS": 5, "WR": 1, "BU": 1, "RU": 5, "FU": 1, "SP": 2,
    "AO": 1, "BR": 5, "AD": 5, "OP": 2,
    "SC": 0.1, "NR": 5, "LU": 1, "BC": 10, "EC": 0.5,
    "A": 1, "B": 1, "M": 1, "Y": 1, "P": 1, "C": 1, "CS": 1, "JD": 1,
    "RR": 1, "L": 1, "V": 1, "PP": 1, "EB": 1, "EG": 1, "PG": 1,
    "I": 0.5, "J": 0.5, "JM": 0.5, "FB": 0.5, "BB": 0.05, "LH": 5, "LG": 0.5,
    "SI": 5, "LC": 20, "PS": 5, "PT": 0.05, "PD": 0.05,
    "WH": 1, "PM": 1, "RI": 1, "LR": 1, "JR": 1, "AP": 1, "CJ": 5,
    "CF": 5, "CY": 5, "SR": 1, "RS": 1, "OI": 1, "RM": 1, "ZC": 0.2,
    "FG": 1, "SA": 1, "MA": 1, "PR": 2, "TA": 2, "UR": 1, "SM": 2, "SF": 2,
    "PF": 2, "PX": 2, "SH": 1, "PK": 2,
    "IF": 0.2, "IH": 0.2, "IC": 0.2, "IM": 0.2,
    "T": 0.005, "TF": 0.005, "TS": 0.002, "TL": 0.01,
}

# 页面用的品种名和交易所。网页和导出不依赖新浪列表，CI 里没装 Akshare 也能跑。
PRODUCTS = {
    "CU": ("铜", "shfe"), "AL": ("铝", "shfe"), "ZN": ("锌", "shfe"), "PB": ("铅", "shfe"),
    "NI": ("镍", "shfe"), "SN": ("锡", "shfe"), "AG": ("白银", "shfe"), "AU": ("黄金", "shfe"),
    "AO": ("氧化铝", "shfe"), "SS": ("不锈钢", "shfe"), "RB": ("螺纹钢", "shfe"), "HC": ("热卷", "shfe"),
    "I": ("铁矿", "dce"), "J": ("焦炭", "dce"), "JM": ("焦煤", "dce"), "SF": ("硅铁", "czce"),
    "SM": ("锰硅", "czce"), "SC": ("原油", "ine"), "FU": ("燃油", "shfe"), "LU": ("低硫燃油", "ine"),
    "BU": ("沥青", "shfe"), "RU": ("橡胶", "shfe"), "NR": ("20号胶", "ine"), "TA": ("PTA", "czce"),
    "MA": ("甲醇", "czce"), "EG": ("乙二醇", "dce"), "L": ("塑料", "dce"), "PP": ("聚丙烯", "dce"),
    "V": ("PVC", "dce"), "EB": ("苯乙烯", "dce"), "SA": ("纯碱", "czce"), "FG": ("玻璃", "czce"),
    "UR": ("尿素", "czce"), "SP": ("纸浆", "shfe"), "PF": ("短纤", "czce"), "PG": ("液化气", "dce"),
    "PX": ("对二甲苯", "czce"), "M": ("豆粕", "dce"), "Y": ("豆油", "dce"), "P": ("棕榈", "dce"),
    "RM": ("菜粕", "czce"), "OI": ("菜油", "czce"), "A": ("豆一", "dce"), "C": ("玉米", "dce"),
    "CS": ("淀粉", "dce"), "CF": ("棉花", "czce"), "SR": ("白糖", "czce"), "LH": ("生猪", "dce"),
    "AP": ("苹果", "czce"), "SI": ("工业硅", "gfex"), "LC": ("碳酸锂", "gfex"), "PS": ("多晶硅", "gfex"),
    "IF": ("沪深300", "cffex"), "IH": ("上证50", "cffex"), "IC": ("中证500", "cffex"), "IM": ("中证1000", "cffex"),
    "T": ("十年国债", "cffex"), "TF": ("五年国债", "cffex"), "TS": ("二年国债", "cffex"), "TL": ("三十年国债", "cffex"),
}

# 页面按板块列常用品种。合约一律用主力，不在这里选月份。
BOARDS = [
    ("有色", ["CU", "AL", "ZN", "PB", "NI", "SN", "AG", "AU", "AO", "SS"]),
    ("黑色", ["RB", "HC", "I", "J", "JM", "SF", "SM"]),
    ("能化", ["SC", "FU", "LU", "BU", "RU", "NR", "TA", "MA", "EG", "L", "PP", "V", "EB", "SA", "FG", "UR", "SP", "PF", "PG", "PX"]),
    ("农产品", ["M", "Y", "P", "RM", "OI", "A", "C", "CS", "CF", "SR", "LH", "AP"]),
    ("新能源", ["SI", "LC", "PS"]),
    ("金融", ["IF", "IH", "IC", "IM", "T", "TF", "TS", "TL"]),
]

ALIASES = {
    "沪银": "白银", "银": "白银",
    "沪金": "黄金", "金": "黄金",
    "沪铜": "铜", "沪铝": "铝", "沪锌": "锌", "沪铅": "铅", "沪镍": "镍", "沪锡": "锡",
    "螺纹": "螺纹钢", "热卷": "热轧卷板",
    "燃油": "燃料油", "沥青": "石油沥青", "橡胶": "天然橡胶",
    "欧线": "集运", "集运": "集运",
    "菜油": "菜籽油", "菜粕": "菜籽粕",
    "棕榈": "棕榈油", "铁矿": "铁矿石",
    "玻璃": "玻璃", "纯碱": "纯碱",
}

EX_NAME = {
    "shfe": "上期所", "dce": "大商所", "czce": "郑商所",
    "cffex": "中金所", "ine": "上期能源", "gfex": "广期所",
}
# Tushare 合约后缀。保证金率有的所给小数（0.22），有的给百分数（9），后面统一换算。
TS_SUFFIX = {
    "shfe": "SHF", "dce": "DCE", "czce": "ZCE",
    "cffex": "CFX", "ine": "INE", "gfex": "GFE",
}

PRIMARY = 60
COMPARE = 120
WEEK = 5
GAP_SKIP = 0.08  # 隔夜跳空超过这个比例的一周窗口丢掉，多半是换月拼接
WEB_DIR = Path(__file__).resolve().parents[1] / "web"
TOKEN_FILE = Path(__file__).resolve().parent / ".tushare_token"
_LOCK = threading.Lock()
_CACHE = {"ak": None, "meta": None, "bars": {}, "margin_tables": {}}


class CalcError(Exception):
    pass


def _import_ak():
    import akshare as ak

    return ak


def money(x: float) -> str:
    neg = x < 0
    v = abs(float(x))
    if v >= 10000:
        body = f"{v / 10000:.1f}".rstrip("0").rstrip(".") + "万元"
    else:
        body = f"{round(v):,}元"
    return ("-" if neg else "") + body


def price_text(p: float) -> str:
    if abs(p - round(p)) < 1e-6:
        return f"{p:,.0f}"
    return f"{p:,.2f}".rstrip("0").rstrip(".")


def parse_side(text: str) -> str:
    t = text.strip().lower()
    if t in {"多", "long", "buy", "b", "l", "涨"}:
        return "long"
    if t in {"空", "short", "sell", "s", "跌"}:
        return "short"
    raise CalcError("方向请写 多 或 空")


def resolve_contract(meta: pd.DataFrame, query: str) -> pd.Series:
    q = ALIASES.get(query.strip(), query.strip())
    qu = q.upper().replace("连续", "")
    symbols = meta["symbol"].astype(str)
    names = meta["name"].astype(str)
    by_code = symbols.str.upper()
    code_key = qu if qu.endswith("0") else qu + "0"
    code_hit = meta[by_code == code_key]
    if len(code_hit) == 1:
        return code_hit.iloc[0]

    bare = names.str.replace("连续", "", regex=False)
    exact = meta[bare == q]
    if len(exact) == 1:
        return exact.iloc[0]
    if len(exact) > 1:
        opts = "、".join(f"{r['name']}({r['symbol']})" for _, r in exact.iterrows())
        raise CalcError(f"「{query}」对上多个品种：{opts}。请用代码，例如 AG。")

    hit = meta[names.str.contains(q, regex=False)]
    if hit.empty:
        raise CalcError(f"没找到「{query}」。可以写中文名或代码，例如 白银、AG。")
    starts = hit[bare.str.startswith(q) | names.str.startswith(q)]
    if len(starts) == 1:
        return starts.iloc[0]
    if len(hit) == 1:
        return hit.iloc[0]
    opts = "、".join(f"{r['name']}({r['symbol']})" for _, r in hit.iterrows())
    raise CalcError(f"「{query}」对上多个品种：{opts}。请写得更具体。")


def product_code(symbol: str) -> str:
    letters = "".join(ch for ch in symbol if ch.isalpha())
    return letters.upper()


def _ts_token() -> str:
    """先读同目录的 .tushare_token（# 开头的行忽略），没有再用环境变量 TUSHARE_TOKEN。"""
    try:
        lines = TOKEN_FILE.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in lines:
        text = line.strip()
        if text and not text.startswith("#"):
            return text
    return os.environ.get("TUSHARE_TOKEN", "").strip()


def _ts_call(api: str, params: dict, fields: str = "") -> pd.DataFrame:
    token = _ts_token()
    if not token:
        raise CalcError("没有 TUSHARE_TOKEN")
    payload = json.dumps(
        {"api_name": api, "token": token, "params": params, "fields": fields}
    ).encode()
    req = urllib.request.Request(
        "https://api.tushare.pro",
        data=payload,
        headers={"Content-Type": "application/json"},
    )
    for attempt in range(3):
        with urllib.request.urlopen(req, timeout=25) as resp:
            data = json.load(resp)
        msg = str(data.get("msg") or "")
        if data.get("code") == 0 or "每分钟" not in msg or attempt == 2:
            break
        time.sleep(61)
    if data.get("code") != 0:
        raise CalcError(data.get("msg") or "Tushare 查询失败")
    body = data.get("data") or {}
    cols = body.get("fields") or []
    rows = body.get("items") or []
    if not cols:
        return pd.DataFrame()
    return pd.DataFrame(rows, columns=cols)


def _ts_index(code: str, exchange: str) -> str:
    suffix = TS_SUFFIX.get(str(exchange).lower())
    if not suffix:
        raise CalcError(f"{exchange} 没有 Tushare 后缀")
    return f"{product_code(code)}.{suffix}"


def _finish_bars(df: pd.DataFrame) -> pd.DataFrame:
    df = df.dropna(subset=["open", "high", "low", "close"])
    df = df[(df["open"] > 0) & (df["high"] > 0) & (df["low"] > 0)]
    df = df.sort_values("date").drop_duplicates("date").reset_index(drop=True)
    prev = df["close"].shift(1)
    df["gap"] = (df["open"] / prev - 1).abs()
    return df


def fetch_bars_tushare(code: str, exchange: str) -> pd.DataFrame:
    """按主力映射把各合约日线拼成连续行情。最后一根是当前主力的收盘价。"""
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    end = now.strftime("%Y%m%d")
    start = (now - timedelta(days=450)).strftime("%Y%m%d")
    index = _ts_index(code, exchange)
    mapping = _ts_call(
        "fut_mapping",
        {"ts_code": index, "start_date": start, "end_date": end, "limit": 4000},
        "trade_date,mapping_ts_code",
    )
    if mapping.empty:
        raise CalcError(f"{index} 没有主力映射")
    frames = []
    for ts_code in mapping["mapping_ts_code"].dropna().unique():
        daily = _ts_call(
            "fut_daily",
            {"ts_code": str(ts_code), "start_date": start, "end_date": end, "limit": 4000},
            "ts_code,trade_date,open,high,low,close",
        )
        if not daily.empty:
            frames.append(daily)
    if not frames:
        raise CalcError(f"{index} 没有主力日线")
    bars = pd.concat(frames, ignore_index=True)
    merged = mapping.merge(bars, left_on=["trade_date", "mapping_ts_code"], right_on=["trade_date", "ts_code"])
    if merged.empty:
        raise CalcError(f"{index} 主力日线对不上")
    out = pd.DataFrame(
        {
            "date": pd.to_datetime(merged["trade_date"]),
            "open": pd.to_numeric(merged["open"], errors="coerce"),
            "high": pd.to_numeric(merged["high"], errors="coerce"),
            "low": pd.to_numeric(merged["low"], errors="coerce"),
            "close": pd.to_numeric(merged["close"], errors="coerce"),
            "contract": merged["mapping_ts_code"].astype(str),
        }
    )
    return _finish_bars(out)


def fetch_margin_tushare(code: str, exchange: str, asof: pd.Timestamp) -> dict | None:
    index = _ts_index(code, exchange)
    day = pd.Timestamp(asof).strftime("%Y%m%d")
    mapping = _ts_call(
        "fut_mapping",
        {"ts_code": index, "start_date": day, "end_date": day},
        "trade_date,mapping_ts_code",
    )
    if mapping.empty:
        mapping = _ts_call(
            "fut_mapping",
            {"ts_code": index, "start_date": (pd.Timestamp(asof) - pd.Timedelta(days=10)).strftime("%Y%m%d"), "end_date": day},
            "trade_date,mapping_ts_code",
        )
    if mapping.empty:
        return None
    mapped = str(mapping.sort_values("trade_date").iloc[-1]["mapping_ts_code"])
    settle = _ts_call(
        "fut_settle",
        {"ts_code": mapped, "trade_date": day},
        "ts_code,trade_date,long_margin_rate,short_margin_rate",
    )
    if settle.empty:
        return None
    row = settle.iloc[0]
    long_ratio = _as_ratio(row["long_margin_rate"])
    short_ratio = _as_ratio(row["short_margin_rate"]) or long_ratio
    if long_ratio is None:
        return None
    return {
        "date": str(row["trade_date"]),
        "symbol": str(row["ts_code"]),
        "long": long_ratio,
        "short": short_ratio,
        "exchange": TS_SUFFIX.get(str(exchange).lower(), exchange),
        "source": "tushare",
    }


def load_market(ak, symbol: str, exchange: str) -> tuple[pd.DataFrame, dict | None, str]:
    """优先 Tushare 的主力合约、收盘价和保证金率，失败再用 Akshare。"""
    if _ts_token():
        try:
            df = fetch_bars_tushare(symbol, exchange)
            if len(df) >= 20:
                margin = fetch_margin_tushare(symbol, exchange, df["date"].iloc[-1])
                return df, margin, "tushare"
        except Exception:
            pass
    ak = ak or _import_ak()
    df = fetch_bars(ak, symbol)
    margin = fetch_margin(ak, exchange, product_code(symbol), df["date"].iloc[-1], float(df["close"].iloc[-1]))
    if margin is not None:
        margin = {**margin, "source": "akshare"}
    return df, margin, "akshare"


def fetch_bars(ak, code: str) -> pd.DataFrame:
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    end = now.strftime("%Y%m%d")
    start = (now - timedelta(days=450)).strftime("%Y%m%d")
    raw = ak.futures_main_sina(symbol=code, start_date=start, end_date=end)
    if raw is None or raw.empty:
        raise CalcError(f"{code} 没有拉到日线。")
    df = raw.rename(
        columns={"日期": "date", "开盘价": "open", "最高价": "high", "最低价": "low", "收盘价": "close"}
    )
    df["date"] = pd.to_datetime(df["date"])
    for c in ("open", "high", "low", "close"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.dropna(subset=["open", "high", "low", "close"])
    df = df[(df["open"] > 0) & (df["high"] > 0) & (df["low"] > 0)]
    df = df.sort_values("date").drop_duplicates("date").reset_index(drop=True)
    prev = df["close"].shift(1)
    df["gap"] = (df["open"] / prev - 1).abs()
    return df


def _as_ratio(value) -> float | None:
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return None
    text = str(value).strip().replace("%", "")
    if text == "" or text.lower() == "nan":
        return None
    try:
        num = float(text)
    except ValueError:
        return None
    if num > 1:
        num = num / 100.0
    if num <= 0 or num >= 1.5:
        return None
    return num


def fetch_margin(ak, exchange: str, product: str, asof: pd.Timestamp, entry: float) -> dict | None:
    market = {"shfe": "SHFE", "czce": "CZCE", "cffex": "CFFEX", "ine": "INE", "gfex": "GFEX"}.get(
        str(exchange).lower()
    )
    if market is None:
        return None
    day = asof.strftime("%Y%m%d")
    try:
        raw = ak.futures_settle(date=day, market=market)
    except Exception:
        return None
    if raw is None or raw.empty or "variety" not in raw.columns:
        return None
    sub = raw[raw["variety"].astype(str).str.upper() == product].copy()
    if sub.empty:
        return None
    ratio_col = "spec_long_margin_ratio" if "spec_long_margin_ratio" in sub.columns else "long_margin_ratio"
    if ratio_col not in sub.columns:
        return None
    sub["ratio"] = sub[ratio_col].map(_as_ratio)
    sub = sub.dropna(subset=["ratio"])
    if sub.empty:
        return None
    if "settle_price" in sub.columns:
        sub["settle_price"] = pd.to_numeric(sub["settle_price"], errors="coerce")
        priced = sub.dropna(subset=["settle_price"])
        if not priced.empty:
            near = priced[(priced["settle_price"] - entry).abs() <= max(entry * 0.08, 1)]
            sub = near if not near.empty else priced
    # 同一品种远月保证金往往更低。结算价接近的合约里取较高一档，贴近主力/近月。
    row = sub.sort_values("ratio", ascending=False).iloc[0]
    ratio = float(row["ratio"])
    # 空头保证金若单独给出且方向是空，下面由调用方决定；这里先给多头投机比例
    short_ratio = ratio
    if "spec_short_margin_ratio" in row.index:
        alt = _as_ratio(row["spec_short_margin_ratio"])
        if alt is not None:
            short_ratio = alt
    return {
        "date": day,
        "symbol": str(row["symbol"]),
        "long": ratio,
        "short": short_ratio,
        "exchange": market,
    }


def _stats(s: pd.Series) -> dict:
    s = s.dropna()
    if s.empty:
        return {}
    return {
        "n": int(len(s)),
        "p50": float(s.quantile(0.5)),
        "p80": float(s.quantile(0.8)),
        "p95": float(s.quantile(0.95)),
    }


def _scale(pct: pd.Series, entry: float, mult: float, lots: float) -> pd.Series:
    return pct * entry * mult * lots


def intraday_frame(df: pd.DataFrame, side: str) -> pd.DataFrame:
    x = df.copy()
    down = (x["open"] - x["low"]) / x["open"]
    up = (x["high"] - x["open"]) / x["open"]
    span = (x["high"] - x["low"]) / x["open"]
    settle = (x["close"] - x["open"]) / x["open"]
    if side == "long":
        x["adverse"] = down.clip(lower=0)
        x["favorable"] = up.clip(lower=0)
        x["close_pnl"] = settle
    else:
        x["adverse"] = up.clip(lower=0)
        x["favorable"] = down.clip(lower=0)
        x["close_pnl"] = -settle
    x["span"] = span.clip(lower=0)
    return x


def summarize_intraday(df: pd.DataFrame, side: str, entry: float, mult: float, lots: float, mark: float) -> dict:
    x = intraday_frame(df, side)
    adv = _scale(x["adverse"], entry, mult, lots)
    fav = _scale(x["favorable"], entry, mult, lots)
    span = _scale(x["span"], entry, mult, lots)
    close = _scale(x["close_pnl"], entry, mult, lots)
    raw_span = (df["high"] - df["low"]) * mult * lots
    out = {
        "n": int(len(x)),
        "start": df["date"].iloc[0],
        "end": df["date"].iloc[-1],
        "px0": float(df["close"].iloc[0]),
        "px1": float(df["close"].iloc[-1]),
        "span": _stats(span),
        "span_mean": float(span.mean()),
        "adverse": _stats(adv),
        "favorable": _stats(fav),
        "close": _stats(close),
        "raw_span_p50": float(raw_span.median()),
    }
    if mark and mark > 0:
        hit = adv >= mark
        out["mark_n"] = int(hit.sum())
        out["mark_still_loss"] = int(((hit) & (close < 0)).sum())
    deep = adv >= adv.median()
    out["deep_n"] = int(deep.sum())
    out["deep_close_p50"] = float(close[deep].median()) if deep.any() else 0.0
    out["deep_back_to_green"] = int(((deep) & (close > 0)).sum())
    imax = span.idxmax()
    out["worst_day"] = df.loc[imax, "date"]
    out["worst_span"] = float(span.loc[imax])
    if not adv.empty:
        i_loss = adv.idxmax()
        out["adverse_max"] = float(adv.loc[i_loss])
        out["adverse_max_day"] = df.loc[i_loss, "date"]
    if not fav.empty:
        i_gain = fav.idxmax()
        out["favorable_max"] = float(fav.loc[i_gain])
        out["favorable_max_day"] = df.loc[i_gain, "date"]
    return out


def summarize_week(df: pd.DataFrame, side: str, entry: float, mult: float, lots: float, window: int) -> dict:
    """开盘价开仓，含当天共 5 个交易日。跳过窗口内隔夜跳空过大的样本。"""
    n = len(df)
    start_i = max(0, n - window - (WEEK - 1))
    last_i = n - WEEK
    advs, favs, closes = [], [], []
    skipped = 0
    used = 0
    for i in range(start_i, last_i + 1):
        sl = df.iloc[i : i + WEEK]
        if len(sl) < WEEK:
            continue
        if sl["gap"].iloc[1:].gt(GAP_SKIP).any():
            skipped += 1
            continue
        base = float(sl["open"].iloc[0])
        if base <= 0:
            continue
        if side == "long":
            adv = (base - float(sl["low"].min())) / base
            fav = (float(sl["high"].max()) - base) / base
            pnl = (float(sl["close"].iloc[-1]) - base) / base
        else:
            adv = (float(sl["high"].max()) - base) / base
            fav = (base - float(sl["low"].min())) / base
            pnl = (base - float(sl["close"].iloc[-1])) / base
        advs.append(max(adv, 0) * entry * mult * lots)
        favs.append(max(fav, 0) * entry * mult * lots)
        closes.append(pnl * entry * mult * lots)
        used += 1
    adv_s = pd.Series(advs, dtype=float)
    fav_s = pd.Series(favs, dtype=float)
    return {
        "n": used,
        "skipped": skipped,
        "adverse": _stats(adv_s),
        "favorable": _stats(fav_s),
        "close": _stats(pd.Series(closes, dtype=float)),
        "adverse_max": float(adv_s.max()) if used else None,
        "favorable_max": float(fav_s.max()) if used else None,
    }


def _chart(df: pd.DataFrame, side: str, entry: float, mult: float, lots: float) -> dict:
    """最近一段日线。一天标出高低差最大的那根，一周标出浮亏最深的那一段。"""
    x = intraday_frame(df, side)
    span = _scale(x["span"], entry, mult, lots)
    day_i = int(span.idxmax())
    week_from = None
    week_yuan = -1.0
    n = len(df)
    for i in range(0, n - WEEK + 1):
        sl = df.iloc[i : i + WEEK]
        if sl["gap"].iloc[1:].gt(GAP_SKIP).any():
            continue
        base = float(sl["open"].iloc[0])
        if base <= 0:
            continue
        if side == "long":
            raw = (base - float(sl["low"].min())) / base
        else:
            raw = (float(sl["high"].max()) - base) / base
        yuan = max(raw, 0.0) * entry * mult * lots
        if yuan > week_yuan:
            week_yuan = yuan
            week_from = i
    candles = [
        {
            "d": f"{row.date:%m-%d}",
            "o": round(float(row.open), 4),
            "h": round(float(row.high), 4),
            "l": round(float(row.low), 4),
            "c": round(float(row.close), 4),
        }
        for row in df.itertuples(index=False)
    ]
    week = None
    if week_from is not None:
        week = {
            "from": week_from,
            "to": week_from + WEEK - 1,
            "d0": candles[week_from]["d"],
            "d1": candles[week_from + WEEK - 1]["d"],
            "yuan": money(week_yuan),
        }
    return {
        "candles": candles,
        "edge": "low" if side == "long" else "high",
        "day": {"i": day_i, "d": candles[day_i]["d"], "yuan": money(float(span.iloc[day_i]))},
        "week": week,
    }


def band(stats: dict) -> str:
    if not stats:
        return "样本不够"
    return f"一半 {money(stats['p50'])}，八成日子不超过 {money(stats['p80'])}，较极端 {money(stats['p95'])}"


def close_band(stats: dict) -> str:
    """收盘盈亏可正可负，「不超过」会把大亏说成上限，这里改成一半/两成。"""
    if not stats:
        return "样本不够"
    mid = stats["p50"]
    mid_txt = f"赚 {money(mid)}" if mid >= 0 else f"亏 {money(abs(mid))}"
    return f"一半大约{mid_txt}，只有两成日子好过 {money(stats['p80'])}"


def render(
    name: str,
    symbol: str,
    exchange: str,
    lots: float,
    side: str,
    entry: float,
    entry_is_last: bool,
    mult: float,
    margin: dict | None,
    primary: dict,
    week: dict,
    compare_span_p50: float | None,
    mark: float,
) -> str:
    side_cn = "做多" if side == "long" else "做空"
    lines = [
        f"{name} {lots:g}手 {side_cn}，开仓价 {price_text(entry)}"
        + ("（最近收盘，要算别的点位加 --price）" if entry_is_last else ""),
        f"1个点 = {mult:g}元，这笔名义约 {money(entry * mult * lots)}。",
    ]
    if margin:
        ratio = margin["long"] if side == "long" else margin["short"]
        m_yuan = entry * mult * lots * ratio
        ex = EX_NAME.get(exchange.lower(), margin["exchange"])
        lines.append(
            f"交易所投机保证金约 {ratio * 100:.0f}%（{margin['date']} {ex} {margin['symbol']}），大约 {money(m_yuan)}。"
            "期货公司通常再加几个点，以你账户为准。"
        )
    else:
        lines.append("这次没取到交易所保证金，下面只谈盈亏金额。")
        m_yuan = None

    p0, p1 = primary["px0"], primary["px1"]
    trend = "跌" if p1 < p0 else "涨"
    lines.append("")
    lines.append(
        f"样本是近{primary['n']}个交易日（{primary['start']:%m-%d}~{primary['end']:%m-%d}），"
        f"收盘从 {price_text(p0)} {trend}到 {price_text(p1)}。"
        "每个交易日都当成开盘按这个方向开仓。金额用历史涨跌幅换到你这个开仓价，不是预测。"
    )
    lines.append("商品日线一般已经含夜盘。股指、国债没有夜盘。")
    lines.append("")
    lines.append(f"日内来回晃：{band(primary['span'])}")
    lines.append(f"当天最深浮亏：{band(primary['adverse'])}")
    lines.append(f"当天最深浮盈：{band(primary['favorable'])}")
    lines.append(f"收到收盘：{close_band(primary['close'])}")
    if m_yuan and primary["adverse"]:
        lines.append(
            f"最常见的那种日内浮亏，大约是保证金的 {primary['adverse']['p50'] / m_yuan * 100:.0f}%。"
        )
    lines.append(
        f"不换算的话，这{primary['n']}天账户里一天来回的中位数是 {money(primary['raw_span_p50'])}（当时的价格，不是你的开仓价）。"
    )
    if mark and mark > 0 and "mark_n" in primary:
        lines.append(
            f"当天浮亏超过 {money(mark)}：{primary['mark_n']}/{primary['n']} 天，"
            f"其中收到收盘还在亏的有 {primary['mark_still_loss']} 天。"
        )
    if primary["deep_n"]:
        lines.append(
            f"浮亏深过中位数的 {primary['deep_n']} 天里，收盘中位数仍是 {money(primary['deep_close_p50'])}，"
            f"只有 {primary['deep_back_to_green']} 天收到转盈。盘中那一下经常不会当天回来。"
        )
    lines.append(
        f"这段里晃得最狠的一天是 {primary['worst_day']:%m-%d}，来回约 {money(primary['worst_span'])}。"
    )

    lines.append("")
    if week["adverse"]:
        lines.append(
            f"拿一周（含当天共{WEEK}个交易日，去掉隔夜跳空超过 {GAP_SKIP * 100:.0f}% 的窗口，剩 {week['n']} 段）："
        )
        lines.append(f"一周最深浮亏：{band(week['adverse'])}")
        lines.append(f"一周最深浮盈：{band(week['favorable'])}")
        lines.append(f"第{WEEK}个交易日收盘：{close_band(week['close'])}")
        move = p1 / p0 - 1
        against = (side == "long" and move <= -0.08) or (side == "short" and move >= 0.08)
        if against:
            lines.append(
                f"这{primary['n']}天本身{trend}了 {abs(move) * 100:.0f}%，"
                f"{side_cn}拿一周的浮亏会被这段方向放大。日内来回那一行不看方向，更适合先建立手感。"
            )
    else:
        lines.append("一周的样本不够，没有给持有数字。")

    if compare_span_p50 is not None and primary["span"]:
        a, b = primary["span"]["p50"], compare_span_p50
        if a > 0 and abs(b - a) / a >= 0.2:
            lines.append(f"拉长到近{COMPARE}天，日内来回的中位数是 {money(b)}，和这{primary['n']}天不是一档。")
        elif a > 0:
            lines.append(f"拉长到近{COMPARE}天，日内来回的中位数仍是 {money(b)}，和最近差不多。")

    lines.append("")
    lines.append("以上都是历史里发生过的幅度，不是后面还会这样走。")
    return "\n".join(lines)


def _pct(amount: float, equity: float | None) -> str | None:
    if not equity:
        return None
    value = amount / equity * 100
    text = f"{value:.0f}%" if value >= 10 else f"{value:.1f}%"
    return text.replace(".0%", "%")


def _fit(ok: str, over: str, stats: dict, mark: float, equity: float | None) -> dict | None:
    if not stats:
        return None
    crossed = bool(mark and mark > 0 and stats["p80"] > mark)
    if not mark or mark <= 0:
        verdict, level = "还没填你能接受的浮亏", "need_line"
    elif crossed:
        verdict, level = over, "no"
    else:
        verdict, level = ok, "ok"
    return {
        "verdict": verdict,
        "level": level,
        "usual": money(stats["p50"]),
        "usual_pct": _pct(stats["p50"], equity),
        "hard": money(stats["p80"]),
        "hard_pct": _pct(stats["p80"], equity),
    }


def _levels(stats: dict) -> dict | None:
    if not stats:
        return None
    return {
        "p50": money(stats["p50"]),
        "p80": money(stats["p80"]),
        "p95": money(stats["p95"]),
        "p50_raw": stats["p50"],
        "p95_raw": stats["p95"],
    }


def calculate(
    product: str,
    lots: float = 1,
    price: float | None = None,
    side: str = "多",
    window: int = PRIMARY,
    mark: float = 3000,
    multiplier: float | None = None,
    equity: float | None = None,
    ak=None,
    meta: pd.DataFrame | None = None,
    df: pd.DataFrame | None = None,
    pre_margin: dict | None = None,
    source: str | None = None,
) -> dict:
    if not str(product or "").strip():
        raise CalcError("先填品种，例如白银。")
    if lots <= 0:
        raise CalcError("手数要大于 0")
    if equity is not None and equity <= 0:
        raise CalcError("账户资金要大于 0")
    if window < 20:
        raise CalcError("样本至少 20 个交易日")

    side_key = parse_side(side)
    if ak is None:
        ak = _import_ak()
    if meta is None:
        meta = ak.futures_display_main_sina()
    row = resolve_contract(meta, product)
    symbol = str(row["symbol"])
    code = product_code(symbol)
    mult = multiplier if multiplier else YUAN_PER_POINT.get(code)
    if not mult:
        raise CalcError(f"{code} 没有内置合约乘数。")

    if df is None:
        df, pre_margin, source = load_market(ak, symbol, str(row["exchange"]))
    if len(df) < window:
        raise CalcError(f"{symbol} 只有 {len(df)} 根日线，不够 {window} 天。")

    entry_is_last = price is None
    entry = float(df["close"].iloc[-1] if entry_is_last else price)
    if entry <= 0:
        raise CalcError("开仓价要大于 0")

    primary_df = df.iloc[-window:].reset_index(drop=True)
    primary = summarize_intraday(primary_df, side_key, entry, mult, lots, mark)
    week = summarize_week(df, side_key, entry, mult, lots, window)
    longer = None
    compare_span = None
    if len(df) >= COMPARE:
        longer = summarize_intraday(df.iloc[-COMPARE:].reset_index(drop=True), side_key, entry, mult, lots, 0)
        compare_span = longer["span"].get("p50")

    margin = pre_margin
    if margin is None:
        margin = fetch_margin(ak, str(row["exchange"]), code, df["date"].iloc[-1], entry)
        source = source or "akshare"
    text = render(
        name=str(row["name"]),
        symbol=symbol,
        exchange=str(row["exchange"]),
        lots=lots,
        side=side_key,
        entry=entry,
        entry_is_last=entry_is_last,
        mult=mult,
        margin=margin,
        primary=primary,
        week=week,
        compare_span_p50=compare_span,
        mark=mark,
    )

    m_yuan = None
    margin_ratio = None
    margin_out = None
    if margin:
        ratio = margin["long"] if side_key == "long" else margin["short"]
        margin_ratio = ratio
        m_yuan = entry * mult * lots * ratio
        margin_out = {
            "text": (
                f"交易所保证金约 {ratio * 100:.0f}%"
                f"（{margin['date']} {EX_NAME.get(str(row['exchange']).lower(), margin['exchange'])} {margin['symbol']}）"
                f"，大约 {money(m_yuan)}。期货公司通常再高一截。"
            ),
            "yuan": money(m_yuan),
            "ratio": f"{ratio * 100:.0f}%",
            "ratio_raw": ratio,
            "contract": str(margin["symbol"]),
            "date": margin["date"],
            "exchange": EX_NAME.get(str(row["exchange"]).lower(), margin["exchange"]),
        }
    notional = entry * mult * lots
    adv = primary["adverse"]
    move = primary["px1"] / primary["px0"] - 1
    against = (side_key == "long" and move <= -0.08) or (side_key == "short" and move >= 0.08)
    trend = "跌" if primary["px1"] < primary["px0"] else "涨"
    trend_note = None
    if against and week["adverse"]:
        trend_note = (
            f"这{primary['n']}天本身{trend}了 {abs(move) * 100:.0f}%，"
            f"{'做多' if side_key == 'long' else '做空'}拿一周的浮亏会被这段方向放大。先看日内来回。"
        )
    compare_note = None
    if compare_span is not None and primary["span"]:
        a = primary["span"]["p50"]
        if a > 0 and abs(compare_span - a) / a >= 0.2:
            compare_note = f"拉长到近{COMPARE}天，日内来回的中位数是 {money(compare_span)}，和这{primary['n']}天不是一档。"
        elif a > 0:
            compare_note = f"拉长到近{COMPARE}天，日内来回的中位数仍是 {money(compare_span)}，和最近差不多。"

    return {
        "symbol": symbol,
        "name": str(row["name"]),
        "side": "做多" if side_key == "long" else "做空",
        "lots": lots,
        "entry": price_text(entry),
        "entry_is_last": entry_is_last,
        "point": f"1个点 = {mult:g}元，名义约 {money(notional)}",
        "setup": {
            "entry": price_text(entry),
            "entry_note": "用的最近收盘" if entry_is_last else "你填的开仓价",
            "point_value": f"{mult:g}元",
            "notional": money(notional),
            "margin": money(m_yuan) if m_yuan is not None else None,
            "margin_ratio": f"{margin_ratio * 100:.0f}%" if margin_ratio is not None else None,
            "margin_note": (
                f"{margin_out['exchange']} {margin_out['contract']} · {margin_out['date']} 交易所投机保证金"
                if margin_out
                else "这次没取到交易所保证金"
            ),
            "equity": money(equity) if equity else None,
            "equity_pct": _pct(m_yuan, equity) if m_yuan is not None else None,
            "broker_note": "期货公司通常再高几个点，以你账户为准。" if margin_out else None,
            "contract": (margin_out["contract"].split(".")[0] if margin_out and margin_out.get("contract") else None),
            "source": "Tushare" if source == "tushare" else "Akshare",
        },
        "margin": margin_out,
        "sample": (
            f"近{primary['n']}个交易日（{primary['start']:%m-%d}~{primary['end']:%m-%d}），"
            f"收盘从 {price_text(primary['px0'])} {trend}到 {price_text(primary['px1'])}。"
            "按开盘开仓，用历史涨跌幅换到你这个价。"
        ),
        "day_adverse": _levels(adv),
        "day_favorable": _levels(primary["favorable"]),
        "day_span": _levels(primary["span"]),
        "day_close": close_band(primary["close"]),
        "margin_pct": round(adv["p50"] / m_yuan * 100) if m_yuan and adv else None,
        "raw_span": money(primary["raw_span_p50"]),
        "mark": money(mark) if mark and mark > 0 else None,
        "mark_n": primary.get("mark_n"),
        "mark_still_loss": primary.get("mark_still_loss"),
        "sample_n": primary["n"],
        "deep_n": primary["deep_n"],
        "deep_close": money(primary["deep_close_p50"]),
        "deep_green": primary["deep_back_to_green"],
        "worst_day": f"{primary['worst_day']:%m-%d}",
        "worst_span": money(primary["worst_span"]),
        "week_n": week["n"],
        "week_adverse": _levels(week["adverse"]),
        "week_favorable": _levels(week["favorable"]),
        "week_close": close_band(week["close"]) if week["close"] else None,
        "day_swing": {
            "avg": money(primary["span_mean"]),
            "avg_pct": _pct(primary["span_mean"], equity),
            "max": money(primary["worst_span"]),
            "max_pct": _pct(primary["worst_span"], equity),
            "max_day": f"{primary['worst_day']:%m-%d}",
        },
        "risk": {
            "sample": (
                f"近{primary['n']}个交易日（{primary['start']:%m-%d}~{primary['end']:%m-%d}）"
            ),
            "day": {
                "avg": money(primary["span_mean"]),
                "avg_pct": _pct(primary["span_mean"], equity),
                "max_loss": money(primary.get("adverse_max", 0)),
                "max_loss_pct": _pct(primary.get("adverse_max", 0), equity),
                "max_loss_day": (
                    f"{primary['adverse_max_day']:%m-%d}" if primary.get("adverse_max_day") is not None else None
                ),
                "max_gain": money(primary.get("favorable_max", 0)),
                "max_gain_pct": _pct(primary.get("favorable_max", 0), equity),
                "max_gain_day": (
                    f"{primary['favorable_max_day']:%m-%d}" if primary.get("favorable_max_day") is not None else None
                ),
            },
            "week": {
                "n": week["n"],
                "usual_loss": money(week["adverse"]["p50"]) if week["adverse"] else None,
                "usual_loss_pct": _pct(week["adverse"]["p50"], equity) if week["adverse"] else None,
                "max_loss": money(week["adverse_max"]) if week.get("adverse_max") is not None else None,
                "max_loss_pct": _pct(week["adverse_max"], equity) if week.get("adverse_max") is not None else None,
                "max_gain": money(week["favorable_max"]) if week.get("favorable_max") is not None else None,
                "max_gain_pct": _pct(week["favorable_max"], equity) if week.get("favorable_max") is not None else None,
            },
            "trend_note": trend_note,
        },
        "fit_day": _fit("日内还在你的线里", "日内会越过你的线", adv, mark, equity),
        "fit_week": _fit("拿一周还在你的线里", "拿一周会越过你的线", week["adverse"], mark, equity),
        "chart": _chart(primary_df, side_key, entry, mult, lots),
        "trend_note": trend_note,
        "compare_note": compare_note,
        "text": text,
    }


def _boards() -> list[dict]:
    boards = []
    for title, codes in BOARDS:
        products = [
            {"code": code, "name": PRODUCTS[code][0]}
            for code in codes
            if code in PRODUCTS and code in YUAN_PER_POINT
        ]
        if products:
            boards.append({"name": title, "products": products})
    return boards


def _contract_label(ts_code: str, exchange: str) -> str | None:
    base = str(ts_code or "").split(".")[0]
    if not base:
        return None
    return base if str(exchange).lower() in {"czce", "cffex"} else base.lower()


def market_payload(product: str) -> dict:
    """页面要的品种参数和最近 COMPARE+1 根日线。日度、周度在浏览器里算。"""
    code = str(product or "").strip().upper()
    if code not in PRODUCTS:
        raise CalcError("先从列表里选品种。")
    name, exchange = PRODUCTS[code]
    with _LOCK:
        packed = _CACHE["bars"].get(code)
        if packed is None:
            packed = load_market(_CACHE["ak"], code + "0", exchange)
            _CACHE["bars"][code] = packed
    df, margin, source = packed
    mult = YUAN_PER_POINT[code]
    if len(df) < COMPARE + 1:
        raise CalcError(f"{name} 只有 {len(df)} 根日线，不够 {COMPARE} 天。")
    has_contract = "contract" in df.columns
    tail = df.iloc[-(COMPARE + 1):]
    bars = []
    for i, r in tail.iterrows():
        roll = bool(has_contract and i > 0 and df.at[i, "contract"] != df.at[i - 1, "contract"])
        bars.append([
            f"{r['date']:%m-%d}",
            round(float(r["open"]), 4), round(float(r["high"]), 4),
            round(float(r["low"]), 4), round(float(r["close"]), 4),
            int(roll),
        ])
    last = df.iloc[-1]
    if has_contract:
        contract = _contract_label(df["contract"].iloc[-1], exchange)
    else:
        contract = _contract_label(margin["symbol"], exchange) if margin else None
    return {
        "code": code,
        "name": name,
        "contract": contract,
        "source": "Tushare" if source == "tushare" else "Akshare",
        "multiplier": mult,
        "tick": TICK.get(code),
        "margin_long": margin["long"] if margin else None,
        "margin_short": margin["short"] if margin else None,
        "last_price": round(float(last["close"]), 4),
        "last_date": f"{last['date']:%m-%d}",
        "bars": bars,
    }


def _write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def export_site(out_dir: str) -> None:
    """导出静态站：index.html + data/。每天收盘后跑一次，整个目录直接放到静态托管。"""
    out = Path(out_dir).resolve()
    (out / "data" / "market").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(WEB_DIR / "index.html", out / "index.html")
    boards = _boards()
    _write_json(out / "data" / "boards.json", {"boards": boards})
    done, failed = {}, []
    for board in boards:
        for item in board["products"]:
            code = item["code"]
            try:
                payload = market_payload(code)
                _write_json(out / "data" / "market" / f"{code}.json", payload)
                done[code] = payload
                print(f"ok   {code} {item['name']}", flush=True)
            except Exception as exc:
                failed.append(code)
                print(f"fail {code} {item['name']}：{exc}", flush=True)
    _write_json(
        out / "data" / "meta.json",
        {"updated": datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M"), "products": len(done), "failed": failed},
    )
    print(f"导出到 {out}：成功 {len(done)} 个，失败 {len(failed)} 个。", flush=True)
    if not done:
        raise SystemExit("一个品种都没导出来。")

    from mobile_site import eligible_quote, export_mobile
    quotes = export_mobile(out, _CACHE["bars"], PRODUCTS, EX_NAME, YUAN_PER_POINT, _ts_call, done)
    for code, payload in done.items():
        df, _, _ = _CACHE["bars"][code]
        latest_day = df.iloc[-1]["date"].strftime("%Y-%m-%d")
        quote = eligible_quote(quotes.get(code), latest_day)
        if quote is not None:
            payload["quote"] = quote
            _write_json(out / "data" / "market" / f"{code}.json", payload)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def _send(self, code: int, body: bytes, content_type: str):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, payload: dict):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(code, body, "application/json; charset=utf-8")

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            page = WEB_DIR / "index.html"
            if not page.exists():
                self._send(500, "页面文件缺失".encode(), "text/plain; charset=utf-8")
                return
            self._send(200, page.read_bytes(), "text/html; charset=utf-8")
            return
        if path == "/data/boards.json":
            self._json(200, {"boards": _boards()})
            return
        if path.startswith("/data/market/") and path.endswith(".json"):
            code = path[len("/data/market/"):-len(".json")]
            try:
                self._json(200, market_payload(code))
            except CalcError as exc:
                self._json(400, {"error": str(exc)})
            except Exception as exc:
                self._json(500, {"error": f"行情没取到：{exc}"})
            return
        self._send(404, b"not found", "text/plain")


def serve(port: int):
    last_error = None
    httpd = None
    chosen = port
    for candidate in range(port, port + 10):
        try:
            httpd = ThreadingHTTPServer(("127.0.0.1", candidate), Handler)
            chosen = candidate
            break
        except OSError as exc:
            last_error = exc
    if httpd is None:
        raise SystemExit(f"网页端口没打开：{last_error}")
    url = f"http://127.0.0.1:{chosen}"
    print(f"开仓计算器已打开 {url}", flush=True)
    print("关掉这个窗口就停。", flush=True)
    webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停下")
    finally:
        httpd.server_close()


def main():
    parser = argparse.ArgumentParser(description="期货开仓体感计算器")
    parser.add_argument("product", nargs="?", help="品种中文名或代码，例如 白银、AG")
    parser.add_argument("--lots", type=float, default=1, help="手数，默认 1")
    parser.add_argument("--price", type=float, default=None, help="开仓点位，默认最近收盘")
    parser.add_argument("--side", help="方向：多 或 空")
    parser.add_argument("--window", type=int, default=PRIMARY, help="主样本交易日数，默认 60")
    parser.add_argument("--mark", type=float, default=3000, help="心里那条浮亏线，默认 3000 元，0 表示不写")
    parser.add_argument("--multiplier", type=float, default=None, help="手动指定每点盈亏（元/手）")
    parser.add_argument("--web", action="store_true", help="打开本机网页")
    parser.add_argument("--port", type=int, default=8765, help="网页端口，默认 8765")
    parser.add_argument("--export", metavar="DIR", help="导出静态站到这个目录（页面 + 全部品种数据）")
    args = parser.parse_args()
    if args.export:
        export_site(args.export)
        return
    if args.web:
        serve(args.port)
        return
    if not args.product or not args.side:
        raise SystemExit("请提供品种和方向，或用 --web 打开网页。")
    try:
        result = calculate(
            args.product, args.lots, args.price, args.side, args.window, args.mark, args.multiplier
        )
    except CalcError as exc:
        raise SystemExit(str(exc))
    print(result["text"])


if __name__ == "__main__":
    main()
