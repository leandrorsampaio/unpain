"""ECB reference rates. Downloads eurofxref-hist once, caches in data/fx/.

Rates are EUR-based: 1 EUR = rate x CUR. Conversion: eur = original / rate.
Weekends/holidays fall back to the previous published business day (max 10 days).
"""
import csv
import io
import os
import tempfile
import threading
import time
import urllib.request
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import money
from .util import DATA

ECB_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.zip"
CACHE = DATA / "fx" / "eurofxref-hist.csv"

_rates = None  # {date_str: {cur: float}}
_refreshed_at = _failed_at = None  # time.monotonic() of the last download, and of the last failure
_lock = threading.RLock()
_offline = False


def stay_offline():
    """Never download in this process. A lookup then answers from the cache or not at all.

    For the AI-assistant server: a question about the ledger must not become a request to
    another machine, or a write to the rate cache."""
    global _offline
    _offline = True


class RatesUnavailable(RuntimeError):
    """The ECB rates are not cached and could not be downloaded."""


def _download():
    if _offline:
        raise RatesUnavailable("This process does not download exchange rates.")
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    try:
        with urllib.request.urlopen(ECB_URL, timeout=60) as resp:
            blob = resp.read()
    except OSError as exc:      # URLError, timeouts and TLS failures are all OSError
        # This reaches the Ingest page as the reason a file was not imported. A bare
        # "<urlopen error ...>" tells a person nothing about what to do next.
        raise RatesUnavailable(
            "UnPAIN needs the ECB exchange rates to convert foreign-currency amounts, and could not "
            "download them (%s). Check the internet connection, then import the file again."
            % getattr(exc, "reason", exc)) from exc
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        name = [n for n in z.namelist() if n.endswith(".csv")][0]
        payload = z.read(name)
    # Published in one step: a reader must never open half a rate table.
    fd, tmp_name = tempfile.mkstemp(dir=str(CACHE.parent), prefix=CACHE.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(payload)
        os.replace(tmp_name, CACHE)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def reset():
    """Forget everything held in memory, including when a download was last tried."""
    global _rates, _refreshed_at, _failed_at
    with _lock:
        _rates = _refreshed_at = _failed_at = None


def _load(allow_download=True):
    global _rates
    # Reads run in parallel, and the table takes long enough to parse that a second request
    # used to find it half filled and report a missing rate. It is built aside and assigned
    # whole, under the lock.
    with _lock:
        if _rates is not None:
            return _rates
        if not CACHE.exists():
            if not allow_download:
                return {}      # read-only callers get "nothing cached", never a download
            _download()
        loaded = {}
        with open(CACHE, encoding="utf-8") as f:
            for row in csv.DictReader(f):
                day = row.get("Date")
                if not day:
                    continue
                loaded[day] = {
                    k.strip(): float(v)
                    for k, v in row.items()
                    if k and k.strip() not in ("Date", "") and v and v.strip() not in ("N/A", "")
                }
        _rates = loaded
        return _rates


# The ECB publishes once per business day, in the afternoon. Until then "today" is newer than
# the newest rate, and asking again on every call downloaded the whole history per account and
# page. An import asks almost every time, because what it converts is stored for good.
IMPORT_REFRESH_SECONDS = 60
DISPLAY_REFRESH_SECONDS = 3600
DISPLAY_RETRY_SECONDS = 300


def _current_rates(requested_date, *, for_display):
    """The rate table, refreshed first when it cannot cover `requested_date` yet.

    Raises RatesUnavailable when a download was needed and failed. A display that failed a
    moment ago does not try again, and gets whatever is cached.
    """
    global _rates, _refreshed_at, _failed_at
    with _lock:
        rates = _load(allow_download=False)
        if rates and (requested_date <= max(rates) or requested_date > date.today().isoformat()):
            return rates
        now = time.monotonic()
        max_age = DISPLAY_REFRESH_SECONDS if for_display else IMPORT_REFRESH_SECONDS
        if rates and _refreshed_at is not None and now - _refreshed_at < max_age:
            return rates
        if for_display and _failed_at is not None and now - _failed_at < DISPLAY_RETRY_SECONDS:
            return rates
        try:
            _download()
        except RatesUnavailable:
            _failed_at = now
            raise
        _refreshed_at, _failed_at, _rates = now, None, None
        return _load(allow_download=False)


FALLBACK_DAYS = 10   # how far back the walk looks for a published rate


def _walk_back(rates, currency, day):
    """The published rate actually used for `day`, and the date it was published on.

    ECB publishes on business days, so a Saturday booking is converted at Friday's
    rate. Which date that turned out to be is the fact an audit needs and the one
    nothing used to record — `rate()` returned only the number. One walk, used by
    both, so the audit can never describe a different fallback than the conversion.

    Returns (rate, publication_date_iso, fallback_days) or None.
    """
    cursor = datetime.strptime(day, "%Y-%m-%d").date()
    for offset in range(FALLBACK_DAYS):
        published = rates.get(cursor.isoformat())
        if published and currency in published:
            return published[currency], cursor.isoformat(), offset
        cursor -= timedelta(days=1)
    return None


def rate_details(currency, requested_date, *, allow_download=False):
    """Where a rate came from, not just what it was.

    `allow_download=False` (the default) never touches the network and never writes
    the cache — an audit that could rewrite the thing it is auditing is not an audit.
    Raises LookupError with the same message `rate()` does when nothing is found.
    """
    currency = (currency or "").upper()
    if currency == "EUR":
        return {"currency": "EUR", "requested_date": requested_date,
                "rate_date": requested_date, "rate": 1.0, "fallback_days": 0}
    rates = _current_rates(requested_date, for_display=False) if allow_download \
        else _load(allow_download=False)
    newest = max(rates) if rates else None
    found = _walk_back(rates, currency, requested_date)
    if found is None:
        raise LookupError("No ECB rate for %s near %s (cache newest: %s). Run 'fx-update' online."
                          % (currency, requested_date, newest))
    value, rate_date, fallback = found
    return {"currency": currency, "requested_date": requested_date, "rate_date": rate_date,
            "rate": value, "fallback_days": fallback}


def rate(currency, day):
    """Rate for currency on ISO date `day`, falling back to previous business days."""
    return rate_details(currency, day, allow_download=True)["rate"]


def display_rate(currency, day):
    """The best rate for *showing* a value at `day` — never for storing one.

    An import must fail without the right rate, because its euros are permanent. A figure
    recomputed on every page load is better served by the newest rate on disk than by
    leaving the account out, which is what being offline used to do to net worth. `stale`
    says the rate is older than the usual weekend-and-holiday fallback, so the page can too.
    """
    currency = (currency or "").upper()
    try:
        rates = _current_rates(day, for_display=True)
    except RatesUnavailable:
        rates = _load(allow_download=False)
    found = _walk_back(rates, currency, day)
    if found:
        return {"rate": found[0], "rate_date": found[1], "stale": False}
    older = max((d for d, row in rates.items() if d < day and currency in row), default=None)
    if older is None:
        raise LookupError("No ECB rate for %s on or before %s." % (currency, day))
    return {"rate": rates[older][currency], "rate_date": older, "stale": True}


def cache_info():
    """What the local ECB cache holds, without downloading anything.

    A stale cache is a reason to run `fx-update` before importing *new* foreign rows.
    It is not evidence that rows converted months ago are wrong, so this reports the
    facts and leaves that judgement to the caller.
    """
    if not CACHE.exists():
        return {"present": False, "newest_rate_date": None, "modified_at": None, "days": 0}
    stat = CACHE.stat()
    rates = _load(allow_download=False)
    return {
        "present": True,
        "newest_rate_date": max(rates) if rates else None,
        "modified_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc)
        .replace(microsecond=0).isoformat(),
        "days": len(rates),
    }


def to_eur(amount, currency, day):
    """Convert to EUR. Returns (eur, rate) — see to_eur_details for the rate's date."""
    details = to_eur_details(amount, currency, day)
    return details["eur"], details["rate"]


def to_eur_details(amount, currency, day, *, allow_download=True):
    """Convert, and say which published rate did it.

    The one conversion helper every ingestion path uses, so the three of them cannot
    drift on which rate date they record."""
    details = rate_details(currency, day, allow_download=allow_download)
    # Through the versioned policy, not `round(amount / rate, 2)`. A float division
    # rounded afterwards disagrees with `money.convert_minor_units` by a cent on values
    # that land on a boundary (-999.87 / 6.0 gives -166.65 one way and -166.64 the
    # other), and the whole point of naming a rounding policy is that one module cannot
    # quietly use a different one.
    eur_cents = money.convert_minor_units(money.to_cents(amount, currency=currency),
                                          details["rate"])
    return dict(details, amount_original=amount, eur=eur_cents / 100.0)
