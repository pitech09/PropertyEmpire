from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from tennants.models import (
    FlatBuilding,
    InvestmentEnquiry,
    MarketplaceListing,
    PropertyOwnership,
    SavedOpportunity,
)


class MarketplaceWorkflowTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user("owner", password="secret", email="owner@example.com")
        self.investor = User.objects.create_user("investor", password="secret", email="investor@example.com")
        self.other = User.objects.create_user("other", password="secret", email="other@example.com")
        self.building = FlatBuilding.objects.create(
            user=self.owner, building_name="Maseru Heights", address="Maseru", number_of_houses=2
        )
        PropertyOwnership.objects.create(building=self.building, owner_user=self.owner)
        self.listing = MarketplaceListing.objects.create(
            building=self.building,
            publisher=self.owner,
            listing_type="residential_investment",
            property_type="residential",
            title="Maseru Heights Opportunity",
            description="A published investment opportunity.",
            status="published",
            include_investment_metrics=False,
        )

    def test_public_discovery_exposes_only_published_listings(self):
        MarketplaceListing.objects.create(
            building=self.building,
            publisher=self.owner,
            listing_type="sale",
            property_type="residential",
            title="Draft opportunity",
            description="Not public.",
            status="draft",
        )
        response = self.client.get(reverse("marketplace_list"))
        self.assertContains(response, self.listing.title)
        self.assertNotContains(response, "Draft opportunity")

    def test_only_authorised_user_can_submit_a_listing(self):
        self.client.login(username="other", password="secret")
        response = self.client.post(reverse("marketplace_listing_create"), {
            "building": self.building.pk,
            "listing_type": "sale",
            "property_type": "residential",
            "title": "Unauthorised listing",
            "description": "Should not be created.",
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(MarketplaceListing.objects.filter(title="Unauthorised listing").exists())

    def test_investor_can_save_and_enquire_without_private_records(self):
        self.client.login(username="investor", password="secret")
        response = self.client.post(reverse("marketplace_toggle_saved", args=[self.listing.pk]))
        self.assertRedirects(response, reverse("marketplace_detail", args=[self.listing.pk]))
        self.assertTrue(SavedOpportunity.objects.filter(user=self.investor, listing=self.listing).exists())

        response = self.client.post(reverse("marketplace_enquiry_create", args=[self.listing.pk]), {
            "message": "Please share more details.",
            "contact_email": self.investor.email,
            "contact_phone": "",
        })
        self.assertRedirects(response, reverse("marketplace_detail", args=[self.listing.pk]))
        self.assertTrue(InvestmentEnquiry.objects.filter(investor=self.investor, listing=self.listing).exists())

    def test_non_owner_cannot_view_authorised_investment_report(self):
        self.listing.include_investment_metrics = True
        self.listing.save()
        self.client.login(username="investor", password="secret")
        response = self.client.get(reverse("marketplace_investment_report", args=[self.listing.pk]))
        self.assertEqual(response.status_code, 403)

    def test_publisher_can_respond_to_enquiry(self):
        enquiry = InvestmentEnquiry.objects.create(
            listing=self.listing,
            investor=self.investor,
            message="Is this still available?",
            contact_email=self.investor.email,
        )
        self.client.login(username="owner", password="secret")
        response = self.client.post(reverse("marketplace_enquiry_respond", args=[enquiry.pk]), {"response": "Yes."})
        self.assertRedirects(response, reverse("marketplace_my_listings"))
        enquiry.refresh_from_db()
        self.assertEqual(enquiry.status, "responded")
        self.assertEqual(enquiry.response, "Yes.")
