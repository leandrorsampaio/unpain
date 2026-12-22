"""Regressions from the December 2026 math review. Each section reproduces one bug that
the rest of the suite passed over, so each failed before its fix.

Hermetic: a temp FA_ROOT, synthetic rows, and an ECB download that is always a stub.
Usage: .venv/bin/python tests/test_math_regressions.py
"""
import datetime
import json
import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
root = Path(tempfile.mkdtemp(prefix="fa-math-regressions-"))
os.environ["FA_ROOT"] = str(root)
shutil.copy(PROJECT / "examples" / "config.json", root / "config.json")
(root / "rules").mkdir()
for name in ("categories.json", "merchant-rules.json", "tax-buckets.json"):
    shutil.copy(PROJECT / "examples" / name, root / "rules" / name)
(root / "inbox" / "processed").mkdir(parents=True)
(root / "data" / "fx").mkdir(parents=True)


def account(ident, owner, currency="EUR"):
    return {"id": ident, "owner": owner, "bank": "B", "type": "giro", "currency": currency}


(root / "data" / "accounts.json").write_text(json.dumps({"accounts": [
    account("a1", "person1"), account("a2", "person1"), account("b1", "person2"),
    account("brl", "person1", "BRL")]}), encoding="utf-8")

from app import server  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from pipeline import (formats, fx, ingest, money, networth, recurring, settle,  # noqa: E402
                      store, transfers)
from pipeline.util import cents, parse_amount  # noqa: E402

failures = []
n = 0
GROCERIES = "core-living/groceries"


def check(name, cond, detail=""):
    global n
    n += 1
    print("  %s %s%s" % ("OK " if cond else "FAIL", name, "" if cond else "  -> %s" % (detail,)))
    if not cond:
        failures.append(name)


def row(ident, acct, amount, day, who="Own transfer"):
    return {"id": ident, "account": acct, "amount_original": amount, "amount_eur": amount,
            "currency": "EUR", "date": day, "counterparty": who, "purpose": "",
            "kind": "normal", "source": {"file": "t.csv", "format": "n26"}}


def seed(rows):
    for directory in (root / "data").iterdir():
        if directory.name.isdigit():
            shutil.rmtree(directory)
    for item in rows:
        target = root / "data" / item["date"][:4] / "transactions"
        target.mkdir(parents=True, exist_ok=True)
        with open(target / "t.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(item) + "\n")


def raw(ident):
    return next(t for y in store.years() for t in store.load_year_raw(y) if t["id"] == ident)


# --- a pass over one year must not judge pairs it can only see half of -------------------
OUT, IN = "out#1", "in#1"


def new_year_pair(*extra):
    seed([row(OUT, "a1", -1000.0, "2025-12-30"), row(IN, "a2", 1000.0, "2026-01-02"), *extra])
    transfers.mark_internal(2025)


new_year_pair(row("shop#1", "a1", -5.0, "2024-06-01", "Shop"),
              row("shop#2", "a1", -5.0, "2027-06-01", "Shop"))
check("the New Year pair is found", raw(OUT)["transfer_partner"] == IN)
server.decision(server.Decision(year=2024, id="shop#1", fields={"category": GROCERIES}))
check("a decision in 2024 leaves a 2025/2026 pair alone",
      raw(OUT)["kind"] == raw(IN)["kind"] == "internal-transfer", (raw(OUT), raw(IN)))
transfers.mark_internal(2027)
check("and so does a pass from the other side",
      raw(OUT)["kind"] == raw(IN)["kind"] == "internal-transfer", (raw(OUT), raw(IN)))

server.transfer_confirm(server.TransferVerdict(year=2025, id=OUT, confirmed=True))
transfers.mark_internal(2024)
transfers.mark_internal(2027)
check("a confirmed pair keeps both links",
      raw(OUT).get("transfer_partner") == IN and raw(IN).get("transfer_partner") == OUT)
verdict = server.transfer_confirm(server.TransferVerdict(year=2026, id=IN, confirmed=False))
check("so a later rejection still moves both legs", sorted(verdict["updated"]) == [IN, OUT], verdict)

# Marks written before partners were recorded have no id to look up in the far year.
new_year_pair(row("shop#1", "a1", -5.0, "2024-06-01", "Shop"))
for year in (2025, 2026):
    files = store.load_year_by_file(year)
    for txns in files.values():
        for txn in txns:
            txn.pop("transfer_partner", None)
    store.rewrite_year(year, files)
transfers.mark_internal(2024)
check("a legacy pair without recorded partners survives too",
      raw(OUT)["kind"] == raw(IN)["kind"] == "internal-transfer", (raw(OUT), raw(IN)))

# The protection is only for pairs that really exist: a partner that is gone is still gone.
new_year_pair(row("shop#1", "a1", -5.0, "2024-06-01", "Shop"))
(root / "data" / "2026" / "transactions" / "t.jsonl").write_text(
    json.dumps(row("other#1", "a1", -1.0, "2026-05-05", "Shop")) + "\n", encoding="utf-8")
transfers.mark_internal(2024)
check("a leg whose partner no longer exists anywhere is released", raw(OUT)["kind"] == "normal")

# --- pairing reads the corrected account, like the totals do ------------------------------
seed([row(OUT, "a1", -100.0, "2025-03-01"), row(IN, "a2", 100.0, "2025-03-02")])
transfers.mark_internal(2025)
store.save_decisions(2025, {IN: {"account": "a1"}})
transfers.mark_internal(2025)
check("two legs corrected onto one account are not a transfer",
      raw(OUT)["kind"] == raw(IN)["kind"] == "normal", (raw(OUT), raw(IN)))
seed([row(OUT, "a1", -100.0, "2025-03-01"), row(IN, "b1", 100.0, "2025-03-02")])
store.save_decisions(2025, {IN: {"account": "a2"}})
transfers.mark_internal(2025)
check("a correction that makes a pair possible lets it be found",
      raw(OUT)["kind"] == raw(IN)["kind"] == "internal-transfer")

# --- a separator in the wrong place is not a thousands separator --------------------------
for text, style, want in (
        ("12.50", "comma", None), ("1234.5", "comma", None), ("1.234.56", "comma", None),
        ("12,50", "dot", None), ("1,234", "dot", 1234.0), ("1,234.56", "dot", 1234.56),
        ("1.234", "comma", 1234.0), ("-1.234.567,89 €", "comma", -1234567.89),
        ("- 839,46", "comma", -839.46), ("1234,5", "comma", 1234.5), ("12.50", "dot", 12.5)):
    got = parse_amount(text, style)
    check("%r read as %s-decimal gives %r" % (text, style, want), got == want, got)

HEADER = ["Referenznummer", "Buchungsdatum", "Betrag", "Beschreibung"]
statement = root / "statement.csv"


def parse_lines(*amounts):
    statement.write_text("\n".join([";".join(HEADER)] + [
        "%d;%02d.03.2025;%s;Shop" % (i, i + 1, amount) for i, amount in enumerate(amounts)]) + "\n",
        encoding="utf-8")
    return [r["amount"] for r in formats.parse(statement, formats.detect(statement))]


for label, amounts in (("two rows", ("-12.50", "-20.00")),
                       ("one among many", ("-1,00", "-2,00", "-3,00", "-4,00", "-20.00"))):
    try:
        check("a dot-decimal amount in a comma file is refused (%s)" % label, False, parse_lines(*amounts))
    except ValueError:
        check("a dot-decimal amount in a comma file is refused (%s)" % label, True)
check("an honest comma file still reads", parse_lines("-12,50", "-1.234,56") == [-12.5, -1234.56])


def parse_xlsx(values):
    book = Workbook()
    book.active.append(HEADER)
    for i, value in enumerate(values):
        book.active.append([i, datetime.datetime(2025, 3, 1 + i), value, "Shop"])
    path = root / "statement.xlsx"
    book.save(path)
    return [r["amount"] for r in formats.parse(path, formats.detect(path))]


for values in ([-12.5, -40], [-12.5, -20, -30, -19.99, -45], [-12.5, -20.75, -30.1, -1234.56]):
    try:
        got = parse_xlsx(values)
    except ValueError as exc:
        got = str(exc)
    check("Excel numbers %r arrive unchanged" % (values,), got == [float(v) for v in values], got)

TWO_COLUMNS = {"name": "t", "signature": ["D", "S", "H"], "delimiter": ";", "decimal": "comma",
               "columns": {"date": "D", "amount_debit": "S", "amount_credit": "H"}}


def two_columns(*lines):
    statement.write_text("D;S;H\n" + "\n".join(lines) + "\n", encoding="utf-8")
    return [r["amount"] for r in formats.parse(statement, TWO_COLUMNS)]


got = two_columns("01.03.2025;0,00;50,00", "02.03.2025;10,00;0,00", "03.03.2025;;7,00")
check("a 0,00 filler does not swallow the other column", got == [50.0, -10.0, 7.0], got)
try:
    check("a row with both a debit and a credit is refused", False,
          two_columns("01.03.2025;10,00;50,00"))
except ValueError:
    check("a row with both a debit and a credit is refused", True)

# --- "Out of scope" on a split excludes the split -----------------------------------------
SPLIT = {"category": GROCERIES, "sharing": "shared", "splits": [
    {"amount": -60.0, "category": GROCERIES, "sharing": "shared"},
    {"amount": -40.0, "category": GROCERIES, "sharing": "personal:person1"}]}


def exclude_single():
    server.decision(server.Decision(year=2025, id="p#1", fields={"sharing": "out-of-scope"}))


def exclude_bulk():
    server.decisions_bulk(server.DecisionsBulk(
        year=2025, items=[{"id": "p#1", "fields": {"sharing": "out-of-scope"}}]))


for label, exclude in (("single", exclude_single), ("bulk", exclude_bulk)):
    seed([row("p#1", "a1", -100.0, "2025-03-01", "AMAZON")])
    server.decision(server.Decision(year=2025, id="p#1", fields=SPLIT))
    check("the split counts at first (%s)" % label, settle.year_summary(2025)["expenses"] == -100.0)
    exclude()
    check("and nothing of it counts once excluded (%s)" % label,
          settle.year_summary(2025)["expenses"] == 0
          and settle.settlement(2025)["total_shared_expenses"] == 0,
          settle.year_summary(2025)["expenses"])
    check("the parts themselves are kept (%s)" % label,
          [p["amount"] for p in store.decisions(2025)["p#1"]["splits"]] == [-60.0, -40.0])
server.decision(server.Decision(year=2025, id="p#1", fields=dict(SPLIT, sharing="out-of-scope")))
check("a write that states the parts itself is taken at its word",
      settle.year_summary(2025)["expenses"] == -100.0)

# --- exchange rates -----------------------------------------------------------------------
TODAY = datetime.date.today()


def day(back):
    return (TODAY - datetime.timedelta(days=back)).isoformat()


def rates(*days):
    fx.CACHE.write_text("Date,USD,BRL\n" + "".join("%s,1.1,6.4\n" % d for d in days), encoding="utf-8")
    fx.reset()


attempts = []


def offline():
    attempts.append(1)
    raise fx.RatesUnavailable("offline")


def nothing_new():
    attempts.append(1)


real_download = fx._download
seed([row("x#1", "a1", -1.0, day(40), "Shop")])


def anchor(acct, currency, balance):
    return {"account": acct, "date": day(40), "balance": balance, "currency": currency,
            "source": "manual", "kind": "manual", "captured_at": day(40) + "T00:00:00Z"}


anchor_file = root / "data" / day(40)[:4] / "balance-anchors.json"
anchor_file.write_text(json.dumps([anchor("a1", "EUR", 1000.0), anchor("brl", "BRL", 6400.0)]),
                       encoding="utf-8")

fx._download = offline
rates(*[day(i) for i in range(1, 50)])
view = networth.series()
check("offline, yesterday's rate still prices the account",
      view["current"]["total_eur"] == 2000.0 and not view["points"][-1]["uncovered"], view["current"])
check("a rate from yesterday is not called old", view["stale_rates"] == [], view["stale_rates"])
check("being offline is asked about once, not per month and account", len(attempts) == 1, len(attempts))

rates(*[day(i) for i in range(35, 50)])
view = networth.series()
check("an old cache prices the account at its newest rate",
      view["current"]["total_eur"] == 2000.0, view["current"])
check("and says so", view["stale_rates"] == [{"currency": "BRL", "rate_date": day(35)}], view["stale_rates"])

fx.CACHE.write_text("Date,USD\n%s,1.1\n" % day(1), encoding="utf-8")
fx.reset()
view = networth.series()
check("an account that cannot be priced at all is named", view["unpriced"] == ["brl"], view["unpriced"])

rates(day(1))
try:
    ingest.converted(-64.0, "BRL", day(0))
    check("an import never stores a stand-in rate", False)
except fx.RatesUnavailable:
    check("an import never stores a stand-in rate", True)

attempts.clear()
fx._download = nothing_new
rates(*[day(i) for i in range(1, 50)])
networth.series()
networth.series()
check("online, an unpublished rate is fetched once, not on every page load", len(attempts) == 1, len(attempts))

# Two page requests at startup: the second must wait for the table, not read half of it.
filler = [(TODAY - datetime.timedelta(days=i)).isoformat() for i in range(1, 6000)]
rates(*filler)
missed = []


def look_up():
    try:
        fx.rate("BRL", filler[-1])
    except LookupError:
        missed.append(1)


sys.setswitchinterval(1e-5)     # change threads often enough that a half-built table is seen
for _ in range(5):
    fx.reset()
    threads = [threading.Thread(target=look_up) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
sys.setswitchinterval(0.005)
check("no request reads a half-loaded rate table", not missed, len(missed))
fx._download = real_download

off = [c for c in range(1, 60000, 7)
       if cents(networth._eur_at(c / 100.0, "BRL", filler[0])[0] or 0)
       != money.convert_minor_units(c, 6.4)]
check("net worth rounds like every other conversion", not off, off[:5])

# --- the monthly equivalent of a cadence --------------------------------------------------


def charges(name, amount, days):
    return [row("%s%d#1" % (name, i), "a1", -amount, d, name) for i, d in enumerate(days)]


def monthly(days, amount, neighbours=(), force=True):
    seed(charges("CLEANER", amount, list(days) + list(neighbours)))
    recurring.set_override("CLEANER", "force" if force else "auto")
    found = recurring.detect(2025, today=datetime.date(2026, 6, 1))["items"]
    return (found[0]["cadence"], found[0]["monthly_equivalent"]) if found else None


start = datetime.date(2025, 1, 6)
weekly = [(start + datetime.timedelta(days=7 * i)).isoformat() for i in range(50)]
got = monthly(weekly, 50.0, force=False)
check("50 a week is about 217 a month", got[0] == "weekly" and abs(got[1] - 217.4) < 1, got)
got = monthly(["2025-%02d-%02d" % (m, d) for m in range(1, 13) for d in (1, 15)], 10.0, force=False)
check("10 twice a month is about 20 a month", got[0] == "biweekly" and abs(got[1] - 20) < 0.5, got)
check("every other month is half",
      monthly(["2025-%02d-01" % m for m in (1, 3, 5, 7, 9, 11)], 60.0) == ("bimonthly", 30.0))
check("quarterly is a third",
      monthly(["2025-%02d-01" % m for m in (1, 4, 7, 10)], 60.0) == ("quarterly", 20.0))
check("twice a year is a sixth",
      monthly(["2025-01-01", "2025-07-01"], 300.0) == ("semiannual", 50.0))
check("monthly is itself", monthly(["2025-%02d-15" % m for m in range(1, 13)], 30.0) == ("monthly", 30.0))
check("one charge in a finished year is a yearly cost",
      monthly(["2025-03-01"], 600.0) == ("yearly", 50.0), monthly(["2025-03-01"], 600.0))
check("a neighbouring year settles the cadence of a single charge",
      monthly(["2025-12-20"], 600.0, ["2024-12-20"]) == ("yearly", 50.0),
      monthly(["2025-12-20"], 600.0, ["2024-12-20"]))
check("and can just as well say monthly",
      monthly(["2025-01-10"], 9.0, ["2024-11-10", "2024-12-10"]) == ("monthly", 9.0),
      monthly(["2025-01-10"], 9.0, ["2024-11-10", "2024-12-10"]))

MIN_CHECKS = 54
check("suite did not shrink", n >= MIN_CHECKS, n)
shutil.rmtree(root, ignore_errors=True)
if failures:
    print("\nFAILED: %s" % ", ".join(failures))
    sys.exit(1)
print("\nmath regressions passed: %d checks" % n)
