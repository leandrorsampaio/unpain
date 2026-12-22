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
        intact = (record["kind"] in KINDS and record["status"] in ("pending", "approved", "rejected")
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


def resolve(suggestion_id, status):
    record = load(suggestion_id)
    _save(dict(record, status=status, resolved_at=_now()))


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


def category_change(ids, category, sharing=None, income_owner=None, tax_bucket=None, note=None):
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
        if part.get("note"):
            row["note"] = part["note"]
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


def add(kind, change, *, reason="", source=""):
    """Store a suggestion as pending. Returns (record, effect)."""
    record = {"id": _digest([kind, change]), "kind": kind, "change": change, "status": "pending",
              "reason": str(reason or "").strip()[:MAX_REASON], "source": str(source or "").strip()[:80],
              "created_at": _now()}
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
    if len(stored("pending")) >= MAX_PENDING:
        raise Refused("%d suggestions are waiting already. A person must work through some of them "
                      "first." % MAX_PENDING)
    _save(record)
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
    state["splits"] = [{"amount": part["amount"], "note": part.get("note"),
                        "category": settle.part_view(txn, part)["category"],
                        "sharing": settle.part_view(txn, part)["sharing"]}
                       for part in txn.get("splits") or []]
    return state


def _row(txn, before, after, closed):
    return {"id": txn["id"], "date": txn["date"], "amount_eur": txn["amount_eur"],
            "counterparty": txn.get("counterparty") or "", "purpose": txn.get("purpose") or "",
            "account": before.get("account") or txn["account"], "before": _state(before),
            "after": _state(after), "month_closed": closed}


def _context():
    return {"rules": rules_engine.load_rules(), "config": load_config(), "accounts": load_accounts()[0],
            "tax_buckets": read_json(RULES / "tax-buckets.json")["buckets"]}


def _view(txn, decision, rules, ctx):
    account = (decision or {}).get("account") or txn.get("account")
    return rules_engine.effective(txn, decision, rules, config=ctx["config"], tax_buckets=ctx["tax_buckets"],
                                  owner=ctx["accounts"].get(account, {}).get("owner"))


def _decision_effect(record, ctx):
    year = record["change"]["year"]
    fields = decision_fields(record)
    decisions, months = store.decisions(year), store.months_state(year)
    rows, missing = [], len(fields)
    for txn in store.load_year_raw(year):
        if txn.get("id") not in fields:
            continue
        missing -= 1
        current = decisions.get(txn["id"])
        before = _view(txn, current, ctx["rules"], ctx)
        after = _view(txn, dict(current or {}, **fields[txn["id"]]), ctx["rules"], ctx)
        rows.append(_row(txn, before, after, months.get(txn["date"][:7]) == "closed"))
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
        decisions, months = store.decisions(year), store.months_state(year)
        for txn in store.load_year_raw(year):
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
    approves something other than what the page showed them.
    """
    ctx = ctx or _context()
    result = _rule_effect(record, ctx) if record["kind"] == "rule" else _decision_effect(record, ctx)
    return dict(result, seen=_digest(result))


SHOWN_ROWS = 5


def pending():
    """Every waiting suggestion that would still change something, with its effect."""
    records = stored("pending")
    if not records:
        return []
    ctx, out = _context(), []
    for record in records:
        result = effect(record, ctx)
        if result["applies"]:
            out.append(dict(record, effect=dict(result, rows=result["rows"][:SHOWN_ROWS])))
    return out
