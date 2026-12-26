from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from tennants.models import Tenant


@override_settings(DEBUG=False, ALLOWED_HOSTS=["testserver"])
class TenantSubscriptionBoundaryTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="tenant-user",
            password="safe-test-password",
        )
        # Use bulk_create so this boundary test does not depend on the
        # application's phone-number validation rules.
        Tenant.objects.bulk_create([
            Tenant(
                user=self.user,
                full_name="Test Tenant",
                email="tenant@example.com",
                phone="+26650000000",
                id_number="1234567890",
            )
        ])
        self.client.force_login(self.user)

    def test_tenant_cannot_open_subscription_dashboard(self):
        response = self.client.get("/api/subscriptions/")

        self.assertEqual(response.status_code, 403)
        self.assertNotContains(response, "Invoice history", status_code=403)

    def test_tenant_does_not_see_subscription_chip_or_pricing_link(self):
        response = self.client.get("/tenant/dashboard/")

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "/api/subscriptions/")
        self.assertNotContains(response, "Manage subscription")
        self.assertNotContains(response, "Past due")
        self.assertNotContains(response, "Pricing")
