from tennants.services.features import ALL_FEATURES, has_feature, subscription_for_entitlements
from tennants.services.subscriptions import is_tenant_account


SUBSCRIPTION_CONTEXT_PREFIXES = (
    "/dashboard/", "/buildings/", "/houses/", "/tenants/", "/payments/",
    "/rent-charges/", "/leases/", "/issues/", "/expenses/", "/reports/",
    "/financials/", "/investment/", "/marketplace/", "/management/",
    "/workers/", "/subscriptions/",
)


class SubscriptionContextMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request_path = request.path_info or request.path
        if request.user.is_authenticated and request_path.startswith(SUBSCRIPTION_CONTEXT_PREFIXES):
            if is_tenant_account(request.user):
                request.current_subscription = None
                request._entitlements = {}
                request.entitlements = {}
                return self.get_response(request)
            if request.user.is_staff or request.user.is_superuser:
                request.current_subscription = None
                request.entitlements = {feature: True for feature in ALL_FEATURES}
                request._entitlements = request.entitlements
            else:
                request.current_subscription = subscription_for_entitlements(request.user)
                request._entitlements = {}
                request.entitlements = {
                    feature: has_feature(request.user, feature, request=request)
                    for feature in ALL_FEATURES
                }
        return self.get_response(request)
