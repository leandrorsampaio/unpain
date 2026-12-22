"""The AI assistant: what it can read, what never leaves, and that it changes nothing itself.

Two promises are made to a person on the settings page: what the assistant gets, and that only
their click changes the ledger. Both are checked here against the real program over its real
stdin and stdout, byte for byte on the data folder, rather than against the functions behind it.

Usage: .venv/bin/python tests/test_assistant.py
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from sandbox import PROJECT, build_sandbox

tmp = Path(tempfile.mkdtemp(prefix="fa-assistant-"))
os.environ["FA_ROOT"] = str(tmp)
build_sandbox(tmp)
sys.path.insert(0, str(PROJECT))

from fastapi import HTTPException  # noqa: E402
from pipeline import assistant, assistant_setup, ingest, mcp_server, networth, proposals, rules_engine, settle, store  # noqa: E402
from pipeline.util import ConfigError, load_config, read_json, write_json  # noqa: E402
from app import server  # noqa: E402

ingest.run(verbose=False)
failures, total_checks = [], 0


def check(name, cond, detail=""):
    global total_checks
    total_checks += 1
    if not cond:
        print("  FAIL %s %s" % (name, str(detail)[:400]))
        failures.append(name)
    return cond


def allow(access):
    server.assistant_access(server.AssistantAccess(access=access))


def tree(*skip):
    return {str(p.relative_to(tmp)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(tmp.rglob("*")) if p.is_file() and p.relative_to(tmp).parts[0] not in skip}


def talk(*messages, env=None):
    """One run of the real program: messages in, replies out. It must end by itself."""
    lines = b"".join(m if isinstance(m, bytes) else json.dumps(m).encode() + b"\n" for m in messages)
    done = subprocess.run([sys.executable, "-B", str(PROJECT / "unpain_mcp.py")], input=lines, timeout=60,
                          capture_output=True, cwd=tempfile.gettempdir(), env=dict(os.environ, **(env or {})))
    replies = [json.loads(line) for line in done.stdout.splitlines()]
    return replies, done


def ask(name, arguments=None):
    return {"jsonrpc": "2.0", "id": name, "method": "tools/call", "params": {"name": name, "arguments": arguments or {}}}


def refusal(function, *args, **kwargs):
    try:
        function(*args, **kwargs)
    except (assistant.ToolError, HTTPException) as exc:
        return str(getattr(exc, "detail", exc)) or "refused"
    return ""


YEAR = max(store.years(), key=lambda y: len(store.load_year_raw(y)))
ROWS = store.effective_year(YEAR)
CATEGORIES = [c["slug"] for c in assistant.categories()["categories"] if c["type"] == "expense"]
normal = [t for t in ROWS if t["kind"] == "normal" and t["amount_eur"] < 0]


print("== off until a person turns it on")
check("a new household is off", assistant.access() == "off")
check("every tool refuses while off", all("Access is off" in refusal(assistant.call, name, {}) for name in assistant.TOOLS))
allow("totals")
allowed = [n for n in assistant.TOOLS if "shares only totals" not in refusal(assistant.call, n, {})]
check("totals opens exactly the figures", allowed == ["household", "categories", "summary", "settlement", "net_worth"], allowed)
figures = json.dumps([assistant.call("household", {}), assistant.call("summary", {"year": YEAR}),
                      assistant.call("settlement", {"year": YEAR}), assistant.call("net_worth", {})])
names = {t["counterparty"] for t in ROWS if len(t["counterparty"] or "") > 4}
check("and the figures name no merchant", names and not [n for n in names if json.dumps(n)[1:-1] in figures])
check("the setting is validated", refusal(server.assistant_access, server.AssistantAccess(access="everything")))
saved = read_json(tmp / "config.json")
write_json(tmp / "config.json", dict(saved, assistant={"access": "ful"}))
try:
    load_config()
    check("a typo in config.json is an error, not a guess", False)
except ConfigError:
    check("a typo in config.json is an error, not a guess", True)
write_json(tmp / "config.json", saved)
settings = server.settings_get()
server.settings_update(server.SettingsUpdate(**{k: settings[k] for k in (
    "reference_ratio", "items_threshold_eur", "transfer_match_window_days", "transfer_match_tolerance_cents",
    "currencies")}, person_labels=settings.get("person_labels") or {p: p for p in settings["people"]}))
check("saving other settings keeps this one", assistant.access() == "totals")
allow("full")


print("== the same figures as the app")
check("summary", assistant.call("summary", {"year": YEAR})["savings"] == settle.year_summary(YEAR)["savings"])
binding = assistant.call("settlement", {"year": YEAR})
check("settlement", all(binding[k] == v for k, v in settle.settlement(YEAR).items()))
check("net worth", assistant.call("net_worth", {})["current"]["total_eur"] == networth.series()["current"]["total_eur"])
everything = assistant.call("search_transactions", {"year": YEAR, "limit": 200})
total = settle.year_summary(YEAR)
check("the total of all transactions is income plus expenses, year costs included",
      settle.cents(everything["total_eur"]) == sum(settle.cents(e["amount"]) for e in settle.entries(ROWS)), everything["total_eur"])
check("it finds every row", everything["found"] == len(ROWS))
one = normal[0]
hit = assistant.call("search_transactions", {"text": one["counterparty"][:8], "date_from": one["date"], "date_to": one["date"]})
check("filters combine", one["id"] in [t["id"] for t in hit["transactions"]] and
      all(t["date"] == one["date"] for t in hit["transactions"]))
paged = assistant.call("search_transactions", {"year": YEAR, "limit": 1, "offset": 1})
check("paging keeps the total of all", paged["shown"] == 1 and paged["total_eur"] == everything["total_eur"])


print("== account numbers do not leave")
def iban(country, account):
    """A made-up account with a correct checksum. Computed, so that no IBAN stands in this file."""
    digits = "".join(str(int(c, 36)) for c in account + country + "00")
    return "%s%02d%s" % (country, 98 - int(digits) % 97, account)


def spaced(number):
    return " ".join(number[i:i + 4] for i in range(0, len(number), 4))


GERMAN = iban("DE", "120300" * 3)
for text, expected in {
    "Miete %s REWE MARKT" % spaced(GERMAN): "Miete [IBAN] REWE MARKT",
    GERMAN: "[IBAN]",
    "iban:%s." % iban("GB", "TEST" + "60" * 7).lower(): "iban:[IBAN].",
    "%s und %s" % (iban("NL", "TEST" + "01" * 5), iban("AT", "19" * 8)): "[IBAN] und [IBAN]",
    "Karte 4111 1111 1111 1111 Berlin": "Karte [number] Berlin",
    "Kundennr 1234567890123": "Kundennr [number]",
    "REWE SAGT DANKE 45678 2026-03-01 2026-03-31": "REWE SAGT DANKE 45678 2026-03-01 2026-03-31",
    "IT24 SERVICES BERLIN GMBH CO KG": "IT24 SERVICES BERLIN GMBH CO KG",
}.items():
    check("mask: %s" % text, assistant.mask(text) == expected, assistant.mask(text))
leaky = normal[1]
store.edit_transaction(YEAR, leaky["id"], {"purpose": "Dauerauftrag " + spaced(GERMAN),
                                           "counterparty_iban": GERMAN})
sent = json.dumps([assistant.call("search_transactions", {"year": YEAR, "limit": 200}),
                   assistant.call("household", {}), assistant.call("review_queue", {}),
                   assistant.call("data_health", {}), assistant.call("recurring_costs", {"year": YEAR})])
check("no IBAN in any answer", GERMAN[4:8] + " " not in sent and GERMAN not in sent and "iban" not in sent.lower().replace("[iban]", ""))
check("no account IBAN either", not [a["iban"] for a in server.load_accounts()[0].values()
                                     if a.get("iban") and a["iban"] in sent])
check("nor where files are", str(tmp) not in sent and ".csv" not in sent)


print("== reading changes nothing, over the real protocol")
before = tree()
start = {"jsonrpc": "2.0", "id": "i", "method": "initialize", "params": {
    "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test-client", "version": "1"}}}
questions = [ask("household"), ask("categories"), ask("summary", {"year": YEAR}), ask("settlement", {"year": YEAR, "month": 3}),
             ask("net_worth"), ask("recurring_costs", {"year": YEAR}), ask("search_transactions", {"text": "e"}),
             ask("review_queue"), ask("what_changed", {"year": YEAR}), ask("data_health"), ask("list_suggestions")]
replies, done = talk(start, {"jsonrpc": "2.0", "method": "notifications/initialized"}, *questions)
check("one reply per request, none for the notification", len(replies) == len(questions) + 1, len(replies))
check("the older handshake agrees on the client's version", replies[0]["result"]["protocolVersion"] == "2025-06-18")
check("every read-only tool is asked here", {q["id"] for q in questions} == set(assistant.TOOLS) - assistant.SUGGESTS)
check("and answers", all(not r["result"].get("isError") for r in replies[1:]), [r for r in replies[1:] if r["result"].get("isError")])
check("the data folder is byte-identical", tree() == before)
check("it ends when its input ends", done.returncode == 0 and not done.stderr, done.stderr)

meta = {"_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {},
                  "io.modelcontextprotocol/clientInfo": {"name": "modern", "version": "2"}}}
replies, _ = talk({"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": meta},
                  {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": meta},
                  {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": dict(meta, name="household")},
                  {"jsonrpc": "2.0", "id": 4, "method": "tools/list", "params": {"_meta": dict(
                      meta["_meta"], **{"io.modelcontextprotocol/protocolVersion": "1900-01-01"})}},
                  {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "delete_everything"}},
                  {"jsonrpc": "2.0", "id": 6, "method": "resources/list"}, b"{not json\n", b"\n", b"[]\n",
                  {"jsonrpc": "2.0", "id": 7, "method": "ping"}, ask("summary", {"year": "2026"}),
                  ask("summary", {"year": YEAR, "path": "/etc"}), ask("summary", {"year": 1901}))
by_id = {r["id"]: r for r in replies if r["id"] is not None}
check("2026-07-28: discover", "2026-07-28" in by_id[1]["result"]["supportedVersions"] and by_id[1]["result"]["resultType"] == "complete")
check("2026-07-28: tools with cache fields", len(by_id[2]["result"]["tools"]) == len(assistant.TOOLS) and by_id[2]["result"]["ttlMs"] >= 0)
check("2026-07-28: a call without a handshake", by_id[3]["result"]["isError"] is False and by_id[3]["result"]["resultType"] == "complete")
check("an unknown version names the known ones", by_id[4]["error"]["code"] == -32022 and by_id[4]["error"]["data"]["supported"])
check("an unknown tool is a protocol error", by_id[5]["error"]["code"] == -32602)
check("an unknown method is a protocol error", by_id[6]["error"]["code"] == -32601)
check("damaged input does not end the server", [r["error"]["code"] for r in replies if r["id"] is None] == [-32700, -32600]
      and by_id[7]["result"] == {}, replies)
check("bad arguments come back as something to correct",
      len([r for r in replies if r["id"] == "summary" and r["result"]["isError"]]) == 3)
for tool in assistant.catalogue():
    check("only suggest_ tools are marked as writing: %s" % tool["name"],
          tool["annotations"]["readOnlyHint"] == (not tool["name"].startswith("suggest_")))


class Broken:
    ToolError, TOOLS = assistant.ToolError, {"x": None}

    @staticmethod
    def call(*_args, **_kwargs):
        raise KeyError("/Users/somebody/secret")


stderr, sys.stderr = sys.stderr, open(os.devnull, "w")
crash = mcp_server.Server(Broken, "t").call({"name": "x"}, "")
sys.stderr = stderr
check("a crash is reported without its details", crash["isError"] and "secret" not in crash["content"][0]["text"])


print("== a suggestion changes nothing; a click does")
free = [t for t in normal if t["id"] != leaky["id"] and not t.get("splits")]
target = free[0]
new_category = next(c for c in CATEGORIES if c != target["category"])
before = tree()
answer = assistant.call("suggest_category", {"transaction_ids": [target["id"]], "category": new_category,
                                             "reason": "Looks like <b>this</b>"}, source="test")
check("the ledger is untouched", tree("suggestions") == before)
check("one file, outside data/", [k for k in tree() if k not in before] == ["suggestions/%s.json" % answer["suggestion_id"]])
check("suggesting it again is the same suggestion", assistant.call("suggest_category", {
    "transaction_ids": [target["id"]], "category": new_category, "reason": "again"})["suggestion_id"] == answer["suggestion_id"])
item = server.suggestions_list()["items"][0]
check("the page gets the real before and after", item["effect"]["rows"][0]["before"]["category"] == target["category"]
      and item["effect"]["rows"][0]["after"]["category"] == new_category and server.suggestions_count()["count"] == 1)
verdict = server.SuggestionVerdict(id=item["id"], seen=item["effect"]["seen"])
check("a click on an outdated page is refused",
      refusal(server.suggestion_approve, server.SuggestionVerdict(id=item["id"], seen="old")) and
      tree("suggestions") == before)
server.suggestion_approve(verdict)
after = {t["id"]: t for t in store.effective_year(YEAR)}
check("approving categorizes it", after[target["id"]]["category"] == new_category and after[target["id"]]["status"] == "confirmed")
check("and nothing else", all(after[t["id"]]["category"] == t["category"] for t in ROWS if t["id"] != target["id"]))
check("it cannot be approved twice", refusal(server.suggestion_approve, verdict))
check("the assistant sees the verdict", assistant.call("list_suggestions", {})["suggestions"][0]["status"] == "approved")

second = free[1]
other = next(c for c in CATEGORIES if c != second["category"])
rejected = assistant.call("suggest_category", {"transaction_ids": [second["id"]], "category": other, "reason": "x"})["suggestion_id"]
server.suggestion_reject(server.SuggestionVerdict(id=rejected))
check("a rejected suggestion is not made again", "already rejected" in refusal(
    assistant.call, "suggest_category", {"transaction_ids": [second["id"]], "category": other, "reason": "please"}))
check("rejecting changed nothing", {t["id"]: t for t in store.effective_year(YEAR)}[second["id"]]["category"] == second["category"])

third = next(c for c in CATEGORIES if c not in (other, second["category"]))
stale = assistant.call("suggest_category", {"transaction_ids": [second["id"]], "category": third, "reason": "x"})["suggestion_id"]
shown = next(i for i in server.suggestions_list()["items"] if i["id"] == stale)
server.decision(server.Decision(year=YEAR, id=second["id"], fields={"note": "a person was faster"}))
check("a transaction that changed meanwhile must be looked at again",
      "changed" in refusal(server.suggestion_approve, server.SuggestionVerdict(id=stale, seen=shown["effect"]["seen"])))
server.suggestion_reject(server.SuggestionVerdict(id=stale))


print("== the person has the last word")
spare = [{"id": "spare-%d" % n, "account": free[0]["account"], "date": free[0]["date"], "currency": "EUR",
          "amount_original": -10.0 - n, "amount_eur": -10.0 - n, "kind": "normal", "counterparty": "Spare shop %d" % n,
          "purpose": "", "source": {"file": "spare.csv"}} for n in range(4)]
(tmp / "data" / str(YEAR) / "transactions" / "spare.jsonl").write_text("".join(json.dumps(t) + "\n" for t in spare))
a, b, c, whole2 = [t["id"] for t in spare]


def suggested(ids, **more):
    made = assistant.call("suggest_category", dict({"transaction_ids": ids, "category": CATEGORIES[0], "reason": "x"}, **more))
    return next(i for i in server.suggestions_list()["items"] if i["id"] == made["suggestion_id"])


def answer(item, only=(), **edits):
    marks = [r["seen"] for r in item["effect"]["rows"] if r["id"] in only]
    return server.suggestion_approve(server.SuggestionVerdict(
        id=item["id"], ids=list(only), seen=",".join(marks) if only else item["effect"]["seen"], edits=edits))


def booked(txn_id):
    return store.decisions(YEAR).get(txn_id, {})


first = suggested([a, b], certainty=90)
check("the page gets every row, what it changes, and how sure the assistant is",
      sorted(first["effect"]["ids"]) == sorted([a, b]) == sorted(r["id"] for r in first["effect"]["rows"]) and first["certainty"] == 90)
newer = suggested([b, c], certainty=85, year_cost=True)
waiting_ids = [i["id"] for i in server.suggestions_list()["items"]]
check("one transaction has one waiting suggestion: the newer", newer["id"] in waiting_ids and first["id"] not in waiting_ids)
check("the older says what became of it", proposals.load(first["id"])["status"] == "replaced")
for bad in ({"category": "no/such"}, {"only": [a]}, {"ids": [c]}, {"account": "x"}, {"year_cost": "yes"}, {"sharing": "everyone"}):
    data = tree("suggestions")
    check("an edit is checked like a suggestion: %s" % bad, refusal(answer, newer, **bad) and tree("suggestions") == data
          and proposals.load(newer["id"])["status"] == "pending")
check("a part is answered only as it was shown", "changed" in refusal(server.suggestion_approve, server.SuggestionVerdict(
    id=newer["id"], ids=[c], seen=newer["effect"]["seen"])))
answer(newer, only=[c], category=CATEGORIES[1], year_cost=False)
check("what the person changed is what is stored", booked(c).get("category") == CATEGORIES[1] and booked(c).get("year_cost") is False, booked(c))
check("a transaction they left out is untouched", booked(b).get("category") != CATEGORIES[0] and booked(b).get("category") != CATEGORIES[1])
left = server.suggestions_list()["items"]
check("and goes on waiting, with the same reason and certainty", [i["effect"]["ids"] for i in left] == [[b]]
      and left[0]["certainty"] == 85 and left[0]["reason"] == "x", left)
server.suggestion_reject(server.SuggestionVerdict(id=left[0]["id"], ids=[b]))
told = next(s for s in assistant.call("list_suggestions", {})["suggestions"] if "the_person_changed_it_to" in s)
check("the assistant sees what they changed", told["status"] == "approved" and told["the_person_changed_it_to"]["fields"]["category"] == CATEGORIES[1]
      and told["change"]["fields"]["category"] == CATEGORIES[0], told)
plain = suggested([a], year_cost=True)
answer(plain)
check("accepted as it is, it says so by saying nothing", booked(a)["year_cost"] is True and "accepted" not in proposals.load(plain["id"]))
queue = lambda: [i for g in assistant.call("review_queue", {"year": YEAR, "limit": 100})["groups"] for i in g["transaction_ids"]]  # noqa: E731
server.decision(server.Decision(year=YEAR, id=b, fields={"force_review": True}))
asked = b in queue()
again = suggested([b])
check("the review queue leaves out what already has a suggestion", asked and b not in queue() and assistant.call(
    "review_queue", {"year": YEAR})["left_out_because_a_suggestion_waits"] == 1)
check("and the badge does not count it twice", server.suggestions_count(year=YEAR)["count"] == server.suggestions_count()["count"] - 1)
server.suggestion_reject(server.SuggestionVerdict(id=again["id"]))
pair = suggested([b, c], category=CATEGORIES[2])
server.decision(server.Decision(year=YEAR, id=c, fields={"category": CATEGORIES[3]}))
now = next(i for i in server.suggestions_list()["items"] if i["id"] == pair["id"])
check("what a person booked since is no longer part of it", now["effect"]["ids"] == [b])
answer(now)
check("so applying it leaves their choice alone", booked(b)["category"] == CATEGORIES[2] and booked(c)["category"] == CATEGORIES[3])
check("and nothing goes on waiting", not server.suggestions_list()["items"])


print("== splits")
whole = free[2]
cents = settle.cents(whole["amount_eur"])
half = cents // 2
parts = [{"amount": half / 100, "category": CATEGORIES[0]}, {"amount": (cents - half) / 100, "sharing": "out-of-scope"}]
check("parts must add up to the cent", "sum to" in refusal(assistant.call, "suggest_split", {
    "transaction_id": whole["id"], "reason": "x", "parts": [dict(parts[0], amount=(half + 1) / 100), parts[1]]}))
check("a part needs a category", "needs a category" in refusal(assistant.call, "suggest_split", {
    "transaction_id": whole["id"], "reason": "x", "parts": [{"amount": p["amount"]} for p in parts]}))
split = assistant.call("suggest_split", {"transaction_id": whole["id"], "parts": parts, "reason": "x"})["suggestion_id"]
item = next(i for i in server.suggestions_list()["items"] if i["id"] == split)
server.suggestion_approve(server.SuggestionVerdict(id=split, seen=item["effect"]["seen"]))
row = {t["id"]: t for t in store.effective_year(YEAR)}[whole["id"]]
check("approving splits it", [settle.cents(p["amount"]) for p in row["splits"]] == [half, cents - half] and row["status"] == "confirmed", row)
made = assistant.call("suggest_split", {"transaction_id": whole2, "reason": "x", "parts": [
    {"amount": -12.0, "category": CATEGORIES[0], "year_cost": True}, {"amount": -1.0, "category": CATEGORIES[1]}]})
item = next(i for i in server.suggestions_list()["items"] if i["id"] == made["suggestion_id"])
check("a part can be a year cost", item["effect"]["rows"][0]["after"]["splits"][0]["year_cost"] is True)
check("changed parts must still add up", refusal(answer, item, parts=[{"amount": -1, "category": CATEGORIES[0]}] * 2))
answer(item, parts=[{"amount": -11.0, "category": CATEGORIES[1], "purpose": "mine"},
                    {"amount": -2.0, "category": CATEGORIES[1]}])
check("a changed split is stored as changed", [p.get("purpose") for p in booked(whole2)["splits"]] == ["mine", None])
search = assistant.call("search_transactions", {"year": YEAR, "category": CATEGORIES[0].split("/")[0], "limit": 200})
counted = sum(settle.cents(e["amount"]) for e in settle.entries(store.effective_year(YEAR))
              if (e["category"] or "").startswith(CATEGORIES[0].split("/")[0] + "/"))
check("a category total counts only the matching part", settle.cents(search["total_eur"]) == counted, (search["total_eur"], counted))


print("== rules")
rules_before = len(rules_engine.load_rules())
server.cash(server.CashEntry(date="%d-02-03" % YEAR, account="cash-person1", amount=-12.5, currency="EUR",
                             description="ZZTOP RECORDS", category=""))
check("a pattern that finds nothing is refused", "change nothing" in refusal(assistant.call, "suggest_rule", {
    "pattern": "NO SUCH SHOP", "category": CATEGORIES[0], "reason": "x"}))
check("a short pattern is refused", "at least 3" in refusal(assistant.call, "suggest_rule", {
    "pattern": "ZZ", "category": CATEGORIES[0], "reason": "x"}))
rule = assistant.call("suggest_rule", {"pattern": "zztop", "field": "any", "category": CATEGORIES[0], "reason": "x"})
check("it says how much it decides", (rule["transactions_matched"], rule["transactions_that_change"]) == (1, 1), rule)
check("no rule exists yet", len(rules_engine.load_rules()) == rules_before)
item = next(i for i in server.suggestions_list()["items"] if i["id"] == rule["suggestion_id"])
server.suggestion_approve(server.SuggestionVerdict(id=item["id"], seen=item["effect"]["seen"]))
zz = next(t for t in store.effective_year(YEAR) if "ZZTOP" in (t["counterparty"] or "") + (t["purpose"] or ""))
check("approving adds one rule that does it", len(rules_engine.load_rules()) == rules_before + 1 and zz["category"] == CATEGORIES[0]
      and zz["status"] == "rule-matched", zz)
check("the same rule again would change nothing", refusal(assistant.call, "suggest_rule", {
    "pattern": "ZZTOP", "field": "any", "category": CATEGORIES[1], "reason": "x"}))


print("== what a suggestion cannot reach")
month = free[3]["date"][:7]
waiting = assistant.call("suggest_category", {"transaction_ids": [free[3]["id"]], "reason": "x",
                         "category": next(c for c in CATEGORIES if c != free[3]["category"])})["suggestion_id"]
server.close_month(server.MonthState(year=YEAR, month=int(month[5:]), state="closed"))
item = next(i for i in server.suggestions_list()["items"] if i["id"] == waiting)
data = tree("suggestions")
check("a month closed meanwhile: the page says so", item["effect"]["problem"] == "closed")
check("and approving is refused", "closed" in refusal(server.suggestion_approve, server.SuggestionVerdict(
    id=waiting, seen=item["effect"]["seen"])) and tree("suggestions") == data)
check("and the assistant cannot suggest for it", "is closed" in refusal(assistant.call, "suggest_category", {
    "transaction_ids": [free[3]["id"]], "category": CATEGORIES[-1], "reason": "x"}))
server.close_month(server.MonthState(year=YEAR, month=int(month[5:]), state="open"))
still_open = free[4]
own = next((t for t in ROWS if t["kind"] == "internal-transfer"), None)
if own:
    check("a transfer needs no category", refusal(assistant.call, "suggest_category", {
        "transaction_ids": [own["id"]], "category": CATEGORIES[0], "reason": "x"}))
check("unknown ids and categories are refused",
      "Unknown transaction" in refusal(assistant.call, "suggest_category", {"transaction_ids": ["nope"], "category": CATEGORIES[0], "reason": "x"})
      and "does not exist" in refusal(assistant.call, "suggest_category", {"transaction_ids": [still_open["id"]], "category": "a/b", "reason": "x"}))
for bad in ("../../config", "", "0" * 15, "Z" * 16):
    check("not a suggestion id: %r" % bad, refusal(server.suggestion_approve, server.SuggestionVerdict(id=bad)))
path = tmp / "suggestions" / ("%s.json" % waiting)
forged = read_json(path)
forged["change"]["fields"]["category"] = CATEGORIES[-1]
write_json(path, forged)
check("a file changed after it was made is not a suggestion",
      waiting not in [i["id"] for i in server.suggestions_list()["items"]]
      and refusal(server.suggestion_approve, server.SuggestionVerdict(id=waiting)))
proposals.MAX_PENDING, kept = 0, proposals.MAX_PENDING
check("the queue has an end", "waiting already" in refusal(assistant.call, "suggest_category", {
    "transaction_ids": [still_open["id"]], "reason": "x", "category": next(c for c in CATEGORIES if c != still_open["category"])}))
proposals.MAX_PENDING = kept


print("== what a person pastes")
setup = assistant_setup.describe()
entry = json.loads(setup["claude_desktop"])["mcpServers"]["unpain"]
run = subprocess.run([entry["command"], "-B", *entry["args"]], input=json.dumps(ask("household")).encode() + b"\n",
                     capture_output=True, timeout=60, cwd="/", env={"PATH": os.environ["PATH"], **entry["env"]})
check("the pasted command answers from another folder", b"years" in run.stdout, run.stderr)
mac = assistant_setup.describe("/Applications/UnPAIN.app/Contents/MacOS/UnPAIN", True, "darwin", "/Users/a b/UnPAIN")
check("installed app on macOS", mac["command"].endswith("/MacOS/unpain-mcp") and "'FA_ROOT=/Users/a b/UnPAIN'" in mac["claude_code"]
      and not mac["move_app_first"], mac)
check("a Mac app that was never moved is told to move",
      assistant_setup.describe("/private/var/x/AppTranslocation/y/UnPAIN.app/Contents/MacOS/UnPAIN", True, "darwin", "/x")["move_app_first"])
_, gone = talk(env={"FA_ROOT": str(tmp / "gone")})
check("a data folder that is gone says so", gone.returncode != 0 and b"does not exist" in gone.stderr and not gone.stdout)
allow("off")
replies, _ = talk(ask("household"))
check("turned off, the running program says how to turn it on", replies[0]["result"]["isError"]
      and "Settings" in replies[0]["result"]["content"][0]["text"])


print("== the mark in the header")
mark = tmp / ".assistant-online"
check("no server, no mark", server.assistant_online() == {"online": False})
mark.touch()
check("a server that reports is shown", server.assistant_online() == {"online": True})
for seconds in (-60, 60):
    os.utime(mark, (mark.stat().st_atime, time.time() + seconds))
    check("a server that stopped reporting is not shown (%d s)" % seconds, server.assistant_online() == {"online": False})
mark.unlink()

MIN_CHECKS = 114     # may only be raised, see AGENTS.md
check("suite did not shrink", total_checks >= MIN_CHECKS, total_checks)
shutil.rmtree(tmp)
if failures:
    print("\nFAILED: %s" % ", ".join(failures))
    sys.exit(1)
print("\nAssistant passed: %d checks." % total_checks)
