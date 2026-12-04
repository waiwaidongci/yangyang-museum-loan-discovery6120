"""Combine public catalog state, schedules, and packing facts into loan decisions."""
from collections import Counter
from datetime import timedelta
import hashlib
import json

from . import calendar, collection, transport

DECISIONS = ("eligible", "review", "blocked")


def fingerprint(result):
    facts = result["transport"]["assessment"]
    shipping = facts["revision"] if facts else None
    changes = {
        "object_code": result["object_code"],
        "catalog_edition": result["catalog_edition"],
        "policy_revision": result["schedule"]["policy_revision"],
        "shipping_revision": shipping,
        "decision": result["decision"],
        "reasons": result["reasons"],
        "request": result["request"],
        "protected_from": result["schedule"]["travel_start"],
        "protected_until": result["schedule"]["travel_end"],
    }
    return hashlib.sha256(json.dumps(changes, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def assess(db, exhibit, dates, route, clock, ignore_hold=None):
    schedule = calendar.assess(db, exhibit["object_code"], dates, clock, ignore_hold)
    shipping = transport.assess(
        transport.current(db, exhibit["object_code"]), route, schedule["travel_start"], schedule["travel_end"],
    )
    reasons = [*schedule["reasons"], *shipping["reasons"]]
    restricted = exhibit["state"] != "circulating"
    if restricted:
        reasons.insert(0, f"catalog_{exhibit['state']}")
    if restricted or schedule["status"] == "blocked" or shipping["status"] == "blocked":
        decision = "blocked"
    elif schedule["status"] == "review" or shipping["status"] == "review":
        decision = "review"
    else:
        decision = "eligible"
    outcome = {
        "object_code": exhibit["object_code"],
        "museum_code": exhibit["museum_code"],
        "title": exhibit["title"],
        "kind": exhibit["kind"],
        "themes": exhibit["themes"],
        "catalog_edition": exhibit["edition"],
        "request": {"starts_on": dates[0].isoformat(), "ends_before": dates[1].isoformat(), "route": route},
        "decision": decision,
        "reasons": reasons,
        "schedule": schedule,
        "transport": shipping,
    }
    return {**outcome, "eligibility_version": fingerprint(outcome)}


def quote(db, data, clock):
    exhibit = collection.current(db, data.get("object_code"))
    dates = calendar.window(data.get("starts_on"), data.get("ends_before"))
    route = transport.profile(data.get("route"))
    return assess(db, exhibit, dates, route, clock)


def _suggestion(plan, start, end):
    return {
        "starts_on": start.isoformat(),
        "ends_before": end.isoformat(),
        "decision": plan["decision"],
        "reasons": plan["reasons"],
        "travel_start": plan["schedule"]["travel_start"],
        "travel_end": plan["schedule"]["travel_end"],
        "eligibility_version": plan["eligibility_version"],
    }


def dates_near(db, data, clock):
    exhibit = collection.current(db, data.get("object_code"))
    start, end = calendar.window(data.get("starts_on"), data.get("ends_before"))
    route = transport.profile(data.get("route"))
    flex_days = collection.integer(data.get("flex_days", 3), "flex_days", 0, 14)
    cap = collection.integer(data.get("limit", 5), "limit", 1, 15)
    offsets = sorted(range(-flex_days, flex_days + 1), key=lambda value: (abs(value), value))
    eligible, reasons = [], Counter()
    for delta in offsets:
        try:
            unit = timedelta(days=delta)
            option_start, option_end = start + unit, end + unit
        except OverflowError:
            continue
        plan = assess(db, exhibit, (option_start, option_end), route, clock)
        if plan["decision"] == "eligible":
            eligible.append(_suggestion(plan, option_start, option_end))
        reasons.update(plan["reasons"])
    return {"object_code": exhibit["object_code"], "eligible_count": len(eligible),
            "options": eligible[:cap], "reason_counts": dict(sorted(reasons.items()))}


def require_eligible(plan, version=None):
    if version is not None:
        if not isinstance(version, str) or version != plan["eligibility_version"]:
            raise ValueError("Loan eligibility changed since this quote.")
    if plan["decision"] != "eligible":
        detail = ", ".join(plan["reasons"])
        raise ValueError(f"Exhibit is not eligible for reservation: {detail}.")
    return plan


def compare_objects(db, data, clock):
    codes = data.get("object_codes")
    if not isinstance(codes, list) or not 2 <= len(codes) <= 20:
        raise ValueError("Compare two to twenty exhibition objects.")
    normalized = [collection.code(value, "object_code") for value in codes]
    if len(set(normalized)) != len(normalized):
        raise ValueError("Comparison contains duplicate exhibition objects.")
    dates = calendar.window(data.get("starts_on"), data.get("ends_before"))
    route = transport.profile(data.get("route"))
    result = [assess(db, collection.current(db, code), dates, route, clock) for code in normalized]
    counts = Counter(item["decision"] for item in result)
    return {"plans": result, "eligible_codes": [item["object_code"] for item in result if item["decision"] == "eligible"],
            "counts": {decision: counts[decision] for decision in DECISIONS}}


def difference(db, data, clock):
    before = data.get("previous")
    if not isinstance(before, dict) or set(before) != {"eligibility_version", "decision", "reasons"}:
        raise ValueError("Previous decision must include eligibility_version, decision, and reasons.")
    collection.pick(before["decision"], "decision", DECISIONS)
    if not isinstance(before["reasons"], list) or any(not isinstance(reason, str) for reason in before["reasons"]):
        raise ValueError("Previous reasons must be a list of reason codes.")
    prior_version = collection.text(before["eligibility_version"], "eligibility_version", 64)
    decision = quote(db, data, clock)
    return {
        "object_code": decision["object_code"],
        "previous_decision": before["decision"],
        "decision": decision["decision"],
        "changed": prior_version != decision["eligibility_version"],
        "new_reasons": sorted(set(decision["reasons"]) - set(before["reasons"])),
        "cleared_reasons": sorted(set(before["reasons"]) - set(decision["reasons"])),
        "current": decision,
    }
