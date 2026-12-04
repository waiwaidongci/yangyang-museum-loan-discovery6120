from datetime import datetime, timezone
from sqlite3 import Row, connect
from unittest import TestCase

from service.domain import calendar, collection, transport, workflow

CLOCK = datetime(2030, 5, 1, 9, tzinfo=timezone.utc)
START = "2030-06-10"
END = "2030-06-13"
DATES = {"starts_on": START, "ends_before": END}
ROUTE = {"clearance_mm": 800, "distance_km": 30, "carrier": "fine_art", "stabilized": True, "courier": True}


def museum(identifier="RIVER", **values):
    return {"museum_code": identifier, "name": f"{identifier.title()} local museum", "region": "WEST", **values}


def exhibit(identifier="E-01", **values):
    return {"object_code": identifier, "museum_code": "RIVER", "expected_edition": 0,
            "title": "Mill shuttle and spool", "description": "Hand-carved loom shuttle from the river mill.",
            "kind": "tool", "themes": ["Weaving", "Local Industry"], "state": "circulating", **values}


def schedule(identifier="E-01", **values):
    return {"object_code": identifier, "expected_revision": 0, "available_from": "2030-05-01",
            "available_until": "2030-09-30", "maximum_days": 21, "lead_days": 4, "prep_days": 1,
            "return_days": 2, **values}


def packing(identifier="E-01", **values):
    return {"object_code": identifier, "expected_revision": 0, "inspected_on": "2030-01-10",
            "review_before": "2030-12-31", "min_clearance_mm": 550, "max_distance_km": 100,
            "carrier": "fine_art", "stabilized": True, "courier": False,
            "signed_reference": "PACK-2030-011", **values}


def request(identifier="E-01", **values):
    return {"object_code": identifier, "route": dict(ROUTE), **DATES, **values}


class ExhibitCase(TestCase):
    def setUp(self):
        self.db = connect(":memory:")
        self.db.row_factory = Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.addCleanup(self.db.close)
        workflow.configure(self.db)
        collection.add_museum(self.db, museum())
        collection.add_museum(self.db, museum("TOWN", region="NORTH"))

    def add(self, identifier="E-01", **values):
        return collection.write_object(self.db, exhibit(identifier, **values))

    def plan(self, identifier="E-01", **values):
        return calendar.put_policy(self.db, schedule(identifier, **values))

    def inspect(self, identifier="E-01", **values):
        return transport.record(self.db, packing(identifier, **values))

    def ready(self, identifier="E-01"):
        self.add(identifier)
        self.plan(identifier)
        self.inspect(identifier)
