from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from tennants.models import (
    FlatBuilding,
    InstitutionalAccessGrant,
    MarketplaceListing,
    PropertyOwnership,
)
from tennants.services.market_insights import aggregate_market_insights


class MarketInsightsGovernanceTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user("owner", password="secret")
        self.institution = User.objects.create_user("institution", password="secret")
        self.outsider = User.objects.create_user("outsider", password="secret")
        self.building = FlatBuilding.objects.create(
            user=self.owner, building_name="Central Heights", address="Maseru", number_of_houses=4
        )
        PropertyOwnership.objects.create(building=self.building, owner_user=self.owner)
        MarketplaceListing.objects.create(
            building=self.building,
            publisher=self.owner,
            listing_type="rent",
            property_type="residential",
            title="Central Heights Rental",
            description="Published listing",
            rental_price="4500.00",
            number_of_units=4,
            status="published",
        )
        InstitutionalAccessGrant.objects.create(
            user=self.institution,
            can_view_insights=True,
            can_export_reports=True,
            granted_by=self.owner,
        )

    def test_aggregation_contains_no_tenant_or_private_finance_fields(self):
        rows = aggregate_market_insights(location="Maseru")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["listing_count"], 1)
        self.assertEqual(rows[0]["available_unit_count"], 4)
        self.assertEqual(str(rows[0]["average_rental_price"]), "4500.00")
        self.assertNotIn("tenant", rows[0])
        self.assertNotIn("payment", rows[0])

    def test_institutional_dashboard_requires_explicit_grant(self):
        self.client.login(username="outsider", password="secret")
        response = self.client.get(reverse("institutional_dashboard"))
        self.assertEqual(response.status_code, 403)

        self.client.login(username="institution", password="secret")
        response = self.client.get(reverse("institutional_dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Central Heights")

    def test_institutional_export_uses_aggregated_rows(self):
        self.client.login(username="institution", password="secret")
        response = self.client.get(reverse("institutional_report_csv"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("Average rental price", response.content.decode())
        self.assertIn("4500.00", response.content.decode())
