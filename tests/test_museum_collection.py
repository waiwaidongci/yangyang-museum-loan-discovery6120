from service.domain import collection
from tests.museum_setup import ExhibitCase


class CollectionTests(ExhibitCase):
    def test_invalid_lender_does_not_create_object(self):
        with self.assertRaisesRegex(ValueError, "Unknown lending museum"):
            self.add(museum_code="ABSENT")
        self.assertEqual(collection.inventory(self.db), [])

    def test_deduplicates_case_insensitively_and_orders_themes(self):
        object_data = self.add(themes=["Weaving", "weaving", "Craft"])
        self.assertEqual(object_data["themes"], ["Craft", "Weaving"])

    def test_edition_change_preserves_prior_catalog_status(self):
        self.add()
        latest = self.add(expected_edition=1, state="conservation")
        self.assertEqual(latest["edition"], 2)
        old, new = collection.history(self.db, "E-01")["editions"]
        self.assertEqual(old["state"], "circulating")
        self.assertEqual(new["state"], "conservation")

    def test_revision_guard_rejects_stale_update(self):
        self.add()
        with self.assertRaisesRegex(ValueError, "stale"):
            self.add(title="Unexpected")
        self.assertEqual(collection.current(self.db, "E-01")["title"], "Mill shuttle and spool")

    def test_transfer_cannot_change_owned_collection_identity(self):
        self.add()
        with self.assertRaisesRegex(ValueError, "assignment is fixed"):
            self.add(expected_edition=1, museum_code="TOWN")

    def test_inventory_current_edition_filters_by_lender_and_kind(self):
        self.add()
        self.add(expected_edition=1, state="internal")
        self.add("E-02", museum_code="TOWN", kind="photograph")
        self.assertEqual(collection.inventory(self.db, "RIVER", "tool")[0]["state"], "internal")
        self.assertEqual(collection.inventory(self.db, "RIVER", "photograph"), [])
