from datetime import date, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.contrib import messages
from django.db import transaction
from django.db.models import Prefetch
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from tennants.models import Subscription, SubscriptionEvent, SubscriptionInvoice, SubscriptionPayment, SubscriptionPlan
from tennants.services.features import (
    ALL_FEATURES,
    FEATURE_DESCRIPTIONS,
    plan_has_feature,
    subscription_for_entitlements,
)
from tennants.services.subscriptions import (
    cancel,
    create_invoice,
    current_subscription,
    is_tenant_account,
    request_plan_change,
    record_usage,
)


def _ensure_subscription_owner(request):
    if is_tenant_account(request.user):
        raise PermissionDenied


def _feature_name(feature_key):
    return feature_key.replace("_", " ").title() if feature_key else "This feature"


def _feature_matrix(plans):
    return [
        {
            "key": feature_key,
            "name": _feature_name(feature_key),
            "description": FEATURE_DESCRIPTIONS.get(feature_key, "Included in selected plans."),
            "plans": {plan.pk: plan_has_feature(plan, feature_key) for plan in plans},
        }
        for feature_key in ALL_FEATURES
    ]


def _required_plan(plans, feature_key):
    eligible = [plan for plan in plans if plan_has_feature(plan, feature_key)]
    return min(eligible, key=lambda plan: (plan.price is None, plan.price or 0), default=None)


def _limit_context(subscription, limit_key, usage):
    labels = {"properties": ("properties", "property_limit", "properties_count"),
              "users": ("users", "user_limit", "users_count"),
              "listings": ("marketplace listings", "listing_limit", "marketplace_listings_count")}
    label, limit_field, count_field = labels.get(limit_key, (limit_key or "resources", None, None))
    plan_limit = getattr(subscription.plan, limit_field, None) if subscription and limit_field else None
    current_count = getattr(usage, count_field, 0) if usage and count_field else 0
    return {"limit_label": label, "plan_limit": plan_limit or "unlimited", "current_count": current_count}


@login_required
def subscription_dashboard(request):
    _ensure_subscription_owner(request)
    subscription = subscription_for_entitlements(request.user)
    active_subscription = current_subscription(request.user)
    plans = list(SubscriptionPlan.objects.filter(is_active=True).order_by("price", "name"))
    usage = None
    invoices = []
    payments = []
    requested_change = None
    payable_invoice = None
    if subscription:
        usage = subscription.usage_records.order_by("-period_end").first()
        invoice_qs = subscription.invoices.prefetch_related(
            Prefetch("payments", queryset=SubscriptionPayment.objects.order_by("-created_at"))
        ).order_by("-period_start")[:10]
        invoices = list(invoice_qs)
        for invoice in invoices:
            invoice.latest_payment = invoice.payments.all()[0] if invoice.payments.all() else None
            invoice.latest_payment_status = invoice.latest_payment.status if invoice.latest_payment else ""
            invoice.latest_payment_rejection_reason = (
                (invoice.latest_payment.raw_response or {}).get("rejection_reason", "")
                if invoice.latest_payment else ""
            )
        payable_invoice = next((invoice for invoice in invoices if invoice.status == "pending"), None)
        payments = list(
            SubscriptionPayment.objects.filter(invoice__subscription=subscription)
            .select_related("invoice").order_by("-created_at")[:10]
        )
        requested_change = subscription.change_requests.filter(status="pending").select_related("requested_plan").first()

    locked_feature_key = request.GET.get("locked", "").strip()
    limit_key = request.GET.get("limit", "").strip()
    current_plan = subscription.plan if subscription else None
    usage_context = _limit_context(subscription, limit_key, usage)
    plan_cards = [
        {
            "plan": plan,
            "is_current": bool(current_plan and plan.pk == current_plan.pk),
            "is_pending": bool(requested_change and requested_change.requested_plan_id == plan.pk),
            "direction": "Upgrade" if not current_plan or (plan.price is not None and current_plan.price is not None and plan.price > current_plan.price) else "Downgrade",
            "features": [
                {"name": _feature_name(feature_key), "included": plan_has_feature(plan, feature_key)}
                for feature_key in ALL_FEATURES
            ],
        }
        for plan in plans
    ]
    return render(request, "subscriptions/dashboard.html", {
        "subscription": subscription,
        "current_subscription": subscription,
        "active_subscription": active_subscription,
        "can_purchase_plan": not active_subscription and not (subscription and subscription.status == "past_due"),
        "can_change_plan": bool(active_subscription),
        "current_plan": current_plan,
        "plans": plans,
        "usage": usage,
        "invoices": invoices,
        "payments": payments,
        "feature_matrix": _feature_matrix(plans),
        "current_plan_features": [feature for feature in ALL_FEATURES if current_plan and plan_has_feature(current_plan, feature)],
        "requested_change": requested_change,
        "payable_invoice": payable_invoice,
        "plan_cards": plan_cards,
        "locked_feature_key": locked_feature_key,
        "locked_feature_name": _feature_name(locked_feature_key),
        "locked_feature_description": FEATURE_DESCRIPTIONS.get(locked_feature_key, "This feature is available on a higher plan."),
        "required_plan": _required_plan(plans, locked_feature_key) if locked_feature_key else None,
        "limit_key": limit_key,
        **usage_context,
    })


@login_required
@require_POST
def subscription_cancel(request):
    _ensure_subscription_owner(request)
    subscription = current_subscription(request.user)
    if not subscription:
        messages.error(request, "No active subscription is available to cancel.")
        return redirect("subscription_dashboard")
    if subscription.cancel_at_period_end:
        messages.info(request, "Your subscription is already scheduled to cancel.")
        return redirect("subscription_dashboard")
    cancel(subscription, at_period_end=True)
    messages.success(request, "Subscription will cancel at the end of the current period.")
    return redirect("subscription_dashboard")


@login_required
@require_POST
def subscription_reactivate(request):
    _ensure_subscription_owner(request)
    subscription = current_subscription(request.user)
    if not subscription:
        messages.error(request, "No active subscription is available to reactivate.")
        return redirect("subscription_dashboard")
    if not subscription.cancel_at_period_end:
        messages.info(request, "Your subscription is already active.")
        return redirect("subscription_dashboard")
    subscription.cancel_at_period_end = False
    subscription.save(update_fields=["cancel_at_period_end", "updated_at"])
    SubscriptionEvent.objects.create(
        subscription=subscription,
        event_type="renewed",
        from_status=subscription.status,
        to_status=subscription.status,
        note="Reactivated from cancellation",
    )
    messages.success(request, "Subscription cancellation was reversed.")
    return redirect("subscription_dashboard")


@login_required
@require_POST
def subscription_request_change(request):
    _ensure_subscription_owner(request)
    subscription = current_subscription(request.user)
    if not subscription:
        return HttpResponseForbidden("No current subscription is available for this account.")
    plan = get_object_or_404(SubscriptionPlan, pk=request.POST.get("plan_id"), is_active=True)
    if plan.pk == subscription.plan_id:
        messages.info(request, "This is already your current plan.")
    else:
        request_plan_change(
            subscription=subscription,
            requested_plan=plan,
            requested_by=request.user,
            note=request.POST.get("note", "").strip(),
        )
        messages.success(request, "Your plan change request was submitted for review.")
    return redirect("subscription_dashboard")


@login_required
@require_POST
def subscription_purchase(request):
    """Create a pending subscription and its first invoice for a new buyer."""
    _ensure_subscription_owner(request)
    if current_subscription(request.user):
        messages.info(request, "You already have a current subscription. Submit a plan-change request instead.")
        return redirect("subscription_dashboard")
    existing_subscription = subscription_for_entitlements(request.user)
    if existing_subscription and existing_subscription.status == "past_due":
        messages.error(request, "Please settle your overdue subscription before purchasing another plan.")
        return redirect("subscription_dashboard")

    plan = get_object_or_404(SubscriptionPlan, pk=request.POST.get("plan_id"), is_active=True)
    if plan.price is None or plan.price <= 0:
        messages.error(request, "This plan requires a custom quote. Please contact the platform team.")
        return redirect("subscription_dashboard")

    with transaction.atomic():
        subscription = Subscription.objects.create(
            subscriber=request.user,
            plan=plan,
            status="pending",
        )
        invoice, _created = create_invoice(
            subscription,
            period_start=timezone.localdate(),
            period_end=timezone.localdate() + timedelta(days=30),
        )

    messages.success(request, f"Your {plan.name} subscription is ready. Complete payment to activate it.")
    return redirect("subscription_pay", invoice_pk=invoice.pk)


@login_required
def subscription_record_usage(request):
    _ensure_subscription_owner(request)
    subscription = current_subscription(request.user)
    if not subscription or request.method != "POST":
        return HttpResponseForbidden("Usage can only be recorded for a current subscription.")
    record_usage(subscription, period_start=date.today().replace(day=1), period_end=date.today())
    messages.success(request, "Current subscription usage recorded.")
    return redirect("subscription_dashboard")
