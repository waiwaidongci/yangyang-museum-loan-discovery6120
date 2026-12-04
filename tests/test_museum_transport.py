from service.domain import transport
from tests.museum_setup import END, ROUTE, START, ExhibitCase


class TransportTests(ExhibitCase):
    def setUp(self):
        super().setUp()
        self.add()

    def test_sparse_review_downgrades_unknown_facts(self):
        result = transport.assess(None, ROUTE, START, END)
        self.assertEqual(result["reasons"], ["packing_assessment_missing"])
        self.assertEqual(result["status"], "review")

    def test_revision_updates_require_a_newer_inspection(self):
        self.inspect()
        with self.assertRaisesRegex(ValueError, "must advance"):
            self.inspect(expected_revision=1, min_clearance_mm=650)
        latest = self.inspect(expected_revision=1, inspected_on="2030-02-01", min_clearance_mm=650)
        self.assertEqual(latest["revision"], 2)
        self.assertEqual([item["revision"] for item in transport.history(self.db, "E-01")["history"]], [2, 1])

    def test_expiration_during_return_leg_requires_review(self):
        facts = self.inspect(review_before=END)
        result = transport.assess(facts, ROUTE, START, "2030-06-15")
        self.assertEqual(result["reasons"], ["packing_assessment_expires_during_loan"])

    def test_combines_each_concrete_transport_restriction(self):
        facts = self.inspect(courier=True)
        bad_route = {"distance_km": 300, "clearance_mm": 500, "carrier": "local_van",
                     "stabilized": False, "courier": False}
        result = transport.assess(facts, bad_route, START, END)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reasons"], ["opening_too_narrow", "distance_over_limit", "carrier_grade_too_low",
                                             "stabilized_transport_required", "courier_required"])

    def test_receiving_profile_distinguishes_missing_from_mismatch(self):
        facts = self.inspect()
        result = transport.assess(facts, None, START, END)
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["reasons"], ["receiving_profile_missing"])
        self.assertIsNotNone(result["assessment"])

    def test_route_comparison_provides_stable_suitable_positions(self):
        self.inspect()
        result = transport.compare_routes(self.db, "E-01", [ROUTE, {**ROUTE, "clearance_mm": 200}], START, END)
        self.assertEqual(result["clear_positions"], [1])
        self.assertEqual(result["comparison"][1]["reasons"], ["opening_too_narrow"])

    def test_future_packing_assessment_is_not_yet_effective(self):
        facts = self.inspect(inspected_on="2030-07-10")
        self.assertEqual(transport.assess(facts, ROUTE, START, END)["reasons"], ["packing_assessment_not_yet_effective"])
