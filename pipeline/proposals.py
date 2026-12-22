"""Changes an AI assistant suggests, waiting for a person.

The assistant (pipeline/assistant.py) can put a suggestion here and can do nothing else that
writes. A person approves it on the Review page, and only then does it go through the same
endpoint code a click would have used: validation, closed months and transfer detection included.

* **Not in `data/`.** Suggestions live in `suggestions/`, one file each. No total, settlement, tax
  figure or check reads that folder.
* **One file each, named by its content.** The assistant is another process, and Windows has no
  file lock between processes (see mutation_lock). Creating a file needs none. The name is a hash
  of the change, so a file cannot say one thing on the page and another thing on the click, and
  the same suggestion made twice is one suggestion.
* **The person has the last word on every field.** They can change a suggestion before they accept
  it. The change they made is checked like the assistant's and stored beside it as `accepted`, so
  the assistant can see what it got wrong. The file still says what was suggested.
* **The effect is computed here, now, from the ledger.** What a person approves is "these rows go
  from this to that", not the assistant's description of it. A bank text can contain words that
  steer an assistant; it cannot change what this module says the click will do.
"""
import hashlib
import json
import re
from datetime import datetime, timezone

from . import choices, rules_engine, settle, store
from .util import ROOT, RULES, cents, load_accounts, load_config, read_json, write_json

FOLDER = ROOT / "suggestions"
KINDS = ("category", "split", "rule")
STATUSES = ("pending", "approved", "rejected", "replaced")
MAX_PENDING = 200           # a queue nobody can read is not a review
MAX_TRANSACTIONS = 100
MAX_REASON = 500
_ID = re.compile(r"^[0-9a-f]{16}$")


class Refused(ValueError):
    """The suggestion cannot be taken. The message is written for whoever made it."""


def _digest(value):
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


# ---------------------------------------------------------------- the files

def _path(suggestion_id):
    if not _ID.match(str(suggestion_id or "")):
        raise KeyError(suggestion_id)
    return FOLDER / ("%s.json" % suggestion_id)


def load(suggestion_id):
    """One stored suggestion, or KeyError. A file whose content does not match its name is
    treated as absent: what is approved must be what was suggested."""
    path = _path(suggestion_id)
    try:
        record = read_json(path)
        intact = (record["kind"] in KINDS and record["status"] in STATUSES
                  and _digest([record["kind"], record["change"]]) == suggestion_id)
    except (OSError, ValueError, KeyError, TypeError):
        intact = False
    if not intact:
        raise KeyError(suggestion_id)
    return dict(record, id=suggestion_id)


def stored(status=None):
    out = []
    for path in sorted(FOLDER.glob("*.json")) if FOLDER.is_dir() else []:
        try:
            record = load(path.stem)
        except KeyError:
            continue
        if status is None or record["status"] == status:
            out.append(record)
    return sorted(out, key=lambda r: (str(r.get("created_at")), r["id"]))


def _save(record):
    FOLDER.mkdir(parents=True, exist_ok=True)
    write_json(_path(record["id"]), {k: v for k, v in record.items() if k != "id"})


def resolve(suggestion_id, status, accepted=None):
    """`accepted` is the change that was really made, when the person altered the suggestion."""
    record = dict(load(suggestion_id), status=status, resolved_at=_now())
    if accepted is not None:
        record["accepted"] = accepted
    _save(record)


# ---------------------------------------------------------------- making one

def _locate(ids):
    """{id: (year, effective row)} for every id, or Refused naming the ones that are missing."""
    wanted, found = set(ids), {}
    for year in store.years():
        for txn in store.effective_year(year):
            if txn.get("id") in wanted:
                found[txn["id"]] = (year, txn)
    missing = [i for i in ids if i not in found]
    if missing:
        raise Refused("Unknown transaction id: %s." % ", ".join(missing[:5]))
    return found


def _one_open_year(found):
    years = {year for year, _ in found.values()}
    if len(years) != 1:
        raise Refused("These transactions are in different years. Make one suggestion for each year.")
    year = years.pop()
    months = store.months_state(year)
    for _, txn in found.values():
        month = txn["date"][:7]
        if months.get(month) == "closed":
            raise Refused("Month %s is closed. A person must reopen it before it can change." % month)
        if txn.get("kind") == "internal-transfer":
            raise Refused("%s is a transfer between the household's own accounts. It does not count, "
                          "so it needs no category." % txn["id"])
    return year


def _checked(check, *args, **kwargs):
    try:
        check(*args, **kwargs)
    except choices.Invalid as exc:
        raise Refused(str(exc)) from exc


def category_change(ids, category, sharing=None, income_owner=None, tax_bucket=None, note=None,
                    year_cost=None):
    ids = list(dict.fromkeys(ids))
    if not 1 <= len(ids) <= MAX_TRANSACTIONS:
        raise Refused("Name between 1 and %d transactions." % MAX_TRANSACTIONS)
    if not category and sharing != "out-of-scope":
        raise Refused("Give a category, or sharing 'out-of-scope'.")
    found = _locate(ids)
    year = _one_open_year(found)
    fields = {key: value for key, value in (("category", category), ("sharing", sharing),
                                            ("income_owner", income_owner), ("tax_bucket", tax_bucket),
                                            ("note", note)) if value}
    if year_cost is not None:
        fields["year_cost"] = year_cost
    for _, txn in found.values():
        if txn.get("splits"):
            raise Refused("%s is already split. Suggest a new split instead." % txn["id"])
        _checked(choices.check_decision, fields, txn)
    return "category", {"year": year, "ids": sorted(ids), "fields": fields}


def split_change(transaction_id, parts):
    found = _locate([transaction_id])
    year = _one_open_year(found)
    if len(parts) < 2:
        raise Refused("A split needs at least two parts.")
    clean = []
    for part in parts:
        try:
            amount = cents(part["amount"]) / 100.0
        except (TypeError, ValueError) as exc:
            raise Refused("A part has an amount that is not a number.") from exc
        row = {"amount": amount, "category": part.get("category"),
               "sharing": part.get("sharing") or "shared"}
        for key in ("note", "purpose", "tax_bucket"):
            if part.get(key):
                row[key] = part[key]
        if part.get("year_cost") is not None:
            row["year_cost"] = part["year_cost"]
        clean.append(row)
    if any(cents(row["amount"]) == 0 for row in clean):
        raise Refused("A part of 0.00 is not a part.")
    _checked(choices.check_decision, {"splits": clean}, found[transaction_id][1])
    return "split", {"year": year, "id": transaction_id, "parts": clean}


def rule_change(pattern, category=None, sharing="shared", field="counterparty", scope="family",
                tax_bucket=None, always_review=False):
    pattern = (pattern or "").strip()
    if always_review:
        category = tax_bucket = None
    elif not category and sharing != "out-of-scope":
        raise Refused("Give a category, or sharing 'out-of-scope', or always_review.")
    action = "review" if always_review else None
    _checked(choices.check_rule, pattern=pattern, field=field, category=category, sharing=sharing,
             tax_bucket=tax_bucket, action=action, scope=scope)
    return "rule", {"pattern": pattern, "field": field, "category": category, "sharing": sharing,
                    "scope": scope, "tax_bucket": tax_bucket, "action": action}


def part(record, ids):
    """The same suggestion for some of its transactions. The page answers one merchant at a time."""
    if record["kind"] != "category":
        raise Refused("This suggestion can only be answered as a whole.")
    known = record["change"]["ids"]
    if not ids or not set(ids) <= set(known):
        raise Refused("Only transactions of this suggestion can be answered with it.")
    change = dict(record["change"], ids=[i for i in known if i in set(ids)])
    return dict(record, id=_digest([record["kind"], change]), change=change)


def answer(record, answered, status, accepted=None):
    """File the answer. `answered` is `record`, or a `part` of it: then the rest goes on waiting."""
    if answered["id"] != record["id"]:
        _save(answered)
        done = set(answered["change"]["ids"])
        rest = [i for i in record["change"]["ids"] if i not in done]
        if rest:
            waiting = part(record, rest)
            if effect(waiting)["applies"]:
                _save(waiting)
        resolve(record["id"], "replaced")
    resolve(answered["id"], status, accepted)


def edited(record, edits):
    """The change a person makes of a suggestion. Checked by the same code that checked the
    suggestion, so an edit can reach nothing a suggestion could not."""
    change = record["change"]
    allowed = {"category": {"category", "sharing", "income_owner", "tax_bucket", "year_cost", "note"},
               "split": {"parts"}, "rule": {"category", "sharing", "tax_bucket"}}[record["kind"]]
    unknown = sorted(set(edits) - allowed)
    if unknown:
        raise Refused("This cannot be changed here: %s." % ", ".join(unknown))
    if record["kind"] == "split":
        return split_change(change["id"], edits["parts"])[1]
    if record["kind"] == "rule":
        merged = dict(change, **edits)
        return rule_change(merged["pattern"], merged["category"], merged["sharing"], merged["field"],
                           merged["scope"], merged["tax_bucket"], merged["action"] == "review")[1]
    merged = dict(change["fields"], **edits)
    return category_change(change["ids"], merged.pop("category", None), **merged)[1]


def _covers(record):
    """The transactions a suggestion is about by name. A rule names none."""
    change = record["change"]
    return set(change["ids"]) if record["kind"] == "category" else \
        {change["id"]} if record["kind"] == "split" else set()


def add(kind, change, *, reason="", source="", certainty=None):
    """Store a suggestion as pending. Returns (record, effect).

    One transaction has one waiting suggestion: a newer one takes the place of the older, or the
    person would answer the same question twice.
    """
    record = {"id": _digest([kind, change]), "kind": kind, "change": change, "status": "pending",
              "reason": str(reason or "").strip()[:MAX_REASON], "source": str(source or "").strip()[:80],
              "created_at": _now()}
    if certainty is not None:
        record["certainty"] = max(0, min(100, int(certainty)))
    try:
        earlier = load(record["id"])
    except KeyError:
        earlier = None
    if earlier and earlier["status"] == "rejected":
        raise Refused("A person already rejected exactly this suggestion.")
    result = effect(record)
    if not result["applies"]:
        raise Refused("This would change nothing. " + (
            "No transaction matches the pattern, or an earlier rule already decides all of them."
            if kind == "rule" else "The transactions already look like this."))
    if earlier and earlier["status"] == "pending":
        return earlier, result
    if kind != "rule":
        record["before"] = {row["id"]: _booked(row["before"]) for row in result["rows"]}
    waiting = stored("pending")
    older = [other for other in waiting if _covers(other) & _covers(record)]
    if len(waiting) - len(older) >= MAX_PENDING:
        raise Refused("%d suggestions are waiting already. A person must work through some of them "
                      "first." % MAX_PENDING)
    _save(record)
    for other in older:
        resolve(other["id"], "replaced")
    return record, result


# ---------------------------------------------------------------- what it would do

def decision_fields(record):
    """The decision an approved category or split suggestion writes, per transaction id."""
    change = record["change"]
    if record["kind"] == "category":
        return {i: dict(change["fields"], force_review=False) for i in change["ids"]}
    # The same fields the split editor saves.
    main = next((part["category"] for part in change["parts"] if part["category"]), None)
    return {change["id"]: {"splits": change["parts"], "category": main,
                           "sharing": "shared", "force_review": False}}


def _state(txn):
    keys = ("category", "sharing", "income_owner", "tax_bucket", "note", "status")
    state = {key: txn.get(key) for key in keys}
    state["year_cost"] = bool(txn.get("year_cost"))
    state["splits"] = [{"amount": part["amount"], "note": part.get("note") or part.get("purpose"),
                        "tax_bucket": part.get("tax_bucket"), "year_cost": bool(part.get("year_cost")),
                        "category": settle.part_view(txn, part)["category"],
                        "sharing": settle.part_view(txn, part)["sharing"]}
                       for part in txn.get("splits") or []]
    return state


def _booked(state):
    """Recognizes how a transaction was booked when the assistant looked at it."""
    return _digest({key: value for key, value in state.items() if key != "note"})


def _row(txn, before, after, closed):
    return {"id": txn["id"], "date": txn["date"], "amount_eur": txn["amount_eur"],
            "currency": txn.get("currency") or "EUR", "amount_original": txn.get("amount_original"),
            "counterparty": txn.get("counterparty") or "", "purpose": txn.get("purpose") or "",
            "account": before.get("account") or txn["account"], "before": _state(before),
            "after": _state(after), "month_closed": closed}


def _context():
    return {"rules": rules_engine.load_rules(), "config": load_config(), "accounts": load_accounts()[0],
            "tax_buckets": read_json(RULES / "tax-buckets.json")["buckets"], "years": {}}


def _ledger(year, ctx):
    """(rows, decisions, months) of one year, read once per question: a page can show 200 answers."""
    if year not in ctx["years"]:
        ctx["years"][year] = store.load_year_raw(year), store.decisions(year), store.months_state(year)
    return ctx["years"][year]


def _view(txn, decision, rules, ctx):
    account = (decision or {}).get("account") or txn.get("account")
    return rules_engine.effective(txn, decision, rules, config=ctx["config"], tax_buckets=ctx["tax_buckets"],
                                  owner=ctx["accounts"].get(account, {}).get("owner"))


def _decision_effect(record, ctx):
    year = record["change"]["year"]
    fields = decision_fields(record)
    ledger, decisions, months = _ledger(year, ctx)
    rows, missing = [], len(fields)
    for txn in ledger:
        if txn.get("id") not in fields:
            continue
        missing -= 1
        current = decisions.get(txn["id"])
        before = _view(txn, current, ctx["rules"], ctx)
        after = _view(txn, dict(current or {}, **fields[txn["id"]]), ctx["rules"], ctx)
        row = _row(txn, before, after, months.get(txn["date"][:7]) == "closed")
        if record.get("before") and record["before"].get(txn["id"]) != _booked(row["before"]):
            continue        # a person or a rule booked it since: the suggestion is not about it any more
        rows.append(dict(row, seen=_digest(row)[:8]))
    changed = [row for row in rows if row["before"] != row["after"]]
    problem = "missing" if missing else "closed" if any(r["month_closed"] for r in rows) else None
    return {"applies": bool(changed) and not missing, "problem": problem, "rows": rows,
            "matched": len(rows), "changed": len(changed),
            "changed_closed": sum(row["month_closed"] for row in changed)}


def _rule_effect(record, ctx):
    change = record["change"]
    rule = {"id": "suggested", "match": {"field": change["field"], "contains": change["pattern"]},
            "sharing": change["sharing"], "scope": change["scope"]}
    for key in ("category", "tax_bucket", "action"):
        if change.get(key):
            rule[key] = change[key]
    rules = ctx["rules"] + [rule]           # where add_rule puts it: the first match wins
    matched, rows = 0, []
    for year in store.years():
        ledger, decisions, months = _ledger(year, ctx)
        for txn in ledger:
            if not rules_engine.matches(rule, txn):
                continue
            current = decisions.get(txn.get("id"))
            alone = {"account": current["account"]} if current and current.get("account") else None
            if _view(txn, alone, rules, ctx).get("matched_rule") != rule["id"]:
                continue                    # another rule, or a transfer: this one never decides it
            matched += 1
            before, after = _view(txn, current, ctx["rules"], ctx), _view(txn, current, rules, ctx)
            row = _row(txn, before, after, months.get(txn["date"][:7]) == "closed")
            if row["before"] != row["after"]:
                rows.append(row)
    return {"applies": matched > 0, "problem": None, "rows": rows, "matched": matched,
            "changed": len(rows), "changed_closed": sum(row["month_closed"] for row in rows)}


def effect(record, ctx=None):
    """What approving would do to the ledger as it is now.

    `seen` identifies this exact answer. The page sends it back with the click, so a person never
    approves something other than what the page showed them. For named transactions it is made of
    one mark per row, so that the page can also send the marks of only the rows it asks about.
    """
    ctx = ctx or _context()
    result = _rule_effect(record, ctx) if record["kind"] == "rule" else _decision_effect(record, ctx)
    return dict(result, seen=_digest(result) if record["kind"] == "rule" else
                ",".join(row["seen"] for row in result["rows"]))


SHOWN_ROWS = 5


def pending():
    """Every waiting suggestion that would still change something, with its effect.

    `effect.ids` names every transaction it changes, so the page can show it on the right ones. All
    rows of a category suggestion are sent, because each merchant is answered alone; a rule can
    match thousands and sends the first few.
    """
    records = stored("pending")
    if not records:
        return []
    ctx, out = _context(), []
    for record in records:
        result = effect(record, ctx)
        if result["applies"]:
            changed = [row["id"] for row in result["rows"] if row["before"] != row["after"]]
            rows = result["rows"][:SHOWN_ROWS] if record["kind"] == "rule" else result["rows"]
            out.append(dict(record, effect=dict(result, rows=rows, ids=changed)))
    return out
