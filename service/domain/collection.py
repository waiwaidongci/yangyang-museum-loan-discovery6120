"""Maintain lender institutions and versioned exhibition object descriptions."""
from datetime import date
import json
import re

CODE = re.compile(r"[A-Z0-9][A-Z0-9-]{0,39}\Z")
KINDS = ("textile", "ceramic", "print", "tool", "photograph", "model", "mixed_media")
STATES = ("circulating", "internal", "conservation")


def configure(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS lending_museum (
            museum_code TEXT PRIMARY KEY, name TEXT NOT NULL, region TEXT NOT NULL
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS loan_object (
            object_code TEXT PRIMARY KEY, museum_code TEXT NOT NULL REFERENCES lending_museum(museum_code)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS object_edition (
            object_code TEXT NOT NULL REFERENCES loan_object(object_code),
            edition INTEGER NOT NULL,
            title TEXT NOT NULL, description TEXT NOT NULL, kind TEXT NOT NULL,
            themes TEXT NOT NULL, state TEXT NOT NULL,
            PRIMARY KEY(object_code, edition)
        ) WITHOUT ROWID
    """)


def code(raw, field):
    if not isinstance(raw, str) or not CODE.fullmatch(raw):
        raise ValueError(f"{field} must be an uppercase catalog identifier.")
    return raw


def integer(raw, field, lower, upper):
    if type(raw) is not int or not lower <= raw <= upper:
        raise ValueError(f"{field} must be an integer from {lower} to {upper}.")
    return raw


def boolean(raw, field):
    if type(raw) is not bool:
        raise ValueError(f"{field} must be a boolean.")
    return raw


def text(raw, field, maximum):
    if not isinstance(raw, str) or not 1 <= len(raw.strip()) <= maximum or not raw.strip().isprintable():
        raise ValueError(f"{field} needs 1 to {maximum} printable characters.")
    return raw.strip()


def pick(raw, field, options):
    if raw not in options:
        raise ValueError(f"{field} must be one of {', '.join(options)}.")
    return raw


def day(raw, field):
    if not isinstance(raw, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", raw):
        raise ValueError(f"{field} must use YYYY-MM-DD.")
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError(f"{field} is outside the calendar.") from exc


def add_museum(db, data):
    code_value = code(data.get("museum_code"), "museum_code")
    name = text(data.get("name"), "name", 120)
    region = code(data.get("region"), "region")
    db.execute("INSERT INTO lending_museum VALUES(?,?,?)", (code_value, name, region))
    return {"museum_code": code_value, "name": name, "region": region}


def get_museum(db, value):
    identifier = code(value, "museum_code")
    row = db.execute("SELECT * FROM lending_museum WHERE museum_code=?", (identifier,)).fetchone()
    if row is None:
        raise ValueError("Unknown lending museum.")
    return dict(row)


def _identity(db, object_code):
    code_value = code(object_code, "object_code")
    return db.execute("SELECT * FROM loan_object WHERE object_code=?", (code_value,)).fetchone()


def _decode(row):
    return {**dict(row), "themes": json.loads(row["themes"])}


def current(db, object_code):
    record = _identity(db, object_code)
    if record is None:
        raise ValueError("Unknown exhibition object.")
    row = db.execute(
        "SELECT * FROM object_edition WHERE object_code=? ORDER BY edition DESC LIMIT 1",
        (record["object_code"],),
    ).fetchone()
    return {**dict(record), **_decode(row)}


def _themes(raw):
    if not isinstance(raw, list) or not 1 <= len(raw) <= 12:
        raise ValueError("themes must contain one to twelve labels.")
    distinct = {}
    for theme in raw:
        display = text(theme, "theme", 48)
        distinct.setdefault(display.casefold(), display)
    return [distinct[key] for key in sorted(distinct)]


def write_object(db, data):
    identifier = code(data.get("object_code"), "object_code")
    museum = get_museum(db, data.get("museum_code"))
    expected = integer(data.get("expected_edition"), "expected_edition", 0, 999_999)
    edition = {
        "title": text(data.get("title"), "title", 120),
        "description": text(data.get("description"), "description", 500),
        "kind": pick(data.get("kind"), "kind", KINDS),
        "themes": _themes(data.get("themes")),
        "state": pick(data.get("state"), "state", STATES),
    }
    previous = current(db, identifier) if _identity(db, identifier) is not None else None
    if previous is not None:
        if previous["museum_code"] != museum["museum_code"]:
            raise ValueError("Museum assignment is fixed for this collection code.")
        if previous["edition"] != expected:
            raise ValueError("Collection edition is stale.")
        if all(previous[key] == value for key, value in edition.items()):
            raise ValueError("Collection edition did not change.")
    else:
        if expected != 0:
            raise ValueError("A new collection object starts from edition zero.")
        db.execute("INSERT INTO loan_object VALUES(?,?)", (identifier, museum["museum_code"]))
    payload = {**edition, "themes": json.dumps(edition["themes"], ensure_ascii=False)}
    db.execute("INSERT INTO object_edition VALUES(?,?,?,?,?,?,?)", (identifier, expected + 1, *payload.values()))
    return {"object_code": identifier, "museum_code": museum["museum_code"], "edition": expected + 1, **edition}


def inventory(db, museum_code=None, kind=None):
    terms, args = [], []
    if museum_code is not None:
        terms.append("o.museum_code=?")
        args.append(get_museum(db, museum_code)["museum_code"])
    if kind is not None:
        terms.append("e.kind=?")
        args.append(pick(kind, "kind", KINDS))
    extra = " WHERE " + " AND ".join(terms) if terms else ""
    rows = db.execute("""
        SELECT e.*, o.museum_code, m.region FROM loan_object AS o
        JOIN lending_museum AS m USING(museum_code)
        JOIN object_edition AS e ON e.object_code=o.object_code
          AND e.edition=(SELECT MAX(c.edition) FROM object_edition AS c WHERE c.object_code=o.object_code)
    """ + extra + " ORDER BY e.object_code", args)
    return [_decode(row) for row in rows]


def history(db, object_code):
    newest = current(db, object_code)
    rows = db.execute("SELECT * FROM object_edition WHERE object_code=? ORDER BY edition", (object_code,))
    return {"object_code": newest["object_code"], "museum_code": newest["museum_code"],
            "editions": [_decode(row) for row in rows]}
