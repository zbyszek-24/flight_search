"""Search flight websites for broad-destination fares."""

import argparse
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from urllib.parse import quote_plus


PROVIDERS = ("Fly4free", "Flipo.pl", "Kayak", "Skyscanner", "Google Flights")
DATE_FORMAT = "%d.%m.%Y"
PRICE_PATTERN = re.compile(
    r"(?:€|£|\$|PLN|EUR|GBP|USD)\s*[\d][\d\s.,]*"
    r"|[\d][\d\s.,]*\s*(?:€|£|\$|PLN|EUR|GBP|USD)",
    re.IGNORECASE,
)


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


def parse_country_codes(value: str) -> list[str]:
    codes = [code.strip().upper() for code in value.split(",") if code.strip()]
    if not 1 <= len(codes) <= 30:
        raise argparse.ArgumentTypeError("enter between 1 and 30 country codes")
    if any(not re.fullmatch(r"[A-Z]{2}", code) for code in codes):
        raise argparse.ArgumentTypeError(
            "country codes must be two letters (for example PL)"
        )
    if len(set(codes)) != len(codes):
        raise argparse.ArgumentTypeError("country codes must not be repeated")
    return codes


def parse_origins(value: str) -> list[str]:
    return parse_country_codes(value)


def parse_destinations(value: str) -> list[str]:
    return parse_country_codes(value)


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
        return f"https://www.kayak.com/flights/{route}?sort=price_a"

    direction = (
        f"from {search.origin} to {search.destination}"
    )
    if returning:
        description = f"Flights {direction} departing {departure} returning {returning}"
    else:
        description = f"Flights {direction} on {departure}"

    if search.provider == "Google Flights":
        return "https://www.google.com/travel/flights?q=" + quote_plus(description)
    site = "fly4free.com" if search.provider == "Fly4free" else "flipo.pl"
    return f"https://www.{site}/?s={quote_plus(description)}"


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


def scrape(searches: list[Search], timeout: float) -> None:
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
    try:
        for index, search in enumerate(searches, start=1):
            url = search_url(search)
            print(f"[{index}/{len(searches)}] {search.provider}: {url}")
            try:
                driver.get(url)
                WebDriverWait(driver, timeout).until(
                    conditions.presence_of_element_located((By.TAG_NAME, "body"))
                )
                text = driver.find_element(By.TAG_NAME, "body").text
                prices = extract_prices(text)
                if prices:
                    print("  Prices shown: " + ", ".join(prices[:10]))
                else:
                    print("  No visible prices found.")
            except (TimeoutException, WebDriverException) as error:
                print(f"  Search failed: {error}")
            time.sleep(1)
    finally:
        driver.quit()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compare broad-destination flight searches across five websites."
    )
    parser.add_argument(
        "--origins",
        required=True,
        type=parse_origins,
        help="1-30 comma-separated ISO country codes, for example PL,DE",
    )
    parser.add_argument(
        "--destinations",
        required=True,
        type=parse_destinations,
        help="1-30 comma-separated ISO country codes, for example ES,IT",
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
    scrape(searches, args.timeout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
