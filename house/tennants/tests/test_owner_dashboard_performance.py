from django.contrib.auth import get_user_model
from django.test import TestCase


class OwnerDashboardPerformanceTests(TestCase):
    def test_owner_dashboard_renders_with_paginated_landlord_rows(self):
        staff = get_user_model().objects.create_user(
            username="platform-owner",
            password="safe-test-password",
            is_staff=True,
        )
        get_user_model().objects.create_user(username="landlord-without-properties")
        self.client.force_login(staff)

        response = self.client.get("/api/owner/dashboard/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["landlord_count"], 1)
        self.assertEqual(len(response.context["landlord_rows"]), 1)
        self.assertContains(response, "Landlord Performance")
