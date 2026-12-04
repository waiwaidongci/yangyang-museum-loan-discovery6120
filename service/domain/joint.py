"""Select joint exhibition batches under total and per-lender quotas."""
from collections import Counter
import json

from . import calendar, collection, eligibility, retrieval, transport

CAP_LIMIT = 50
ITEM_LIMIT = 50
CANDIDATE_LIMIT = 100


def configure(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS joint_exhibition (
            show_code TEXT PRIMARY KEY,
            borrower_code TEXT NOT NULL REFERENCES lending_museum(museum_code),
            keywords TEXT NOT NULL,
            total_cap INTEGER NOT NULL, museum_cap INTEGER NOT NULL,
            starts_on TEXT NOT NULL, ends_before TEXT NOT NULL,
            route TEXT NOT NULL
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS joint_pick (
            show_code TEXT NOT NULL REFERENCES joint_exhibition(show_code),
            object_code TEXT NOT NULL REFERENCES loan_object(object_code),
            batch INTEGER NOT NULL, museum_code TEXT NOT NULL,
            catalog_edition INTEGER NOT NULL, matched_terms TEXT NOT NULL,
            relevance REAL NOT NULL, eligibility_version TEXT NOT NULL,
            picked_at TEXT NOT NULL,
            PRIMARY KEY(show_code, object_code)
        )
    """)


def _keywords(raw):
    if not isinstance(raw, list) or not 1 <= len(raw) <= 12:
        raise ValueError("keywords must list one to twelve entries.")
    found = []
    for entry in raw:
        words = retrieval.terms(collection.text(entry, "keyword", 48))
        if not words:
            raise ValueError("Each keyword needs a letter or number.")
        found.extend(words)
    distinct = list(dict.fromkeys(found))
    if len(distinct) > 12:
        raise ValueError("Keywords must contain at most twelve distinct terms.")
    return distinct


def open_exhibition(db, data):
    show_code = collection.code(data.get("show_code"), "show_code")
    borrower = collection.get_museum(db, data.get("borrower_code"))["museum_code"]
    keywords = _keywords(data.get("keywords"))
    total_cap = collection.integer(data.get("total_cap"), "total_cap", 1, CAP_LIMIT)
    museum_cap = collection.integer(data.get("museum_cap"), "museum_cap", 1, CAP_LIMIT)
    if museum_cap > total_cap:
        raise ValueError("museum_cap cannot exceed total_cap.")
    start, end = calendar.window(data.get("starts_on"), data.get("ends_before"))
    route = transport.profile(data.get("route"))
    if route is None:
        raise ValueError("A receiving profile is required as route.")
    db.execute("INSERT INTO joint_exhibition VALUES(?,?,?,?,?,?,?,?)", (
        show_code, borrower, json.dumps(keywords, ensure_ascii=False), total_cap, museum_cap,
        start.isoformat(), end.isoformat(), json.dumps(route, sort_keys=True),
    ))
    return {"show_code": show_code, "borrower_code": borrower, "keywords": keywords,
            "total_cap": total_cap, "museum_cap": museum_cap,
            "starts_on": start.isoformat(), "ends_before": end.isoformat(), "route": route}


def _show(db, show_code):
    code = collection.code(show_code, "show_code")
    row = db.execute("SELECT * FROM joint_exhibition WHERE show_code=?", (code,)).fetchone()
    if row is None:
        raise ValueError("Unknown joint exhibition.")
    result = dict(row)
    result["keywords"] = json.loads(result["keywords"])
    result["route"] = json.loads(result["route"])
    return result


def _picks(db, show_code):
    rows = db.execute(
        "SELECT * FROM joint_pick WHERE show_code=? ORDER BY batch, object_code", (show_code,),
    ).fetchall()
    return [{**dict(row), "matched_terms": json.loads(row["matched_terms"])} for row in rows]


def _dates(show):
    return (collection.day(show["starts_on"], "starts_on"),
            collection.day(show["ends_before"], "ends_before"))


def _current_terms(record, keywords):
    hits = retrieval.match_any([record], keywords)
    return hits[0][2] if hits else []


def _coverage(db, show, picks):
    covered = set()
    for pick in picks:
        covered.update(_current_terms(collection.current(db, pick["object_code"]), show["keywords"]))
    keywords = show["keywords"]
    return ([term for term in keywords if term in covered],
            [term for term in keywords if term not in covered])


def _pool(db, show, picked_codes, clock):
    keywords = show["keywords"]
    records = [record for record in collection.inventory(db) if record["state"] == "circulating"]
    dates, route = _dates(show), show["route"]
    candidates = []
    for record, score, present in retrieval.match_any(records, keywords):
        if record["object_code"] in picked_codes:
            continue
        plan = eligibility.assess(db, record, dates, route, clock)
        if plan["decision"] != "eligible":
            continue
        candidates.append({
            "object_code": record["object_code"], "museum_code": record["museum_code"],
            "catalog_edition": record["edition"], "matched_terms": present,
            "terms": set(present), "relevance": score,
            "micro": int(round(score * 10**8)),
            "eligibility_version": plan["eligibility_version"],
        })
    return candidates


def _choose(candidates, missing, total_left, museum_cap, usage):
    """Pick the lexicographically largest (missing terms covered, total relevance) subset."""
    pool = [candidate for candidate in candidates
            if usage[candidate["museum_code"]] < museum_cap]
    pool.sort(key=lambda candidate: (-candidate["micro"], candidate["object_code"]))
    truncated = len(pool) > CANDIDATE_LIMIT
    pool = pool[:CANDIDATE_LIMIT]
    size = len(pool)
    suffix_terms = [set() for _ in range(size + 1)]
    suffix_micro = [0] * (size + 1)
    for index in range(size - 1, -1, -1):
        suffix_terms[index] = suffix_terms[index + 1] | (pool[index]["terms"] & missing)
        suffix_micro[index] = suffix_micro[index + 1] + pool[index]["micro"]
    left = {}
    for candidate in pool:
        museum = candidate["museum_code"]
        left.setdefault(museum, museum_cap - usage[museum])
    best_key, best_pick = (-1, -1), []

    def search(index, chosen, covered, micro, slots):
        nonlocal best_key, best_pick
        if (len(covered), micro) > best_key:
            best_key, best_pick = (len(covered), micro), list(chosen)
        if index >= size or slots == 0:
            return
        take = min(slots, size - index)
        bound = (len(covered | suffix_terms[index]),
                 micro + suffix_micro[index] - suffix_micro[index + take])
        if bound <= best_key:
            return
        candidate = pool[index]
        museum = candidate["museum_code"]
        if left[museum] > 0:
            left[museum] -= 1
            chosen.append(candidate)
            search(index + 1, chosen, covered | (candidate["terms"] & missing),
                   micro + candidate["micro"], slots - 1)
            chosen.pop()
            left[museum] += 1
        search(index + 1, chosen, covered, micro, slots)

    search(0, [], set(), 0, total_left)
    return best_pick, truncated


def recommend_batch(db, data, clock):
    show = _show(db, data.get("show_code"))
    picks = _picks(db, show["show_code"])
    usage = Counter(pick["museum_code"] for pick in picks)
    covered, missing = _coverage(db, show, picks)
    total_left = show["total_cap"] - len(picks)
    candidates = _pool(db, show, {pick["object_code"] for pick in picks}, clock)
    chosen, truncated = _choose(candidates, set(missing), total_left, show["museum_cap"], usage)
    lacking = set(missing)
    items = [{
        "object_code": candidate["object_code"],
        "museum_code": candidate["museum_code"],
        "catalog_edition": candidate["catalog_edition"],
        "matched_terms": candidate["matched_terms"],
        "covers_terms": [term for term in show["keywords"] if term in candidate["terms"] & lacking],
        "relevance": candidate["relevance"],
        "eligibility_version": candidate["eligibility_version"],
    } for candidate in chosen]
    return {
        "show_code": show["show_code"],
        "batch": max((pick["batch"] for pick in picks), default=0) + 1,
        "keywords": show["keywords"],
        "covered_terms": covered,
        "missing_terms": missing,
        "items": items,
        "selected_count": len(picks),
        "remaining_slots": total_left - len(items),
        "candidates_examined": len(candidates),
        "truncated": truncated,
    }


def confirm_batch(db, data, clock):
    show = _show(db, data.get("show_code"))
    raw_items = data.get("items")
    if not isinstance(raw_items, list) or not 1 <= len(raw_items) <= ITEM_LIMIT:
        raise ValueError("items must list one to fifty recommended objects.")
    guards = []
    for item in raw_items:
        if not isinstance(item, dict) or set(item) != {"object_code", "eligibility_version"}:
            raise ValueError("Each item needs object_code and eligibility_version.")
        guards.append((collection.code(item["object_code"], "object_code"),
                       collection.text(item["eligibility_version"], "eligibility_version", 64)))
    if len({code for code, _ in guards}) != len(guards):
        raise ValueError("items contain duplicate object codes.")
    picks = _picks(db, show["show_code"])
    picked = {pick["object_code"]: pick for pick in picks}
    usage = Counter(pick["museum_code"] for pick in picks)
    total_left = show["total_cap"] - len(picks)
    records = [record for record in collection.inventory(db) if record["state"] == "circulating"]
    scored = {record["object_code"]: (score, present)
              for record, score, present in retrieval.match_any(records, show["keywords"])}
    dates, route = _dates(show), show["route"]
    batch = max((pick["batch"] for pick in picks), default=0) + 1
    stamp = calendar.timestamp(clock)
    added = Counter()
    pending, duplicates = [], []
    for code, version in guards:
        existing = picked.get(code)
        if existing is not None:
            if existing["eligibility_version"] != version:
                raise ValueError(f"Object {code} was already selected under another recommendation.")
            duplicates.append(code)
            continue
        exhibit = collection.current(db, code)
        plan = eligibility.assess(db, exhibit, dates, route, clock)
        if plan["eligibility_version"] != version:
            raise ValueError(f"Recommendation for {code} is stale; run recommend_joint_batch again.")
        if plan["decision"] != "eligible":
            raise ValueError(f"Object {code} is not eligible for the joint exhibition.")
        score, present = scored.get(code, (0.0, []))
        if not present:
            raise ValueError(f"Object {code} does not match any exhibition keyword.")
        if total_left - len(pending) == 0:
            raise ValueError("Joint exhibition total capacity is reached.")
        if usage[exhibit["museum_code"]] + added[exhibit["museum_code"]] >= show["museum_cap"]:
            raise ValueError(f"Museum {exhibit['museum_code']} capacity is reached.")
        added[exhibit["museum_code"]] += 1
        pending.append({
            "object_code": code, "museum_code": exhibit["museum_code"], "batch": batch,
            "catalog_edition": exhibit["edition"], "matched_terms": present,
            "relevance": score, "eligibility_version": version, "picked_at": stamp,
        })
    for entry in pending:
        db.execute("INSERT INTO joint_pick VALUES(?,?,?,?,?,?,?,?,?)", (
            show["show_code"], entry["object_code"], batch, entry["museum_code"],
            entry["catalog_edition"], json.dumps(entry["matched_terms"], ensure_ascii=False),
            entry["relevance"], entry["eligibility_version"], stamp,
        ))
    return {
        "show_code": show["show_code"],
        "batch": batch if pending else None,
        "picked": pending,
        "duplicates": duplicates,
        "selected_count": len(picks) + len(pending),
        "remaining_slots": total_left - len(pending),
    }


def read_exhibition(db, data):
    show = _show(db, data.get("show_code"))
    picks = _picks(db, show["show_code"])
    keywords = show["keywords"]
    entries = []
    for pick in picks:
        record = collection.current(db, pick["object_code"])
        current_terms = _current_terms(record, keywords)
        entries.append({
            "object_code": pick["object_code"], "museum_code": pick["museum_code"],
            "batch": pick["batch"], "catalog_edition": pick["catalog_edition"],
            "matched_terms": pick["matched_terms"], "relevance": pick["relevance"],
            "eligibility_version": pick["eligibility_version"], "picked_at": pick["picked_at"],
            "current_catalog_edition": record["edition"],
            "current_matched_terms": current_terms,
            "coverage_changed": set(current_terms) != set(pick["matched_terms"]),
        })
    covered, missing = _coverage(db, show, picks)
    usage = Counter(pick["museum_code"] for pick in picks)
    return {
        "show_code": show["show_code"], "borrower_code": show["borrower_code"],
        "keywords": keywords, "total_cap": show["total_cap"], "museum_cap": show["museum_cap"],
        "starts_on": show["starts_on"], "ends_before": show["ends_before"], "route": show["route"],
        "selected_count": len(picks), "remaining_slots": show["total_cap"] - len(picks),
        "museum_usage": dict(sorted(usage.items())),
        "covered_terms": covered,
        "missing_terms": missing,
        "picks": entries,
    }
