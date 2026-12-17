from django.db import transaction
from django.utils import timezone

from tennants.models import Payment, PaymentAttempt


def provider_for_method(payment_method):
    return {
        "mobile_money": "manual",
        "bank_transfer": "bank",
        "cash": "manual",
        "cheque": "manual",
    }.get(payment_method, "manual")


def create_payment_attempt(payment_request):
    """Create one pending attempt without trusting client-supplied payment state."""
    return PaymentAttempt.objects.create(
        payment_request=payment_request,
        provider=payment_request.payment_provider or provider_for_method(payment_request.payment_method),
        amount=payment_request.amount,
        external_reference=payment_request.payment_reference or "",
    )


def settle_payment_attempt(attempt, *, external_reference=None, metadata=None, user=None):
    """Post a verified attempt exactly once to the rent payment ledger."""
    with transaction.atomic():
        locked_attempt = PaymentAttempt.objects.select_for_update().select_related(
            "payment_request__tenant", "payment_request__rent_charge"
        ).get(pk=attempt.pk)

        if locked_attempt.status == "succeeded":
            return locked_attempt.payment_request.payments.order_by("-paid_at").first()
        if locked_attempt.status != "pending":
            return None

        payment_request = locked_attempt.payment_request
        payment_reference = external_reference or payment_request.payment_reference
        payment = Payment.objects.create(
            user=user,
            tenant=payment_request.tenant,
            rent_charge=payment_request.rent_charge,
            amount=locked_attempt.amount,
            payment_method=payment_request.payment_method,
            payment_reference=payment_reference,
        )
        locked_attempt.status = "succeeded"
        locked_attempt.external_reference = payment_reference or locked_attempt.external_reference
        locked_attempt.metadata = metadata or locked_attempt.metadata
        locked_attempt.completed_at = timezone.now()
        locked_attempt.save(update_fields=[
            "status", "external_reference", "metadata", "completed_at", "updated_at"
        ])
        payment_request.status = "approved"
        payment_request.save(update_fields=["status"])
        return payment
