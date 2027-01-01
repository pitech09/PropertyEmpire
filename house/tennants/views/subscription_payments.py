import logging
import uuid
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.files.storage import default_storage
from django.db import IntegrityError, transaction
from django.http import HttpResponseBadRequest, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from tennants.models import (
    OrganisationMembership,
    SubscriptionInvoice,
    SubscriptionPayment,
    Tenant,
)
from tennants.services.sms import TwilioNotificationService
from tennants.services.subscriptions import initiate_subscription_payment, is_tenant_account, mark_invoice_paid


logger = logging.getLogger(__name__)
MAX_PROOF_FILE_BYTES = 10 * 1024 * 1024
ALLOWED_PROOF_CONTENT_TYPES = {"application/pdf", "image/jpeg", "image/png", "image/webp"}


def _is_platform_staff(user):
    return bool(
        user.is_authenticated
        and not is_tenant_account(user)
        and (user.is_staff or user.is_superuser)
    )


def _ensure_subscription_owner(request):
    if is_tenant_account(request.user):
        raise PermissionDenied


def _owns_subscription(user, subscription):
    if subscription.subscriber_id == user.pk:
        return True
    return OrganisationMembership.objects.filter(
        user=user, organisation_id=subscription.organisation_id, is_active=True
    ).exists() if subscription.organisation_id else False


def _subscription_destination():
    return {
        "mpesa_number": getattr(settings, "COMPANY_MPESA_NUMBER", ""),
        "bank_account_name": getattr(settings, "BANK_TRANSFER_ACCOUNT_NAME", ""),
        "bank_account_number": getattr(settings, "BANK_TRANSFER_ACCOUNT_NUMBER", ""),
        "bank_name": getattr(settings, "BANK_TRANSFER_BANK_NAME", ""),
    }


def _subscriber_phone(subscription):
    user = subscription.subscriber
    profile = getattr(user, "landlord_profile", None)
    if profile and profile.sms_notifications and profile.phone:
        return profile.phone
    tenant = Tenant.objects.filter(user=user, sms_notifications=True).first()
    return tenant.phone if tenant else None


def _send_status_sms(payment, *, rejected=False, reason="", request=None):
    subscription = payment.invoice.subscription
    phone = _subscriber_phone(subscription) if subscription.subscriber_id else None
    if not phone:
        logger.info("No subscriber SMS number for subscription payment %s", payment.pk)
        return
    reference = payment.provider_reference or "-"
    if rejected:
        resubmit_url = ""
        if request is not None:
            resubmit_url = request.build_absolute_uri(
                reverse("subscription_pay", kwargs={"invoice_pk": payment.invoice_id})
            )
        message = (
            f"Your subscription payment proof was rejected. Reason: {reason}. "
            f"Please resubmit at {resubmit_url}."
        )
    else:
        message = (
            f"Payment of M{payment.amount:,.2f} for {subscription.plan.name} received. "
            f"Your subscription is active. Ref: {reference}. — PropertyEmpire"
        )
    try:
        TwilioNotificationService().send_sms(phone, message)
    except Exception:
        logger.exception("Subscription payment SMS failed", extra={"payment_pk": payment.pk})


def _payment_context(payment, *, error=""):
    return {
        "payment": payment,
        "invoice": payment.invoice,
        "subscription": payment.invoice.subscription,
        "subscription_destination": _subscription_destination(),
        "provider_label": payment.get_provider_display(),
        "error": error,
    }


@login_required
def subscription_initiate_payment(request, invoice_pk):
    _ensure_subscription_owner(request)
    invoice = get_object_or_404(
        SubscriptionInvoice.objects.select_related("subscription", "subscription__plan"),
        pk=invoice_pk,
    )
    if not _owns_subscription(request.user, invoice.subscription):
        return HttpResponseForbidden("You are not authorised to pay this subscription invoice.")

    if request.method != "POST":
        if invoice.status != "pending":
            return HttpResponseBadRequest("This invoice is no longer payable.")
        return render(request, "subscriptions/payment_start.html", {
            "invoice": invoice,
            "subscription": invoice.subscription,
            "subscription_destination": _subscription_destination(),
        })

    provider = request.POST.get("provider", "mpesa").strip().lower()
    if provider not in {"mpesa", "bank", "manual"}:
        return HttpResponseBadRequest("Choose M-Pesa, bank transfer, or manual verification.")
    try:
        payment, _created = initiate_subscription_payment(invoice, provider)
    except ValueError as exc:
        return HttpResponseBadRequest(str(exc))
    return redirect("subscription_payment_submit_proof", payment_pk=payment.pk)


@login_required
def subscription_payment_submit_proof(request, payment_pk):
    _ensure_subscription_owner(request)
    payment = get_object_or_404(
        SubscriptionPayment.objects.select_related(
            "invoice", "invoice__subscription", "invoice__subscription__plan"
        ),
        pk=payment_pk,
    )
    if not _owns_subscription(request.user, payment.invoice.subscription):
        return HttpResponseForbidden("You are not authorised to submit proof for this payment.")

    if payment.status != "pending_verification":
        return HttpResponseBadRequest("This payment is no longer awaiting proof.")
    if request.method != "POST":
        return render(request, "subscriptions/payment_instructions.html", _payment_context(payment))

    reference = request.POST.get("reference", "").strip()
    amount_text = request.POST.get("amount", "").strip()
    if not reference:
        return render(request, "subscriptions/payment_instructions.html", _payment_context(payment, error="Payment reference is required."), status=400)
    if len(reference) > 128:
        return render(request, "subscriptions/payment_instructions.html", _payment_context(payment, error="Payment reference must be 128 characters or fewer."), status=400)

    try:
        amount = Decimal(amount_text)
    except (InvalidOperation, TypeError):
        amount = None
    if amount is None or not amount.is_finite() or amount <= 0:
        return render(request, "subscriptions/payment_instructions.html", _payment_context(payment, error="Enter a valid amount paid."), status=400)
    if amount != payment.invoice.balance_due:
        return render(
            request,
            "subscriptions/payment_instructions.html",
            _payment_context(payment, error=f"Enter the full invoice balance: M{payment.invoice.balance_due:,.2f}."),
            status=400,
        )

    if SubscriptionPayment.objects.filter(provider_reference=reference).exclude(pk=payment.pk).exists():
        return render(request, "subscriptions/payment_instructions.html", _payment_context(payment, error="This payment reference has already been submitted."), status=400)

    uploaded = request.FILES.get("proof_file")
    if uploaded:
        content_type = (uploaded.content_type or "").lower()
        if uploaded.size > MAX_PROOF_FILE_BYTES:
            return render(request, "subscriptions/payment_instructions.html", _payment_context(payment, error="Proof files must be 10 MB or smaller."), status=400)
        if content_type not in ALLOWED_PROOF_CONTENT_TYPES:
            return render(request, "subscriptions/payment_instructions.html", _payment_context(payment, error="Upload a PDF, JPG, PNG, or WebP proof file."), status=400)

    raw_response = dict(payment.raw_response or {})
    raw_response.update({
        "submitted_at": timezone.now().isoformat(),
        "reference": reference,
        "submitted_amount": str(amount),
    })
    stored_name = None
    try:
        with transaction.atomic():
            locked = SubscriptionPayment.objects.select_for_update().get(pk=payment.pk)
            if locked.status != "pending_verification":
                return HttpResponseBadRequest("This payment is no longer awaiting proof.")
            if uploaded:
                suffix = Path(uploaded.name).suffix.lower()
                stored_name = default_storage.save(
                    f"subscription_proofs/{uuid.uuid4().hex}{suffix}", uploaded
                )
                raw_response["proof_file"] = {
                    "name": stored_name,
                    "size": uploaded.size,
                    "content_type": uploaded.content_type or "",
                }
            locked.provider_reference = reference
            locked.amount = amount
            locked.raw_response = raw_response
            locked.save(update_fields=["provider_reference", "amount", "raw_response"])
    except Exception as exc:
        if stored_name:
            default_storage.delete(stored_name)
        if isinstance(exc, IntegrityError):
            return render(request, "subscriptions/payment_instructions.html", _payment_context(payment, error="This payment reference has already been submitted."), status=400)
        raise

    messages.success(request, "Proof submitted. We'll verify and activate your subscription shortly.")
    return redirect("subscription_dashboard")


@login_required
def subscription_payments_verification(request):
    _ensure_subscription_owner(request)
    if not _is_platform_staff(request.user):
        return HttpResponseForbidden("Only PropertyEmpire platform staff can verify subscriptions.")
    payments = SubscriptionPayment.objects.filter(
        status="pending_verification"
    ).select_related("invoice", "invoice__subscription", "invoice__subscription__plan", "invoice__subscription__subscriber")
    return render(request, "subscriptions/payment_verification_list.html", {"payments": payments})


@login_required
def subscription_payment_detail(request, payment_pk):
    _ensure_subscription_owner(request)
    if not _is_platform_staff(request.user):
        return HttpResponseForbidden("Only PropertyEmpire platform staff can verify subscriptions.")
    payment = get_object_or_404(
        SubscriptionPayment.objects.select_related(
            "invoice", "invoice__subscription", "invoice__subscription__plan", "invoice__subscription__subscriber"
        ), pk=payment_pk
    )
    return render(request, "subscriptions/payment_detail.html", {"payment": payment})


@login_required
@require_POST
def subscription_payment_approve(request, payment_pk):
    _ensure_subscription_owner(request)
    if not _is_platform_staff(request.user):
        return HttpResponseForbidden("Only PropertyEmpire platform staff can verify subscriptions.")
    payment = get_object_or_404(SubscriptionPayment, pk=payment_pk)
    try:
        with transaction.atomic():
            locked = SubscriptionPayment.objects.select_for_update().select_related(
                "invoice", "invoice__subscription", "invoice__subscription__plan"
            ).get(pk=payment.pk)
            if locked.status != "pending_verification":
                messages.warning(request, "This subscription payment was already reviewed.")
                return redirect("subscription_payment_detail", payment_pk=locked.pk)
            mark_invoice_paid(locked.invoice, locked)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("subscription_payment_detail", payment_pk=payment.pk)
    logger.info("Subscription payment %s approved by %s", payment.pk, request.user.pk)
    _send_status_sms(locked)
    messages.success(request, "Subscription payment approved and subscription activated.")
    return redirect("subscription_payments_verification")


@login_required
@require_POST
def subscription_payment_reject(request, payment_pk):
    _ensure_subscription_owner(request)
    if not _is_platform_staff(request.user):
        return HttpResponseForbidden("Only PropertyEmpire platform staff can verify subscriptions.")
    reason = request.POST.get("rejection_reason", "").strip()
    if not reason:
        return HttpResponseBadRequest("A rejection reason is required.")
    payment = get_object_or_404(SubscriptionPayment, pk=payment_pk)
    with transaction.atomic():
        locked = SubscriptionPayment.objects.select_for_update().select_related(
            "invoice", "invoice__subscription", "invoice__subscription__plan"
        ).get(pk=payment.pk)
        if locked.status != "pending_verification":
            messages.warning(request, "This subscription payment was already reviewed.")
            return redirect("subscription_payment_detail", payment_pk=locked.pk)
        raw_response = dict(locked.raw_response or {})
        raw_response.update({
            "rejected_at": timezone.now().isoformat(),
            "rejected_by_id": request.user.pk,
            "rejection_reason": reason,
        })
        locked.status = "failed"
        locked.raw_response = raw_response
        locked.save(update_fields=["status", "raw_response"])
    logger.info("Subscription payment %s rejected by %s", payment.pk, request.user.pk)
    _send_status_sms(locked, rejected=True, reason=reason, request=request)
    messages.success(request, "Subscription payment rejected; the subscriber may submit a new proof.")
    return redirect("subscription_payments_verification")
