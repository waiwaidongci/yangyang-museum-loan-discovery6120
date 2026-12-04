"""Evaluate route and receiving constraints from dated packing assessments."""
from . import collection

CARRIERS = ("local_van", "fine_art")
REVIEW_DAYS_LIMIT = 3650


def configure(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS object_shipping (
            object_code TEXT NOT NULL REFERENCES loan_object(object_code),
            revision INTEGER NOT NULL,
            inspected_on TEXT NOT NULL, review_before TEXT NOT NULL,
            min_clearance_mm INTEGER NOT NULL, max_distance_km INTEGER NOT NULL,
            carrier TEXT NOT NULL, stabilized INTEGER NOT NULL, courier INTEGER NOT NULL,
            signed_reference TEXT NOT NULL,
            PRIMARY KEY(object_code, revision)
        ) WITHOUT ROWID
    """)


def _decode(row):
    result = dict(row)
    result["stabilized"] = bool(result["stabilized"])
    result["courier"] = bool(result["courier"])
    return result


def current(db, object_code):
    row = db.execute(
        "SELECT * FROM object_shipping WHERE object_code=? ORDER BY revision DESC LIMIT 1", (object_code,),
    ).fetchone()
    return _decode(row) if row else None


def record(db, data):
    object_code = collection.current(db, data.get("object_code"))["object_code"]
    expected = collection.integer(data.get("expected_revision"), "expected_revision", 0, 999_999)
    last = current(db, object_code)
    if expected != (last["revision"] if last else 0):
        raise ValueError("Packing assessment revision is stale.")
    inspected = collection.day(data.get("inspected_on"), "inspected_on")
    review = collection.day(data.get("review_before"), "review_before")
    if not 1 <= (review - inspected).days <= REVIEW_DAYS_LIMIT:
        raise ValueError("Review deadline must follow inspection and be within ten years.")
    if last and inspected.isoformat() <= last["inspected_on"]:
        raise ValueError("New packing inspection date must advance.")
    shipping = {
        "inspected_on": inspected.isoformat(),
        "review_before": review.isoformat(),
        "min_clearance_mm": collection.integer(data.get("min_clearance_mm"), "min_clearance_mm", 100, 5000),
        "max_distance_km": collection.integer(data.get("max_distance_km"), "max_distance_km", 1, 3000),
        "carrier": collection.pick(data.get("carrier"), "carrier", CARRIERS),
        "stabilized": collection.boolean(data.get("stabilized"), "stabilized"),
        "courier": collection.boolean(data.get("courier"), "courier"),
        "signed_reference": collection.text(data.get("signed_reference"), "signed_reference", 120),
    }
    db.execute("INSERT INTO object_shipping VALUES(?,?,?,?,?,?,?,?,?,?)",
               (object_code, expected + 1, *shipping.values()))
    return {"object_code": object_code, "revision": expected + 1, **shipping}


def profile(data):
    if data is None:
        return None
    if not isinstance(data, dict):
        raise ValueError("route must be a receiving profile.")
    fields = {"clearance_mm", "distance_km", "carrier", "stabilized", "courier"}
    if fields != set(data):
        raise ValueError("Receiving profile must give clearance, distance, carrier, stabilization and courier.")
    return {
        "clearance_mm": collection.integer(data["clearance_mm"], "clearance_mm", 100, 5000),
        "distance_km": collection.integer(data["distance_km"], "distance_km", 0, 10_000),
        "carrier": collection.pick(data["carrier"], "carrier", CARRIERS),
        "stabilized": collection.boolean(data["stabilized"], "stabilized"),
        "courier": collection.boolean(data["courier"], "courier"),
    }


def _gaps(facts, route):
    if route is None:
        return ["receiving_profile_missing"]
    issues = []
    if route["clearance_mm"] < facts["min_clearance_mm"]:
        issues.append("opening_too_narrow")
    if route["distance_km"] > facts["max_distance_km"]:
        issues.append("distance_over_limit")
    if CARRIERS.index(route["carrier"]) < CARRIERS.index(facts["carrier"]):
        issues.append("carrier_grade_too_low")
    if facts["stabilized"] and not route["stabilized"]:
        issues.append("stabilized_transport_required")
    if facts["courier"] and not route["courier"]:
        issues.append("courier_required")
    return issues


def assess(facts, route, travel_start, travel_end):
    if facts is None:
        return {"status": "review", "reasons": ["packing_assessment_missing"], "assessment": None}
    requirements = {
        "revision": facts["revision"],
        "review_before": facts["review_before"],
        "minimum_opening_mm": facts["min_clearance_mm"],
        "maximum_distance_km": facts["max_distance_km"],
        "carrier": facts["carrier"],
        "stabilized": facts["stabilized"],
        "courier": facts["courier"],
        "signed_reference": facts["signed_reference"],
    }
    if facts["inspected_on"] > travel_start:
        return {"status": "review", "reasons": ["packing_assessment_not_yet_effective"], "assessment": requirements}
    if facts["review_before"] < travel_end:
        return {"status": "review", "reasons": ["packing_assessment_expires_during_loan"], "assessment": requirements}
    gaps = _gaps(facts, route)
    if not gaps:
        return {"status": "clear", "reasons": [], "assessment": requirements}
    status = "review" if route is None else "blocked"
    return {"status": status, "reasons": gaps, "assessment": requirements}


def history(db, object_code, limit=25):
    object_code = collection.current(db, object_code)["object_code"]
    limit = collection.integer(limit, "limit", 1, 100)
    rows = db.execute(
        "SELECT * FROM object_shipping WHERE object_code=? ORDER BY revision DESC LIMIT ?", (object_code, limit + 1),
    ).fetchall()
    return {"object_code": object_code, "history": [_decode(row) for row in rows[:limit]],
            "truncated": len(rows) > limit}


def compare_routes(db, object_code, routes, start, end):
    object_code = collection.current(db, object_code)["object_code"]
    if not isinstance(routes, list) or not 2 <= len(routes) <= 12:
        raise ValueError("Supply between two and twelve receiving profiles.")
    facts = current(db, object_code)
    results = []
    for number, route in enumerate(routes, 1):
        parsed = profile(route)
        if parsed is None:
            raise ValueError("Each comparison entry needs a receiving profile.")
        result = assess(facts, parsed, start, end)
        results.append({"position": number, **result})
    return {"object_code": object_code, "comparison": results,
            "clear_positions": [result["position"] for result in results if result["status"] == "clear"]}
