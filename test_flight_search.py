import argparse
import base64
import json
import unittest
from contextlib import redirect_stdout
from datetime import date
from io import BytesIO, StringIO
from unittest.mock import Mock, call, patch
from urllib.parse import unquote_plus

from flight_search import (
    PROVIDERS,
    PRICE_SELECTORS,
    Search,
    build_searches,
    extract_prices,
    fetch_eur_rates,
    main,
    parse_date_window,
    parse_destinations,
    parse_origins,
    price_in_eur,
    search_url,
    visible_price_text,
    wait_for_prices,
)


class InputTests(unittest.TestCase):
    def test_parse_single_date_and_inclusive_window(self):
        self.assertEqual(
            parse_date_window("10.1.2026"),
            (date(2026, 1, 10), date(2026, 1, 10)),
        )
        self.assertEqual(
            parse_date_window("10.1.2026 - 12.1.2026"),
            (date(2026, 1, 10), date(2026, 1, 12)),
        )

    def test_rejects_invalid_or_reversed_date_window(self):
        for value in ("31.2.2026", "12.1.2026 - 10.1.2026", "2026-01-10"):
            with self.subTest(value=value), self.assertRaises(argparse.ArgumentTypeError):
                parse_date_window(value)

    def test_validates_and_normalizes_origin_airport_codes(self):
        self.assertEqual(parse_origins("ams, JFK"), ["AMS", "JFK"])
        for value in ("", "AMS," * 31, "AM", "AMSS"):
            with self.subTest(value=value), self.assertRaises(argparse.ArgumentTypeError):
                parse_origins(value)

    def test_validates_and_normalizes_destination_airport_codes(self):
        self.assertEqual(parse_destinations("eze, ROM"), ["EZE", "ROM"])
        for value in ("", "EZE," * 31, "EZ", "EZEE"):
            with self.subTest(value=value), self.assertRaises(argparse.ArgumentTypeError):
                parse_destinations(value)


class SearchTests(unittest.TestCase):
    def test_generates_only_valid_round_trips_and_both_one_way_legs(self):
        searches = build_searches(
            ["AMS"],
            ["EZE"],
            parse_date_window("10.1.2026 - 11.1.2026"),
            parse_date_window("11.1.2026 - 12.1.2026"),
        )
        self.assertEqual(len(searches), len(PROVIDERS) * 8)
        round_trips = [search for search in searches if search.kind == "round-trip"]
        self.assertEqual(len(round_trips), len(PROVIDERS) * 4)
        self.assertTrue(all(search.return_date >= search.departure for search in round_trips))
        self.assertEqual(
            sum(search.kind == "outbound" for search in searches),
            len(PROVIDERS) * 2,
        )
        self.assertEqual(
            sum(search.kind == "inbound" for search in searches),
            len(PROVIDERS) * 2,
        )

    def test_search_urls_include_anywhere_and_dates(self):
        skyscanner = Search(
            "Skyscanner",
            "AMS",
            "EZE",
            "round-trip",
            date(2026, 1, 10),
            date(2026, 1, 12),
        )
        self.assertIn(
            "/AMS/EZE/2026-01-10/2026-01-12/",
            search_url(skyscanner),
        )
        kayak_inbound = Search(
            "Kayak",
            "EZE",
            "AMS",
            "inbound",
            date(2026, 1, 12),
        )
        self.assertIn("/EZE-AMS/2026-01-12", search_url(kayak_inbound))
        google = Search(
            "Google Flights",
            "AMS",
            "EZE",
            "outbound",
            date(2026, 1, 10),
        )
        self.assertIn(
            "Flights from AMS to EZE on 2026-01-10",
            unquote_plus(search_url(google)),
        )

    def test_builds_flipo_kayak_and_momondo_urls(self):
        round_trip = Search(
            "Flipo.pl",
            "AMS",
            "EZE",
            "round-trip",
            date(2026, 12, 27),
            date(2026, 12, 28),
        )
        self.assertEqual(
            search_url(round_trip),
            "https://www.flipo.pl/pl/loty/"
            "T:1,P:1000E_0_0,CDF:AAMS,CDT:AEZE,R:0,"
            "DD:2026_12_27,DR:2026_12_28,LOAD/",
        )
        flipo_one_way = Search(
            "Flipo.pl",
            "AMS",
            "EZE",
            "outbound",
            date(2026, 12, 27),
        )
        self.assertEqual(
            search_url(flipo_one_way),
            "https://www.flipo.pl/pl/loty/"
            "T:2,P:1000E_0_0,CDF:AAMS,CDT:AEZE,R:0,"
            "DD:2026_12_27,LOAD/",
        )
        one_way = Search(
            "Momondo",
            "AMS",
            "EZE",
            "outbound",
            date(2026, 12, 27),
        )
        self.assertEqual(
            search_url(one_way),
            "https://www.momondo.com/flight-search/"
            "AMS-EZE/2026-12-27?sort=bestflight_a",
        )
        kayak = Search(
            "Kayak",
            "AMS",
            "EZE",
            "round-trip",
            date(2026, 12, 27),
            date(2026, 12, 28),
        )
        self.assertEqual(
            search_url(kayak),
            "https://www.kayak.pl/flights/"
            "AMS-EZE/2026-12-27/2026-12-28?sort=bestflight_a",
        )

    def test_builds_ita_matrix_search_payload(self):
        ita = Search(
            "ITA Matrix",
            "AMS",
            "EZE",
            "round-trip",
            date(2026, 12, 27),
            date(2026, 12, 28),
        )
        url = search_url(ita)
        query = json.loads(base64.urlsafe_b64decode(url.split("search=", 1)[1]))
        self.assertEqual(query["type"], "round-trip")
        self.assertEqual(query["slices"][0]["origin"], ["AMS"])
        self.assertEqual(query["slices"][0]["dest"], ["EZE"])
        self.assertEqual(
            query["slices"][0]["dates"]["returnDate"], "2026-12-28"
        )

    def test_builds_cartesian_outbound_and_incoming_routes(self):
        searches = build_searches(
            ["AMS", "JFK"],
            ["EZE", "ROM"],
            parse_date_window("10.1.2026"),
            parse_date_window("15.1.2026"),
        )
        outbound = [
            (search.origin, search.destination)
            for search in searches
            if search.kind == "outbound"
        ]
        inbound = [
            (search.origin, search.destination)
            for search in searches
            if search.kind == "inbound"
        ]
        expected_outbound = {
            ("AMS", "EZE"),
            ("AMS", "ROM"),
            ("JFK", "EZE"),
            ("JFK", "ROM"),
        }
        expected_inbound = {
            ("EZE", "AMS"),
            ("ROM", "AMS"),
            ("EZE", "JFK"),
            ("ROM", "JFK"),
        }
        self.assertEqual(set(outbound), expected_outbound)
        self.assertEqual(set(inbound), expected_inbound)

    def test_extracts_visible_currency_prices_without_duplicates(self):
        self.assertEqual(
            extract_prices("From € 120 to PLN 450.00, then € 120"),
            ["€ 120", "PLN 450.00"],
        )

    def test_extracts_polish_zloty_prices(self):
        self.assertEqual(extract_prices("1 234,50 zł"), ["1 234,50 zł"])
        self.assertEqual(
            price_in_eur("1 234,50 zł", {"PLN": 4.0}),
            308.62,
        )

    def test_reads_site_price_selectors_and_skips_hidden_elements(self):
        driver = Mock()
        visible = Mock(text="1 200 zł")
        visible.is_displayed.return_value = True
        hidden = Mock(text="€ 999")
        hidden.is_displayed.return_value = False
        driver.find_elements.return_value = [visible, hidden]
        driver.find_element.return_value = Mock(text="")

        class By:
            CSS_SELECTOR = "css selector"
            TAG_NAME = "tag name"

        text = visible_price_text(driver, "Flipo.pl", By)
        self.assertEqual(extract_prices(text), ["1 200 zł"])
        driver.find_elements.assert_called_once_with(
            By.CSS_SELECTOR, "div.fly-search-price-info-wrapp div"
        )
        self.assertEqual(
            PRICE_SELECTORS["Kayak"],
            ("div.e2GB-price-text",),
        )
        self.assertEqual(
            PRICE_SELECTORS["Momondo"],
            ("div.e2GB-price-text",),
        )
        self.assertEqual(
            PRICE_SELECTORS["Google Flights"],
            ("div.YMlIz.FpEdX.jLMuyc span",),
        )
        self.assertEqual(
            PRICE_SELECTORS["ITA Matrix"],
            ("td.mat-column-price span.mdc-button__label",),
        )

    def test_waits_for_prices_and_returns_as_soon_as_they_appear(self):
        page_text = iter(("", "", "From € 120"))
        with (
            patch("flight_search.time.monotonic", side_effect=(0, 0, 0.5)),
            patch("flight_search.time.sleep") as sleep,
        ):
            prices = wait_for_prices(lambda: next(page_text))
        self.assertEqual(prices, ["€ 120"])
        self.assertEqual(sleep.call_args_list, [call(0.5), call(0.5)])

    def test_stops_waiting_after_timeout_when_no_prices_appear(self):
        with (
            patch("flight_search.time.monotonic", side_effect=(0, 0, 7)),
            patch("flight_search.time.sleep") as sleep,
        ):
            prices = wait_for_prices(lambda: "")
        self.assertEqual(prices, [])
        sleep.assert_called_once_with(0.5)

    def test_converts_prices_to_eur_with_live_rate_table(self):
        rates = {"EUR": 1, "USD": 1.2, "GBP": 0.8, "PLN": 4.0}
        self.assertEqual(price_in_eur("€ 120.00", rates), 120)
        self.assertEqual(price_in_eur("$ 120", rates), 100)
        self.assertEqual(price_in_eur("90 GBP", rates), 112.5)
        self.assertEqual(price_in_eur("PLN 1.234,50", rates), 308.62)

    def test_fetches_eur_based_rates_online(self):
        payload = json.dumps(
            {"result": "success", "base_code": "EUR", "rates": {"EUR": 1, "USD": 1.2}}
        ).encode()
        with patch("flight_search.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value = BytesIO(payload)
            self.assertEqual(fetch_eur_rates(), {"EUR": 1, "USD": 1.2})
        urlopen.assert_called_once_with(
            "https://open.er-api.com/v6/latest/EUR", timeout=15
        )

    def test_dry_run_reports_total_and_estimate_without_browser(self):
        output = StringIO()
        with redirect_stdout(output):
            result = main(
                [
                    "--origins",
                    "AMS",
                    "--destinations",
                    "EZE",
                    "--outbound",
                    "10.1.2026",
                    "--inbound",
                    "10.1.2026",
                    "--dry-run",
                    "--seconds-per-search",
                    "2",
                ]
            )
        self.assertEqual(result, 0)
        self.assertIn("Search combinations: 18", output.getvalue())
        self.assertIn("Estimated time: 36 sec", output.getvalue())


if __name__ == "__main__":
    unittest.main()
