from service.domain import calendar, eligibility
from tests.museum_setup import CLOCK, ROUTE, ExhibitCase, request


class EligibilityTests(ExhibitCase):
    def test_graceful_fallback_lists_missing_features(self):
        self.add()
        result = eligibility.quote(self.db, request(), CLOCK)
        self.assertEqual(result["decision"], "review")
        self.assertEqual(result["reasons"], ["loan_calendar_missing", "packing_assessment_missing"])

    def test_catalog_restriction_blocks_even_when_other_constraints_are_clear(self):
        self.ready()
        self.add(expected_edition=1, state="conservation")
        result = eligibility.quote(self.db, request(), CLOCK)
        self.assertEqual(result["decision"], "blocked")
        self.assertEqual(result["reasons"], ["catalog_conservation"])

    def test_dynamic_update_invalidates_previous_eligibility_version(self):
        self.ready()
        before = eligibility.quote(self.db, request(), CLOCK)
        self.inspect(expected_revision=1, inspected_on="2030-02-01", max_distance_km=15)
        after = eligibility.quote(self.db, request(), CLOCK)
        self.assertEqual(after["reasons"], ["distance_over_limit"])
        with self.assertRaisesRegex(ValueError, "changed"):
            eligibility.require_eligible(after, before["eligibility_version"])
        previous = {key: before[key] for key in ("eligibility_version", "decision", "reasons")}
        difference = eligibility.difference(self.db, request(previous=previous), CLOCK)
        self.assertTrue(difference["changed"])
        self.assertEqual(difference["new_reasons"], ["distance_over_limit"])

    def test_route_context_is_bound_to_quote_version(self):
        self.ready()
        old = eligibility.quote(self.db, request(), CLOCK)
        new = eligibility.quote(self.db, request(route={**ROUTE, "distance_km": 10}), CLOCK)
        self.assertNotEqual(new["eligibility_version"], old["eligibility_version"])

    def test_alternative_dates_try_same_length_before_late_days_when_tied(self):
        self.ready()
        options = eligibility.dates_near(self.db, request(flex_days=1), CLOCK)
        self.assertEqual([opt["starts_on"] for opt in options["options"]],
                         ["2030-06-10", "2030-06-09", "2030-06-11"])
        plan = eligibility.quote(self.db, request(), CLOCK)
        hold = request(hold_code="H-01", borrower_code="TOWN")
        calendar.reserve(self.db, hold, plan, ROUTE, CLOCK)
        options = eligibility.dates_near(self.db, request(flex_days=1), CLOCK)
        self.assertEqual(options["eligible_count"], 0)
        self.assertEqual(options["reason_counts"], {"calendar_overlap": 3})

    def test_comparison_separates_eligible_and_unreviewed_objects(self):
        self.ready()
        self.add("E-02")
        data = request(object_codes=["E-01", "E-02"])
        comparison = eligibility.compare_objects(self.db, data, CLOCK)
        self.assertEqual(comparison["eligible_codes"], ["E-01"])
        self.assertEqual(comparison["counts"], {"eligible": 1, "review": 1, "blocked": 0})
