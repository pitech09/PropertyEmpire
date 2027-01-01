"""Subscription feature entitlements.

Feature flags belong in ``SubscriptionPlan.features`` and should be edited in
admin when a plan changes.  ``FEATURE_MAP`` is a compatibility bridge for
older plans whose JSON has not been populated yet; it accepts the existing
plan categories because this checkout has no plan seed data to verify slugs
against.  JSON is always checked first.

Add a feature by adding a constant, adding its fallback plan categories to
``FEATURE_MAP``, and updating the plan's ``features`` JSON.  Staff and
superusers bypass all checks.  Backend code enforces access; templates may
hide controls later, but they cannot enforce authorization.

Past-due subscriptions remain visible for payment recovery, but do not retain
feature access. Expired and cancelled subscriptions do not either.
"""

from tennants.models import OrganisationMembership, Subscription
from tennants.services.subscriptions import ACTIVE_SUBSCRIPTION_STATUSES, current_subscription


class Feature:
    SMS_RENT_REMINDERS = "sms_rent_reminders"
    TENANT_PORTAL = "tenant_portal"
    MAINTENANCE_WORK_ORDERS = "maintenance_work_orders"
    VENDOR_BIDDING = "vendor_bidding"
    ADVANCED_REPORTING = "advanced_reporting"
    MULTI_STAFF = "multi_staff"
    LEASE_MANAGEMENT = "lease_management"
    MARKETPLACE_PUBLISH = "marketplace_publish"
    INVESTMENT_ANALYTICS = "investment_analytics"

    # Verbose aliases keep the catalogue easy to discover at call sites.
    FEATURE_SMS_RENT_REMINDERS = SMS_RENT_REMINDERS
    FEATURE_TENANT_PORTAL = TENANT_PORTAL
    FEATURE_MAINTENANCE_WORK_ORDERS = MAINTENANCE_WORK_ORDERS
    FEATURE_VENDOR_BIDDING = VENDOR_BIDDING
    FEATURE_ADVANCED_REPORTING = ADVANCED_REPORTING
    FEATURE_MULTI_STAFF = MULTI_STAFF
    FEATURE_LEASE_MANAGEMENT = LEASE_MANAGEMENT
    FEATURE_MARKETPLACE_PUBLISH = MARKETPLACE_PUBLISH
    FEATURE_INVESTMENT_ANALYTICS = INVESTMENT_ANALYTICS


FEATURE_MAP = {
    # Starter: the core rental-management workflow.
    Feature.TENANT_PORTAL: ["starter", "standard", "professional"],
    Feature.MAINTENANCE_WORK_ORDERS: ["starter", "standard", "professional"],
    Feature.LEASE_MANAGEMENT: ["starter", "standard", "professional"],
    # Standard: core workflows plus automation, collaboration, and reporting.
    Feature.SMS_RENT_REMINDERS: ["standard", "professional"],
    Feature.VENDOR_BIDDING: ["standard", "professional"],
    Feature.ADVANCED_REPORTING: ["standard", "professional"],
    Feature.MULTI_STAFF: ["standard", "professional"],
    # Professional: the complete product catalogue.
    Feature.MARKETPLACE_PUBLISH: ["professional"],
    Feature.INVESTMENT_ANALYTICS: ["professional"],
}

ALL_FEATURES = tuple(FEATURE_MAP)

FEATURE_DESCRIPTIONS = {
    Feature.SMS_RENT_REMINDERS: "Send automated rent reminders to tenants.",
    Feature.TENANT_PORTAL: "Give tenants a dedicated portal for their rental account.",
    Feature.MAINTENANCE_WORK_ORDERS: "Coordinate maintenance requests and work orders.",
    Feature.VENDOR_BIDDING: "Collect and compare bids from maintenance vendors.",
    Feature.ADVANCED_REPORTING: "Unlock deeper financial and operational reporting.",
    Feature.MULTI_STAFF: "Work with multiple staff members across your properties.",
    Feature.LEASE_MANAGEMENT: "Create, manage, and track leases in one place.",
    Feature.MARKETPLACE_PUBLISH: "Publish investment opportunities to the marketplace.",
    Feature.INVESTMENT_ANALYTICS: "Understand property performance with investment analytics.",
}


def plan_has_feature(plan, feature_key):
    """Resolve a plan feature using explicit JSON, then the compatibility map."""
    json_value = _json_has_feature(plan.features, feature_key)
    if json_value is not None:
        return json_value
    return plan.slug in FEATURE_MAP.get(feature_key, ()) or plan.category in FEATURE_MAP.get(feature_key, ())


def _json_has_feature(features, feature_key):
    if isinstance(features, dict):
        return bool(features.get(feature_key, False)) if features else None
    if isinstance(features, (list, tuple, set)):
        return feature_key in features if features else None
    return None


def subscription_for_entitlements(user):
    """Return the account subscription used by UI context and entitlement checks.

    Expired and cancelled subscriptions are returned for status presentation;
    ``has_feature`` still denies them because they are outside the active
    entitlement statuses.
    """
    subscription = current_subscription(user)
    if subscription is not None:
        return subscription
    subscription = Subscription.objects.filter(
        subscriber=user, status="past_due"
    ).select_related("plan").order_by("-starts_at", "-created_at").first()
    if subscription is not None:
        return subscription
    organisation_ids = OrganisationMembership.objects.filter(
        user=user, is_active=True
    ).values_list("organisation_id", flat=True)
    subscription = Subscription.objects.filter(
        organisation_id__in=organisation_ids, status="past_due"
    ).select_related("plan").order_by("-starts_at", "-created_at").first()
    if subscription is not None:
        return subscription

    # Keep the latest terminal subscription available to the UI so expired or
    # cancelled accounts receive an upgrade/resubscribe surface.
    subscriptions = Subscription.objects.filter(
        subscriber=user, status__in=("expired", "cancelled")
    ).select_related("plan").order_by("-created_at")
    subscription = subscriptions.first()
    if subscription is not None:
        return subscription
    return Subscription.objects.filter(
        organisation_id__in=organisation_ids, status__in=("expired", "cancelled")
    ).select_related("plan").order_by("-created_at").first()


def has_feature(user, feature_key, request=None):
    """Return whether ``user`` may use ``feature_key`` for this request."""
    cache = getattr(request, "_entitlements", None) if request is not None else None
    if cache is not None and feature_key in cache:
        return cache[feature_key]

    if not user or not user.is_authenticated:
        allowed = False
    elif user.is_staff or user.is_superuser:
        allowed = True
    else:
        subscription = getattr(request, "current_subscription", None) if request is not None else None
        if subscription is None:
            subscription = subscription_for_entitlements(user)
        allowed = bool(subscription and subscription.status in ACTIVE_SUBSCRIPTION_STATUSES)
        if allowed:
            allowed = plan_has_feature(subscription.plan, feature_key)

    if request is not None:
        request._entitlements = cache if cache is not None else {}
        request._entitlements[feature_key] = allowed
        request.entitlements = request._entitlements
    return allowed
