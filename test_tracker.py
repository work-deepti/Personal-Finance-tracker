"""Calculation, import and corporate-action tests. Price sources are simulated."""
import base64
import datetime
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import storage
import tracker

STOCKS = {"RELIANCE.NS": (1500, "INR"), "HDFCBANK.NS": (860, "INR"), "KVB.NS": (200, "INR"),
          "DEM.NS": (100, "INR"), "AAPL": (200, "USD"), "VOD.L": (100, "GBp"),
          "USDINR=X": (90, "INR"), "GBPINR=X": (110, "INR")}
SPLITS = {"HDFCBANK.NS": ("2025-08-26", 2, 1), "KVB.NS": ("2025-08-26", 6, 5), "DEM.NS": ("2025-08-26", 1234, 1000)}


def stamp(day, hour=4):
    return int(datetime.datetime.fromisoformat(day).replace(tzinfo=datetime.timezone.utc, hour=hour).timestamp())


def fake_fetch(url, **params):
    if "finance/chart/" not in url:
        raise OSError("not simulated")
    symbol = tracker.urllib.parse.unquote(url.rsplit("/", 1)[1])
    price, currency = STOCKS[symbol]
    now = int(datetime.datetime.now(datetime.timezone.utc).timestamp())
    start, end = params.get("period1", now - 700 * 86400), min(params.get("period2", now), now)
    times = list(range(int(start), int(end), 86400 if "period1" in params else 7 * 86400))
    result = {"meta": {"regularMarketPrice": price, "currency": currency}, "timestamp": times,
              "indicators": {"quote": [{"close": [price] * len(times)}]}}
    if symbol in SPLITS and "splits" in params.get("events", ""):
        day, new, old = SPLITS[symbol]
        if start <= stamp(day) < end:
            result["events"] = {"splits": {"1": {"date": stamp(day), "numerator": new, "denominator": old}}}
    return {"chart": {"result": [result]}}


HDFC = {"id": "h", "type": "stock", "name": "HDFC Bank", "symbol": "HDFCBANK.NS", "units": 25, "buy": 1640,
        "date": "2024-06-14"}
DHAN = "Trade Date,Symbol,Trade Type,Quantity,Price,Exchange,Segment,Trade No\n"


class Tracker(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for name in ("DB", "SNAP", "CACHE2Y", "BACKUPS"):
            patcher = patch.object(tracker, name, Path(folder.name) / getattr(tracker, name).name)
            patcher.start()
            self.addCleanup(patcher.stop)
        # app.py swaps these for database storage when it is imported
        for name, function in (("read", lambda path, default: storage.read(path, default, tracker.BACKUPS)),
                               ("write", lambda path, data, indent=None: storage.write(path, data, tracker.BACKUPS, indent, backup=False))):
            patcher = patch.object(tracker, name, function)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(tracker, "fetch", fake_fetch)
        patcher.start()
        self.addCleanup(patcher.stop)
        tracker.cache.clear()

    def call(self, method, path, body=None):
        handler = tracker.Handler.__new__(tracker.Handler)
        handler.path, out = path, []
        handler.allowed = lambda write: True
        handler.body = lambda: json.loads(json.dumps(body or {}))
        handler.send = lambda code, data, *a, **k: out.append((code, data))
        getattr(handler, "do_" + method)()
        return out[0]

    def save(self, *rows):
        tracker.write(tracker.DB, json.loads(json.dumps(rows)))

    def held(self):
        return tracker.read(tracker.DB, [])

    def load(self, text, preview=False):
        return tracker.do_import({"data": base64.b64encode(text.encode()).decode()}, preview)

    def settle(self, apply, hid="h"):
        pending = self.call("GET", "/api/splits")[1]
        return self.call("POST", "/api/splits", {"id": hid, "date": pending[0]["date"], "apply": apply})


class CorporateActions(Tracker):
    def test_asks_and_updates_an_old_holding(self):
        self.save(HDFC)
        pending = self.call("GET", "/api/splits")[1]
        self.assertEqual([(p["id"], p["date"], p["units"], p["next"]) for p in pending], [("h", "2025-08-26", 25, 50)])
        self.assertEqual(self.held()[0]["units"], 25)
        self.assertEqual(self.settle(True)[0], 200)
        self.assertEqual((self.held()[0]["units"], self.held()[0]["buy"]), (50, 820))
        self.assertEqual(self.call("GET", "/api/splits")[1], [])

    def test_already_updated_is_remembered_through_an_edit(self):
        self.save({**HDFC, "units": 50, "buy": 820})
        self.settle(False)
        self.assertEqual(self.call("PUT", "/api/holdings/h", {**self.held()[0], "name": "HDFC"})[0], 200)
        self.assertEqual((self.held()[0]["units"], self.call("GET", "/api/splits")[1]), (50, []))

    def test_no_question_when_bought_on_the_ex_date_or_closed(self):
        self.save({**HDFC, "date": "2025-08-26"}, {**HDFC, "id": "c", "closed_date": "2025-01-01", "closed_value": 9})
        self.assertEqual(self.call("GET", "/api/splits")[1], [])

    def test_part_shares_are_dropped_and_cost_kept(self):
        self.save({**HDFC, "symbol": "KVB.NS", "units": 11, "buy": 120})
        self.settle(True)
        row = self.held()[0]
        self.assertEqual(row["units"], 13)
        self.assertAlmostEqual(row["units"] * row["buy"], 1320, 4)

    def test_failed_lookup_is_harmless(self):
        self.save(HDFC)
        with patch.object(tracker, "fetch", side_effect=OSError):
            self.assertEqual(self.call("GET", "/api/splits"), (200, []))

    def test_ledger_bonus_then_sale(self):
        self.save(HDFC)
        self.call("POST", "/api/transactions/h", {"side": "buy", "date": "2024-07-01", "units": 5, "price": 1700})
        self.settle(True)
        self.assertEqual(self.held()[0]["units"], 60)
        code, row = self.call("POST", "/api/transactions/h", {"side": "sell", "date": "2025-09-01", "units": 40, "price": 950})
        self.assertEqual((code, row["units"]), (200, 20))
        self.assertAlmostEqual(row["realized"], 38000 - 33000, 4)

    def test_history_values_before_a_bonus_are_not_halved(self):
        self.save({**HDFC, "date": "2025-06-02"})
        self.call("POST", "/api/transactions/h", {"side": "buy", "date": "2025-06-03", "units": 5, "price": 1700})
        self.settle(True)
        chart = tracker.chart_series()
        before = max(i for i, d in enumerate(chart["dates"]) if "2025-06-10" < d < "2025-08-20")
        self.assertAlmostEqual(chart["values"][before], 60 * 860)

    def test_original_file_is_still_a_duplicate_after_a_bonus(self):
        self.save(HDFC)
        self.settle(True)
        self.assertEqual(self.load("type,name,symbol,units,buy,date\nstock,HDFC Bank,HDFCBANK.NS,25,1640,2024-06-14\n")["added"], 0)


class Dhan(Tracker):
    first = "2025-01-01,RELIANCE,BUY,10,1000,NSE,EQ,1\n"
    second = "2025-06-01,RELIANCE,BUY,5,1200,NSE,EQ,2\n"
    sale = "2025-07-01,RELIANCE,SELL,5,1500,NSE,EQ,3\n"

    def test_newer_tradebook_updates_one_holding(self):
        self.load(DHAN + self.first)
        self.load(DHAN + self.first + self.second)
        self.assertEqual([h["units"] for h in self.held()], [15])
        self.load(DHAN + self.sale)
        self.assertEqual(self.held()[0]["units"], 10)
        self.assertAlmostEqual(self.held()[0]["realized"], 7500 - 5 * 16000 / 15, 4)
        before = self.held()
        self.load(DHAN + self.first + self.second + self.sale)
        self.assertEqual(self.held(), before)

    def test_preview_changes_nothing(self):
        result = self.load(DHAN + self.first, preview=True)
        self.assertEqual((result["added"], self.held()), (1, []))

    def test_earlier_total_is_replaced_but_a_manual_entry_is_not(self):
        row = {"id": "x", "type": "stock", "name": "RELIANCE.NS", "symbol": "RELIANCE.NS", "units": 10, "buy": 1000, "date": "2025-01-01"}
        self.save(row)
        self.load(DHAN + self.first + self.second)
        self.assertEqual([h["units"] for h in self.held()], [15])
        self.save({**row, "units": 7, "date": "2024-05-05"})
        self.assertEqual(len(self.load(DHAN + self.first)["skipped"]), 1)
        self.assertEqual(self.held()[0]["units"], 7)

    def test_fully_sold_share_keeps_its_profit(self):
        self.load(DHAN + "2025-07-01,RELIANCE,SELL,10,1500,NSE,EQ,2\n" + self.first)
        self.assertEqual((self.held()[0]["units"], self.held()[0]["realized"]), (0, 5000))

    def test_bonus_between_trades_is_added(self):
        self.load(DHAN + "2024-06-14,HDFCBANK,BUY,25,1640,NSE,EQ,1\n2025-09-01,HDFCBANK,SELL,30,950,NSE,EQ,2\n")
        self.assertEqual(self.held()[0]["units"], 20)
        self.assertEqual(self.call("GET", "/api/splits")[1], [])

    def test_odd_ratio_is_asked_about(self):
        self.load(DHAN + "2024-06-14,DEM,BUY,10,100,NSE,EQ,1\n")
        self.assertEqual((self.held()[0]["units"], len(self.call("GET", "/api/splits")[1])), (10, 1))


class Rules(Tracker):
    def test_dates_are_read_day_first(self):
        result = self.load("type,name,symbol,units,buy,date\nstock,A,RELIANCE.NS,1,1,12/03/2024\nstock,B,RELIANCE.NS,2,1,25-3-24\n"
                           "stock,C,RELIANCE.NS,3,1,5-Mar-2024\nstock,D,RELIANCE.NS,4,1,03/25/2024\nstock,E,RELIANCE.NS,5,1,45363\n")
        self.assertEqual([h["date"] for h in self.held()], ["2024-03-12", "2024-03-25", "2024-03-05", "2024-03-12"])
        self.assertEqual(len(result["errors"]), 1)

    def test_pence_quotes_become_pounds(self):
        self.assertAlmostEqual(tracker.price_info("stock", "VOD.L")["price"], 110)
        self.assertAlmostEqual(list(tracker.series("stock", "VOD.L", 365).values())[0], 110)

    def test_last_transaction_is_protected_and_ledger_can_be_deleted(self):
        self.save({**HDFC, "symbol": "RELIANCE.NS"})
        self.call("POST", "/api/transactions/h", {"side": "buy", "date": "2025-01-01", "units": 1, "price": 1})
        for expected in (200, 400):
            trade = self.held()[0]["transactions"][0]
            self.assertEqual(self.call("DELETE", "/api/transactions/h/0", {"original": trade})[0], expected)
        self.assertEqual(self.call("DELETE", "/api/holdings/h")[0], 200)

    def test_samples_and_template(self):
        tracker.load_samples()
        rows = {h["id"]: h for h in self.held()}
        self.assertIn("ELSS", rows["sample-axis"]["name"])
        self.assertEqual(rows["sample-hdfc"]["units"], 50)
        self.assertFalse(any("TATA" in h.get("symbol", "") for h in rows.values()))
        self.assertEqual(self.call("GET", "/api/splits")[1], [])
        self.save()
        self.assertEqual(self.load(tracker.TEMPLATE_CSV)["errors"], [])
        self.assertNotIn("Bluechip", tracker.TEMPLATE_CSV)


class Setup(unittest.TestCase):
    def test_missing_settings_are_named(self):
        import app
        with patch.dict(os.environ, {}, clear=True):
            response = app.app.test_client().get("/api/holdings")
        self.assertEqual(response.status_code, 503)
        self.assertIn("DATABASE_URL", response.json["error"])

    def test_settings_added_by_vercel_are_used(self):
        import app
        url = "postgres://u:p%40x@db.example:6543/postgres?sslmode=require&supa=base-pooler.x"
        with patch.dict(os.environ, {"POSTGRES_URL": url, "SUPABASE_ANON_KEY": "anon"}, clear=True):
            self.assertEqual(app.database_url(), "postgres://u:p%40x@db.example:6543/postgres")
            self.assertEqual(app.setting("SUPABASE_PUBLISHABLE_KEY"), "anon")

    def test_origin_defaults_to_the_sites_own_address(self):
        import app
        with patch.dict(os.environ, {}, clear=True):
            for origin, expected in (("https://tracker.example", True), ("https://other.example", False)):
                with app.app.test_request_context("/signin", base_url="https://tracker.example", headers={"Origin": origin}):
                    self.assertEqual(app.same_origin(), expected)

    def test_tables_are_created_once_when_missing(self):
        import app

        class Connection:
            ran = []

            def execute(self, query):
                self.ran.append(query)
                return self

            def fetchone(self):
                return (None,)

            def commit(self):
                self.ran.append("commit")

        with patch.object(app, "tables_ready", False), patch.object(app.psycopg, "connect", return_value=Connection()), \
                patch.dict(os.environ, {"DATABASE_URL": "postgres://x/y"}):
            app.database()
            count = len(Connection.ran)
            app.database()
        self.assertIn("create schema if not exists tracker_private", Connection.ran[1])
        self.assertEqual((Connection.ran[2], len(Connection.ran)), ("commit", count))


if __name__ == "__main__":
    unittest.main()
