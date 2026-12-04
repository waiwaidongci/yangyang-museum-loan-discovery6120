from service.domain import retrieval
from tests.museum_setup import CLOCK, DATES, ROUTE, ExhibitCase


class MuseumRetrievalTests(ExhibitCase):
    def setUp(self):
        super().setUp()
        self.ready()
        self.add("E-02", title="Weaving mill photograph", description="Old textile works", kind="photograph", museum_code="TOWN")
        self.plan("E-02")
        self.add("E-03", state="internal")
        self.request = {**DATES, "route": ROUTE}

    def test_circulating_search_never_returns_internal_objects(self):
        result = retrieval.discover(self.db, self.request, CLOCK)
        self.assertEqual(result["object_codes"], ["E-01"])
        self.assertEqual(result["decision_counts"], {"eligible": 1, "review": 1, "blocked": 0})

    def test_review_fallback_ranks_below_confirmed_candidate(self):
        result = retrieval.discover(self.db, {**self.request, "include_review": True}, CLOCK)
        self.assertEqual(result["object_codes"], ["E-01", "E-02"])
        self.assertEqual(result["items"][1]["reasons"], ["packing_assessment_missing"])

    def test_filter_composition_uses_exact_normalized_theme_and_region(self):
        query = {**self.request, "theme": "Ｌｏｃａｌ  Ｉｎｄｕｓｔｒｙ", "region": "NORTH", "include_review": True}
        result = retrieval.discover(self.db, query, CLOCK)
        self.assertEqual(result["object_codes"], ["E-02"])
        self.assertEqual(retrieval.discover(self.db, {**query, "theme": "local"}, CLOCK)["object_codes"], [])

    def test_ranked_results_return_relevant_document_features(self):
        self.inspect("E-02")
        result = retrieval.discover(self.db, {**self.request, "query": "ＭＩＬＬ shuttle", "operator": "any"}, CLOCK)
        self.assertEqual(result["items"][0]["object_code"], "E-01")
        self.assertEqual(result["items"][0]["matched_terms"], ["mill", "shuttle"])
        self.assertGreater(result["items"][0]["relevance"], result["items"][1]["relevance"])

    def test_search_gap_records_only_applicable_query_results(self):
        result = retrieval.gaps(self.db, {**self.request, "query": "photograph"}, CLOCK)
        self.assertEqual(result["candidates_examined"], 1)
        self.assertEqual(result["reason_counts"], {"packing_assessment_missing": 1})

    def test_lender_facets_tally_review_and_eligible_separately(self):
        result = retrieval.lender_facets(self.db, self.request, CLOCK)
        self.assertEqual(result["lenders"]["RIVER"]["eligible_count"], 1)
        self.assertEqual(result["lenders"]["TOWN"]["review_count"], 1)

    def test_coverage_distinguishes_missing_and_expiring_reviews(self):
        initial = retrieval.feature_coverage(self.db, self.request, CLOCK)
        self.assertEqual(initial["objects_examined"], 2)
        self.assertEqual(initial["kinds"]["photograph"]["missing_packing"], 1)
        self.inspect("E-02", review_before="2030-06-14")
        updated = retrieval.feature_coverage(self.db, self.request, CLOCK)
        self.assertEqual(updated["kinds"]["photograph"]["expired_packing"], 1)
        self.assertNotIn("missing_packing", updated["kinds"]["photograph"])
