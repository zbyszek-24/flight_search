This is code that is AI-generated (copilot) , and tested by a human. It is a utility project which has a high chance of errors and/or not working on other devices.

# Flight Search

A small Python command-line tool that checks flight searches from one or more
airport codes. It visits Flipo.pl, Kayak, Momondo, Skyscanner, Google Flights,
and ITA Matrix, looking for visible prices on each result page.

## Setup

Use Python 3.10 or newer and install the dependency:

```sh
python -m pip install -r requirements.txt
```

Actual searches use headless Google Chrome or Chromium. Selenium Manager will
try to find or download the matching browser driver.

## Dry run

Try a dry run before starting a search:

```sh
python flight_search.py \
  --origins AMS,JFK \
  --destinations EZE,ROM \
  --outbound "10.1.2026 - 12.1.2026" \
  --inbound "15.1.2026 - 17.1.2026" \
  --dry-run
```

Enter one to 30 comma-separated three-letter airport codes. Each date argument
accepts one `D.M.YYYY` date or an inclusive date range. The outbound and inbound
windows are both required. Round trips are only counted when the return date is
the same day or later than the departure date.

The dry run reports the number of website searches and estimates elapsed time
using five seconds per search by default. Change that estimate with
`--seconds-per-search`.

## Search

Remove `--dry-run` to open the pages and print prices visible in their text:

```sh
python flight_search.py \
  --origins AMS \
  --destinations EZE \
  --outbound "10.1.2026 - 12.1.2026" \
  --inbound "15.1.2026 - 17.1.2026"
```

Origins and destinations are each lists of comma-separated IATA airport codes.
Outbound searches use every origin-to-destination pair, while inbound one-way
searches reverse every pair (destination-to-origin). Round-trip searches use
origin-to-destination pairs. Websites can change their pages, block
automated browsers, or hide prices, so the displayed price list may be
incomplete and should be checked on the source page.
If a page initially has no visible prices, the tool checks for up to seven
seconds before moving on to the next search.

Each search with a visible price saves its lowest visible amount to
`cheapest_flights.csv`; prices are converted to EUR using exchange rates fetched
online when the search starts.
The CSV contains the 200 lowest-priced search rows (or fewer if fewer searches
show prices). Set `--output` to choose a different CSV path. Each URL opens the
provider's search page, not a guaranteed direct booking link. Because prices
are read from visible page text, a displayed price may not correspond to the
exact route and dates in that search.
