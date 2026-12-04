"""Search collection text and rank compatible public exhibition loans."""
from collections import Counter
from math import log1p
import re
from unicodedata import normalize

from . import calendar, collection, eligibility, transport

WORDS = re.compile(r"[^\W_]+", re.UNICODE)
WEIGHTS = {"title": 3, "themes": 2, "description": 1}


def terms(raw):
    return tuple(WORDS.findall(normalize("NFKC", raw).casefold()))


def _features(record):
    fields = {"title": record["title"], "themes": " ".join(record["themes"]),
              "description": record["description"]}
    result = Counter()
    for name, value in fields.items():
        for term in terms(value):
            result[term] += WEIGHTS[name]
    return result


def _query(data):
    raw = data.get("query")
    if raw is None:
        return ()
    cleaned = collection.text(raw, "query", 180)
    keys = tuple(dict.fromkeys(terms(cleaned)))
    if not 1 <= len(keys) <= 12:
        raise ValueError("Query must contain one to twelve distinct terms.")
    return keys


def _filtered(db, data):
    selected = collection.inventory(db, data.get("museum_code"), data.get("kind"))
    region = data.get("region")
    if region is not None:
        region = collection.code(region, "region")
    raw_theme = data.get("theme")
    theme = " ".join(terms(collection.text(raw_theme, "theme", 48))) if raw_theme is not None else None
    if raw_theme is not None and not theme:
        raise ValueError("Theme filter requires a letter or number.")
    return [
        record for record in selected
        if record["state"] == "circulating" and (region is None or record["region"] == region)
        and (theme is None or any(" ".join(terms(value)) == theme for value in record["themes"]))
    ]


def _matching(records, keywords, mode):
    frequencies = Counter()
    entries = []
    for record in records:
        feature = _features(record)
        for term in keywords:
            if feature.get(term):
                frequencies[term] += 1
        entries.append((record, feature))
    for record, feature in entries:
        present = [term for term in keywords if term in feature]
        if keywords and (not present or (mode == "all" and len(present) != len(keywords))):
            continue
        score = sum(log1p(len(records) / frequencies[term]) * log1p(feature[term]) for term in present)
        yield record, round(score, 8), present


def match_any(records, keywords):
    """Score records against keyword terms, keeping any record that hits at least one."""
    return list(_matching(records, keywords, "any"))


def _ranking(record, order):
    review = 0 if record["decision"] == "eligible" else 1
    if order == "departure":
        return review, record["schedule"]["travel_start"], -record["relevance"], record["object_code"]
    return review, -record["relevance"], record["schedule"]["travel_start"], record["object_code"]


def _results(db, data, clock):
    keywords = _query(data)
    operator = collection.pick(data.get("operator", "all"), "operator", ("all", "any"))
    dates = calendar.window(data.get("starts_on"), data.get("ends_before"))
    route = transport.profile(data.get("route"))
    candidates = _filtered(db, data)
    for record, score, matched in _matching(candidates, keywords, operator):
        yield {**eligibility.assess(db, record, dates, route, clock),
               "matched_terms": matched, "relevance": score, "region": record["region"]}


def discover(db, data, clock):
    include_review = collection.boolean(data.get("include_review", False), "include_review")
    limit = collection.integer(data.get("limit", 15), "limit", 1, 100)
    order = collection.pick(data.get("order", "relevance"), "order", ("relevance", "departure"))
    outcomes = list(_results(db, data, clock))
    decisions = Counter(item["decision"] for item in outcomes)
    chosen = [
        item for item in outcomes
        if item["decision"] == "eligible" or (include_review and item["decision"] == "review")
    ]
    chosen.sort(key=lambda item: _ranking(item, order))
    return {
        "candidate_count": len(chosen),
        "object_codes": [item["object_code"] for item in chosen[:limit]],
        "decision_counts": {decision: decisions[decision] for decision in eligibility.DECISIONS},
        "items": chosen[:limit],
        "truncated": len(chosen) > limit,
    }


def gaps(db, data, clock):
    report = Counter()
    by_decision = Counter()
    for item in _results(db, data, clock):
        by_decision[item["decision"]] += 1
        report.update(item["reasons"])
    return {"candidates_examined": sum(by_decision.values()),
            "decision_counts": dict(sorted(by_decision.items())),
            "reason_counts": dict(sorted(report.items()))}


def lender_facets(db, data, clock):
    counts = {}
    for item in _results(db, data, clock):
        if item["decision"] == "blocked":
            continue
        museum = counts.setdefault(item["museum_code"], {
            "eligible_count": 0, "review_count": 0, "object_kinds": set(),
        })
        key = "eligible_count" if item["decision"] == "eligible" else "review_count"
        museum[key] += 1
        museum["object_kinds"].add(item["kind"])
    return {"lenders": {
        code: {**row, "object_kinds": sorted(row["object_kinds"])}
        for code, row in sorted(counts.items())
    }}


def feature_coverage(db, data, clock):
    states = {}
    for item in _results(db, data, clock):
        kind = item["kind"]
        counts = states.setdefault(kind, Counter())
        counts["total"] += 1
        counts[item["decision"]] += 1
        if item["schedule"]["policy_revision"] is None:
            counts["missing_calendar"] += 1
        if item["transport"]["assessment"] is None:
            counts["missing_packing"] += 1
        elif "packing_assessment_expires_during_loan" in item["reasons"]:
            counts["expired_packing"] += 1
    return {
        "kinds": {kind: dict(sorted(counts.items())) for kind, counts in sorted(states.items())},
        "objects_examined": sum(counts["total"] for counts in states.values()),
    }
