"""Build a standalone phone page using the same daily run as the main site."""
import json
import math
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from session_quotes import build_quotes

EXTRA = {
    "大商所": "B豆二 JD鸡蛋 FB纤维板 RR粳米 LG原木",
    "郑商所": "RS菜籽 WH强麦 JR粳稻 RI早籼稻 LR晚籼稻 CY棉纱 CJ红枣 PK花生 SH烧碱 PR瓶片",
    "上期能源": "BC国际铜 EC集运指数欧线",
    "上期所": "BR丁二烯橡胶 AD铸造铝合金 OP胶版印刷纸",
    "广期所": "PT铂 PD钯",
}


def sina(code):
    symbol = code + "0"
    url = ("https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_"
           + symbol + "=/InnerFuturesNewService.getDailyKLine?symbol=" + symbol)
    try:
        with urllib.request.urlopen(url, timeout=6) as response:
            data = response.read(5_000_000)
        rows = json.loads(data[data.index(b"["):data.rindex(b"]") + 1])
        bars = {}
        for r in rows[-150:]:
            day = date.fromisoformat(r["d"]).isoformat()
            o, h, low, c = (float(r[k]) for k in "ohlc")
            if 0 < low <= min(o,c) <= max(o,c) <= h and math.isfinite(h):
                bars[day] = [day, o, h, low, c]
        return [bars[d] for d in sorted(bars)[-124:]]
    except Exception:
        return []


def write_page(out, items):
    if not items:
        raise ValueError("没有可用日线")
    template = (Path(__file__).resolve().parents[1] / "web" / "mobile.html").read_text(encoding="utf-8")
    encoded = json.dumps(items, ensure_ascii=False, allow_nan=False, separators=(",", ":")).replace("<", r"\u003c")
    target = Path(out) / "mobile"
    target.mkdir(exist_ok=True, parents=True)
    (target / "index.html").write_text(template.replace("/*MARKETS*/{}", encoded),encoding="utf-8")


def eligible_quote(quote, latest_day):
    if quote and quote["trade_date"] > latest_day and quote["at"][:10] >= latest_day:
        return quote
    return None


def export_mobile(out, cache, products, exchanges, multipliers, ts_call, main_codes=()):
    items = {}
    catalog = {code:(name, exchanges[ex]) for code,(name,ex) in products.items()}
    for exchange, group in EXTRA.items():
        for pair in group.split():
            code = re.match("[A-Z]+", pair)[0]
            catalog[code] = (pair[len(code):],exchange)
    for code,(name,exchange) in catalog.items():
        if code not in cache:
            continue
        df, margin, source = cache[code]
        if len(df) < 20:
            continue
        bars = [[r.date.strftime("%Y-%m-%d"), *[round(float(x),4) for x in (r.open,r.high,r.low,r.close)]]
                for r in df.tail(124).itertuples()
                if 0 < r.low <= min(r.open,r.close) <= max(r.open,r.close) <= r.high and math.isfinite(r.high)]
        if len(bars)<20:
            continue
        rates = []
        if (margin and re.fullmatch(r"[A-Za-z0-9.]+", str(margin["symbol"]))
                and margin["date"] == bars[-1][0].replace("-","")
                and all(0 < margin[k] <= 1 for k in ("long","short"))):
            rates = [{k:margin[k] for k in ("symbol","long","short")}]
        items[code] = dict(code=code,name=name,exchange=exchange,multiplier=multipliers[code],
                           bars=bars,rates=rates,source="Tushare" if source=="tushare" else "新浪主连")
    missing = [code for code in catalog if code not in items and code in multipliers]
    with ThreadPoolExecutor(max_workers=3) as pool:
        for code,bars in zip(missing,pool.map(sina, missing)):
            if len(bars)>=20:
                name,exchange=catalog[code]
                items[code]=dict(code=code,name=name,exchange=exchange,multiplier=multipliers[code],
                                 bars=bars,rates=[],source="新浪主连")
    quotes = build_quotes(sorted(set(items).union(main_codes)), ts_call)
    for code, item in items.items():
        quote = eligible_quote(quotes.get(code), item["bars"][-1][0])
        if quote is not None:
            item["quote"] = quote
    write_page(out, items)
    print(f"手机版导出完成，共 {len(items)} 个品种。", flush=True)
    return quotes
