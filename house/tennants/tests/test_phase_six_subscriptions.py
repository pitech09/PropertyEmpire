from datetime import date

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from tennants.models import FlatBuilding, PropertyOwnership, Subscription, SubscriptionChangeRequest, SubscriptionPlan
from tennants.services.subscriptions import record_usage


class SubscriptionArchitectureTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("owner", password="secret")
        self.admin = User.objects.create_superuser("admin", password="secret", email="admin@example.com")
        self.building = FlatBuilding.objects.create(
            user=self.user, building_name="Subscription Property", address="Maseru", number_of_houses=1
        )
        PropertyOwnership.objects.create(building=self.building, owner_user=self.user)
        self.plan = SubscriptionPlan.objects.create(
            name="Individual", slug="individual", category="individual", price="99.00", property_limit=5, user_limit=2
        )
        self.enterprise = SubscriptionPlan.objects.create(
            name="Enterprise", slug="enterprise", category="enterprise", price=None, billing_cycle="custom"
        )
        self.subscription = Subscription.objects.create(
            plan=self.plan, subscriber=self.user, status="active"
        )

    def test_subscription_requires_exactly_one_subscriber(self):
        with self.assertRaisesMessage(Exception, "exactly one"):
            Subscription.objects.create(plan=self.plan, status="active")

    def test_owner_can_request_plan_change_without_fake_billing(self):
        self.client.login(username="owner", password="secret")
        response = self.client.post(reverse("subscription_request_change"), {
            "plan_id": self.enterprise.pk,
            "note": "Need more portfolio capacity.",
        })
        self.assertRedirects(response, reverse("subscription_dashboard"))
        self.assertTrue(SubscriptionChangeRequest.objects.filter(subscription=self.subscription, requested_plan=self.enterprise).exists())
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.plan, self.plan)
        self.assertEqual(self.subscription.status, "active")

    def test_usage_records_are_scoped_to_current_subscription(self):
        usage = record_usage(self.subscription, period_start=date(2026, 12, 1), period_end=date(2026, 12, 4))
        self.assertEqual(usage.properties_count, 1)
        self.assertEqual(usage.users_count, 1)
