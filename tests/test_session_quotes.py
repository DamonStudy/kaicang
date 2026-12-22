import datetime as dt
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import session_quotes as sq


class Frame:
    def __init__(self, *days):
        self.rows = [{"cal_date": day.replace("-", ""), "is_open": 1} for day in days]

    def iterrows(self):
        return iter(enumerate(self.rows))


def bar(stamp, price):
    return {"d": stamp, "c": price}


def quote(kind, price, stamp, trade_date):
    return {
        "kind": kind,
        "price": price,
        "at": stamp,
        "trade_date": trade_date,
        "source": "新浪主连",
    }


class QuotesTest(unittest.TestCase):
    def setUp(self):
        bars_patch = patch.object(sq, "_bars")
        self.bars = bars_patch.start()
        self.addCleanup(bars_patch.stop)
        self.calendar = Mock(return_value=Frame("2026-12-18", "2026-12-21", "2026-12-22"))

    def build(self, now, codes=("AG",)):
        return sq.build_quotes(codes, self.calendar, dt.datetime.fromisoformat(now))

    def test_calendar_failure_skips_quotes(self):
        self.calendar.side_effect = RuntimeError
        self.assertEqual({}, self.build("2026-12-18 23:10"))
        self.bars.assert_not_called()

    def test_day_snapshot_requires_completed_trade_day_and_exact_close(self):
        self.bars.return_value = [
            bar("2026-12-18 15:05:00", 105),
            bar("2026-12-18 15:00:00", 100),
            bar("2026-12-18 14:55:00", 99),
        ]
        self.assertEqual({}, self.build("2026-12-18 15:19"))
        expected = {"AG": quote("day", 100, "2026-12-18 15:00", "2026-12-18")}
        for now in ("2026-12-18 15:20", "2026-12-18 15:27", "2026-12-18 23:04"):
            with self.subTest(now=now):
                self.assertEqual(expected, self.build(now))

    def test_friday_night_persists_until_monday_close(self):
        self.bars.return_value = [
            bar("2026-12-18 15:00:00", 90),
            bar("2026-12-18 23:00:00", "98"),
            bar("2026-12-18 23:05:00", 100),
            bar("2026-12-19 00:00:00", 101),
            bar("2026-12-21 15:00:00", 110),
        ]
        expected = {"AG": quote("night", 98, "2026-12-18 23:00", "2026-12-21")}
        for now in (
            "2026-12-18 23:05",
            "2026-12-18 23:07",
            "2026-12-18 23:07+08:00",
            "2026-12-18 15:07+00:00",
            "2026-12-19 00:01",
            "2026-12-20 16:00",
            "2026-12-21 15:19",
        ):
            with self.subTest(now=now):
                self.assertEqual(expected, self.build(now))
        self.assertEqual(
            {"AG": quote("day", 110, "2026-12-21 15:00", "2026-12-21")},
            self.build("2026-12-21 15:27"),
        )

    def test_weekday_night_survives_midnight(self):
        self.bars.return_value = [bar("2026-12-21 23:00:00", 98)]
        self.assertEqual(
            {"AG": quote("night", 98, "2026-12-21 23:00", "2026-12-22")},
            self.build("2026-12-22 01:00"),
        )

    def test_exact_night_bar_for_any_code_and_day_fallback(self):
        self.bars.side_effect = lambda code: {
            "BB": [bar("2026-12-18 23:00:00", 98)],
            "IF": [bar("2026-12-18 15:00:00", 100)],
            "AG": [
                bar("2026-12-18 23:00:01", 101),
                bar("2026-12-18 23:05:00", 100),
                bar("2026-12-18 22:55:00", 99),
            ],
        }[code]
        self.assertEqual(
            {
                "BB": quote("night", 98, "2026-12-18 23:00", "2026-12-21"),
                "IF": quote("day", 100, "2026-12-18 15:00", "2026-12-18"),
            },
            self.build("2026-12-18 23:07", ["bb", "BB", "IF", "AG"]),
        )
        self.assertEqual(3, self.bars.call_count)

    def test_holiday_closure_preserves_day_snapshot(self):
        self.calendar.return_value = Frame("2026-02-13", "2026-02-24")
        self.bars.return_value = [
            bar("2026-02-13 15:00:00", 92),
            bar("2026-02-13 23:00:00", 98),
        ]
        expected = {"AG": quote("day", 92, "2026-02-13 15:00", "2026-02-13")}
        self.assertEqual(expected, self.build("2026-02-13 23:07"))
        self.assertEqual(expected, self.build("2026-02-22 23:07"))
        endpoint, params, fields = self.calendar.call_args.args
        self.assertEqual("trade_cal", endpoint)
        self.assertEqual("SHFE", params["exchange"])
        self.assertLessEqual(params["start_date"], "20260213")
        self.assertGreaterEqual(params["end_date"], "20260224")
        self.assertEqual("cal_date,is_open", fields)

    def test_missing_next_trading_day_skips_night_snapshot(self):
        self.calendar.return_value = Frame("2026-12-18")
        self.bars.return_value = [bar("2026-12-18 23:00:00", 98)]
        self.assertEqual({}, self.build("2026-12-18 23:07"))

    def test_missing_bars_and_invalid_prices_skip_quote(self):
        self.bars.side_effect = [
            None,
            [],
            RuntimeError("unavailable"),
            [bar("2026-12-18 23:00:00", value) for value in ("nan", "inf", -1, 0, True, None, "bad")],
        ]
        self.assertEqual({}, self.build("2026-12-18 23:07", ["A", "B", "C", "D"]))

    def test_treasury_futures_use_1515_close(self):
        self.bars.return_value = [
            bar("2026-12-18 15:20:00", 110),
            bar("2026-12-18 15:15:00", "109.125"),
            bar("2026-12-18 15:00:00", 109),
        ]
        for code in ("T", "TF", "TS", "TL"):
            with self.subTest(code=code):
                self.assertEqual(
                    {code: quote("day", 109.125, "2026-12-18 15:15", "2026-12-18")},
                    self.build("2026-12-18 23:07", [code]),
                )


if __name__ == "__main__":
    unittest.main()
