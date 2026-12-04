from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from service.application import Application
from service.domain import calendar, collection, eligibility, joint, workflow
from tests.museum_setup import CLOCK, DATES, END, ROUTE, START, ExhibitCase, exhibit, museum, packing, schedule


def show(keywords=("red", "blue"), total=3, per=3, **values):
    return {"show_code": "SHOW-1", "borrower_code": "TOWN", "keywords": list(keywords),
            "total_cap": total, "museum_cap": per, "route": dict(ROUTE), **DATES, **values}


class JointCase(ExhibitCase):
    def ready_exhibit(self, identifier, museum_code="RIVER", **values):
        self.add(identifier, museum_code=museum_code, **values)
        self.plan(identifier)
        self.inspect(identifier)

    def open(self, **values):
        return joint.open_exhibition(self.db, show(**values))

    def recommend(self, show_code="SHOW-1"):
        return joint.recommend_batch(self.db, {"show_code": show_code}, CLOCK)

    def confirm(self, items, show_code="SHOW-1"):
        return joint.confirm_batch(self.db, {"show_code": show_code, "items": items}, CLOCK)

    def read(self, show_code="SHOW-1"):
        return joint.read_exhibition(self.db, {"show_code": show_code})

    def version(self, identifier):
        record = collection.current(self.db, identifier)
        dates = calendar.window(START, END)
        return eligibility.assess(self.db, record, dates, dict(ROUTE), CLOCK)["eligibility_version"]

    @staticmethod
    def guards(recommendation):
        return [{"object_code": item["object_code"],
                 "eligibility_version": item["eligibility_version"]}
                for item in recommendation["items"]]


class JointOpenTests(JointCase):
    def test_open_normalizes_keywords_and_stores_caps(self):
        result = self.open(keywords=["Ｂｌｕｅ", "red", "RED "])
        self.assertEqual(result["keywords"], ["blue", "red"])
        self.assertEqual((result["total_cap"], result["museum_cap"]), (3, 3))
        stored = self.read()
        self.assertEqual(stored["keywords"], ["blue", "red"])
        self.assertEqual(stored["selected_count"], 0)
        self.assertEqual(stored["remaining_slots"], 3)
        self.assertEqual(stored["missing_terms"], ["blue", "red"])
        self.assertEqual(stored["picks"], [])

    def test_open_validates_caps_keywords_borrower_and_route(self):
        with self.assertRaises(ValueError):
            self.open(total=1, per=2)
        with self.assertRaises(ValueError):
            self.open(keywords=["!!!"])
        with self.assertRaises(ValueError):
            self.open(keywords=[f"k{number}" for number in range(13)])
        with self.assertRaises(ValueError):
            joint.open_exhibition(self.db, {**show(), "keywords": "red"})
        with self.assertRaises(ValueError):
            self.open(borrower_code="GHOST")
        with self.assertRaises(ValueError):
            self.open(route=None)

    def test_unknown_show_rejected(self):
        with self.assertRaises(ValueError):
            self.recommend()
        with self.assertRaises(ValueError):
            self.read()
        with self.assertRaises(ValueError):
            self.confirm([{"object_code": "E-01", "eligibility_version": "0" * 64}])


class JointRecommendTests(JointCase):
    def setUp(self):
        super().setUp()
        self.ready_exhibit("E-01", title="Plain box", description="A red lid.", themes=["Storage"])
        self.ready_exhibit("E-02", museum_code="TOWN", title="Blue vase",
                           description="Blue glaze in blue kiln.", themes=["Blue Ware"])
        self.ready_exhibit("E-03", museum_code="TOWN", title="Blue blue cup",
                           description="Cobalt glaze.", themes=["Blue"])

    def test_missing_terms_beat_total_relevance(self):
        self.open(total=2, per=2)
        result = self.recommend()
        self.assertEqual([item["object_code"] for item in result["items"]], ["E-03", "E-01"])
        covers = {item["object_code"]: item["covers_terms"] for item in result["items"]}
        self.assertEqual(covers, {"E-03": ["blue"], "E-01": ["red"]})
        self.assertEqual(result["missing_terms"], ["red", "blue"])
        self.assertEqual(result["remaining_slots"], 0)
        self.assertEqual(result["batch"], 1)
        self.assertFalse(result["truncated"])

    def test_remaining_slots_fill_by_relevance_after_coverage(self):
        self.ready_exhibit("E-04", title="Blue door", description="Oak planks.", themes=["Timber"])
        self.ready_exhibit("E-05", title="Oak table", description="Waxed pine.", themes=["Furniture"])
        self.add("E-06", museum_code="TOWN", title="Blue flag", description="Dyed cloth.", themes=["Banner"])
        self.plan("E-06")
        self.add("E-07", museum_code="TOWN", title="Blue jar", description="Ash glaze.", themes=["Kiln"])
        self.plan("E-07")
        self.inspect("E-07", min_clearance_mm=5000)
        self.open(keywords=["blue"], total=3, per=3)
        result = self.recommend()
        self.assertEqual([item["object_code"] for item in result["items"]], ["E-03", "E-02", "E-04"])
        self.assertEqual(result["candidates_examined"], 3)

    def test_museum_cap_limits_each_lender(self):
        self.ready_exhibit("E-04", title="Blue door", description="Oak planks.", themes=["Timber"])
        self.open(keywords=["blue"], total=3, per=1)
        result = self.recommend()
        self.assertEqual([item["object_code"] for item in result["items"]], ["E-03", "E-04"])
        self.assertEqual(result["remaining_slots"], 1)


class JointConfirmTests(JointCase):
    def setUp(self):
        super().setUp()
        self.ready_exhibit("E-01", title="Plain box", description="A red lid.", themes=["Storage"])
        self.ready_exhibit("E-02", museum_code="TOWN", title="Blue vase",
                           description="Blue glaze in blue kiln.", themes=["Blue Ware"])
        self.open()

    def test_confirm_stores_selection_snapshot(self):
        result = self.confirm(self.guards(self.recommend()))
        self.assertEqual(result["batch"], 1)
        self.assertEqual(result["selected_count"], 2)
        self.assertEqual(result["remaining_slots"], 1)
        self.assertEqual(result["duplicates"], [])
        picked = {item["object_code"]: item for item in result["picked"]}
        self.assertEqual(picked["E-01"]["matched_terms"], ["red"])
        self.assertEqual(picked["E-01"]["catalog_edition"], 1)
        self.assertEqual(picked["E-01"]["picked_at"], "2030-05-01T09:00:00Z")
        stored = self.read()
        self.assertEqual(stored["covered_terms"], ["red", "blue"])
        self.assertEqual(stored["missing_terms"], [])
        self.assertEqual(stored["museum_usage"], {"RIVER": 1, "TOWN": 1})
        entry = {pick["object_code"]: pick for pick in stored["picks"]}["E-01"]
        self.assertEqual(entry["current_matched_terms"], ["red"])
        self.assertFalse(entry["coverage_changed"])

    def test_picked_objects_keep_occupying_quota(self):
        self.confirm(self.guards(self.recommend()))
        again = self.recommend()
        self.assertEqual(again["items"], [])
        self.assertEqual(again["selected_count"], 2)
        self.assertEqual(again["remaining_slots"], 1)
        self.assertEqual(again["batch"], 2)

    def test_retrying_confirm_does_not_double_count(self):
        guards = self.guards(self.recommend())
        first = self.confirm(guards)
        retry = self.confirm(guards)
        self.assertEqual(retry["picked"], [])
        self.assertEqual(sorted(retry["duplicates"]), ["E-01", "E-02"])
        self.assertEqual(retry["selected_count"], first["selected_count"])
        self.assertIsNone(retry["batch"])
        self.assertEqual(self.read()["selected_count"], 2)

    def test_conflicting_retry_version_rejected(self):
        guards = self.guards(self.recommend())
        self.confirm(guards)
        tampered = [{**guards[0], "eligibility_version": "0" * 64}]
        with self.assertRaises(ValueError):
            self.confirm(tampered)

    def test_stale_recommendation_must_be_rechecked_after_revision(self):
        guards = self.guards(self.recommend())
        self.add("E-01", description="A green lid.", expected_edition=1)
        with self.assertRaises(ValueError) as caught:
            self.confirm(guards)
        self.assertIn("stale", str(caught.exception))
        fresh = self.confirm(self.guards(self.recommend()))
        self.assertEqual(fresh["selected_count"], 1)
        self.assertEqual([item["object_code"] for item in fresh["picked"]], ["E-02"])

    def test_late_catalog_correction_rejudges_coverage(self):
        self.confirm(self.guards(self.recommend()))
        self.add("E-01", description="A green lid.", expected_edition=1)
        stored = self.read()
        entry = {pick["object_code"]: pick for pick in stored["picks"]}["E-01"]
        self.assertEqual(entry["catalog_edition"], 1)
        self.assertEqual(entry["matched_terms"], ["red"])
        self.assertEqual(entry["current_catalog_edition"], 2)
        self.assertEqual(entry["current_matched_terms"], [])
        self.assertTrue(entry["coverage_changed"])
        self.assertEqual(stored["covered_terms"], ["blue"])
        self.assertEqual(stored["missing_terms"], ["red"])

    def test_next_batch_covers_terms_lost_by_late_correction(self):
        self.confirm(self.guards(self.recommend()))
        self.add("E-01", description="A green lid.", expected_edition=1)
        self.ready_exhibit("E-06", title="Red barn", description="Brick yard.", themes=["Clay"])
        result = self.recommend()
        self.assertEqual([item["object_code"] for item in result["items"]], ["E-06"])
        self.assertEqual(result["items"][0]["covers_terms"], ["red"])
        self.assertEqual(result["batch"], 2)
        self.assertEqual(result["remaining_slots"], 0)
        confirmed = self.confirm(self.guards(result))
        self.assertEqual(confirmed["batch"], 2)
        stored = self.read()
        self.assertEqual(stored["covered_terms"], ["red", "blue"])
        self.assertEqual([pick["batch"] for pick in stored["picks"]], [1, 1, 2])

    def test_confirm_enforces_total_and_museum_capacity(self):
        self.open(show_code="SMALL", total=1, per=1)
        guards = [{"object_code": code, "eligibility_version": self.version(code)}
                  for code in ("E-01", "E-02")]
        with self.assertRaises(ValueError):
            self.confirm(guards, show_code="SMALL")
        self.ready_exhibit("E-03", museum_code="TOWN", title="Blue blue cup",
                           description="Cobalt glaze.", themes=["Blue"])
        self.open(show_code="TIGHT", total=2, per=1, keywords=["blue"])
        town_guards = [{"object_code": code, "eligibility_version": self.version(code)}
                       for code in ("E-02", "E-03")]
        with self.assertRaises(ValueError):
            self.confirm(town_guards, show_code="TIGHT")

    def test_confirm_rejects_non_matching_and_unknown_objects(self):
        self.ready_exhibit("E-09", title="Oak stool", description="Waxed pine.", themes=["Furniture"])
        with self.assertRaises(ValueError):
            self.confirm([{"object_code": "E-09", "eligibility_version": self.version("E-09")}])
        with self.assertRaises(ValueError):
            self.confirm([{"object_code": "E-99", "eligibility_version": "0" * 64}])

    def test_confirm_validates_item_shape(self):
        with self.assertRaises(ValueError):
            self.confirm([])
        with self.assertRaises(ValueError):
            self.confirm([{"object_code": "E-01"}])
        with self.assertRaises(ValueError):
            self.confirm([{"object_code": "E-01", "eligibility_version": "v", "extra": 1}])
        with self.assertRaises(ValueError):
            self.confirm([{"object_code": "E-01", "eligibility_version": "a"},
                          {"object_code": "E-01", "eligibility_version": "b"}])


class JointApplicationTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.app = Application(Path(directory.name) / "joint.sqlite", workflow.configure,
                               workflow.ACTIONS, workflow.REPLAY_ACTIONS)
        clock = patch("service.domain.calendar.now", return_value=CLOCK)
        clock.start()
        self.addCleanup(clock.stop)
        for action, data in (
            ("register_museum", museum()),
            ("register_museum", museum("TOWN", region="NORTH")),
            ("catalog_exhibit", exhibit("E-01", title="Plain box", description="A red lid.", themes=["Storage"])),
            ("catalog_exhibit", exhibit("E-02", museum_code="TOWN", title="Blue vase",
                                        description="Blue glaze in blue kiln.", themes=["Blue Ware"])),
            ("set_loan_calendar", schedule("E-01")),
            ("set_loan_calendar", schedule("E-02")),
            ("record_packing_review", packing("E-01")),
            ("record_packing_review", packing("E-02")),
            ("open_joint_exhibition", show()),
        ):
            result, replayed = self.app.dispatch(action, data)
            self.assertFalse(replayed, action)
            self.assertNotIn("error", str(result)[:0], action)

    def dispatch(self, action, data, request_id=None):
        return self.app.dispatch(action, data, request_id)

    def test_confirm_replays_by_request_id_and_reads_stay_volatile(self):
        first_read, replayed = self.dispatch("recommend_joint_batch", {"show_code": "SHOW-1"}, "R-1")
        self.assertFalse(replayed)
        self.assertEqual(first_read["selected_count"], 0)
        payload = {"show_code": "SHOW-1", "items": JointCase.guards(first_read)}
        first, replayed = self.dispatch("confirm_joint_batch", payload, "BATCH-1")
        self.assertFalse(replayed)
        self.assertEqual(first["selected_count"], 2)
        again, replayed = self.dispatch("confirm_joint_batch", payload, "BATCH-1")
        self.assertTrue(replayed)
        self.assertEqual(again, first)
        stored, _ = self.dispatch("read_joint_exhibition", {"show_code": "SHOW-1"})
        self.assertEqual(stored["selected_count"], 2)
        second_read, replayed = self.dispatch("recommend_joint_batch", {"show_code": "SHOW-1"}, "R-1")
        self.assertFalse(replayed)
        self.assertEqual(second_read["selected_count"], 2)
