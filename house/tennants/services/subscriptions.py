from datetime import date

from django.db.models import Count

from tennants.models import MarketplaceListing, Subscription, SubscriptionChangeRequest, SubscriptionUsage
from tennants.services.property_access import accessible_buildings


def current_subscription(user):
    subscriptions = Subscription.objects.filter(subscriber=user).select_related("plan")
    return next((subscription for subscription in subscriptions if subscription.is_current), None)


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
