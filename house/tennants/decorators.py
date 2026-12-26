from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.http import HttpResponseRedirect
from django.shortcuts import render, resolve_url
from django.urls import reverse
from django.views import View
from urllib.parse import urlencode

from tennants.services.features import has_feature


def require_feature(feature_key, plan_required_template=None):
    def decorator(view_func):
        @wraps(view_func)
        def wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path(), resolve_url("login"))
            if has_feature(request.user, feature_key, request=request):
                return view_func(request, *args, **kwargs)
            if plan_required_template:
                return render(request, plan_required_template, {
                    "required_feature": feature_key,
                    "current_plan": getattr(getattr(request, "current_subscription", None), "plan", None),
                    "upgrade_url": reverse("subscription_dashboard"),
                })
            return HttpResponseRedirect(
                f"{reverse('subscription_dashboard')}?{urlencode({'locked': feature_key})}"
            )
        return wrapped
    return decorator


class FeatureRequiredMixin(View):
    feature_key = None
    plan_required_template = None

    def dispatch(self, request, *args, **kwargs):
        return require_feature(self.feature_key, self.plan_required_template)(
            super().dispatch
        )(request, *args, **kwargs)
