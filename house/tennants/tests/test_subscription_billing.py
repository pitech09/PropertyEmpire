from datetime import date, timedelta
from decimal import Decimal
from unittest import TestCase

from django.contrib.auth.models import User
from django.db import IntegrityError
from django.test import TestCase as DjangoTestCase
from django.utils import timezone

from tennants.models import (
    Organisation,
    OrganisationMembership,
    Subscription,
    SubscriptionEvent,
    SubscriptionInvoice,
    SubscriptionPayment,
    SubscriptionPlan,
)
from tennants.services.subscriptions import (
    TRIAL_DAYS,
    activate,
    cancel,
    create_invoice,
    current_subscription,
    expire,
    mark_invoice_paid,
    mark_past_due,
    renew,
    start_trial,
)


class SubscriptionBillingTests(DjangoTestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="owner", password="password")
        self.other_user = User.objects.create_user(username="member", password="password")
        self.plan = SubscriptionPlan.objects.create(
            name="Professional",
            slug="professional",
            category="professional",
            price=Decimal("200.00"),
        )

    def subscription(self, status="pending", *, user=None, organisation=None):
        return Subscription.objects.create(
            plan=self.plan,
            subscriber=user or self.user if organisation is None else None,
            organisation=organisation,
            status=status,
        )

    def test_start_trial_sets_fields_and_logs_event(self):
        subscription = self.subscription()

        updated = start_trial(subscription)

        self.assertEqual(updated.status, "trialing")
        self.assertIsNotNone(updated.trial_started_at)
        self.assertIsNotNone(updated.trial_ends_at)
        self.assertEqual((updated.trial_ends_at - updated.trial_started_at).days, TRIAL_DAYS)
        self.assertEqual(SubscriptionEvent.objects.get().event_type, "trial_started")

    def test_start_trial_from_active_raises(self):
        with self.assertRaises(ValueError):
            start_trial(self.subscription("active"))

    def test_activate_from_trialing_sets_period(self):
        subscription = self.subscription("trialing")

        updated = activate(subscription)

        self.assertEqual(updated.status, "active")
        self.assertIsNotNone(updated.current_period_start)
        self.assertIsNotNone(updated.current_period_end)
        self.assertEqual(SubscriptionEvent.objects.get().event_type, "activated")

    def test_activate_from_past_due_clears_grace_period(self):
        subscription = self.subscription("past_due")
        subscription.grace_period_ends_at = timezone.now() + timedelta(days=2)
        subscription.save(update_fields=["grace_period_ends_at", "updated_at"])

        updated = activate(subscription)

        self.assertEqual(updated.status, "active")
        self.assertIsNone(updated.grace_period_ends_at)
        self.assertEqual(SubscriptionEvent.objects.get().event_type, "recovered")

    def test_renew_extends_active_period(self):
        subscription = self.subscription("active")
        prior_end = timezone.now() + timedelta(days=3)
        subscription.current_period_end = prior_end
        subscription.ends_at = prior_end
        subscription.save(update_fields=["current_period_end", "ends_at", "updated_at"])

        updated = renew(subscription)

        self.assertEqual(updated.status, "active")
        self.assertEqual(updated.current_period_start, prior_end)
        self.assertEqual((updated.current_period_end - prior_end).days, 30)
        self.assertEqual(SubscriptionEvent.objects.get().event_type, "renewed")

    def test_mark_past_due_sets_grace_period(self):
        updated = mark_past_due(self.subscription("active"))

        self.assertEqual(updated.status, "past_due")
        self.assertIsNotNone(updated.grace_period_ends_at)
        self.assertEqual(SubscriptionEvent.objects.get().event_type, "marked_past_due")

    def test_expire_from_any_status_logs_event(self):
        updated = expire(self.subscription("pending"))

        self.assertEqual(updated.status, "expired")
        self.assertEqual(SubscriptionEvent.objects.get().event_type, "expired")

    def test_cancel_deferred_keeps_status(self):
        subscription = self.subscription("active")

        updated = cancel(subscription, at_period_end=True)

        self.assertEqual(updated.status, "active")
        self.assertTrue(updated.cancel_at_period_end)
        self.assertIsNone(updated.cancelled_at)
        self.assertEqual(SubscriptionEvent.objects.get().to_status, "active")

    def test_cancel_immediate_changes_status(self):
        updated = cancel(self.subscription("active"), at_period_end=False)

        self.assertEqual(updated.status, "cancelled")
        self.assertIsNotNone(updated.cancelled_at)

    def test_create_invoice_is_idempotent(self):
        subscription = self.subscription("active")
        period_start = date(2027, 1, 1)
        period_end = date(2027, 1, 31)

        first, created = create_invoice(subscription, period_start, period_end)
        second, created_again = create_invoice(subscription, period_start, period_end)

        self.assertTrue(created)
        self.assertFalse(created_again)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(first.amount_due, Decimal("200.00"))

    def test_invoice_unique_constraint_blocks_duplicate_period(self):
        subscription = self.subscription("active")
        create_invoice(subscription, date(2027, 1, 1), date(2027, 1, 31))

        with self.assertRaises(IntegrityError):
            SubscriptionInvoice.objects.create(
                subscription=subscription,
                invoice_number="INV-DUPLICATE",
                period_start=date(2027, 1, 1),
                period_end=date(2027, 1, 31),
                amount_due=Decimal("200.00"),
                due_date=date(2027, 1, 1),
            )

    def test_mark_invoice_paid_activates_pending_subscription(self):
        subscription = self.subscription("pending")
        invoice, _ = create_invoice(subscription, date(2027, 1, 1), date(2027, 1, 31))

        mark_invoice_paid(invoice)

        subscription.refresh_from_db()
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "paid")
        self.assertEqual(subscription.status, "active")

    def test_mark_invoice_paid_is_noop_when_already_paid(self):
        subscription = self.subscription("pending")
        invoice, _ = create_invoice(subscription, date(2027, 1, 1), date(2027, 1, 31))
        mark_invoice_paid(invoice)
        event_count = SubscriptionEvent.objects.count()

        mark_invoice_paid(invoice)

        self.assertEqual(SubscriptionEvent.objects.count(), event_count)

    def test_mark_invoice_paid_activates_trialing_subscription(self):
        subscription = self.subscription("trialing")
        invoice, _ = create_invoice(subscription, date(2027, 1, 1), date(2027, 1, 31))

        mark_invoice_paid(invoice)

        subscription.refresh_from_db()
        self.assertEqual(subscription.status, "active")

    def test_mark_invoice_paid_renews_active_subscription(self):
        subscription = self.subscription("active")
        prior_end = timezone.now() + timedelta(days=2)
        subscription.current_period_end = prior_end
        subscription.ends_at = prior_end
        subscription.save(update_fields=["current_period_end", "ends_at", "updated_at"])
        invoice, _ = create_invoice(subscription, date(2027, 1, 1), date(2027, 1, 31))

        mark_invoice_paid(invoice)

        subscription.refresh_from_db()
        self.assertEqual(subscription.status, "active")
        self.assertEqual(subscription.current_period_start, prior_end)

    def test_mark_invoice_paid_recovers_past_due_subscription(self):
        subscription = self.subscription("past_due")
        invoice, _ = create_invoice(subscription, date(2027, 1, 1), date(2027, 1, 31))

        mark_invoice_paid(invoice)

        subscription.refresh_from_db()
        self.assertEqual(subscription.status, "active")
        self.assertEqual(SubscriptionEvent.objects.filter(event_type="recovered").count(), 1)

    def test_current_subscription_returns_user_owned_active_subscription(self):
        subscription = self.subscription("active")

        self.assertEqual(current_subscription(self.user).pk, subscription.pk)

    def test_current_subscription_falls_back_to_active_organisation_membership(self):
        organisation = Organisation.objects.create(name="Empire Group", slug="empire-group", created_by=self.user)
        OrganisationMembership.objects.create(organisation=organisation, user=self.other_user, is_active=True)
        subscription = self.subscription("active", user=self.other_user, organisation=organisation)

        self.assertEqual(current_subscription(self.other_user).pk, subscription.pk)

    def test_current_subscription_ignores_expired_and_cancelled(self):
        self.subscription("expired")
        self.subscription("cancelled")

        self.assertIsNone(current_subscription(self.user))


class SubscriptionPaymentModelTests(TestCase):
    """Keep the model import referenced by the foundation test module."""

    def test_subscription_payment_model_is_available(self):
        self.assertEqual(SubscriptionPayment._meta.model_name, "subscriptionpayment")
