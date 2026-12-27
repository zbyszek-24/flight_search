"""Search flight websites for broad-destination fares."""

import argparse
import base64
import json
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Callable
from urllib.parse import quote_plus
from urllib.request import urlopen


PROVIDERS = (
    "Flipo.pl",
    "Kayak",
    "Momondo",
    "Skyscanner",
    "Google Flights",
    "ITA Matrix",
)
DATE_FORMAT = "%d.%m.%Y"
EXCHANGE_RATE_URL = "https://open.er-api.com/v6/latest/EUR"
PRICE_PATTERN = re.compile(
    r"(?:€|£|\$|zł|PLN|EUR|GBP|USD)\s*[\d][\d\s.,]*"
    r"|[\d][\d\s.,]*\s*(?:€|£|\$|zł|PLN|EUR|GBP|USD)",
    re.IGNORECASE,
)
PRICE_SELECTORS = {
    "Flipo.pl": ("div.fly-search-price-info-wrapp div",),
    "Kayak": ("div.e2GB-price-text",),
    "Momondo": ("div.e2GB-price-text",),
    "Google Flights": ("div.YMlIz.FpEdX.jLMuyc span",),
    "ITA Matrix": ("td.mat-column-price span.mdc-button__label",),
}
CSV_COLUMNS = (
    "price",
    "origin",
    "destination",
    "date of departure",
    "date of return",
    "ticket type",
    "url",
)
PRICE_WAIT_SECONDS = 7
PRICE_POLL_INTERVAL = 0.5


@dataclass(frozen=True)
class Search:
    provider: str
    origin: str
    destination: str
    kind: str
    departure: date
    return_date: date | None = None


def parse_date_window(value: str) -> tuple[date, date]:
    """Read one date or an inclusive D.M.YYYY - D.M.YYYY range."""
    parts = re.fullmatch(
        r"\s*(\d{1,2}\.\d{1,2}\.\d{4})"
        r"(?:\s*-\s*(\d{1,2}\.\d{1,2}\.\d{4}))?\s*",
        value,
    )
    if not parts:
        raise argparse.ArgumentTypeError("use D.M.YYYY or D.M.YYYY - D.M.YYYY")
    try:
        start = datetime.strptime(parts.group(1), DATE_FORMAT).date()
        end_text = parts.group(2) or parts.group(1)
        end = datetime.strptime(end_text, DATE_FORMAT).date()
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error
    if end < start:
        raise argparse.ArgumentTypeError(
            "the end date must not be before the start date"
        )
    return start, end


def parse_airport_codes(value: str) -> list[str]:
    codes = [code.strip().upper() for code in value.split(",") if code.strip()]
    if not 1 <= len(codes) <= 30:
        raise argparse.ArgumentTypeError("enter between 1 and 30 airport codes")
    if any(not re.fullmatch(r"[A-Z]{3}", code) for code in codes):
        raise argparse.ArgumentTypeError(
            "airport codes must be three letters (for example AMS)"
        )
    if len(set(codes)) != len(codes):
        raise argparse.ArgumentTypeError("airport codes must not be repeated")
    return codes


def parse_origins(value: str) -> list[str]:
    return parse_airport_codes(value)


def parse_destinations(value: str) -> list[str]:
    return parse_airport_codes(value)


def each_date(window: tuple[date, date]):
    current, end = window
    while current <= end:
        yield current
        current += timedelta(days=1)


def build_searches(
    origins: list[str],
    destinations: list[str],
    outbound: tuple[date, date],
    inbound: tuple[date, date],
    providers: tuple[str, ...] = PROVIDERS,
) -> list[Search]:
    """Create round trips and both one-way legs for every applicable date."""
    outbound_dates = list(each_date(outbound))
    inbound_dates = list(each_date(inbound))
    searches = []
    for origin in origins:
        for destination in destinations:
            for provider in providers:
                for depart in outbound_dates:
                    searches.append(
                        Search(provider, origin, destination, "outbound", depart)
                    )
                for arrive in inbound_dates:
                    searches.append(
                        Search(
                            provider,
                            destination,
                            origin,
                            "inbound",
                            arrive,
                        )
                    )
                for depart in outbound_dates:
                    for arrive in inbound_dates:
                        if arrive >= depart:
                            searches.append(
                                Search(
                                    provider,
                                    origin,
                                    destination,
                                    "round-trip",
                                    depart,
                                    arrive,
                                )
                            )
    return searches


def search_url(search: Search) -> str:
    departure = search.departure.isoformat()
    returning = search.return_date.isoformat() if search.return_date else None
    source, destination = search.origin, search.destination

    if search.provider == "Skyscanner":
        route = f"{source}/{destination}/{departure}"
        if returning:
            route += f"/{returning}"
        return (
            f"https://www.skyscanner.net/transport/flights/{route}/"
            "?adultsv2=1&cabinclass=economy"
        )
    if search.provider == "Kayak":
        route = f"{source}-{destination.upper()}/{departure}"
        if returning:
            route += f"/{returning}"
        return f"https://www.kayak.pl/flights/{route}?sort=bestflight_a"
    if search.provider == "Momondo":
        route = f"{source}-{destination.upper()}/{departure}"
        if returning:
            route += f"/{returning}"
        return f"https://www.momondo.com/flight-search/{route}?sort=bestflight_a"
    if search.provider == "Flipo.pl":
        trip_type = "1" if returning else "2"
        route = (
            f"T:{trip_type},P:1000E_0_0,CDF:A{source},CDT:A{destination},"
            f"R:0,DD:{departure.replace('-', '_')}"
        )
        if returning:
            route += f",DR:{returning.replace('-', '_')}"
        return f"https://www.flipo.pl/pl/loty/{route},LOAD/"

    direction = (
        f"from {search.origin} to {search.destination}"
    )
    if returning:
        description = f"Flights {direction} departing {departure} returning {returning}"
    else:
        description = f"Flights {direction} on {departure}"

    if search.provider == "Google Flights":
        return "https://www.google.com/travel/flights?q=" + quote_plus(description)
    if search.provider == "ITA Matrix":
        dates = {
            "searchDateType": "specific",
            "departureDate": departure,
            "departureDateType": "depart",
            "departureDateModifier": "0",
            "departureDatePreferredTimes": [],
        }
        if returning:
            dates.update(
                {
                    "returnDate": returning,
                    "returnDateType": "depart",
                    "returnDateModifier": "0",
                    "returnDatePreferredTimes": [],
                }
            )
        query = {
            "type": "round-trip" if returning else "one-way",
            "slices": [
                {
                    "origin": [source],
                    "dest": [destination],
                    "dates": dates,
                }
            ],
            "options": {
                "cabin": "COACH",
                "stops": "-1",
                "extraStops": "2",
                "allowAirportChanges": "true",
                "showOnlyAvailable": "true",
            },
            "pax": {"adults": "1"},
        }
        encoded = base64.urlsafe_b64encode(
            json.dumps(query, separators=(",", ":")).encode()
        ).decode()
        return f"https://matrix.itasoftware.com/flights?search={encoded}"
    raise ValueError(f"Unsupported search provider: {search.provider}")


def format_duration(seconds: float) -> str:
    total_seconds = max(0, round(seconds))
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    parts = []
    if hours:
        parts.append(f"{hours} h")
    if minutes:
        parts.append(f"{minutes} min")
    if seconds or not parts:
        parts.append(f"{seconds} sec")
    return " ".join(parts)


def extract_prices(text: str) -> list[str]:
    return list(
        dict.fromkeys(
            price.strip().rstrip(".,") for price in PRICE_PATTERN.findall(text)
        )
    )


def visible_price_text(driver, provider: str, by) -> str:
    """Read provider-specific visible price elements and retain the page fallback."""
    texts = []
    for selector in PRICE_SELECTORS.get(provider, ()):
        for element in driver.find_elements(by.CSS_SELECTOR, selector):
            if element.is_displayed() and element.text:
                texts.append(element.text)
    texts.append(driver.find_element(by.TAG_NAME, "body").text)
    return "\n".join(texts)


def wait_for_prices(
    get_text: Callable[[], str], timeout: float = PRICE_WAIT_SECONDS
) -> list[str]:
    """Poll page text for prices until one appears or the timeout expires."""
    deadline = time.monotonic() + timeout
    while True:
        prices = extract_prices(get_text())
        if prices:
            return prices
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return []
        time.sleep(min(PRICE_POLL_INTERVAL, remaining))


def fetch_eur_rates() -> dict[str, float]:
    """Fetch live exchange rates expressed as units of currency per EUR."""
    with urlopen(EXCHANGE_RATE_URL, timeout=15) as response:
        data = json.load(response)
    if not isinstance(data, dict):
        raise ValueError("The exchange-rate service returned invalid data.")
    if data.get("result") != "success" or data.get("base_code") != "EUR":
        raise ValueError("The exchange-rate service did not return EUR-based rates.")
    rates = data.get("rates")
    if not isinstance(rates, dict):
        raise ValueError("The exchange-rate service returned invalid rates.")
    return rates


def price_in_eur(price: str, rates: dict[str, float]) -> float | None:
    """Convert one extracted price to EUR, or return None if it cannot be parsed."""
    currency_pattern = r"(?:PLN|EUR|GBP|USD|€|£|\$|zł)"
    match = re.fullmatch(
        rf"\s*(?:(?P<prefix>{currency_pattern})\s*(?P<before>[\d][\d\s.,]*)"
        rf"|(?P<after>[\d][\d\s.,]*)\s*(?P<suffix>{currency_pattern}))\s*",
        price,
        re.IGNORECASE,
    )
    if not match:
        return None

    currency = (match.group("prefix") or match.group("suffix")).upper()
    currency = {"€": "EUR", "£": "GBP", "$": "USD", "ZŁ": "PLN"}.get(
        currency, currency
    )
    amount_text = (match.group("before") or match.group("after")).replace(" ", "")
    if "," in amount_text and "." in amount_text:
        decimal_separator = max(",", ".", key=amount_text.rfind)
        grouping_separator = "," if decimal_separator == "." else "."
        amount_text = amount_text.replace(grouping_separator, "")
        amount_text = amount_text.replace(decimal_separator, ".")
    elif "," in amount_text or "." in amount_text:
        separator = "," if "," in amount_text else "."
        whole, fraction = amount_text.rsplit(separator, 1)
        if len(fraction) in (1, 2):
            amount_text = whole.replace(",", "").replace(".", "") + "." + fraction
        else:
            amount_text = amount_text.replace(",", "").replace(".", "")

    try:
        amount = Decimal(amount_text)
    except InvalidOperation:
        return None
    if currency not in rates:
        raise ValueError(f"No live EUR exchange rate is available for {currency}.")
    try:
        rate = Decimal(str(rates[currency]))
    except (InvalidOperation, TypeError, ValueError) as error:
        raise ValueError(f"Invalid EUR exchange rate for {currency}.") from error
    if not rate.is_finite() or rate <= 0:
        raise ValueError(f"Invalid EUR exchange rate for {currency}.")
    return round(float(amount / rate), 2)


def scrape(
    searches: list[Search],
    timeout: float,
    rates: dict[str, float],
) -> list[dict[str, str | float]]:
    from selenium import webdriver
    from selenium.common.exceptions import TimeoutException, WebDriverException
    from selenium.webdriver.chrome.options import Options
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support import expected_conditions as conditions
    from selenium.webdriver.support.ui import WebDriverWait

    options = Options()
    options.add_argument("--headless")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    driver = webdriver.Chrome(options=options)
    results = []
    try:
        for index, search in enumerate(searches, start=1):
            url = search_url(search)
            print(f"[{index}/{len(searches)}] {search.provider}: {url}")
            try:
                driver.get(url)
                WebDriverWait(driver, timeout).until(
                    conditions.presence_of_element_located((By.TAG_NAME, "body"))
                )
                text = visible_price_text(driver, search.provider, By)
                prices = extract_prices(text)
                if not prices:
                    prices = wait_for_prices(
                        lambda: visible_price_text(driver, search.provider, By)
                    )
                euro_prices = [
                    converted
                    for price in prices
                    if (converted := price_in_eur(price, rates)) is not None
                ]
                if euro_prices:
                    price = min(euro_prices)
                    results.append(
                        {
                            "price": price,
                            "origin": search.origin,
                            "destination": search.destination,
                            "date of departure": search.departure.isoformat(),
                            "date of return": (
                                search.return_date.isoformat()
                                if search.return_date
                                else ""
                            ),
                            "ticket type": (
                                "round trip"
                                if search.kind == "round-trip"
                                else "one way"
                            ),
                            "url": url,
                        }
                    )
                    print(f"  Cheapest visible price: €{price:.2f}")
                else:
                    print("  No visible prices found.")
            except (TimeoutException, WebDriverException) as error:
                print(f"  Search failed: {error}")
            time.sleep(1)
    finally:
        driver.quit()
    return results


def save_cheapest_results(
    results: list[dict[str, str | float]], output: str
) -> int:
    import pandas as pd

    dataframe = pd.DataFrame(results, columns=CSV_COLUMNS)
    cheapest = dataframe.sort_values("price", kind="stable").head(200)
    cheapest.to_csv(output, index=False)
    return len(cheapest)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compare broad-destination flight searches across five websites."
    )
    parser.add_argument(
        "--origins",
        required=True,
        type=parse_origins,
        help="1-30 comma-separated three-letter airport codes, for example AMS,JFK",
    )
    parser.add_argument(
        "--destinations",
        required=True,
        type=parse_destinations,
        help="1-30 comma-separated three-letter airport codes, for example EZE,ROM",
    )
    parser.add_argument(
        "--outbound",
        required=True,
        type=parse_date_window,
        metavar="DATE[-DATE]",
        help="outbound date or inclusive range, for example '10.1.2026 - 12.1.2026'",
    )
    parser.add_argument(
        "--inbound",
        required=True,
        type=parse_date_window,
        metavar="DATE[-DATE]",
        help="return date or inclusive range in the same format",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="count searches without opening a browser"
    )
    parser.add_argument(
        "--seconds-per-search",
        type=float,
        default=5,
        help="estimated seconds per website search in dry-run mode (default: 5)",
    )
    parser.add_argument(
        "--timeout", type=float, default=15, help="page load wait limit in seconds"
    )
    parser.add_argument(
        "--output",
        default="cheapest_flights.csv",
        help="CSV path for the 200 cheapest results (default: cheapest_flights.csv)",
    )
    args = parser.parse_args(argv)
    if args.seconds_per_search <= 0:
        parser.error("--seconds-per-search must be greater than zero")
    if args.timeout <= 0:
        parser.error("--timeout must be greater than zero")

    searches = build_searches(
        args.origins,
        args.destinations,
        args.outbound,
        args.inbound,
    )
    estimate = len(searches) * args.seconds_per_search
    print(f"Origins: {len(args.origins)}")
    print(f"Destinations: {len(args.destinations)}")
    print(f"Websites: {len(PROVIDERS)}")
    print(f"Search combinations: {len(searches)}")
    print(f"Estimated time: {format_duration(estimate)}")
    if args.dry_run:
        return 0
    try:
        rates = fetch_eur_rates()
    except (OSError, ValueError) as error:
        parser.error(f"could not fetch current EUR exchange rates: {error}")
    print("Fetched current EUR exchange rates.")
    results = scrape(searches, args.timeout, rates)
    saved = save_cheapest_results(results, args.output)
    print(f"Saved {saved} cheapest results to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
