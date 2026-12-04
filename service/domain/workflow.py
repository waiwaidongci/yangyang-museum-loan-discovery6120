"""Apply catalog, packing assurance, and transactional exhibition loan actions."""
from . import calendar, collection, eligibility, joint, retrieval, transport

DATES = ("starts_on", "ends_before")
SEARCH = ("route", "query", "operator", "museum_code", "kind", "region", "theme")


def configure(db):
    collection.configure(db)
    calendar.configure(db)
    transport.configure(db)
    joint.configure(db)


def _input(data, required, optional=()):
    missing = sorted(set(required) - set(data))
    if missing:
        raise ValueError(f"Missing fields: {', '.join(missing)}.")
    unknown = sorted(set(data) - set(required) - set(optional))
    if unknown:
        raise ValueError(f"Unexpected fields: {', '.join(unknown)}.")


def register_museum(db, data):
    _input(data, ("museum_code", "name", "region"))
    return collection.add_museum(db, data)


def catalog_exhibit(db, data):
    _input(data, ("object_code", "museum_code", "expected_edition", "title", "description", "kind", "themes", "state"))
    return collection.write_object(db, data)


def exhibit_history(db, data):
    _input(data, ("object_code",))
    return collection.history(db, data["object_code"])


def set_loan_calendar(db, data):
    _input(data, ("object_code", "expected_revision", "available_from", "available_until",
                  "maximum_days", "lead_days", "prep_days", "return_days"))
    return calendar.put_policy(db, data)


def record_packing_review(db, data):
    _input(data, ("object_code", "expected_revision", "inspected_on", "review_before", "min_clearance_mm",
                  "max_distance_km", "carrier", "stabilized", "courier", "signed_reference"))
    return transport.record(db, data)


def packing_history(db, data):
    _input(data, ("object_code",), ("limit",))
    return transport.history(db, data["object_code"], data.get("limit", 25))


def quote_loan(db, data):
    _input(data, ("object_code", *DATES), ("route",))
    return eligibility.quote(db, data, calendar.now())


def compare_quotes(db, data):
    _input(data, ("object_codes", *DATES), ("route",))
    return eligibility.compare_objects(db, data, calendar.now())


def compare_routes(db, data):
    _input(data, ("object_code", "routes", *DATES))
    dates = calendar.window(data["starts_on"], data["ends_before"])
    exhibit = collection.current(db, data["object_code"])
    schedule = calendar.assess(db, exhibit["object_code"], dates, calendar.now())
    return transport.compare_routes(db, exhibit["object_code"], data["routes"],
                                    schedule["travel_start"], schedule["travel_end"])


def recheck_quote(db, data):
    _input(data, ("object_code", "previous", *DATES), ("route",))
    return eligibility.difference(db, data, calendar.now())


def alternative_dates(db, data):
    _input(data, ("object_code", *DATES), ("route", "flex_days", "limit"))
    return eligibility.dates_near(db, data, calendar.now())


def discover_exhibits(db, data):
    _input(data, DATES, (*SEARCH, "include_review", "limit", "order"))
    return retrieval.discover(db, data, calendar.now())


def explain_search_gaps(db, data):
    _input(data, DATES, SEARCH)
    return retrieval.gaps(db, data, calendar.now())


def lender_facets(db, data):
    _input(data, DATES, SEARCH)
    return retrieval.lender_facets(db, data, calendar.now())


def feature_coverage(db, data):
    _input(data, DATES, SEARCH)
    return retrieval.feature_coverage(db, data, calendar.now())


def place_hold(db, data):
    _input(data, ("hold_code", "borrower_code", "object_code", "route", *DATES), ("hold_minutes", "eligibility_version"))
    clock = calendar.now()
    plan = eligibility.require_eligible(eligibility.quote(db, data, clock), data.get("eligibility_version"))
    return calendar.reserve(db, data, plan, transport.profile(data["route"]), clock)


def confirm_hold(db, data):
    _input(data, ("hold_code", "expected_revision"))
    clock = calendar.now()
    held = calendar.load(db, data["hold_code"], clock)
    if held["status"] != "held":
        raise ValueError("Only an active hold can be confirmed.")
    exhibit = collection.current(db, held["object_code"])
    window = calendar.window(held["starts_on"], held["ends_before"])
    proposed = eligibility.assess(db, exhibit, window, held["route"], clock, held["hold_code"])
    plan = eligibility.require_eligible(proposed)
    return calendar.confirm(db, held, data["expected_revision"], plan, clock)


def release_hold(db, data):
    _input(data, ("hold_code", "expected_revision"))
    return calendar.release(db, data["hold_code"], data["expected_revision"], calendar.now())


def read_hold(db, data):
    _input(data, ("hold_code",))
    return calendar.load(db, data["hold_code"], calendar.now())


def open_joint_exhibition(db, data):
    _input(data, ("show_code", "borrower_code", "keywords", "total_cap", "museum_cap", "route", *DATES))
    return joint.open_exhibition(db, data)


def recommend_joint_batch(db, data):
    _input(data, ("show_code",))
    return joint.recommend_batch(db, data, calendar.now())


def confirm_joint_batch(db, data):
    _input(data, ("show_code", "items"))
    return joint.confirm_batch(db, data, calendar.now())


def read_joint_exhibition(db, data):
    _input(data, ("show_code",))
    return joint.read_exhibition(db, data)


ACTIONS = {action.__name__: action for action in (
    register_museum, catalog_exhibit, exhibit_history, set_loan_calendar, record_packing_review,
    packing_history, quote_loan, compare_quotes, compare_routes, recheck_quote, alternative_dates,
    discover_exhibits, explain_search_gaps, lender_facets, feature_coverage, place_hold, confirm_hold, release_hold, read_hold,
    open_joint_exhibition, recommend_joint_batch, confirm_joint_batch, read_joint_exhibition,
)}

# Confirmed batches may be replayed by request identifier; reads always recheck current state.
REPLAY_ACTIONS = ("confirm_joint_batch",)
