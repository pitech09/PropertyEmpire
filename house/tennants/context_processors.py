def operational_counts(request):
    counts = {
        "pending_payment_request_count": 0,
        "open_maintenance_count": 0,
        "pending_application_count": 0,
        "pending_renewal_count": 0,
        "account_role": None,
    }
    if not request.user.is_authenticated:
        return counts

    from tennants.models import Issue, LeaseRenewal, PaymentRequest, RentalApplication, UserRole
    if request.user.tenant_set.exists():
        counts["account_role"] = "tenant"
    elif hasattr(request.user, "worker_profile"):
        counts["account_role"] = "worker"
    elif UserRole.objects.filter(user=request.user, role__in=("manager", "staff")).exists():
        counts["account_role"] = "manager"
    elif UserRole.objects.filter(user=request.user, role="owner").exists():
        counts["account_role"] = "owner"
    from tennants.services.property_access import accessible_buildings

    finance_buildings = accessible_buildings(request.user, "finance")
    maintenance_buildings = accessible_buildings(request.user, "maintenance")
    tenant_buildings = accessible_buildings(request.user, "tenants")
    lease_buildings = accessible_buildings(request.user, "leases")
    counts["pending_payment_request_count"] = PaymentRequest.objects.filter(
        tenant__house__flat_building__in=finance_buildings, status="pending"
    ).count()
    counts["open_maintenance_count"] = Issue.objects.filter(
        tenant__house__flat_building__in=maintenance_buildings,
        status__in=("pending", "approved", "in_progress"),
    ).count()
    counts["pending_application_count"] = RentalApplication.objects.filter(
        house__flat_building__in=tenant_buildings, status__in=("submitted", "under_review")
    ).count()
    counts["pending_renewal_count"] = LeaseRenewal.objects.filter(
        lease__house__flat_building__in=lease_buildings, status="requested"
    ).count()
    return counts


def subscription_context(request):
    """Expose request-scoped subscription state without querying public pages."""
    empty = {
        "is_tenant_account": False,
        "current_plan": None,
        "current_subscription": None,
        "entitlements": {},
        "is_trialing": False,
        "trial_days_left": None,
        "is_past_due": False,
        "is_expired": False,
        "is_cancelled": False,
        "is_active": False,
    }
    if not request.user.is_authenticated:
        return empty

    # Subscription billing belongs to property owners/platform staff. Tenant
    # accounts must not receive plan, invoice, trial, or payment state in the
    # shared template context.
    from tennants.services.subscriptions import is_tenant_account
    if is_tenant_account(request.user):
        return {**empty, "is_tenant_account": True}

    from datetime import datetime, timezone as dt_timezone
    from math import ceil
    from tennants.services.features import subscription_for_entitlements

    subscription = getattr(request, "current_subscription", None)
    if subscription is None and not (request.user.is_staff or request.user.is_superuser):
        subscription = subscription_for_entitlements(request.user)
    if subscription is None:
        return {**empty, "entitlements": getattr(request, "entitlements", {})}

    trial_days_left = None
    if subscription.status == "trialing" and subscription.trial_ends_at:
        end = subscription.trial_ends_at
        if end.tzinfo is None:
            end = end.replace(tzinfo=dt_timezone.utc)
        trial_days_left = max(0, ceil((end - datetime.now(dt_timezone.utc)).total_seconds() / 86400))
    return {
        "current_plan": subscription.plan,
        "current_subscription": subscription,
        "entitlements": getattr(request, "entitlements", {}),
        "is_trialing": subscription.status == "trialing",
        "trial_days_left": trial_days_left,
        "is_past_due": subscription.status == "past_due",
        "is_expired": subscription.status == "expired",
        "is_cancelled": subscription.status == "cancelled",
        "is_active": subscription.status == "active",
    }
