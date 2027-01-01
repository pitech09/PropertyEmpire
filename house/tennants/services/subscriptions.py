from datetime import date, timedelta
from decimal import Decimal
import uuid

from django.conf import settings
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from tennants.models import (
    MarketplaceListing,
    OrganisationMembership,
    Subscription,
    SubscriptionChangeRequest,
    SubscriptionEvent,
    SubscriptionInvoice,
    SubscriptionPayment,
    SubscriptionUsage,
    Tenant,
)
from tennants.services.property_access import accessible_buildings


TRIAL_DAYS = 32

# Past-due subscriptions remain available for payment recovery, but do not
# grant product features after the trial or paid period ends.
ACTIVE_SUBSCRIPTION_STATUSES = ("trialing", "active")


def is_tenant_account(user):
    """Return whether a user is a tenant rather than a subscription owner."""
    return bool(
        getattr(user, "is_authenticated", False)
        and Tenant.objects.filter(user=user).exists()
    )


def subscription_payment_url(invoice):
    """Return the absolute manual-payment URL for a subscription invoice."""
    if invoice is None:
        return f"{settings.BASE_URL.rstrip('/')}{reverse('subscription_dashboard')}"
    invoice_pk = getattr(invoice, "pk", invoice)
    return f"{settings.BASE_URL.rstrip('/')}{reverse('subscription_pay', kwargs={'invoice_pk': invoice_pk})}"


def _locked_subscription(subscription):
    return Subscription.objects.select_for_update().select_related("plan").get(pk=subscription.pk)


def _record_event(subscription, *, event_type, from_status, to_status, note=""):
    return SubscriptionEvent.objects.create(
        subscription=subscription,
        event_type=event_type,
        from_status=from_status,
        to_status=to_status,
        note=note,
    )


def current_subscription(user):
    """Return a current user subscription, falling back to an active organisation.

    User-owned subscriptions take precedence. If none is current, an active
    organisation membership is used to find an organisation-owned subscription.
    """
    statuses = ACTIVE_SUBSCRIPTION_STATUSES
    subscriptions = Subscription.objects.filter(
        subscriber=user, status__in=statuses
    ).select_related("plan").order_by("-starts_at", "-created_at")
    for subscription in subscriptions:
        if subscription.is_current:
            return subscription

    organisation_ids = OrganisationMembership.objects.filter(
        user=user, is_active=True
    ).values_list("organisation_id", flat=True)
    subscriptions = Subscription.objects.filter(
        organisation_id__in=organisation_ids, status__in=statuses
    ).select_related("plan").order_by("-starts_at", "-created_at")
    for subscription in subscriptions:
        if subscription.is_current:
            return subscription
    return None


@transaction.atomic
def start_trial(subscription, trial_days=TRIAL_DAYS):
    """Move pending to trialing and set dates; return it or raise ``ValueError``.

    The transition is not idempotent because repeating it would restart the
    trial; the pending-status check makes that failure explicit.
    """
    locked = _locked_subscription(subscription)
    if locked.status != "pending":
        raise ValueError("Only a pending subscription can start a trial.")
    now = timezone.now()
    from_status = locked.status
    locked.status = "trialing"
    locked.starts_at = locked.starts_at or now
    locked.trial_started_at = now
    locked.trial_ends_at = now + timedelta(days=trial_days)
    locked.ends_at = locked.trial_ends_at
    locked.save(update_fields=[
        "status", "starts_at", "trial_started_at", "trial_ends_at", "ends_at", "updated_at"
    ])
    _record_event(locked, event_type="trial_started", from_status=from_status, to_status=locked.status)
    return locked


@transaction.atomic
def activate(subscription, period_days=30):
    """Activate pending, trialing, or past-due for one period and return it.

    Raises ``ValueError`` for other states; repeating activation is therefore
    an explicit failure rather than an idempotent period reset.
    """
    locked = _locked_subscription(subscription)
    if locked.status not in {"pending", "trialing", "past_due"}:
        raise ValueError("Only a pending, trialing, or past-due subscription can be activated.")
    now = timezone.now()
    from_status = locked.status
    period_end = now + timedelta(days=period_days)
    locked.status = "active"
    locked.starts_at = locked.starts_at or now
    locked.current_period_start = now
    locked.current_period_end = period_end
    locked.ends_at = period_end
    locked.grace_period_ends_at = None
    locked.save(update_fields=[
        "status", "starts_at", "current_period_start", "current_period_end",
        "ends_at", "grace_period_ends_at", "updated_at"
    ])
    _record_event(
        locked,
        event_type="recovered" if from_status == "past_due" else "activated",
        from_status=from_status,
        to_status=locked.status,
    )
    return locked


@transaction.atomic
def renew(subscription, period_days=30):
    """Extend active from its period end and return it, or raise ``ValueError``.

    It is intentionally not repeatable: each call creates another renewal
    period and therefore requires an explicit caller decision.
    """
    locked = _locked_subscription(subscription)
    if locked.status != "active":
        raise ValueError("Only an active subscription can be renewed.")
    period_start = locked.current_period_end or timezone.now()
    period_end = period_start + timedelta(days=period_days)
    locked.current_period_start = period_start
    locked.current_period_end = period_end
    locked.ends_at = period_end
    locked.save(update_fields=["current_period_start", "current_period_end", "ends_at", "updated_at"])
    _record_event(locked, event_type="renewed", from_status="active", to_status="active")
    return locked


@transaction.atomic
def mark_past_due(subscription, grace_days=7):
    """Mark active or trialing past due, set grace end, and return it.

    A trial ending without a paid invoice uses the same grace period as an
    overdue renewal. Raises ``ValueError`` for all other states so a retry
    cannot extend grace silently.
    """
    locked = _locked_subscription(subscription)
    if locked.status not in {"active", "trialing"}:
        raise ValueError("Only an active or trialing subscription can be marked past due.")
    from_status = locked.status
    locked.status = "past_due"
    locked.grace_period_ends_at = timezone.now() + timedelta(days=grace_days)
    locked.save(update_fields=["status", "grace_period_ends_at", "updated_at"])
    _record_event(
        locked,
        event_type="trial_ended" if from_status == "trialing" else "marked_past_due",
        from_status=from_status,
        to_status="past_due",
    )
    return locked


@transaction.atomic
def expire(subscription):
    """Move any non-expired subscription to expired and return it.

    It is idempotent once expired and logs only the first transition.
    """
    locked = _locked_subscription(subscription)
    if locked.status == "expired":
        return locked
    from_status = locked.status
    locked.status = "expired"
    locked.save(update_fields=["status", "updated_at"])
    _record_event(locked, event_type="expired", from_status=from_status, to_status="expired")
    return locked


@transaction.atomic
def cancel(subscription, at_period_end=True):
    """Cancel immediately or defer cancellation and return the subscription.

    Already-cancelled subscriptions are idempotent no-ops; expired
    subscriptions raise ``ValueError``.
    """
    locked = _locked_subscription(subscription)
    if locked.status == "cancelled":
        return locked
    if locked.status == "expired":
        raise ValueError("An expired subscription cannot be cancelled.")
    from_status = locked.status
    if at_period_end:
        locked.cancel_at_period_end = True
        locked.save(update_fields=["cancel_at_period_end", "updated_at"])
    else:
        locked.status = "cancelled"
        locked.cancel_at_period_end = False
        locked.cancelled_at = timezone.now()
        locked.save(update_fields=["status", "cancel_at_period_end", "cancelled_at", "updated_at"])
    _record_event(locked, event_type="cancelled", from_status=from_status, to_status=locked.status)
    return locked


@transaction.atomic
def create_invoice(subscription, period_start, period_end, due_date=None):
    """Create or return ``(invoice, created)`` for a subscription period.

    It is idempotent through the subscription/period unique constraint and
    raises database errors if an invalid invoice conflicts with another key.
    """
    due_date = due_date or period_start
    amount_due = subscription.plan.price if subscription.plan.price is not None else Decimal("0")
    return SubscriptionInvoice.objects.get_or_create(
        subscription=subscription,
        period_start=period_start,
        defaults={
            "invoice_number": f"INV-{period_start:%Y%m}-{subscription.pk}",
            "period_end": period_end,
            "amount_due": amount_due,
            "due_date": due_date,
        },
    )


@transaction.atomic
def mark_invoice_paid(invoice, payment=None):
    """Mark an invoice paid, settle an optional payment, and advance the plan.

    Returns the invoice. A paid invoice is an idempotent no-op; missing records
    raise the normal model ``DoesNotExist`` exception.
    """
    locked_invoice = SubscriptionInvoice.objects.select_for_update().select_related(
        "subscription__plan"
    ).get(pk=invoice.pk)
    if locked_invoice.status == "paid":
        if payment is not None and payment.status != "settled":
            raise ValueError("This subscription invoice has already been paid.")
        return locked_invoice
    if locked_invoice.status != "pending":
        raise ValueError("Only a pending subscription invoice can be paid.")

    subscription = locked_invoice.subscription
    if subscription.status not in {"pending", "trialing", "past_due", "active"}:
        raise ValueError("This subscription is no longer eligible for payment activation.")
    if payment is not None:
        if payment.invoice_id != locked_invoice.pk:
            raise ValueError("The payment does not belong to this invoice.")
        if payment.amount != locked_invoice.balance_due:
            raise ValueError("The payment amount must match the invoice balance.")

    now = timezone.now()
    locked_invoice.status = "paid"
    locked_invoice.amount_paid = locked_invoice.amount_due
    locked_invoice.paid_at = now
    locked_invoice.save(update_fields=["status", "amount_paid", "paid_at", "updated_at"])

    if payment is not None:
        payment.status = "settled"
        payment.settled_at = now
        payment.save(update_fields=["status", "settled_at"])

    if subscription.status in {"pending", "trialing", "past_due"}:
        activate(subscription)
    elif subscription.status == "active":
        renew(subscription)
    return locked_invoice


@transaction.atomic
def initiate_subscription_payment(invoice, provider, *, idempotency_key=None):
    """Create one manual subscription-payment attempt without settling it.

    A pending verification attempt is reused when the subscriber repeats the
    initiation request. Failed attempts remain historical records, so a later
    initiation creates a new attempt with a new idempotency key.
    """
    locked_invoice = SubscriptionInvoice.objects.select_for_update().get(pk=invoice.pk)
    if locked_invoice.status == "paid":
        raise ValueError("This subscription invoice has already been paid.")
    if locked_invoice.status == "void":
        raise ValueError("A void subscription invoice cannot receive payment.")

    existing = locked_invoice.payments.filter(status="pending_verification").order_by("-created_at").first()
    if existing is not None:
        return existing, False

    idempotency_key = idempotency_key or f"subscription-{locked_invoice.pk}-{uuid.uuid4().hex}"
    payment = SubscriptionPayment.objects.create(
        invoice=locked_invoice,
        amount=locked_invoice.balance_due,
        currency=locked_invoice.currency,
        provider=provider,
        idempotency_key=idempotency_key[:64],
        status="pending_verification",
        raw_response={"created_by": "manual_subscription_flow"},
    )
    return payment, True


def record_usage(subscription, *, period_start, period_end):
    user = subscription.subscriber
    properties_count = accessible_buildings(user, "property").count() if user else 0
    users_count = 1 if user else 0
    listings_count = MarketplaceListing.objects.filter(publisher=user).count() if user else 0
    return SubscriptionUsage.objects.update_or_create(
        subscription=subscription,
        period_start=period_start,
        period_end=period_end,
        defaults={
            "properties_count": properties_count,
            "users_count": users_count,
            "marketplace_listings_count": listings_count,
        },
    )[0]


def within_plan_limits(subscription, *, properties=None, users=None, marketplace_listings=None):
    plan = subscription.plan
    if properties is not None and plan.property_limit is not None and properties > plan.property_limit:
        return False
    if users is not None and plan.user_limit is not None and users > plan.user_limit:
        return False
    return True if marketplace_listings is None else (
        "marketplace" not in plan.features
        or marketplace_listings >= 0
    )


def request_plan_change(*, subscription, requested_plan, requested_by, note=""):
    if subscription.subscriber_id != requested_by.id:
        raise PermissionError("Only the subscription owner may request a plan change.")
    if not subscription.is_current:
        raise ValueError("Only a current subscription can be changed.")
    return SubscriptionChangeRequest.objects.create(
        subscription=subscription,
        requested_plan=requested_plan,
        requested_by=requested_by,
        note=note,
    )
