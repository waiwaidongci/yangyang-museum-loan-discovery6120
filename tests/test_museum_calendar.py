from datetime import timedelta

from service.domain import calendar, eligibility
from tests.museum_setup import CLOCK, END, ROUTE, START, ExhibitCase, request


class CalendarTests(ExhibitCase):
    def setUp(self):
        super().setUp()
        self.ready()

    def hold(self, clock=CLOCK, **patch):
        data = request(hold_code="H-01", borrower_code="TOWN", hold_minutes=1, **patch)
        quote = eligibility.quote(self.db, data, clock)
        return calendar.reserve(self.db, data, quote, ROUTE, clock)

    def test_setup_and_return_extend_both_ends_of_window(self):
        plan = calendar.assess(self.db, "E-01", calendar.window(START, END), CLOCK)
        self.assertEqual((plan["travel_start"], plan["travel_end"]), ("2030-06-09", "2030-06-15"))
        self.assertEqual(plan["status"], "clear")

    def test_padding_can_collide_when_exhibition_dates_do_not(self):
        self.hold()
        pairs = calendar.window("2030-06-14", "2030-06-16")
        result = calendar.assess(self.db, "E-01", pairs, CLOCK)
        self.assertEqual(result["reasons"], ["calendar_overlap"])
        pairs = calendar.window("2030-06-16", "2030-06-18")
        self.assertEqual(calendar.assess(self.db, "E-01", pairs, CLOCK)["status"], "clear")

    def test_expired_hold_releases_protected_interval_without_cleanup_job(self):
        self.hold()
        after_expiry = CLOCK + timedelta(minutes=1)
        self.assertEqual(calendar.load(self.db, "H-01", after_expiry)["status"], "expired")
        result = calendar.assess(self.db, "E-01", calendar.window(START, END), after_expiry)
        self.assertEqual(result["conflict_count"], 0)

    def test_confirmed_hold_remains_after_hold_deadline_and_can_be_released(self):
        held = self.hold()
        plan = eligibility.quote(self.db, request(), CLOCK)
        calendar.confirm(self.db, held, 1, plan, CLOCK)
        later = CLOCK + timedelta(days=1)
        self.assertEqual(calendar.load(self.db, "H-01", later)["status"], "confirmed")
        assessment = calendar.assess(self.db, "E-01", calendar.window(START, END), later)
        self.assertEqual(assessment["conflict_count"], 1)
        final = calendar.release(self.db, "H-01", 2, later)
        self.assertEqual(final["status"], "released")

    def test_rules_enforce_notice_and_post_exhibition_return(self):
        self.plan(expected_revision=1, available_until="2030-06-14", lead_days=50)
        result = calendar.assess(self.db, "E-01", calendar.window(START, END), CLOCK)
        self.assertEqual(result["reasons"], ["notice_too_short", "outside_lending_window"])

    def test_conflict_check_can_ignore_confirmed_candidate_itself(self):
        held = self.hold()
        result = calendar.assess(self.db, "E-01", calendar.window(START, END), CLOCK, held["hold_code"])
        self.assertEqual(result["status"], "clear")

    def test_self_borrowing_is_rejected(self):
        data = request(hold_code="H-01", borrower_code="RIVER")
        with self.assertRaisesRegex(ValueError, "own object"):
            calendar.reserve(self.db, data, eligibility.quote(self.db, data, CLOCK), ROUTE, CLOCK)
