from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import AnonymousUser, User
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone
from django.http import HttpResponse

from tennants.context_processors import subscription_context
from tennants.decorators import require_feature
from tennants.middleware import SubscriptionContextMiddleware
from tennants.models import FlatBuilding, Organisation, OrganisationMembership, PropertyOwnership, Subscription, SubscriptionPlan
from tennants.services.features import Feature, FEATURE_MAP, has_feature


class FeatureEntitlementTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.user = User.objects.create_user(username="owner", password="pass")
        self.plan = SubscriptionPlan.objects.create(
            name="Professional", slug="professional", category="professional", features=[]
        )

    def subscription(self, status="active", features=None, **kwargs):
        plan = self.plan
        if features is not None:
            plan.features = features
            plan.save(update_fields=["features"])
        return Subscription.objects.create(
            plan=plan, subscriber=self.user, status=status,
            starts_at=timezone.now() - timedelta(days=1),
            ends_at=timezone.now() + timedelta(days=30), **kwargs
        )

    def request(self, path="/dashboard/"):
        request = self.factory.get(path)
        request.user = self.user
        return request

    def test_staff_bypasses_feature_without_subscription(self):
        self.user.is_staff = True
        self.user.save(update_fields=["is_staff"])
        self.assertTrue(has_feature(self.user, Feature.INVESTMENT_ANALYTICS))

    def test_json_features_are_source_of_truth(self):
        self.subscription(features=[Feature.INVESTMENT_ANALYTICS])
        self.assertTrue(has_feature(self.user, Feature.INVESTMENT_ANALYTICS))

    def test_feature_map_is_fallback(self):
        self.subscription()
        self.assertIn("professional", FEATURE_MAP[Feature.ADVANCED_REPORTING])
        self.assertTrue(has_feature(self.user, Feature.ADVANCED_REPORTING))

    def test_expired_and_cancelled_have_no_features(self):
        for status in ("expired", "cancelled"):
            self.subscription(status=status, features=[Feature.TENANT_PORTAL])
            self.assertFalse(has_feature(self.user, Feature.TENANT_PORTAL))
            Subscription.objects.all().delete()

    def test_trialing_is_entitled_when_json_or_map_allows_it(self):
        self.subscription(status="trialing", features=[Feature.TENANT_PORTAL])
        self.assertTrue(has_feature(self.user, Feature.TENANT_PORTAL))

    def test_past_due_is_not_entitled_after_trial_or_paid_period_ends(self):
        self.subscription(status="past_due", features=[Feature.TENANT_PORTAL])
        self.assertFalse(has_feature(self.user, Feature.TENANT_PORTAL))

    def test_decorator_redirects_missing_feature(self):
        self.plan.category = "individual"
        self.plan.save(update_fields=["category"])
        self.subscription(features=[])
        @require_feature(Feature.INVESTMENT_ANALYTICS)
        def view(request):
            return HttpResponse("ok")
        response = view(self.request())
        self.assertEqual(response.status_code, 302)
        self.assertIn("locked=investment_analytics", response.url)

    def test_decorator_allows_staff_and_redirects_anonymous(self):
        @require_feature(Feature.INVESTMENT_ANALYTICS)
        def view(request):
            return HttpResponse("ok")
        staff = User.objects.create_user(username="staff", is_staff=True)
        staff_request = self.factory.get("/dashboard/")
        staff_request.user = staff
        self.assertEqual(view(staff_request).status_code, 200)
        anonymous_request = self.factory.get("/dashboard/")
        anonymous_request.user = AnonymousUser()
        self.assertEqual(view(anonymous_request).status_code, 302)
        self.assertIn("login", anonymous_request and view(anonymous_request).url)

    def test_middleware_attaches_only_to_private_prefixes(self):
        request = self.request()
        response = SubscriptionContextMiddleware(lambda request: HttpResponse("ok"))(request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(request.current_subscription, None)
        public_request = self.request("/")
        SubscriptionContextMiddleware(lambda request: HttpResponse("ok"))(public_request)
        self.assertFalse(hasattr(public_request, "entitlements"))

    def test_context_processor_reports_trial_and_past_due_state(self):
        subscription = self.subscription(status="trialing", features=[Feature.TENANT_PORTAL], trial_ends_at=timezone.now() + timedelta(days=2))
        request = self.request()
        request.current_subscription = subscription
        request.entitlements = {Feature.TENANT_PORTAL: True}
        context = subscription_context(request)
        self.assertTrue(context["is_trialing"])
        self.assertGreaterEqual(context["trial_days_left"], 1)
        subscription.status = "past_due"
        subscription.save(update_fields=["status", "updated_at"])
        request.current_subscription = subscription
        self.assertTrue(subscription_context(request)["is_past_due"])

    def test_building_limit_redirects_before_creation(self):
        self.plan.property_limit = 1
        self.plan.save(update_fields=["property_limit"])
        Subscription.objects.create(
            plan=self.plan, subscriber=self.user, status="active",
            starts_at=timezone.now() - timedelta(days=1), ends_at=timezone.now() + timedelta(days=30)
        )
        building = FlatBuilding.objects.create(user=self.user, building_name="Existing", address="Maseru")
        PropertyOwnership.objects.create(building=building, owner_user=self.user)
        request = self.factory.post(reverse("building_add"), {
            "building_name": "Blocked", "address": "Maseru", "number_of_houses": 1,
        })
        request.user = self.user
        from tennants.views.web import BuildingCreateViewWeb
        response = BuildingCreateViewWeb.as_view()(request)
        self.assertEqual(response.status_code, 302)
        self.assertIn("limit=properties", response.url)
