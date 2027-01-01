from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from tennants.models import (
    Subscription,
    SubscriptionEvent,
    SubscriptionInvoice,
    SubscriptionPayment,
    SubscriptionPlan,
)


class ManualSubscriptionPaymentTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="subscriber", password="pass")
        self.other_user = User.objects.create_user(username="other", password="pass")
        self.staff = User.objects.create_user(username="platform", password="pass", is_staff=True)
        self.plan = SubscriptionPlan.objects.create(
            name="Professional", slug="professional", category="professional", price=Decimal("100.00")
        )
        self.subscription = Subscription.objects.create(
            plan=self.plan,
            subscriber=self.user,
            status="pending",
            starts_at=timezone.now(),
        )
        self.invoice = SubscriptionInvoice.objects.create(
            subscription=self.subscription,
            invoice_number="INV-TEST-001",
            period_start=date.today(),
            period_end=date.today() + timedelta(days=30),
            amount_due=Decimal("100.00"),
            due_date=date.today(),
        )

    def login_user(self):
        self.client.login(username="subscriber", password="pass")

    def login_staff(self):
        self.client.login(username="platform", password="pass")

    def initiate(self):
        self.login_user()
        return self.client.post(reverse("subscription_pay", kwargs={"invoice_pk": self.invoice.pk}), {"provider": "mpesa"})

    def submit_proof(self, payment, reference="MPESA-123", amount="100.00"):
        self.login_user()
        return self.client.post(
            reverse("subscription_payment_submit_proof", kwargs={"payment_pk": payment.pk}),
            {"reference": reference, "amount": amount},
        )

    def test_owner_initiates_pending_verification_and_repeat_reuses_pending_attempt(self):
        first = self.initiate()
        self.assertEqual(first.status_code, 302)
        payment = SubscriptionPayment.objects.get(invoice=self.invoice)
        self.assertEqual(payment.status, "pending_verification")
        second = self.initiate()
        self.assertEqual(second.status_code, 302)
        self.assertEqual(SubscriptionPayment.objects.filter(invoice=self.invoice).count(), 1)

    def test_get_pay_page_shows_payment_method_selection(self):
        self.login_user()
        response = self.client.get(reverse("subscription_pay", kwargs={"invoice_pk": self.invoice.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Choose payment method")
        self.assertContains(response, "Continue to payment proof")

    def test_non_owner_cannot_initiate_or_submit_proof(self):
        self.client.login(username="other", password="pass")
        response = self.client.post(reverse("subscription_pay", kwargs={"invoice_pk": self.invoice.pk}), {"provider": "bank"})
        self.assertEqual(response.status_code, 403)

    def test_proof_submission_stores_reference_and_amount_without_settling(self):
        self.initiate()
        payment = SubscriptionPayment.objects.get(invoice=self.invoice)
        response = self.submit_proof(payment, amount="100.00")
        self.assertEqual(response.status_code, 302)
        payment.refresh_from_db()
        self.assertEqual(payment.status, "pending_verification")
        self.assertEqual(payment.provider_reference, "MPESA-123")
        self.assertEqual(payment.amount, Decimal("100.00"))
        self.assertEqual(payment.raw_response["submitted_amount"], "100.00")

    def test_partial_proof_is_rejected_before_verification(self):
        self.initiate()
        payment = SubscriptionPayment.objects.get(invoice=self.invoice)
        response = self.submit_proof(payment, amount="75.00")
        self.assertEqual(response.status_code, 400)
        payment.refresh_from_db()
        self.assertIsNone(payment.provider_reference)

    def test_approval_rejects_tampered_partial_payment(self):
        self.initiate()
        payment = SubscriptionPayment.objects.get(invoice=self.invoice)
        payment.amount = Decimal("75.00")
        payment.provider_reference = "MPESA-TAMPERED"
        payment.save(update_fields=["amount", "provider_reference"])
        self.login_staff()
        response = self.client.post(reverse("subscription_payment_approve", kwargs={"payment_pk": payment.pk}))
        self.assertEqual(response.status_code, 302)
        payment.refresh_from_db()
        self.invoice.refresh_from_db()
        self.subscription.refresh_from_db()
        self.assertEqual(payment.status, "pending_verification")
        self.assertEqual(self.invoice.status, "pending")
        self.assertEqual(self.subscription.status, "pending")

    def test_duplicate_reference_is_rejected(self):
        self.initiate()
        first = SubscriptionPayment.objects.get(invoice=self.invoice)
        self.submit_proof(first)
        second_invoice = SubscriptionInvoice.objects.create(
            subscription=self.subscription,
            invoice_number="INV-TEST-002",
            period_start=date.today() + timedelta(days=31),
            period_end=date.today() + timedelta(days=61),
            amount_due=Decimal("100.00"),
            due_date=date.today() + timedelta(days=31),
        )
        self.client.post(reverse("subscription_pay", kwargs={"invoice_pk": second_invoice.pk}), {"provider": "mpesa"})
        second = SubscriptionPayment.objects.get(invoice=second_invoice)
        response = self.submit_proof(second)
        self.assertEqual(response.status_code, 400)
        second.refresh_from_db()
        self.assertIsNone(second.provider_reference)

    def test_anonymous_queue_redirects_and_nonstaff_is_forbidden(self):
        queue_url = reverse("subscription_payments_verification")
        self.assertEqual(self.client.get(queue_url).status_code, 302)
        self.login_user()
        self.assertEqual(self.client.get(queue_url).status_code, 403)

    @patch("tennants.views.subscription_payments._subscriber_phone", return_value="+26650000000")
    @patch("tennants.views.subscription_payments.TwilioNotificationService.send_sms", return_value=(True, "sms-id"))
    def test_staff_approve_settles_invoice_activates_subscription_and_sends_one_sms(self, send_sms, subscriber_phone):
        self.initiate()
        payment = SubscriptionPayment.objects.get(invoice=self.invoice)
        self.submit_proof(payment)
        self.login_staff()
        response = self.client.post(reverse("subscription_payment_approve", kwargs={"payment_pk": payment.pk}))
        self.assertEqual(response.status_code, 302)
        payment.refresh_from_db()
        self.invoice.refresh_from_db()
        self.subscription.refresh_from_db()
        self.assertEqual(payment.status, "settled")
        self.assertEqual(self.invoice.status, "paid")
        self.assertEqual(self.subscription.status, "active")
        self.assertEqual(SubscriptionEvent.objects.filter(subscription=self.subscription).count(), 1)
        self.assertEqual(send_sms.call_count, 1)

        self.client.post(reverse("subscription_payment_approve", kwargs={"payment_pk": payment.pk}))
        self.assertEqual(send_sms.call_count, 1)
        self.assertEqual(SubscriptionEvent.objects.filter(subscription=self.subscription).count(), 1)

    @patch("tennants.views.subscription_payments._subscriber_phone", return_value="+26650000000")
    @patch("tennants.views.subscription_payments.TwilioNotificationService.send_sms", return_value=(True, "sms-id"))
    def test_staff_reject_requires_reason_and_allows_new_attempt(self, send_sms, subscriber_phone):
        self.initiate()
        payment = SubscriptionPayment.objects.get(invoice=self.invoice)
        self.submit_proof(payment)
        self.login_staff()
        reject_url = reverse("subscription_payment_reject", kwargs={"payment_pk": payment.pk})
        self.assertEqual(self.client.post(reject_url).status_code, 400)
        response = self.client.post(reject_url, {"rejection_reason": "Reference is not visible on the platform statement."})
        self.assertEqual(response.status_code, 302)
        payment.refresh_from_db()
        self.invoice.refresh_from_db()
        self.subscription.refresh_from_db()
        self.assertEqual(payment.status, "failed")
        self.assertIn("rejection_reason", payment.raw_response)
        self.assertEqual(self.invoice.status, "pending")
        self.assertEqual(self.subscription.status, "pending")
        self.assertEqual(send_sms.call_count, 1)

        self.login_user()
        self.client.post(reverse("subscription_pay", kwargs={"invoice_pk": self.invoice.pk}), {"provider": "bank"})
        self.assertEqual(SubscriptionPayment.objects.filter(invoice=self.invoice).count(), 2)

    def test_get_initiation_is_not_allowed(self):
        self.login_user()
        response = self.client.get(reverse("subscription_pay", kwargs={"invoice_pk": self.invoice.pk}))
        self.assertEqual(response.status_code, 405)

    def test_paid_invoice_cannot_be_initiated(self):
        self.invoice.status = "paid"
        self.invoice.save(update_fields=["status", "updated_at"])
        response = self.initiate()
        self.assertEqual(response.status_code, 400)
