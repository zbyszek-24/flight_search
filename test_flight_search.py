import argparse
import unittest
from contextlib import redirect_stdout
from datetime import date
from io import StringIO
from urllib.parse import unquote_plus

from flight_search import (
    PROVIDERS,
    Search,
    build_searches,
    extract_prices,
    main,
    parse_date_window,
    parse_destinations,
    parse_origins,
    search_url,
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

    def test_validates_and_normalizes_origin_codes(self):
        self.assertEqual(parse_origins("pl, DE"), ["PL", "DE"])
        for value in ("", "PL," * 31, "P", "POL"):
            with self.subTest(value=value), self.assertRaises(argparse.ArgumentTypeError):
                parse_origins(value)

    def test_validates_and_normalizes_destination_codes(self):
        self.assertEqual(parse_destinations("es, IT"), ["ES", "IT"])
        for value in ("", "ES," * 31, "E", "ESP"):
            with self.subTest(value=value), self.assertRaises(argparse.ArgumentTypeError):
                parse_destinations(value)


class SearchTests(unittest.TestCase):
    def test_generates_only_valid_round_trips_and_both_one_way_legs(self):
        searches = build_searches(
            ["PL"],
            ["DE"],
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
            "PL",
            "DE",
            "round-trip",
            date(2026, 1, 10),
            date(2026, 1, 12),
        )
        self.assertIn(
            "/PL/DE/2026-01-10/2026-01-12/",
            search_url(skyscanner),
        )
        kayak_inbound = Search(
            "Kayak",
            "DE",
            "PL",
            "inbound",
            date(2026, 1, 12),
        )
        self.assertIn("/DE-PL/2026-01-12", search_url(kayak_inbound))
        google = Search(
            "Google Flights",
            "PL",
            "DE",
            "outbound",
            date(2026, 1, 10),
        )
        self.assertIn(
            "Flights from PL to DE on 2026-01-10",
            unquote_plus(search_url(google)),
        )

    def test_builds_cartesian_outbound_and_incoming_routes(self):
        searches = build_searches(
            ["PL", "DE"],
            ["ES", "IT"],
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
        expected_outbound = {("PL", "ES"), ("PL", "IT"), ("DE", "ES"), ("DE", "IT")}
        expected_inbound = {("ES", "PL"), ("IT", "PL"), ("ES", "DE"), ("IT", "DE")}
        self.assertEqual(set(outbound), expected_outbound)
        self.assertEqual(set(inbound), expected_inbound)

    def test_extracts_visible_currency_prices_without_duplicates(self):
        self.assertEqual(
            extract_prices("From € 120 to PLN 450.00, then € 120"),
            ["€ 120", "PLN 450.00"],
        )

    def test_dry_run_reports_total_and_estimate_without_browser(self):
        output = StringIO()
        with redirect_stdout(output):
            result = main(
                [
                    "--origins",
                    "PL",
                    "--destinations",
                    "DE",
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
        self.assertIn("Search combinations: 15", output.getvalue())
        self.assertIn("Estimated time: 30 sec", output.getvalue())


if __name__ == "__main__":
    unittest.main()
