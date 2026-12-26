import logging
import uuid

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from tennants.models import SubscriptionInvoice, SubscriptionPayment
from tennants.services.sms import TwilioNotificationService
from tennants.services.subscriptions import mark_invoice_paid


logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Settle a subscription invoice against a verified bank transfer reference."

    def add_arguments(self, parser):
        parser.add_argument("--invoice-id", required=True, type=int)
        parser.add_argument("--reference", required=True)

    def handle(self, *args, **options):
        invoice_id = options["invoice_id"]
        reference = options["reference"].strip()
        if not reference:
            raise CommandError("--reference cannot be empty.")
        if len(reference) > 128:
            raise CommandError("--reference must be 128 characters or fewer.")

        try:
            with transaction.atomic():
                invoice = SubscriptionInvoice.objects.select_for_update().select_related(
                    "subscription", "subscription__plan"
                ).get(pk=invoice_id)
                if invoice.status == "paid":
                    raise CommandError(f"Invoice {invoice.invoice_number} is already paid.")
                if invoice.status == "void":
                    raise CommandError(f"Invoice {invoice.invoice_number} is void.")
                payment = SubscriptionPayment.objects.create(
                    invoice=invoice,
                    amount=invoice.balance_due,
                    currency=invoice.currency,
                    provider="bank",
                    idempotency_key=f"bank-{reference}"[:64],
                    provider_reference=reference,
                    status="settled",
                    settled_at=timezone.now(),
                    raw_response={"source": "settle_subscription_invoice", "reference": reference},
                )
                mark_invoice_paid(invoice, payment)
        except SubscriptionInvoice.DoesNotExist as exc:
            raise CommandError(f"Invoice {invoice_id} was not found.") from exc

        subscriber = invoice.subscription.subscriber
        profile = getattr(subscriber, "landlord_profile", None) if subscriber else None
        if profile and profile.sms_notifications and profile.phone:
            try:
                TwilioNotificationService().send_sms(
                    profile.phone,
                    f"Payment of M{payment.amount:,.2f} for {invoice.subscription.plan.name} received. "
                    f"Your subscription is active. Ref: {reference}. — PropertyEmpire",
                )
            except Exception:
                logger.exception("Subscription payment SMS failed", extra={"payment_pk": payment.pk})

        self.stdout.write(self.style.SUCCESS(
            f"Settled {invoice.invoice_number}: payment={payment.pk}, reference={reference}, "
            f"subscription={invoice.subscription.status}."
        ))
