from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from tennants.models import (
    LandlordProfile,
    Subscription,
    SubscriptionEvent,
    SubscriptionInvoice,
    SubscriptionPlan,
)
from tennants.tasks import (
    expire_past_due_subscriptions,
    process_renewals,
    process_trial_expirations,
)


class SubscriptionLifecycleTaskTests(TestCase):
    def setUp(self):
        self.plan = SubscriptionPlan.objects.create(
            name="Professional",
            slug="professional-tasks",
            category="professional",
            price=Decimal("200.00"),
        )
        self.user_number = 0

    def user(self):
        self.user_number += 1
        user = User.objects.create_user(
            username=f"subscriber-{self.user_number}", password="password"
        )
        LandlordProfile.objects.create(user=user, phone=f"+266500000{self.user_number:02d}")
        return user

    def subscription(self, status, **fields):
        return Subscription.objects.create(
            plan=self.plan,
            subscriber=fields.pop("subscriber", self.user()),
            status=status,
            **fields,
        )

    def invoice(self, subscription, start=None, status="pending"):
        start = start or date.today()
        return SubscriptionInvoice.objects.create(
            subscription=subscription,
            invoice_number=f"INV-{subscription.pk}-{start:%Y%m%d}",
            period_start=start,
            period_end=start + timedelta(days=30),
            amount_due=self.plan.price,
            due_date=start,
            status=status,
            amount_paid=self.plan.price if status == "paid" else Decimal("0"),
        )

    @patch("tennants.tasks.TwilioNotificationService.send_sms", return_value=(True, "sid"))
    def test_trial_expiry_creates_invoice_marks_past_due_and_is_idempotent(self, send_sms):
        subscription = self.subscription(
            "trialing", trial_ends_at=timezone.now() - timedelta(minutes=1)
        )

        first = process_trial_expirations.run()
        subscription.refresh_from_db()
        self.assertEqual(subscription.status, "past_due")
        self.assertEqual(first["invoices_created"], 1)
        self.assertEqual(first["sms_sent"], 1)
        self.assertEqual(SubscriptionEvent.objects.filter(subscription=subscription).count(), 1)

        second = process_trial_expirations.run()
        self.assertEqual(second["processed"], 0)
        self.assertEqual(send_sms.call_count, 1)
        self.assertEqual(SubscriptionEvent.objects.filter(subscription=subscription).count(), 1)

    def test_future_trial_is_untouched(self):
        subscription = self.subscription(
            "trialing", trial_ends_at=timezone.now() + timedelta(days=1)
        )

        result = process_trial_expirations.run()

        subscription.refresh_from_db()
        self.assertEqual(subscription.status, "trialing")
        self.assertEqual(result["processed"], 0)
        self.assertFalse(subscription.invoices.exists())

    @patch("tennants.tasks.TwilioNotificationService.send_sms", return_value=(True, "sid"))
    def test_expired_trial_with_paid_invoice_marks_past_due_without_sms(self, send_sms):
        subscription = self.subscription(
            "trialing", trial_ends_at=timezone.now() - timedelta(minutes=1)
        )
        self.invoice(subscription, status="paid")

        result = process_trial_expirations.run()

        subscription.refresh_from_db()
        self.assertEqual(subscription.status, "past_due")
        self.assertEqual(result["sms_sent"], 0)
        send_sms.assert_not_called()

    @patch("tennants.tasks.TwilioNotificationService.send_sms", return_value=(True, "sid"))
    def test_renewal_approaching_creates_one_invoice_and_sms(self, send_sms):
        period_start = timezone.now() - timedelta(days=28)
        subscription = self.subscription(
            "active",
            current_period_start=period_start,
            current_period_end=timezone.now() + timedelta(days=2),
        )

        first = process_renewals.run()
        second = process_renewals.run()

        self.assertEqual(first["invoices_created"], 1)
        self.assertEqual(first["sms_sent"], 1)
        self.assertEqual(second["invoices_created"], 0)
        self.assertEqual(second["sms_sent"], 0)
        self.assertEqual(subscription.invoices.count(), 1)
        send_sms.assert_called_once()
        self.assertIn(reverse("subscription_pay", kwargs={"invoice_pk": subscription.invoices.get().pk}), send_sms.call_args.args[1])

    def test_renewal_ten_days_away_is_untouched(self):
        subscription = self.subscription(
            "active", current_period_end=timezone.now() + timedelta(days=10)
        )

        result = process_renewals.run()

        subscription.refresh_from_db()
        self.assertEqual(subscription.status, "active")
        self.assertEqual(result["processed"], 0)

    @patch("tennants.tasks.TwilioNotificationService.send_sms", return_value=(True, "sid"))
    def test_renewal_due_without_paid_invoice_marks_past_due(self, send_sms):
        current_start = (timezone.now() - timedelta(days=31)).date()
        subscription = self.subscription(
            "active",
            current_period_start=timezone.now() - timedelta(days=31),
            current_period_end=timezone.now() - timedelta(days=1),
        )
        self.invoice(subscription, start=current_start)

        result = process_renewals.run()

        subscription.refresh_from_db()
        self.assertEqual(subscription.status, "past_due")
        self.assertEqual(result["past_due_marked"], 1)
        send_sms.assert_called_once()

    def test_renewal_due_with_paid_invoice_warns_and_does_not_double_transition(self):
        current_start = (timezone.now() - timedelta(days=31)).date()
        subscription = self.subscription(
            "active",
            current_period_start=timezone.now() - timedelta(days=31),
            current_period_end=timezone.now() - timedelta(days=1),
        )
        self.invoice(subscription, start=current_start, status="paid")

        result = process_renewals.run()

        subscription.refresh_from_db()
        self.assertEqual(subscription.status, "active")
        self.assertEqual(result["past_due_marked"], 0)

    def test_cancel_at_period_end_cancels_without_sms(self):
        subscription = self.subscription(
            "active",
            cancel_at_period_end=True,
            current_period_end=timezone.now() - timedelta(minutes=1),
        )

        result = process_renewals.run()

        subscription.refresh_from_db()
        self.assertEqual(subscription.status, "cancelled")
        self.assertEqual(result["cancelled"], 1)
        self.assertEqual(result["sms_sent"], 0)

    @patch("tennants.tasks.TwilioNotificationService.send_sms", return_value=(True, "sid"))
    @patch("tennants.tasks.time.sleep")
    def test_sms_rate_limit_sleeps_between_messages(self, sleep, send_sms):
        for _ in range(2):
            self.subscription("trialing", trial_ends_at=timezone.now() - timedelta(minutes=1))

        result = process_trial_expirations.run()

        self.assertEqual(result["sms_sent"], 2)
        self.assertEqual(sleep.call_count, 1)
        sleep.assert_called_once_with(0.3)

    @patch("tennants.tasks.TwilioNotificationService.send_sms", return_value=(True, "sid"))
    def test_past_due_unpaid_subscription_expires_and_is_idempotent(self, send_sms):
        subscription = self.subscription(
            "past_due",
            current_period_start=timezone.now() - timedelta(days=30),
            grace_period_ends_at=timezone.now() - timedelta(minutes=1),
        )
        self.invoice(subscription, start=(timezone.now() - timedelta(days=30)).date())

        first = expire_past_due_subscriptions.run()
        second = expire_past_due_subscriptions.run()

        subscription.refresh_from_db()
        self.assertEqual(subscription.status, "expired")
        self.assertEqual(first["expired"], 1)
        self.assertEqual(second["processed"], 0)
        send_sms.assert_called_once()

    @patch("tennants.tasks.TwilioNotificationService.send_sms", return_value=(True, "sid"))
    def test_past_due_paid_subscription_recovers(self, send_sms):
        subscription = self.subscription(
            "past_due",
            current_period_start=timezone.now() - timedelta(days=30),
            grace_period_ends_at=timezone.now() - timedelta(minutes=1),
        )
        self.invoice(subscription, start=(timezone.now() - timedelta(days=30)).date(), status="paid")

        result = expire_past_due_subscriptions.run()

        subscription.refresh_from_db()
        self.assertEqual(subscription.status, "active")
        self.assertEqual(result["recovered"], 1)
        send_sms.assert_called_once()

    def test_future_grace_period_is_untouched(self):
        subscription = self.subscription(
            "past_due", grace_period_ends_at=timezone.now() + timedelta(days=1)
        )

        result = expire_past_due_subscriptions.run()

        subscription.refresh_from_db()
        self.assertEqual(subscription.status, "past_due")
        self.assertEqual(result["processed"], 0)

    def test_tasks_are_celery_tasks_and_url_helper_is_absolute(self):
        self.assertTrue(hasattr(process_trial_expirations, "apply"))
        self.assertTrue(hasattr(process_renewals, "apply"))
        self.assertTrue(hasattr(expire_past_due_subscriptions, "apply"))
        subscription = self.subscription("active")
        invoice = self.invoice(subscription)
        from tennants.services.subscriptions import subscription_payment_url

        self.assertEqual(
            subscription_payment_url(invoice),
            f"http://localhost:8000{reverse('subscription_pay', kwargs={'invoice_pk': invoice.pk})}",
        )
