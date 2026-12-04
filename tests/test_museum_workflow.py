from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from service.application import Application
from service.domain import workflow
from service.errors import ServiceError
from service.scenario import load_steps, play
from tests.museum_setup import CLOCK, exhibit, museum, packing, request, schedule


class WorkflowTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name) / "museum.sqlite"
        self.app = Application(self.db, workflow.configure, workflow.ACTIONS)
        clock = patch("service.domain.calendar.now", return_value=CLOCK)
        clock.start()
        self.addCleanup(clock.stop)

    def dispatch(self, action, data):
        result, _ = self.app.dispatch(action, data)
        return result

    def seed(self):
        self.dispatch("register_museum", museum())
        self.dispatch("register_museum", museum("TOWN"))
        self.dispatch("catalog_exhibit", exhibit())
        self.dispatch("set_loan_calendar", schedule())
        self.dispatch("record_packing_review", packing())

    def test_demo_records_exclusive_hold_and_catalog_update(self):
        result = play(self.app, load_steps(Path(__file__).parents[1] / "fixtures/demo.json"))
        self.assertGreaterEqual(result["passed"], 15)

    def test_concurrent_holds_for_same_object_have_a_single_winner(self):
        self.seed()

        def place(number):
            try:
                self.dispatch("place_hold", request(hold_code=f"H-{number}", borrower_code="TOWN"))
            except ServiceError as error:
                return error.status
            return 200

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(place, (1, 2)))
        self.assertEqual(sorted(results), [200, 422])

    def test_confirmation_rechecks_changed_packing_requirements(self):
        self.seed()
        self.dispatch("place_hold", request(hold_code="H-01", borrower_code="TOWN"))
        self.dispatch("record_packing_review", packing(expected_revision=1, inspected_on="2030-03-01", min_clearance_mm=1000))
        with self.assertRaises(ServiceError) as error:
            self.dispatch("confirm_hold", {"hold_code": "H-01", "expected_revision": 1})
        self.assertEqual(error.exception.status, 422)
        self.assertEqual(self.dispatch("read_hold", {"hold_code": "H-01"})["status"], "held")
