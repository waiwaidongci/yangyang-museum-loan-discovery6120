"""Compute protected exhibit windows and maintain exclusive loan reservations."""
from datetime import datetime, timedelta, timezone
import json

from . import collection

RESERVATION_STATES = ("held", "confirmed", "released")


def configure(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS object_loan_policy (
            object_code TEXT PRIMARY KEY REFERENCES loan_object(object_code),
            revision INTEGER NOT NULL,
            available_from TEXT NOT NULL, available_until TEXT NOT NULL,
            maximum_days INTEGER NOT NULL, lead_days INTEGER NOT NULL,
            prep_days INTEGER NOT NULL, return_days INTEGER NOT NULL
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS object_reservation (
            hold_code TEXT PRIMARY KEY,
            object_code TEXT NOT NULL REFERENCES loan_object(object_code),
            borrower_code TEXT NOT NULL,
            revision INTEGER NOT NULL,
            status TEXT NOT NULL,
            starts_on TEXT NOT NULL, ends_before TEXT NOT NULL,
            travel_start TEXT NOT NULL, travel_end TEXT NOT NULL,
            expires_at TEXT NOT NULL, route TEXT NOT NULL
        )
    """)
    db.execute("CREATE INDEX IF NOT EXISTS reservation_window ON object_reservation(object_code,travel_start,travel_end)")


def now():
    return datetime.now(timezone.utc).replace(microsecond=0)


def timestamp(value):
    return value.isoformat(timespec="seconds").replace("+00:00", "Z")


def policy(db, object_code):
    row = db.execute("SELECT * FROM object_loan_policy WHERE object_code=?", (object_code,)).fetchone()
    return dict(row) if row else None


def put_policy(db, data):
    object_code = collection.current(db, data.get("object_code"))["object_code"]
    expected = collection.integer(data.get("expected_revision"), "expected_revision", 0, 999_999)
    prior = policy(db, object_code)
    if expected != (prior["revision"] if prior else 0):
        raise ValueError("Loan calendar policy revision is stale.")
    lower = collection.day(data.get("available_from"), "available_from")
    upper = collection.day(data.get("available_until"), "available_until")
    if lower >= upper:
        raise ValueError("Loan availability needs a nonempty interval.")
    bounds = {"maximum_days": (1, 365), "lead_days": (0, 120), "prep_days": (0, 30), "return_days": (0, 30)}
    timeline = {field: collection.integer(data.get(field), field, *pair) for field, pair in bounds.items()}
    db.execute("""
        INSERT INTO object_loan_policy VALUES(?,?,?,?,?,?,?,?)
        ON CONFLICT(object_code) DO UPDATE SET revision=excluded.revision,
            available_from=excluded.available_from,available_until=excluded.available_until,
            maximum_days=excluded.maximum_days,lead_days=excluded.lead_days,
            prep_days=excluded.prep_days,return_days=excluded.return_days
    """, (object_code, expected + 1, lower.isoformat(), upper.isoformat(), *timeline.values()))
    return policy(db, object_code)


def window(starts_on, ends_before):
    start = collection.day(starts_on, "starts_on")
    end = collection.day(ends_before, "ends_before")
    if not 1 <= (end - start).days <= 365:
        raise ValueError("Exhibition window must last between 1 and 365 days.")
    return start, end


def _protected(start, end, rules):
    try:
        earlier = start - timedelta(days=rules["prep_days"])
        later = end + timedelta(days=rules["return_days"])
    except OverflowError as exc:
        raise ValueError("Protected window crosses the supported calendar.") from exc
    return earlier.isoformat(), later.isoformat()


def _conflict_count(db, object_code, start, end, stamp, ignore_hold):
    row = db.execute("""
        SELECT COUNT(*) FROM object_reservation
        WHERE object_code=? AND travel_start<? AND travel_end>?
          AND (status='confirmed' OR (status='held' AND expires_at>?))
          AND hold_code!=?
    """, (object_code, end, start, stamp, ignore_hold or "")).fetchone()
    return row[0]


def assess(db, object_code, dates, clock, ignore_hold=None):
    start, end = dates
    rules = policy(db, object_code)
    if rules is None:
        return {"status": "review", "reasons": ["loan_calendar_missing"],
                "travel_start": start.isoformat(), "travel_end": end.isoformat(),
                "conflict_count": 0, "policy_revision": None}
    travel_start, travel_end = _protected(start, end, rules)
    conflicts = _conflict_count(db, object_code, travel_start, travel_end, timestamp(clock), ignore_hold)
    issues = []
    if (start - clock.date()).days < rules["lead_days"] + rules["prep_days"]:
        issues.append("notice_too_short")
    if (end - start).days > rules["maximum_days"]:
        issues.append("loan_too_long")
    if travel_start < rules["available_from"] or travel_end > rules["available_until"]:
        issues.append("outside_lending_window")
    if conflicts:
        issues.append("calendar_overlap")
    return {
        "status": "blocked" if issues else "clear", "reasons": issues,
        "travel_start": travel_start, "travel_end": travel_end,
        "conflict_count": conflicts, "policy_revision": rules["revision"],
    }


def load(db, hold_code, clock):
    hold_code = collection.code(hold_code, "hold_code")
    row = db.execute("SELECT * FROM object_reservation WHERE hold_code=?", (hold_code,)).fetchone()
    if row is None:
        raise ValueError("Unknown exhibit reservation.")
    result = dict(row)
    if result["status"] == "held" and result["expires_at"] <= timestamp(clock):
        result["status"] = "expired"
    return {**result, "route": json.loads(row["route"])}


def reserve(db, data, plan, route, clock):
    hold_code = collection.code(data.get("hold_code"), "hold_code")
    borrower = collection.get_museum(db, data.get("borrower_code"))["museum_code"]
    if borrower == plan["museum_code"]:
        raise ValueError("A museum cannot borrow its own object.")
    minutes = collection.integer(data.get("hold_minutes", 60), "hold_minutes", 1, 2880)
    expiry = timestamp(clock + timedelta(minutes=minutes))
    db.execute("INSERT INTO object_reservation VALUES(?,?,?,1,'held',?,?,?,?,?,?)", (
        hold_code, plan["object_code"], borrower, data["starts_on"], data["ends_before"],
        plan["schedule"]["travel_start"], plan["schedule"]["travel_end"], expiry,
        json.dumps(route, sort_keys=True),
    ))
    return load(db, hold_code, clock)


def _expected(reservation, revision):
    revision = collection.integer(revision, "expected_revision", 1, 999_999)
    if reservation["revision"] != revision:
        raise ValueError("Reservation revision is stale.")
    return revision


def confirm(db, reservation, revision, plan, clock):
    revision = _expected(reservation, revision)
    if reservation["status"] != "held":
        raise ValueError("Only an active hold can be confirmed.")
    db.execute("""
        UPDATE object_reservation SET status='confirmed',revision=?,travel_start=?,travel_end=? WHERE hold_code=?
    """, (revision + 1, plan["schedule"]["travel_start"], plan["schedule"]["travel_end"], reservation["hold_code"]))
    return load(db, reservation["hold_code"], clock)


def release(db, hold_code, revision, clock):
    reservation = load(db, hold_code, clock)
    revision = _expected(reservation, revision)
    if reservation["status"] not in ("held", "confirmed"):
        raise ValueError("Only active reservations can be released.")
    db.execute("UPDATE object_reservation SET status='released',revision=? WHERE hold_code=?",
               (revision + 1, hold_code))
    return load(db, hold_code, clock)
