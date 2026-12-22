"""What a decision and a merchant rule may contain.

One definition for everyone who proposes a change: the endpoints in app/server.py, which turn a
refusal into an HTTP 400, and pipeline/proposals.py, which hands it back to the AI assistant that
asked. A suggestion that passed a different check than the endpoint applies would be shown to a
person and then fail on the click.
"""
from .util import RULES, cents, load_accounts, load_config, read_json


class Invalid(ValueError):
    """The change is not one UnPAIN can store. The message is written for a person."""


DECISION_FIELDS = {"category", "sharing", "income_owner", "tax_bucket", "tax_confirmed",
                   "tax_owner", "year_cost", "splits", "note", "receipt", "attachments",
                   "account", "kind", "force_review"}


def decision_options():
    categories = read_json(RULES / "categories.json")["categories"]
    category_slugs = {"%s/%s" % (group["slug"], sub["slug"])
                      for group in categories for sub in group.get("subs", [])}
    category_slugs.add("auto:items")
    tax_slugs = {bucket["slug"] for bucket in read_json(RULES / "tax-buckets.json")["buckets"]}
    accounts, _ = load_accounts()
    people = load_config()["people"]
    return category_slugs, tax_slugs, set(accounts), people


def check_decision(fields, raw, options=None):
    unknown = sorted(set(fields) - DECISION_FIELDS)
    if unknown:
        raise Invalid("Unknown decision field(s): %s" % ", ".join(unknown))
    categories, tax_buckets, accounts, people = options or decision_options()
    sharings = {"shared", "out-of-scope"} | {"personal:" + p for p in people}

    def valid_category(value, label="category"):
        if value is not None and value not in categories:
            raise Invalid("%s '%s' does not exist" % (label, value))

    def valid_sharing(value, label="sharing"):
        if value not in sharings:
            raise Invalid("%s must be shared, out-of-scope, or personal:<person>" % label)

    valid_category(fields.get("category"))
    if "sharing" in fields:
        valid_sharing(fields["sharing"])
    if "income_owner" in fields and fields["income_owner"] not in people + ["couple", None]:
        raise Invalid("income_owner must be one of %s or couple" % people)
    if "tax_owner" in fields and fields["tax_owner"] not in people + [None]:
        raise Invalid("tax_owner must be one of %s" % people)
    if "account" in fields and fields["account"] not in accounts:
        raise Invalid("Unknown account '%s'" % fields["account"])
    if "tax_bucket" in fields and fields["tax_bucket"] is not None and fields["tax_bucket"] not in tax_buckets:
        raise Invalid("Unknown tax bucket '%s'" % fields["tax_bucket"])
    if "kind" in fields and fields["kind"] not in ("normal", "internal-transfer"):
        raise Invalid("kind must be normal or internal-transfer")
    for flag in ("tax_confirmed", "year_cost", "force_review"):
        if flag in fields and not isinstance(fields[flag], bool):
            raise Invalid("%s must be true or false" % flag)

    if "splits" in fields and fields["splits"] is not None:
        splits = fields["splits"]
        if not isinstance(splits, list) or not splits:
            raise Invalid("splits must be a non-empty list")
        total = 0
        for index, part in enumerate(splits, 1):
            if not isinstance(part, dict) or "amount" not in part:
                raise Invalid("split %d must include an amount" % index)
            try:
                total += cents(part["amount"])
            except (TypeError, ValueError):
                raise Invalid("split %d has an invalid amount" % index)
            valid_category(part.get("category"), "split %d category" % index)
            sharing = part.get("sharing") or fields.get("sharing") or "shared"
            valid_sharing(sharing, "split %d sharing" % index)
            if not part.get("category") and sharing != "out-of-scope":
                raise Invalid("split %d needs a category or out-of-scope sharing" % index)
            bucket = part.get("tax_bucket")
            if bucket is not None and bucket not in tax_buckets:
                raise Invalid("split %d has unknown tax bucket '%s'" % (index, bucket))
        if total != cents(raw["amount_eur"]):
            raise Invalid("split amounts sum to %.2f, expected %.2f" %
                          (total / 100.0, cents(raw["amount_eur"]) / 100.0))


RULE_MATCH_FIELDS = ("counterparty", "purpose", "any")
RULE_MIN_PATTERN = 3      # same floor as the UI: shorter patterns over-match the whole history


def check_rule(*, pattern=None, field=None, category=None, sharing=None,
               tax_bucket=None, action=None, scope=None):
    """One definition of a valid rule, shared by create and update.

    A rule is retroactive by nature — it applies to every transaction already in the
    store and every one still to come. Creation used to check `scope` and nothing
    else, so an empty pattern (a substring of every string) reclassified the whole
    history in one POST, and a category that does not exist could be written into a
    rule that every screen then had to cope with. Update checked all of it. The two
    paths write the same file, so they answer to the same rules.

    Every argument is optional because update is a patch: None means "not being set".
    """
    people = load_config()["people"]
    if scope is not None and scope not in ["family"] + people:
        raise Invalid("scope must be 'family' or one of %s" % people)
    if pattern is not None and len((pattern or "").strip()) < RULE_MIN_PATTERN:
        raise Invalid("pattern must contain at least %d characters" % RULE_MIN_PATTERN)
    if field is not None and field not in RULE_MATCH_FIELDS:
        raise Invalid("field must be counterparty, purpose or any")
    if sharing is not None and sharing not in {"shared", "out-of-scope"} | {"personal:" + p for p in people}:
        raise Invalid("sharing must be shared, out-of-scope, or personal:<person>")
    if category:
        categories, _, _, _ = decision_options()
        if category not in categories:
            raise Invalid("category '%s' does not exist" % category)
    if tax_bucket:
        tax_slugs = {bucket["slug"] for bucket in read_json(RULES / "tax-buckets.json")["buckets"]}
        if tax_bucket not in tax_slugs:
            raise Invalid("Unknown tax bucket '%s'" % tax_bucket)
    if action is not None and action not in ("review", ""):
        raise Invalid("action must be 'review' or empty")
