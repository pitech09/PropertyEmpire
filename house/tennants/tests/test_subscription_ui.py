from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from tennants.models import LandlordProfile, Subscription, SubscriptionEvent, SubscriptionInvoice, SubscriptionPayment, SubscriptionPlan


class SubscriptionUITests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="ui-user", password="password")
        self.plan = SubscriptionPlan.objects.create(
            name="Professional", slug="ui-professional", category="professional", price=Decimal("200.00")
        )
        self.other_plan = SubscriptionPlan.objects.create(
            name="Enterprise", slug="ui-enterprise", category="enterprise", price=Decimal("500.00")
        )

    def login(self):
        self.client.login(username="ui-user", password="password")

    def subscription(self, status):
        values = {"status": status, "subscriber": self.user, "plan": self.plan}
        if status in {"trialing", "active", "past_due"}:
            values["starts_at"] = timezone.now() - timedelta(days=2)
        if status == "trialing":
            values["trial_ends_at"] = timezone.now() + timedelta(days=5)
            values["ends_at"] = values["trial_ends_at"]
        if status == "active":
            values["current_period_start"] = timezone.now() - timedelta(days=10)
            values["current_period_end"] = timezone.now() + timedelta(days=20)
            values["ends_at"] = values["current_period_end"]
        if status == "past_due":
            values["current_period_start"] = timezone.now() - timedelta(days=30)
            values["current_period_end"] = timezone.now() - timedelta(days=1)
            values["grace_period_ends_at"] = timezone.now() + timedelta(days=5)
        return Subscription.objects.create(**values)

    def invoice(self, subscription, status="pending"):
        period_start = date.today() + timedelta(days=subscription.invoices.count() * 31)
        return SubscriptionInvoice.objects.create(
            subscription=subscription,
            invoice_number=f"UI-{subscription.pk}-{status}-{subscription.invoices.count()}",
            period_start=period_start,
            period_end=period_start + timedelta(days=30),
            amount_due=Decimal("200.00"),
            amount_paid=Decimal("200.00") if status == "paid" else Decimal("0.00"),
            status=status,
            due_date=period_start,
        )

    def test_dashboard_renders_each_subscription_state(self):
        for status, text in (("trialing", "trial ends in"), ("active", "Next billing"), ("past_due", "Payment overdue"), ("expired", "expired"), ("cancelled", "cancelled")):
            with self.subTest(status=status):
                self.subscription(status)
                self.login()
                response = self.client.get(reverse("subscription_dashboard"))
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, text, status_code=200)
                Subscription.objects.all().delete()

    def test_invoice_states_and_payment_history_are_visible(self):
        subscription = self.subscription("active")
        no_payment = self.invoice(subscription)
        pending = self.invoice(subscription)
        SubscriptionPayment.objects.create(
            invoice=pending, amount=Decimal("200.00"), provider="mpesa", idempotency_key="ui-pending", status="pending_verification", provider_reference="MP-1"
        )
        rejected = self.invoice(subscription)
        SubscriptionPayment.objects.create(
            invoice=rejected, amount=Decimal("200.00"), provider="bank", idempotency_key="ui-failed", status="failed", raw_response={"rejection_reason": "Reference not found"}
        )
        self.invoice(subscription, "paid")
        self.invoice(subscription, "void")
        self.login()
        response = self.client.get(reverse("subscription_dashboard"))
        self.assertContains(response, "Awaiting verification")
        self.assertContains(response, "Payment rejected")
        self.assertContains(response, "Reference not found")
        self.assertContains(response, "Paid")
        self.assertContains(response, "Void")
        self.assertContains(response, reverse("subscription_pay", kwargs={"invoice_pk": no_payment.pk}))
        self.assertContains(response, "MP-1")

    def test_cancel_and_reactivate_are_post_only_and_log_reactivation(self):
        subscription = self.subscription("active")
        self.login()
        cancel_url = reverse("subscription_cancel")
        self.assertEqual(self.client.get(cancel_url).status_code, 405)
        response = self.client.post(cancel_url)
        self.assertEqual(response.status_code, 302)
        subscription.refresh_from_db()
        self.assertTrue(subscription.cancel_at_period_end)

        response = self.client.post(reverse("subscription_reactivate"))
        self.assertEqual(response.status_code, 302)
        subscription.refresh_from_db()
        self.assertFalse(subscription.cancel_at_period_end)
        self.assertTrue(SubscriptionEvent.objects.filter(subscription=subscription, event_type="renewed", note="Reactivated from cancellation").exists())

    def test_locked_and_limit_callouts(self):
        self.subscription("active")
        self.login()
        response = self.client.get(reverse("subscription_dashboard") + "?locked=advanced_reporting&limit=properties")
        self.assertContains(response, "Advanced Reporting")
        self.assertContains(response, "You've reached your properties limit")

    def test_no_subscription_still_shows_plans(self):
        self.login()
        response = self.client.get(reverse("subscription_dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "No subscription yet")
        self.assertContains(response, self.plan.name)
        self.assertNotContains(response, reverse("subscription_request_change"))

    def test_plan_change_endpoint_requires_post(self):
        self.login()
        response = self.client.get(reverse("subscription_request_change"))
        self.assertEqual(response.status_code, 405)

    def test_new_owner_can_purchase_selected_plan_from_dashboard(self):
        self.login()
        response = self.client.post(
            reverse("subscription_purchase"),
            {"plan_id": self.plan.pk},
        )
        subscription = Subscription.objects.get(subscriber=self.user)
        invoice = SubscriptionInvoice.objects.get(subscription=subscription)
        self.assertEqual(subscription.plan_id, self.plan.pk)
        self.assertEqual(subscription.status, "pending")
        self.assertEqual(invoice.amount_due, self.plan.price)
        self.assertRedirects(response, reverse("subscription_pay", kwargs={"invoice_pk": invoice.pk}))

    def test_owner_registration_starts_selected_plan_trial(self):
        response = self.client.post(
            f"{reverse('register')}?plan={self.plan.slug}",
            {
                "account_type": "owner",
                "username": "new-owner",
                "first_name": "New",
                "last_name": "Owner",
                "email": "new-owner@example.com",
                "phone": "+26650000001",
                "password1": "Strong-password-123!",
                "password2": "Strong-password-123!",
                "plan": self.plan.slug,
            },
        )
        self.assertRedirects(response, reverse("dashboard"))
        user = User.objects.get(username="new-owner")
        subscription = Subscription.objects.get(subscriber=user)
        self.assertEqual(subscription.plan_id, self.plan.pk)
        self.assertEqual(subscription.status, "trialing")
        self.assertTrue(LandlordProfile.objects.filter(user=user).exists())

    def test_public_pricing_is_available_anonymously_and_highlights_current_plan(self):
        response = self.client.get(reverse("pricing"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Simple, transparent")
        self.subscription("active")
        self.login()
        response = self.client.get(reverse("pricing"))
        self.assertContains(response, "Current plan")

    def test_dashboard_pay_now_links_to_phase_three_payment_page(self):
        subscription = self.subscription("active")
        invoice = self.invoice(subscription)
        self.login()
        response = self.client.get(reverse("subscription_dashboard"))
        self.assertContains(response, reverse("subscription_pay", kwargs={"invoice_pk": invoice.pk}))
