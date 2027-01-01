import logging
import time
from datetime import timedelta

from celery import shared_task
from django.db import transaction
from django.utils import timezone

from tennants.models import Subscription, SubscriptionInvoice, Tenant
from tennants.services.sms import TwilioNotificationService
from tennants.services.subscriptions import (
    activate,
    cancel,
    create_invoice,
    expire,
    mark_past_due,
    subscription_payment_url,
)


logger = logging.getLogger(__name__)


def _subscription_phone(subscription):
    """Resolve the subscriber's SMS number without making SMS a task dependency."""
    user = subscription.subscriber
    if user is not None:
        profile = getattr(user, "landlord_profile", None)
        if profile and profile.sms_notifications and profile.phone:
            return profile.phone
        tenant = Tenant.objects.filter(user=user, sms_notifications=True).first()
        if tenant:
            return tenant.phone

    organisation = getattr(subscription, "organisation", None)
    if organisation is not None:
        owner = organisation.created_by
        profile = getattr(owner, "landlord_profile", None)
        if profile and profile.sms_notifications and profile.phone:
            return profile.phone
    return None


def _send_lifecycle_sms(subscription, message, counts):
    """Send once and account for provider failures; the SMS service queues retries."""
    if counts["sms_attempts"]:
        # Simple rate limit for provider protection; adjust for stricter limits.
        time.sleep(0.3)
    counts["sms_attempts"] += 1

    phone = _subscription_phone(subscription)
    if not phone:
        counts["sms_failed"] += 1
        logger.warning("No SMS recipient for subscription", extra={"subscription_pk": subscription.pk})
        return False

    try:
        success, result = TwilioNotificationService().send_sms(phone, message)
    except Exception:
        logger.exception("Subscription lifecycle SMS raised an exception", extra={"subscription_pk": subscription.pk})
        counts["sms_failed"] += 1
        return False
    if success:
        counts["sms_sent"] += 1
        return True
    counts["sms_failed"] += 1
    logger.warning(
        "Subscription lifecycle SMS failed: %s",
        result,
        extra={"subscription_pk": subscription.pk},
    )
    return False


def _base_counts():
    return {"processed": 0, "invoices_created": 0, "past_due_marked": 0,
            "cancelled": 0, "recovered": 0, "expired": 0,
            "sms_sent": 0, "sms_failed": 0, "errors": 0, "sms_attempts": 0}


@shared_task(bind=True, max_retries=3, default_retry_delay=300)
def process_trial_expirations(self):
    now = timezone.now()
    counts = _base_counts()
    logger.info("Starting trial-expiration processing", extra={"as_of": now.isoformat()})
    candidates = Subscription.objects.filter(
        status="trialing", trial_ends_at__isnull=False, trial_ends_at__lte=now
    ).values_list("pk", flat=True)

    for subscription_pk in candidates:
        sms = None
        locked_subscription = None
        try:
            with transaction.atomic():
                locked_subscription = Subscription.objects.select_for_update().select_related(
                    "plan", "subscriber", "organisation__created_by"
                ).get(pk=subscription_pk)
                if locked_subscription.status != "trialing":
                    continue
                invoice, created = create_invoice(
                    locked_subscription,
                    period_start=now.date(),
                    period_end=now.date() + timedelta(days=30),
                )
                if created:
                    counts["invoices_created"] += 1
                paid_drift = invoice.status == "paid"
                mark_past_due(locked_subscription, grace_days=7)
                counts["processed"] += 1
                counts["past_due_marked"] += 1
                if not paid_drift:
                    sms = (
                        f"Your PropertyEmpire trial ended. Pay M{invoice.amount_due:,.2f} "
                        f"at {subscription_payment_url(invoice)} within 7 days to restore access."
                    )
                else:
                    logger.warning(
                        "Trial expired with a paid invoice; marked past_due without SMS",
                        extra={"subscription_pk": subscription_pk},
                    )
            if sms:
                _send_lifecycle_sms(locked_subscription, sms, counts)
        except Exception:
            counts["errors"] += 1
            logger.exception("Trial expiration failed", extra={"subscription_pk": subscription_pk})

    counts.pop("sms_attempts")
    logger.info("Trial-expiration processing complete", extra={"counts": counts})
    return counts


@shared_task(bind=True, max_retries=3, default_retry_delay=300)
def process_renewals(self):
    now = timezone.now()
    counts = _base_counts()
    logger.info("Starting subscription renewal processing", extra={"as_of": now.isoformat()})
    candidates = Subscription.objects.filter(status="active").values_list("pk", flat=True)

    for subscription_pk in candidates:
        sms = None
        locked_subscription = None
        try:
            with transaction.atomic():
                locked_subscription = Subscription.objects.select_for_update().select_related(
                    "plan", "subscriber", "organisation__created_by"
                ).get(pk=subscription_pk)
                if locked_subscription.status != "active" or not locked_subscription.current_period_end:
                    continue

                period_end = locked_subscription.current_period_end
                if locked_subscription.cancel_at_period_end and period_end <= now:
                    cancel(locked_subscription, at_period_end=False)
                    counts["processed"] += 1
                    counts["cancelled"] += 1
                elif period_end <= now:
                    period_start = locked_subscription.current_period_start
                    paid_exists = bool(period_start) and locked_subscription.invoices.filter(
                        period_start=period_start.date(), status="paid"
                    ).exists()
                    if paid_exists:
                        logger.warning(
                            "Active subscription period ended with a paid invoice; skipping transition",
                            extra={"subscription_pk": subscription_pk},
                        )
                        counts["processed"] += 1
                        continue
                    mark_past_due(locked_subscription, grace_days=7)
                    counts["processed"] += 1
                    counts["past_due_marked"] += 1
                    balance = locked_subscription.plan.price or 0
                    invoice = locked_subscription.invoices.order_by("-created_at").first()
                    sms = (
                        f"Payment overdue. Pay M{balance:,.2f} at "
                        f"{subscription_payment_url(invoice)} "
                        "within 7 days to restore access."
                    )
                elif period_end <= now + timedelta(days=3):
                    next_period_start = period_end.date()
                    invoice, created = create_invoice(
                        locked_subscription,
                        period_start=next_period_start,
                        period_end=next_period_start + timedelta(days=30),
                    )
                    counts["processed"] += 1
                    if created:
                        counts["invoices_created"] += 1
                        sms = (
                            f"Your PropertyEmpire subscription renews on {next_period_start:%d %b %Y} "
                            f"for M{invoice.amount_due:,.2f}. Pay at {subscription_payment_url(invoice)}."
                        )
            if sms:
                _send_lifecycle_sms(locked_subscription, sms, counts)
        except Exception:
            counts["errors"] += 1
            logger.exception("Subscription renewal failed", extra={"subscription_pk": subscription_pk})

    counts.pop("sms_attempts")
    logger.info("Subscription renewal processing complete", extra={"counts": counts})
    return counts


@shared_task(bind=True, max_retries=3, default_retry_delay=300)
def expire_past_due_subscriptions(self):
    now = timezone.now()
    counts = _base_counts()
    logger.info("Starting past-due expiration processing", extra={"as_of": now.isoformat()})
    candidates = Subscription.objects.filter(
        status="past_due", grace_period_ends_at__isnull=False, grace_period_ends_at__lte=now
    ).values_list("pk", flat=True)

    for subscription_pk in candidates:
        sms = None
        locked_subscription = None
        try:
            with transaction.atomic():
                locked_subscription = Subscription.objects.select_for_update().select_related(
                    "plan", "subscriber", "organisation__created_by"
                ).get(pk=subscription_pk)
                if locked_subscription.status != "past_due":
                    continue
                current_start = locked_subscription.current_period_start
                paid_exists = bool(current_start) and locked_subscription.invoices.filter(
                    period_start=current_start.date(), status="paid"
                ).exists()
                if paid_exists:
                    activate(locked_subscription)
                    counts["recovered"] += 1
                    sms = "Payment received. Your PropertyEmpire subscription is active again. Thank you."
                else:
                    expire(locked_subscription)
                    counts["expired"] += 1
                    invoice = locked_subscription.invoices.order_by("-created_at").first()
                    sms = (
                        f"Your PropertyEmpire subscription has expired. Resubscribe at "
                        f"{subscription_payment_url(invoice)}."
                    )
                counts["processed"] += 1
            if sms:
                _send_lifecycle_sms(locked_subscription, sms, counts)
        except Exception:
            counts["errors"] += 1
            logger.exception("Past-due expiration failed", extra={"subscription_pk": subscription_pk})

    counts.pop("sms_attempts")
    logger.info("Past-due expiration processing complete", extra={"counts": counts})
    return counts
