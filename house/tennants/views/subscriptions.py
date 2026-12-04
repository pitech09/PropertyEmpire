from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render

from tennants.models import SubscriptionPlan
from tennants.services.subscriptions import current_subscription, request_plan_change, record_usage


@login_required
def subscription_dashboard(request):
    subscription = current_subscription(request.user)
    plans = SubscriptionPlan.objects.filter(is_active=True)
    usage = None
    if subscription:
        usage = subscription.usage_records.order_by("-period_end").first()
    return render(request, "subscriptions/dashboard.html", {
        "subscription": subscription,
        "plans": plans,
        "usage": usage,
    })


@login_required
def subscription_request_change(request):
    subscription = current_subscription(request.user)
    if not subscription:
        return HttpResponseForbidden("No current subscription is available for this account.")
    if request.method == "POST":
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
def subscription_record_usage(request):
    subscription = current_subscription(request.user)
    if not subscription or request.method != "POST":
        return HttpResponseForbidden("Usage can only be recorded for a current subscription.")
    record_usage(subscription, period_start=date.today().replace(day=1), period_end=date.today())
    messages.success(request, "Current subscription usage recorded.")
    return redirect("subscription_dashboard")
