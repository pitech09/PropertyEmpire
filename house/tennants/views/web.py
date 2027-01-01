from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from rest_framework.views import APIView
from rest_framework.decorators import api_view
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework import serializers, generics
from rest_framework.filters import OrderingFilter
from django_filters.rest_framework import DjangoFilterBackend
from tennants.models import (Tenant, House, HouseImage, Payment, FlatBuilding, RentCharge,
                             Issue, PaymentRequest, LandlordProfile, PropertyOwnership, MaintenanceBid,
                             SubscriptionPlan, SubscriptionPayment)
from tennants.serializers import (TenantSerializer, HouseSerializer, PaymentSerializer,
                          FlatBuildingSerializer, RegisterAdminSerializer, AdminLoginSerializer, ForgotPasswordSerializer)
import logging
import requests
from django.conf import settings
from django.http import JsonResponse, HttpResponseRedirect
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django.contrib.auth import authenticate, login
from rest_framework.permissions import IsAuthenticated, AllowAny
from django.core.cache import cache
from django.db.models import Count, Sum, F, Q, Value, ExpressionWrapper, DecimalField, IntegerField, Exists, OuterRef, Prefetch
from django.db.models.functions import Coalesce, Greatest
from django.core.exceptions import ValidationError
from rest_framework.decorators import permission_classes

from django.contrib.auth.models import User
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status, permissions
from rest_framework.exceptions import PermissionDenied, NotFound
from rest_framework_simplejwt.tokens import RefreshToken
import hashlib
import json
import logging
from urllib.parse import quote
from tennants.forms import RegistrationForm, HouseImageForm
from django.shortcuts import render, redirect
from django.db import IntegrityError, transaction

from django.views.generic import ListView, CreateView, UpdateView, DeleteView, DetailView
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.decorators import login_required
from django.urls import reverse, reverse_lazy
from django.contrib import messages
from django.shortcuts import render
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.db.models import Sum
from django.http import HttpResponseForbidden
from tennants.services.sms import TwilioNotificationService
from tennants.services.tenant_accounts import create_tenant_login_user, send_tenant_credentials_sms
from tennants.decorators import FeatureRequiredMixin, require_feature
from tennants.services.features import ALL_FEATURES, FEATURE_DESCRIPTIONS, Feature, plan_has_feature, subscription_for_entitlements
from tennants.services.subscriptions import current_subscription, is_tenant_account, within_plan_limits

def _set_landlord_contact(house, profile):
    phone = str(profile.phone) if profile and profile.phone else ""
    phone_digits = "".join(character for character in phone if character.isdigit())
    building = getattr(house, "flat_building", house)
    house_number = getattr(house, "house_number", None)
    property_name = f"House {house_number} at {building.building_name}" if house_number else building.building_name
    inquiry_message = (
        f"Hello, I am interested in {property_name}. "
        "Please share more details. From a potential tenant via PropertyEmpire."
    )
    house.landlord_phone = phone
    house.landlord_whatsapp_url = (
        f"https://wa.me/{phone_digits}?text={quote(inquiry_message)}"
        if phone_digits else ""
    )
from tennants.services.payment_requests import (
    notify_tenant_issue_status,
    notify_tenant_payment_request_status,
    approve_payment_request as service_approve_payment_request,
    reject_payment_request as service_reject_payment_request,
)
from decimal import Decimal
from tennants.services.property_access import accessible_buildings, ensure_role




logger = logging.getLogger(__name__)


def _money(value):
    return value or Decimal("0.00")


def _safe_next_url(request, candidate, fallback="payment_request_list"):
    if candidate and url_has_allowed_host_and_scheme(
        candidate, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return candidate
    return fallback


def _landlord_financials(user):
    from tennants.models import Expense
    buildings = accessible_buildings(user, "finance")
    payments = Payment.objects.filter(tenant__house__flat_building__in=buildings)
    charges = RentCharge.objects.filter(
        tenant__house__flat_building__in=buildings
    ).select_related("tenant", "tenant__house")
    active_tenants = Tenant.objects.filter(
        house__flat_building__in=buildings, is_active=True, house__isnull=False
    )
    houses = House.objects.filter(flat_building__in=buildings)

    # Income
    total_collected = _money(payments.aggregate(total=Sum("amount"))["total"])
    total_billed = _money(charges.aggregate(total=Sum("amount_due"))["total"])

    # Outstanding computed in SQL (avoids the N+1 from RentCharge.total_paid)
    # and clamped at zero so overpayments don't mask arrears on other charges.
    zero = Value(Decimal("0.00"), output_field=DecimalField(max_digits=10, decimal_places=2))
    charges = charges.annotate(
        paid_total=Coalesce(Sum("payments__amount"), zero),
        outstanding_balance=ExpressionWrapper(
            Greatest(F("amount_due") - Coalesce(Sum("payments__amount"), zero), zero),
            output_field=DecimalField(max_digits=10, decimal_places=2),
        ),
    )
    total_outstanding = _money(charges.aggregate(total=Sum("outstanding_balance"))["total"])
    expected_monthly_rent = sum((tenant.rent for tenant in active_tenants), Decimal("0.00"))
    collection_rate = round((total_collected / total_billed * 100), 1) if total_billed else 0

    # Expenses
    expense_scope = (
        Q(user=user)
        | Q(flat_building__in=buildings)
        | Q(house__flat_building__in=buildings)
        | Q(tenant__house__flat_building__in=buildings)
    )
    total_expenses = _money(Expense.objects.filter(expense_scope).aggregate(total=Sum("amount"))["total"])
    unrecovered_expenses = _money(
        Expense.objects.filter(expense_scope, is_recoverable=True, is_recovered=False)
        .aggregate(total=Sum("amount"))["total"]
    )
    effective_expenses = total_expenses - unrecovered_expenses
    net_income = total_collected - effective_expenses

    # Platform fees. The subscription is a monthly cost, so the "net after
    # fees" figure is computed against the current month's collections rather
    # than all-time collections (which would understate fees for any landlord
    # with more than one month of history).
    platform_fee = total_collected * settings.PLATFORM_TRANSACTION_FEE_RATE
    now = timezone.now()
    collected_this_month = _money(
        payments.filter(paid_at__year=now.year, paid_at__month=now.month)
        .aggregate(total=Sum("amount"))["total"]
    )
    platform_fee_this_month = collected_this_month * settings.PLATFORM_TRANSACTION_FEE_RATE

    # Security deposits held — only for houses with active tenants
    # (a vacant house's deposit has been refunded and must not be counted)
    occupied_houses = houses.filter(tenants__is_active=True).distinct()
    total_deposits_held = _money(
        occupied_houses.aggregate(total=Sum("deposit_amount"))["total"]
    )

    # Pending
    pending_payment_requests = PaymentRequest.objects.filter(
        tenant__house__flat_building__in=buildings, status="pending"
    ).count()
    pending_recoverable_count = Expense.objects.filter(
        expense_scope, is_recoverable=True, is_recovered=False
    ).count()

    return {
        # Income
        "total_collected": total_collected,
        "total_billed": total_billed,
        "total_outstanding": total_outstanding,
        "expected_monthly_rent": expected_monthly_rent,
        "collection_rate": collection_rate,
        # Expenses
        "total_expenses": total_expenses,
        "unrecovered_expenses": unrecovered_expenses,
        "net_income": net_income,
        # Deposits
        "total_deposits_held": total_deposits_held,
        "deposit_count": occupied_houses.filter(deposit_amount__gt=0).count(),
        # Platform
        "platform_fee": platform_fee,
        "collected_this_month": collected_this_month,
        "platform_fee_this_month": platform_fee_this_month,
        "net_after_fees_platform": collected_this_month - platform_fee_this_month,
        # Pending
        "pending_recoverable_count": pending_recoverable_count,
        "pending_payment_requests": pending_payment_requests,
        # Counts
        "payment_count": payments.count(),
        "tenant_count": active_tenants.count(),
        "active_tenant_count": active_tenants.count(),
        "house_count": houses.count(),
    }


def _landlord_building_financials(user):
    rows = []
    buildings = accessible_buildings(user, "finance").prefetch_related("houses")
    from tennants.models import Expense
    from django.db.models import Sum, Q

    for building in buildings:
        payments = Payment.objects.filter(tenant__house__flat_building=building)
        zero = Value(Decimal("0.00"), output_field=DecimalField(max_digits=10, decimal_places=2))
        charges = RentCharge.objects.filter(tenant__house__flat_building=building).annotate(
            outstanding_balance=ExpressionWrapper(
                Greatest(F("amount_due") - Coalesce(Sum("payments__amount"), zero), zero),
                output_field=DecimalField(max_digits=10, decimal_places=2),
            ),
        )
        active_tenants = Tenant.objects.filter(house__flat_building=building, is_active=True)
        collected = _money(payments.aggregate(total=Sum("amount"))["total"])
        billed = _money(charges.aggregate(total=Sum("amount_due"))["total"])
        outstanding = _money(charges.aggregate(total=Sum("outstanding_balance"))["total"])
        expected_rent = sum((tenant.rent for tenant in active_tenants), Decimal("0.00"))

        # Expense tracking per building (consistent with the top-level logic:
        # only expenses that will NOT be recovered reduce net income).
        # Expenses can be attached to the building directly, to a house in the
        # building, or to a tenant of the building — all three count here so
        # building rows reconcile with the top-level totals.
        expense_scope = Q(flat_building=building) | Q(house__flat_building=building) | Q(tenant__house__flat_building=building)
        total_expenses = _money(
            Expense.objects.filter(expense_scope).aggregate(total=Sum("amount"))["total"]
        )
        unrecovered_expenses = _money(
            Expense.objects.filter(expense_scope, is_recoverable=True, is_recovered=False)
            .aggregate(total=Sum("amount"))["total"]
        )
        net_income = collected - (total_expenses - unrecovered_expenses)

        rows.append({
            "building": building,
            "collected": collected,
            "billed": billed,
            "outstanding": outstanding,
            "expected_rent": expected_rent,
            "expenses": total_expenses,
            "net_income": net_income,
            "active_tenants": active_tenants.count(),
            "occupancy": building.how_many_occupied,
        })

    return rows


# this views are for returning html pages
# ============================================================================
# WEB TEMPLATE VIEWS (for normal users in browser)
# ============================================================================

def _landing_search_results(search_query):
    houses = House.objects.select_related("flat_building").annotate(
        has_active_tenant=Exists(
            Tenant.objects.filter(house=OuterRef("pk"), is_active=True)
        )
    )

    if search_query:
        status_terms = {
            "available": Q(occupation=False, has_active_tenant=False),
            "vacant": Q(occupation=False, has_active_tenant=False),
            "open": Q(occupation=False, has_active_tenant=False),
            "occupied": Q(occupation=True) | Q(has_active_tenant=True),
            "rented": Q(occupation=True) | Q(has_active_tenant=True),
            "unavailable": Q(occupation=True) | Q(has_active_tenant=True),
        }
        for term in search_query.lower().split():
            if term in status_terms:
                houses = houses.filter(status_terms[term])
            else:
                houses = houses.filter(
                    Q(flat_building__building_name__icontains=term)
                    | Q(flat_building__address__icontains=term)
                    | Q(house_number__icontains=term)
                    | Q(house_size__icontains=term)
                )
    matching_building_ids = houses.values_list("flat_building_id", flat=True).distinct()
    # Public cards only render gallery images for available homes. Avoid
    # loading image rows for occupied homes into the response payload.
    available_images = HouseImage.objects.filter(
        house__occupation=False
    ).exclude(house__tenants__is_active=True)
    buildings = FlatBuilding.objects.filter(pk__in=matching_building_ids).prefetch_related(
        Prefetch(
            "houses",
            queryset=House.objects.prefetch_related(
                Prefetch("images", queryset=available_images)
            ).annotate(
                has_active_tenant=Exists(
                    Tenant.objects.filter(house=OuterRef("pk"), is_active=True)
                )
            ).order_by("house_number"),
            to_attr="public_houses",
        )
    ).order_by("building_name")[:50]

    results = list(buildings)
    owner_ids = {
        owner_id
        for building in results
        for owner_id in [building.user_id, *(house.user_id for house in building.public_houses)]
        if owner_id
    }
    profiles = LandlordProfile.objects.filter(user_id__in=owner_ids).in_bulk(field_name="user_id")
    for building in results:
        building.total_property_houses = len(building.public_houses)
        building.occupied_property_houses = sum(
            1 for house in building.public_houses
            if house.occupation or house.has_active_tenant
        )
        building.available_property_houses = (
            building.total_property_houses - building.occupied_property_houses
        )
        building.available_houses = [
            house for house in building.public_houses
            if not house.occupation and not house.has_active_tenant
        ]
        owner_id = building.user_id or next(
            (house.user_id for house in building.public_houses if house.user_id),
            None,
        )
        _set_landlord_contact(building, profiles.get(owner_id))
    return results


# landing page
def landing_page(request):
    """Render the public landing page and searchable rental listings."""
    search_query = request.GET.get("q", "").strip()
    search_results = _landing_search_results(search_query)

    return render(request, "landing.html", {
        "search_query": search_query,
        "search_results": search_results,
        "platform_fee_percent": settings.PLATFORM_TRANSACTION_FEE_RATE * 100,
    })


def public_pricing(request):
    if request.user.is_authenticated and is_tenant_account(request.user):
        return redirect("landing")
    plans = list(SubscriptionPlan.objects.filter(is_active=True).order_by("price", "name"))
    feature_matrix = [
        {
            "key": feature_key,
            "name": feature_key.replace("_", " ").title(),
            "description": FEATURE_DESCRIPTIONS.get(feature_key, "Included in selected plans."),
            "plans": {plan.pk: plan_has_feature(plan, feature_key) for plan in plans},
        }
        for feature_key in ALL_FEATURES
    ]
    for feature in feature_matrix:
        feature["plan_values"] = [feature["plans"][plan.pk] for plan in plans]
    pricing_plans = [
        {
            "plan": plan,
            "features": [feature["plans"][plan.pk] and feature["name"] for feature in feature_matrix if feature["plans"][plan.pk]],
        }
        for plan in plans
    ]
    current = subscription_for_entitlements(request.user) if request.user.is_authenticated else None
    return render(request, "pricing.html", {
        "plans": plans,
        "pricing_plans": pricing_plans,
        "feature_matrix": feature_matrix,
        "current_plan": current.plan if current else None,
    })


def public_marketplace(request):
    """Public rental marketplace with available homes and landlord contacts."""
    search_query = request.GET.get("q", "").strip()
    size_query = request.GET.get("size", "").strip()
    min_rent = request.GET.get("min_rent", "").strip()
    max_rent = request.GET.get("max_rent", "").strip()
    buildings = _landing_search_results(search_query)
    homes = []

    try:
        min_rent_value = Decimal(min_rent) if min_rent else None
    except (TypeError, ValueError):
        min_rent_value = None
    try:
        max_rent_value = Decimal(max_rent) if max_rent else None
    except (TypeError, ValueError):
        max_rent_value = None

    for building in buildings:
        for house in building.available_houses:
            if size_query and size_query.lower() not in house.house_size.lower():
                continue
            if min_rent_value is not None and house.house_rent_amount < min_rent_value:
                continue
            if max_rent_value is not None and house.house_rent_amount > max_rent_value:
                continue
            house.marketplace_building = building
            homes.append(house)

    return render(request, "marketplace/public_rentals.html", {
        "homes": homes,
        "search_query": search_query,
        "size_query": size_query,
        "min_rent": min_rent,
        "max_rent": max_rent,
        "result_count": len(homes),
    })

# view to change passowrd for normal users
class ForgotPasswordViewWeb(APIView):
    permission_classes = [AllowAny]
    
    def post(self, request):
        serializer = ForgotPasswordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        
        

# Dashboard
@login_required
def dashboard(request):
    """Main dashboard showing summary stats"""
    occupied_count = Count(
        "houses",
        filter=Q(houses__occupation=True),
        distinct=True,
    )
    buildings = accessible_buildings(request.user).annotate(
        occupied_house_count=occupied_count,
        vacant_house_count=ExpressionWrapper(
            F("number_of_houses") - occupied_count,
            output_field=IntegerField(),
        ),
    )
    total_houses = House.objects.filter(flat_building__in=buildings).count()
    occupied_houses = House.objects.filter(flat_building__in=buildings, occupation=True).count()
    active_tenants = Tenant.objects.filter(house__flat_building__in=buildings, is_active=True).count()
    
    # Recent payments (last 5) — scoped via the tenant/house chain so payments
    # saved without a `user` are still attributed to the right landlord.
    recent_payments = Payment.objects.filter(
        tenant__house__flat_building__in=buildings
    ).select_related("tenant", "rent_charge").order_by('-paid_at')[:5]

    zero_amount = Value(Decimal("0.00"), output_field=DecimalField(max_digits=10, decimal_places=2))
    unpaid_charges = RentCharge.objects.filter(
        tenant__house__flat_building__in=buildings
    ).select_related("tenant", "tenant__house").annotate(
        paid_total=Coalesce(Sum("payments__amount"), zero_amount),
        outstanding_balance=ExpressionWrapper(
            F("amount_due") - Coalesce(Sum("payments__amount"), zero_amount),
            output_field=DecimalField(max_digits=10, decimal_places=2),
        ),
    ).filter(outstanding_balance__gt=0).order_by("-year", "-month")[:5]

    recent_issues = Issue.objects.filter(
        tenant__house__flat_building__in=buildings
    ).select_related(
        "tenant",
        "tenant__house",
        "tenant__house__flat_building",
    ).annotate(bid_count=Count("bids")).order_by("-created_at")[:5]

    recent_payment_requests = PaymentRequest.objects.filter(
        tenant__house__flat_building__in=buildings
    ).select_related(
        "tenant",
        "tenant__house",
        "rent_charge",
    ).order_by("-created_at")[:5]
    pending_payment_requests = PaymentRequest.objects.filter(
        tenant__house__flat_building__in=buildings,
        status="pending",
    ).count()

    pending_issues = Issue.objects.filter(
        tenant__house__flat_building__in=buildings,
        status="pending",
    ).count()
    in_progress_issues = Issue.objects.filter(
        tenant__house__flat_building__in=buildings,
        status="in_progress",
    ).count()
    resolved_issues = Issue.objects.filter(
        tenant__house__flat_building__in=buildings,
        status="resolved",
    ).count()
    
    # Calculate percentage of occupied houses (avoid division by zero)
    if total_houses:
        percent_occupied = round((occupied_houses / total_houses) * 100, 2)
    else:
        percent_occupied = 0.0
    
    context = {
        'buildings': buildings,
        'total_houses': total_houses,
        'occupied_houses': occupied_houses,
        'vacant_houses': total_houses - occupied_houses,
        'active_tenants': active_tenants,
        'recent_payments': recent_payments,
        'unpaid_charges': unpaid_charges,
        'recent_issues': recent_issues,
        'recent_payment_requests': recent_payment_requests,
        'pending_issues': pending_issues,
        'in_progress_issues': in_progress_issues,
        'resolved_issues': resolved_issues,
        'pending_payment_requests': pending_payment_requests,
        'percent_occupied': percent_occupied,
    }
    return render(request, 'dashboard.html', context)


@require_feature(Feature.ADVANCED_REPORTING)
@login_required
def reports(request):
    """Reports hub: financial, occupancy, payment, maintenance, tenant."""
    from datetime import datetime
    from django.db.models.functions import TruncMonth
    from django.db.models import Count

    if Tenant.objects.filter(user=request.user).exists():
        return HttpResponseForbidden()

    user = request.user
    report_type = request.GET.get('type', 'financial')
    months_back = int(request.GET.get('months', '6'))
    months_back = max(1, min(months_back, 24))

    now = timezone.now()
    start_date = now - timezone.timedelta(days=30 * months_back)

    # --- Financial report ---
    financials = _landlord_financials(user)
    buildings = accessible_buildings(user, "finance").prefetch_related('houses')
    payments = Payment.objects.filter(
        tenant__house__flat_building__in=buildings, paid_at__gte=start_date
    ).select_related('tenant', 'tenant__house', 'rent_charge').order_by('-paid_at')
    charges = RentCharge.objects.filter(
        tenant__house__flat_building__in=buildings
    ).select_related('tenant', 'tenant__house').order_by('-year', '-month')

    # --- Occupancy report ---
    total_houses = House.objects.filter(flat_building__in=buildings).count()
    occupied_houses = House.objects.filter(flat_building__in=buildings, occupation=True).count()
    vacant_houses = total_houses - occupied_houses
    occupancy_pct = round((occupied_houses / total_houses) * 100, 1) if total_houses else 0

    # --- Payment report (monthly buckets) ---
    monthly_payments = (
        Payment.objects
        .filter(tenant__house__flat_building__in=buildings, paid_at__gte=start_date)
        .annotate(month=TruncMonth('paid_at'))
        .values('month')
        .annotate(total=Sum('amount'), count=Count('id'))
        .order_by('month')
    )
    monthly_outstanding = (
        RentCharge.objects
        .filter(tenant__house__flat_building__in=buildings, year__gte=start_date.year)
        .values('year', 'month')
        .annotate(billed=Sum('amount_due'))
        .order_by('year', 'month')
    )

    # --- Maintenance report ---
    issues_qs = Issue.objects.filter(tenant__house__flat_building__in=buildings)
    issues_pending = issues_qs.filter(status='pending').count()
    issues_inprogress = issues_qs.filter(status='in_progress').count()
    issues_approved = issues_qs.filter(status='approved').count()
    issues_resolved = issues_qs.filter(status='resolved').count()
    recent_issues = issues_qs.select_related('tenant', 'tenant__house').order_by('-created_at')[:20]

    # --- Tenant report ---
    tenants_all = Tenant.objects.filter(
        house__flat_building__in=buildings
    ).select_related('house', 'house__flat_building')
    tenants_active = tenants_all.filter(is_active=True)
    tenants_inactive = tenants_all.filter(is_active=False)
    tenants_with_balance = []
    for t in tenants_active:
        b = sum(c.balance for c in RentCharge.objects.filter(tenant=t))
        if b > 0:
            tenants_with_balance.append({'tenant': t, 'balance': b})
    tenants_with_balance.sort(key=lambda x: x['balance'], reverse=True)

    context = {
        'report_type': report_type,
        'months_back': months_back,
        'start_date': start_date,
        'end_date': now,
        'buildings_count': buildings.count(),

        # Financial
        'financials': financials,
        'payments': payments[:50],
        'charges': charges[:50],

        # Occupancy
        'buildings': buildings,
        'total_houses': total_houses,
        'occupied_houses': occupied_houses,
        'vacant_houses': vacant_houses,
        'occupancy_pct': occupancy_pct,

        # Monthly series
        'monthly_payments': list(monthly_payments),
        'monthly_outstanding': list(monthly_outstanding),

        # Maintenance
        'issues_pending': issues_pending,
        'issues_inprogress': issues_inprogress,
        'issues_approved': issues_approved,
        'issues_resolved': issues_resolved,
        'recent_issues': recent_issues,

        # Tenants
        'tenants_active_count': tenants_active.count(),
        'tenants_inactive_count': tenants_inactive.count(),
        'tenants_with_balance': tenants_with_balance[:20],
    }
    return render(request, 'reports.html', context)


@require_feature(Feature.ADVANCED_REPORTING)
@login_required
def export_payments_csv(request):
    """Export payments to CSV for the current landlord."""
    import csv
    from django.http import HttpResponse

    if Tenant.objects.filter(user=request.user).exists():
        return HttpResponseForbidden()

    payments = Payment.objects.filter(
        tenant__house__flat_building__in=accessible_buildings(request.user, "finance")
    ).select_related('tenant', 'tenant__house', 'rent_charge').order_by('-paid_at')

    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="payments_export.csv"'
    writer = csv.writer(response)
    writer.writerow(['Date', 'Tenant', 'House', 'Rent Period', 'Amount (M)', 'Method', 'Reference'])
    for p in payments:
        writer.writerow([
            p.paid_at.strftime('%Y-%m-%d %H:%M'),
            p.tenant.full_name,
            p.tenant.house.house_number if p.tenant.house else '-',
            f"{p.rent_charge.get_month_display()} {p.rent_charge.year}" if p.rent_charge else '-',
            p.amount,
            p.get_payment_method_display(),
            p.payment_reference or '-',
        ])
    return response


@require_feature(Feature.ADVANCED_REPORTING)
@login_required
def export_tenants_csv(request):
    """Export tenants to CSV for the current landlord."""
    import csv
    from django.http import HttpResponse

    if Tenant.objects.filter(user=request.user).exists():
        return HttpResponseForbidden()

    tenants = Tenant.objects.filter(
        house__flat_building__in=accessible_buildings(request.user, "tenants")
    ).select_related('house', 'house__flat_building').order_by('full_name')

    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="tenants_export.csv"'
    writer = csv.writer(response)
    writer.writerow(['Name', 'Phone', 'Email', 'ID Number', 'House', 'Building', 'Status', 'Rent Due Date'])
    for t in tenants:
        writer.writerow([
            t.full_name,
            t.phone or '-',
            t.email or '-',
            t.id_number or '-',
            t.house.house_number if t.house else '-',
            t.house.flat_building.building_name if t.house and t.house.flat_building else '-',
            'Active' if t.is_active else 'Inactive',
            t.rent_due_date.strftime('%Y-%m-%d') if t.rent_due_date else '-',
        ])
    return response


@login_required
def landlord_financial_dashboard(request):

    if Tenant.objects.filter(user=request.user).exists():
        return HttpResponseForbidden()

    financials = _landlord_financials(request.user)
    recent_payments = Payment.objects.filter(
        tenant__house__flat_building__in=accessible_buildings(request.user, "finance")
    ).select_related("tenant", "tenant__house", "rent_charge").order_by("-paid_at")[:10]

    # Unpaid charges filtered in SQL (annotated balance) instead of evaluating
    # the per-instance `balance` property, which ran 2 queries per charge.
    unpaid_charges = (
        RentCharge.objects.filter(tenant__house__flat_building__in=accessible_buildings(request.user, "finance"))
        .select_related("tenant", "tenant__house")
        .annotate(
            paid_total=Coalesce(
                Sum("payments__amount"),
                Value(Decimal("0.00")),
                output_field=DecimalField(max_digits=10, decimal_places=2),
            ),
            balance_annot=ExpressionWrapper(
                F("amount_due") - Coalesce(
                    Sum("payments__amount"),
                    Value(Decimal("0.00")),
                    output_field=DecimalField(max_digits=10, decimal_places=2),
                ),
                output_field=DecimalField(max_digits=10, decimal_places=2),
            ),
        )
        .filter(amount_due__gt=F("paid_total"))
        .order_by("-year", "-month")[:10]
    )

    context = {
        **financials,
        "transaction_fee_rate": settings.PLATFORM_TRANSACTION_FEE_RATE,
        "transaction_fee_rate_percent": settings.PLATFORM_TRANSACTION_FEE_RATE * 100,
        "building_financials": _landlord_building_financials(request.user),
        "recent_payments": recent_payments,
        "unpaid_charges": unpaid_charges,
    }
    return render(request, "financials/landlord_dashboard.html", context)


@login_required
def owner_dashboard(request):
    if not (request.user.is_staff or request.user.is_superuser):
        return HttpResponseForbidden()

    landlords = User.objects.filter(
        is_staff=False,
        is_superuser=False,
        tenant__isnull=True,
    ).distinct().order_by("username")
    landlord_page = Paginator(landlords, 5).get_page(request.GET.get("page"))
    landlord_rows = []

    # Resolve the relationship counts for the visible page in grouped queries.
    # Doing these inside the row loop caused one count query per landlord (the
    # last production timeout was on the maintenance Issue count).
    landlord_ids = [landlord.id for landlord in landlord_page.object_list]

    def grouped_count(queryset, group_by):
        return {
            row[group_by]: row["count"]
            for row in queryset.values(group_by).annotate(count=Count("id"))
        }

    buildings_by_landlord = grouped_count(
        FlatBuilding.objects.filter(user_id__in=landlord_ids), "user_id"
    )
    houses_by_landlord = grouped_count(
        House.objects.filter(user_id__in=landlord_ids), "user_id"
    )
    occupied_houses_by_landlord = grouped_count(
        House.objects.filter(user_id__in=landlord_ids, occupation=True), "user_id"
    )
    tenants_by_landlord = grouped_count(
        Tenant.objects.filter(house__user_id__in=landlord_ids, is_active=True),
        "house__user_id",
    )
    payment_requests_by_landlord = grouped_count(
        PaymentRequest.objects.filter(tenant__house__user_id__in=landlord_ids),
        "tenant__house__user_id",
    )
    maintenance_by_landlord = grouped_count(
        Issue.objects.filter(tenant__house__user_id__in=landlord_ids),
        "tenant__house__user_id",
    )

    # Do not build a complete financial report for every landlord in one web
    # request. That created an N-query fan-out and caused Render/Gunicorn to
    # kill the worker while the first aggregate was still running. The table
    # is paginated, while these headline totals are calculated once globally.
    for landlord in landlord_page.object_list:
        financials = _landlord_financials(landlord)
        landlord_rows.append({
            "landlord": landlord,
            **financials,
            "buildings": buildings_by_landlord.get(landlord.id, 0),
            "houses": houses_by_landlord.get(landlord.id, 0),
            "occupied_houses": occupied_houses_by_landlord.get(landlord.id, 0),
            "tenant_count": tenants_by_landlord.get(landlord.id, 0),
            "payment_requests": payment_requests_by_landlord.get(landlord.id, 0),
            "maintenance_reports": maintenance_by_landlord.get(landlord.id, 0),
        })

    total_collected = _money(Payment.objects.aggregate(total=Sum("amount"))["total"])
    platform_transaction_revenue = total_collected * settings.PLATFORM_TRANSACTION_FEE_RATE
    zero = Value(Decimal("0.00"), output_field=DecimalField(max_digits=10, decimal_places=2))
    total_outstanding = _money(
        RentCharge.objects.annotate(
            paid_total=Coalesce(Sum("payments__amount"), zero),
            outstanding_balance=Greatest(F("amount_due") - Coalesce(Sum("payments__amount"), zero), zero),
        ).aggregate(total=Sum("outstanding_balance"))["total"]
    )

    total_houses = House.objects.count()
    occupied_houses = House.objects.filter(occupation=True).count()
    occupancy_rate = round((occupied_houses / total_houses) * 100, 2) if total_houses else 0

    context = {
        "landlord_rows": landlord_rows,
        "landlord_count": landlord_page.paginator.count,
        "landlord_page": landlord_page,
        "building_count": FlatBuilding.objects.count(),
        "house_count": total_houses,
        "occupied_houses": occupied_houses,
        "vacant_houses": total_houses - occupied_houses,
        "tenant_count": Tenant.objects.count(),
        "active_tenant_count": Tenant.objects.filter(is_active=True).count(),
        "occupancy_rate": occupancy_rate,
        "payment_count": Payment.objects.count(),
        "payment_request_count": PaymentRequest.objects.count(),
        "pending_payment_request_count": PaymentRequest.objects.filter(status="pending").count(),
        "maintenance_report_count": Issue.objects.count(),
        "pending_maintenance_count": Issue.objects.filter(status="pending").count(),
        "approved_maintenance_count": Issue.objects.filter(status="approved").count(),
        "pending_subscription_payment_count": SubscriptionPayment.objects.filter(
            status="pending_verification"
        ).count(),
        # Rental (houses) totals
        "total_collected": total_collected,
        "total_outstanding": total_outstanding,
        # Rental platform revenue split
        "rental_transaction_revenue": platform_transaction_revenue,
        "platform_transaction_revenue": platform_transaction_revenue,
        "total_platform_revenue": platform_transaction_revenue,
        "transaction_fee_rate": settings.PLATFORM_TRANSACTION_FEE_RATE,
        "recent_payments": Payment.objects.select_related(
            "tenant",
            "tenant__house",
            "tenant__house__user",
            "rent_charge",
        ).order_by("-paid_at")[:10],
        "recent_payment_requests": PaymentRequest.objects.select_related(
            "tenant",
            "tenant__house",
            "tenant__house__user",
            "rent_charge",
        ).order_by("-created_at")[:10],
        "recent_issues": Issue.objects.select_related(
            "tenant",
            "tenant__house",
            "tenant__house__user",
        ).order_by("-created_at")[:10],
    }
    return render(request, "financials/owner_dashboard.html", context)


# ============================================================================
# BUILDING VIEWS
# ============================================================================

class BuildingListViewWeb(LoginRequiredMixin, ListView):
    model = FlatBuilding
    template_name = 'buildings/building_list.html'
    context_object_name = 'buildings'
    
    def get_queryset(self):
        return accessible_buildings(self.request.user)


class BuildingCreateViewWeb(LoginRequiredMixin, CreateView):
    model = FlatBuilding
    fields = ['building_name', 'address', 'number_of_houses']
    template_name = 'buildings/building_form.html'
    success_url = reverse_lazy('building_list')
    
    def form_valid(self, form):
        # Phase 2: enforce the subscription property limit before saving.
        if not (self.request.user.is_staff or self.request.user.is_superuser):
            subscription = current_subscription(self.request.user)
            count = FlatBuilding.objects.filter(
                Q(ownership_record__owner_user=self.request.user) | Q(user=self.request.user)
            ).distinct().count()
            if not subscription or not within_plan_limits(subscription, properties=count + 1):
                return HttpResponseRedirect(f"{reverse('subscription_dashboard')}?limit=properties")
        form.instance.user = self.request.user
        response = super().form_valid(form)
        PropertyOwnership.objects.get_or_create(
            building=self.object, defaults={"owner_user": self.request.user}
        )
        ensure_role(self.request.user, "owner")
        messages.success(self.request, 'Building created successfully!')
        return response


class BuildingUpdateViewWeb(LoginRequiredMixin, UpdateView):
    model = FlatBuilding
    fields = ['building_name', 'address', 'number_of_houses']
    template_name = 'buildings/building_form.html'
    success_url = reverse_lazy('building_list')
    
    def get_queryset(self):
        return accessible_buildings(self.request.user)
    
    def form_valid(self, form):
        messages.success(self.request, 'Building updated successfully!')
        return super().form_valid(form)


class BuildingDeleteViewWeb(LoginRequiredMixin, DeleteView):
    model = FlatBuilding
    template_name = 'buildings/building_confirm_delete.html'
    success_url = reverse_lazy('building_list')
    
    def get_queryset(self):
        return accessible_buildings(self.request.user)
    
    def delete(self, request, *args, **kwargs):
        # first check if building has houses and those houses have tenants
        building = self.get_object()
        if building.houses.filter(Q(occupation=True) | Q(tenants__is_active=True)).exists():
            messages.error(self.request, 'Cannot delete building with occupied houses!')
            return redirect('building_list')
        messages.success(self.request, 'Building deleted successfully!')
        return super().delete(request, *args, **kwargs)
        

class BuildingDetailViewWeb(LoginRequiredMixin, DetailView):
    model = FlatBuilding
    template_name = 'buildings/building_detail.html'
    context_object_name = 'building'
    
    def get_queryset(self):
        return accessible_buildings(self.request.user)
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Get all houses in this building
        context['houses'] = self.object.houses.all()
        return context


# ============================================================================
# HOUSE VIEWS
# ============================================================================

class HouseListViewWeb(LoginRequiredMixin, ListView):
    model = House
    template_name = 'houses/house_list.html'
    context_object_name = 'houses'
    
    def get_queryset(self):
        queryset = House.objects.filter(flat_building__in=accessible_buildings(self.request.user))
        # Optional filter by building
        building_id = self.request.GET.get('building')
        if building_id:
            queryset = queryset.filter(flat_building_id=building_id)
        return queryset
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['buildings'] = accessible_buildings(self.request.user)
        return context


class HouseCreateViewWeb(LoginRequiredMixin, CreateView):
    model = House
    fields = ['flat_building', 'house_number', 'house_size', 'house_rent_amount', 'deposit_amount']
    template_name = 'houses/house_form.html'
    success_url = reverse_lazy('house_list')
    
    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        # Only show user's buildings in dropdown
        form.fields['flat_building'].queryset = accessible_buildings(self.request.user)
        return form
    
    def form_valid(self, form):
        form.instance.user = form.cleaned_data["flat_building"].user or self.request.user
        try:
            messages.success(self.request, 'House created successfully!')
            return super().form_valid(form)
        except ValidationError as e:
            messages.error(self.request, str(e))
            return self.form_invalid(form)


class HouseUpdateViewWeb(LoginRequiredMixin, UpdateView):
    model = House
    fields = ['flat_building', 'house_number', 'house_size', 'house_rent_amount', 'deposit_amount']
    template_name = 'houses/house_form.html'
    success_url = reverse_lazy('house_list')
    
    def get_queryset(self):
        return House.objects.filter(flat_building__in=accessible_buildings(self.request.user))
    
    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        form.fields['flat_building'].queryset = accessible_buildings(self.request.user)
        return form
    
    def form_valid(self, form):
        messages.success(self.request, 'House updated successfully!')
        return super().form_valid(form)


class HouseDeleteViewWeb(LoginRequiredMixin, DeleteView):
    model = House
    template_name = 'houses/house_confirm_delete.html'
    success_url = reverse_lazy('house_list')
    
    def get_queryset(self):
        return House.objects.filter(flat_building__in=accessible_buildings(self.request.user))

    def delete(self, request, *args, **kwargs):
        house = self.get_object()
        if house.occupation or house.tenants.filter(is_active=True).exists():
            messages.error(request, "Cannot delete an occupied house. Deactivate or move the tenant first.")
            return redirect("house_list")
        try:
            return super().delete(request, *args, **kwargs)
        except ValidationError as exc:
            messages.error(request, str(exc))
            return redirect("house_list")


class HouseDetailViewWeb(LoginRequiredMixin, DetailView):
    model = House
    template_name = 'houses/house_detail.html'
    context_object_name = 'house'
    
    def get_queryset(self):
        return House.objects.filter(flat_building__in=accessible_buildings(self.request.user))
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Get current tenant if any
        context['tenant'] = self.object.tenants.filter(is_active=True).first()
        context['issues'] = Issue.objects.filter(
            tenant__house=self.object,
            tenant__house__flat_building__in=accessible_buildings(self.request.user, "maintenance"),
        ).select_related("tenant").order_by("-created_at")
        return context


class PublicHouseDetailView(DetailView):
    """Public, read-only property page used by rental search visitors."""
    model = House
    template_name = "houses/public_house_detail.html"
    context_object_name = "house"

    def get_queryset(self):
        return House.objects.select_related(
            "flat_building", "flat_building__user", "user"
        ).prefetch_related("images").annotate(
            has_active_tenant=Exists(
                Tenant.objects.filter(house=OuterRef("pk"), is_active=True)
            )
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        owner_id = self.object.flat_building.user_id or self.object.user_id
        profile = LandlordProfile.objects.filter(user_id=owner_id).first()
        _set_landlord_contact(self.object, profile)
        return context


class PublicBuildingDetailView(DetailView):
    """Public property page showing all houses in a building."""
    model = FlatBuilding
    template_name = "houses/public_building_detail.html"
    context_object_name = "building"

    def get_queryset(self):
        return FlatBuilding.objects.select_related("user").prefetch_related(
            Prefetch(
                "houses",
                queryset=House.objects.prefetch_related(
                    Prefetch(
                        "images",
                        queryset=HouseImage.objects.filter(
                            house__occupation=False
                        ).exclude(house__tenants__is_active=True),
                    )
                ).annotate(
                    has_active_tenant=Exists(
                        Tenant.objects.filter(house=OuterRef("pk"), is_active=True)
                    )
                ).order_by("house_number"),
                to_attr="public_houses",
            )
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        houses = self.object.public_houses
        self.object.total_property_houses = len(houses)
        self.object.occupied_property_houses = sum(
            1 for house in houses if house.occupation or house.has_active_tenant
        )
        self.object.available_property_houses = (
            self.object.total_property_houses - self.object.occupied_property_houses
        )
        self.object.available_houses = [
            house for house in houses
            if not house.occupation and not house.has_active_tenant
        ]
        owner_id = self.object.user_id or next(
            (house.user_id for house in houses if house.user_id),
            None,
        )
        profile = LandlordProfile.objects.filter(user_id=owner_id).first()
        _set_landlord_contact(self.object, profile)
        return context


# ============================================================================
# TENANT VIEWS
# ============================================================================

class TenantListViewWeb(LoginRequiredMixin, ListView):
    model = Tenant
    template_name = 'tenants/tenant_list.html'
    context_object_name = 'tenants'
    
    def get_queryset(self):
        queryset = Tenant.objects.filter(
            house__flat_building__in=accessible_buildings(self.request.user, "tenants")
        )
        # Optional filter by active status
        status = self.request.GET.get('status')
        if status == 'active':
            queryset = queryset.filter(is_active=True)
        elif status == 'inactive':
            queryset = queryset.filter(is_active=False)
        return queryset


class TenantCreateViewWeb(LoginRequiredMixin, CreateView):
    model = Tenant
    fields = ['full_name', 'email', 'phone', 'id_number', 'house', 'rent_due_date']
    template_name = 'tenants/tenant_form.html'
    success_url = reverse_lazy('tenant_list')
    
    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        # Only show vacant houses
        form.fields['house'].queryset = House.objects.filter(
            flat_building__in=accessible_buildings(self.request.user, "tenants"),
            occupation=False,
        )
        return form
    
    def form_valid(self, form):
        try:
            with transaction.atomic():
                tenant = form.save(commit=False)
                tenant.user, password = create_tenant_login_user(
                    tenant.full_name,
                    email=tenant.email,
                    phone=tenant.phone,
                    id_number=tenant.id_number,
                )
                tenant._skip_welcome_sms = True
                tenant.save()
                form.save_m2m()
                self.object = tenant

                login_url = self.request.build_absolute_uri(reverse_lazy("login"))
                transaction.on_commit(
                    lambda: send_tenant_credentials_sms(tenant, password, login_url=login_url)
                )

            messages.success(
                self.request,
                f"Tenant added successfully. Login credentials were sent to {tenant.phone}.",
            )
            return redirect(self.get_success_url())
        except ValidationError as e:
            messages.error(self.request, str(e))
            return self.form_invalid(form)


class TenantUpdateViewWeb(LoginRequiredMixin, UpdateView):
    model = Tenant
    fields = ['full_name', 'email', 'phone', 'id_number', 'house', 'rent_due_date', 'is_active']
    template_name = 'tenants/tenant_form.html'
    success_url = reverse_lazy('tenant_list')
    
    def get_queryset(self):
        return Tenant.objects.filter(
            house__flat_building__in=accessible_buildings(self.request.user, "tenants")
        )
    
    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        # Show all user's houses
        form.fields['house'].queryset = House.objects.filter(
            flat_building__in=accessible_buildings(self.request.user, "tenants")
        )
        return form
    
    def form_valid(self, form):
        messages.success(self.request, 'Tenant updated successfully!')
        return super().form_valid(form)


class TenantDeleteViewWeb(LoginRequiredMixin, DeleteView):
    model = Tenant
    template_name = 'tenants/tenant_confirm_delete.html'
    success_url = reverse_lazy('tenant_list')
    
    def get_queryset(self):
        return Tenant.objects.filter(
            house__flat_building__in=accessible_buildings(self.request.user, "tenants")
        )


class TenantDetailViewWeb(LoginRequiredMixin, DetailView):
    model = Tenant
    template_name = 'tenants/tenant_detail.html'
    context_object_name = 'tenant'
    
    def get_queryset(self):
        return Tenant.objects.filter(
            house__flat_building__in=accessible_buildings(self.request.user, "tenants")
        )
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Get payment history
        context['payments'] = self.object.payments.all().order_by('-paid_at')
        context['issues'] = self.object.issue_set.all().order_by("-created_at")
        # context['overdue_payments'] = self.object.rent_payments.filter(is_paid=False)
        return context


class PaymentDeleteViewWeb(LoginRequiredMixin, DeleteView):
    model = PaymentRequest
    template_name = 'payments/payment_confirm_delete.html'
    success_url = reverse_lazy('payment_list')
    
    def get_queryset(self):
        return PaymentRequest.objects.filter(tenant__house__flat_building__in=accessible_buildings(self.request.user, "finance"))


class PaymentRequestListViewWeb(LoginRequiredMixin, ListView):
    model = PaymentRequest
    template_name = "payments/payment_request_list.html"
    context_object_name = "payment_requests"

    def get_queryset(self):
        queryset = PaymentRequest.objects.filter(
            tenant__house__flat_building__in=accessible_buildings(self.request.user, "finance")
        ).select_related("tenant", "tenant__house", "rent_charge")

        status_filter = self.request.GET.get("status")
        if status_filter in dict(PaymentRequest.STATUS_CHOICES):
            queryset = queryset.filter(status=status_filter)

        return queryset.order_by("-created_at")


class PaymentRequestDetailViewWeb(LoginRequiredMixin, DetailView):
    model = PaymentRequest
    template_name = "payments/payment_request_detail.html"
    context_object_name = "payment_request"

    def get_queryset(self):
        return PaymentRequest.objects.filter(
            tenant__house__flat_building__in=accessible_buildings(self.request.user, "finance")
        ).select_related("tenant", "tenant__house", "rent_charge")


class PaymentRequestCreateViewWeb(LoginRequiredMixin, CreateView):
    model = PaymentRequest
    fields = ["tenant", "rent_charge", "amount", "payment_method", "payment_reference"]
    template_name = "payments/payment_request_form.html"
    success_url = reverse_lazy("payment_request_list")

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        form.fields["tenant"].queryset = Tenant.objects.filter(house__flat_building__in=accessible_buildings(self.request.user, "finance"))
        form.fields["rent_charge"].queryset = RentCharge.objects.filter(
            tenant__house__flat_building__in=accessible_buildings(self.request.user, "finance")
        )
        for field in form.fields.values():
            field.widget.attrs.setdefault("class", "form-control")
        return form

    def form_valid(self, form):
        messages.success(self.request, "Payment request created successfully!")
        return super().form_valid(form)


class PaymentRequestUpdateViewWeb(LoginRequiredMixin, UpdateView):
    model = PaymentRequest
    fields = ["status"]
    template_name = "payments/payment_request_form.html"
    success_url = reverse_lazy("payment_request_list")

    def get_queryset(self):
        return PaymentRequest.objects.filter(
            tenant__house__flat_building__in=accessible_buildings(self.request.user, "finance")
        ).select_related("tenant", "rent_charge")

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        for field in form.fields.values():
            field.widget.attrs.setdefault("class", "form-control")
        return form

    def form_valid(self, form):
        if form.instance.status != "pending":
            form.add_error(None, "Only pending payment requests can be reviewed.")
            return self.form_invalid(form)

        requested_status = form.cleaned_data["status"]
        if requested_status == "approved":
            changed = service_approve_payment_request(form.instance, user=self.request.user)
        elif requested_status == "rejected":
            changed = service_reject_payment_request(form.instance, user=self.request.user)
        else:
            changed = False

        if not changed and requested_status != "pending":
            form.add_error(None, "This payment request was already reviewed.")
            return self.form_invalid(form)

        messages.success(self.request, "Payment request status updated successfully!")
        return redirect(self.get_success_url())


def _payment_request_base_queryset(request):
    """Payment requests that belong to the current user's properties."""
    return PaymentRequest.objects.filter(
        tenant__house__flat_building__in=accessible_buildings(request.user, "finance")
    ).select_related("tenant", "tenant__house", "rent_charge")


@login_required
@require_POST
def approve_payment_request(request, pk):
    """Verify a tenant's payment request, recording it in the payment ledger."""
    payment_request = get_object_or_404(_payment_request_base_queryset(request), pk=pk)
    redirect_url = _safe_next_url(request, request.POST.get("next"))

    if payment_request.status == "pending":
        service_approve_payment_request(payment_request, user=request.user)
        messages.success(
            request,
            f"Payment of M{payment_request.amount} by "
            f"{payment_request.tenant.full_name} verified and recorded.",
        )
    else:
        messages.info(request, "This payment request has already been reviewed.")

    return redirect(redirect_url)


@login_required
@require_POST
def reject_payment_request(request, pk):
    """Reject a tenant's payment request."""
    payment_request = get_object_or_404(_payment_request_base_queryset(request), pk=pk)
    redirect_url = _safe_next_url(request, request.POST.get("next"))

    if payment_request.status == "pending":
        service_reject_payment_request(payment_request, user=request.user)
        messages.success(
            request,
            f"Payment request from {payment_request.tenant.full_name} rejected.",
        )
    else:
        messages.info(request, "This payment request has already been reviewed.")

    return redirect(redirect_url)


class IssueListViewWeb(FeatureRequiredMixin, LoginRequiredMixin, ListView):
    # Phase 2: gated by maintenance_work_orders.
    feature_key = Feature.MAINTENANCE_WORK_ORDERS
    model = Issue
    template_name = "issues/issue_list.html"
    context_object_name = "issues"

    def get_queryset(self):
        queryset = Issue.objects.filter(
            tenant__house__flat_building__in=accessible_buildings(self.request.user, "maintenance")
        ).select_related("tenant", "tenant__house", "tenant__house__flat_building").annotate(bid_count=Count("bids"))

        status_filter = self.request.GET.get("status")
        if status_filter in dict(Issue.STATUS_CHOICES):
            queryset = queryset.filter(status=status_filter)

        return queryset.order_by("-created_at")


class IssueDetailViewWeb(FeatureRequiredMixin, LoginRequiredMixin, DetailView):
    # Phase 2: gated by maintenance_work_orders.
    feature_key = Feature.MAINTENANCE_WORK_ORDERS
    model = Issue
    template_name = "issues/issue_detail.html"
    context_object_name = "issue"

    def get_queryset(self):
        return Issue.objects.filter(
            tenant__house__flat_building__in=accessible_buildings(self.request.user, "maintenance")
        ).select_related("tenant", "tenant__house", "tenant__house__flat_building").prefetch_related("bids__worker", "work_order__worker")


class IssueUpdateViewWeb(FeatureRequiredMixin, LoginRequiredMixin, UpdateView):
    # Phase 2: gated by maintenance_work_orders.
    feature_key = Feature.MAINTENANCE_WORK_ORDERS
    model = Issue
    fields = ["status"]
    template_name = "issues/issue_form.html"
    success_url = reverse_lazy("issue_list")

    def get_queryset(self):
        return Issue.objects.filter(tenant__house__flat_building__in=accessible_buildings(self.request.user, "maintenance"))

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        for field in form.fields.values():
            field.widget.attrs.setdefault("class", "form-control")
        return form

    def form_valid(self, form):
        old_status = Issue.objects.get(pk=form.instance.pk).status
        response = super().form_valid(form)

        if old_status != self.object.status:
            transaction.on_commit(lambda: notify_tenant_issue_status(self.object))

        messages.success(self.request, "Maintenance report status updated successfully!")
        return response

# ============================================================================
# PAYMENT VIEWS
# ============================================================================
class PaymentDetailViewWeb(LoginRequiredMixin, DetailView):
    model = Payment
    template_name = 'payments/payment_detail.html'
    context_object_name = 'payment'
    
    def get_queryset(self):
        return Payment.objects.filter(tenant__house__flat_building__in=accessible_buildings(self.request.user, "finance"))
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        return context

class PaymentUpdateViewWeb(LoginRequiredMixin, UpdateView):
    model = Payment
    fields = [
        "tenant",
        "rent_charge",
        "amount",
        "payment_reference",
        "payment_method",
    ]
    template_name = 'payments/payment_form.html'
    success_url = reverse_lazy('payment_list')
    
    def get_queryset(self):
        return Payment.objects.filter(tenant__house__flat_building__in=accessible_buildings(self.request.user, "finance"))
    
    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        # Only show user's tenants
        form.fields['tenant'].queryset = Tenant.objects.filter(house__flat_building__in=accessible_buildings(self.request.user, "finance"))
        form.fields['rent_charge'].queryset = RentCharge.objects.filter(tenant__house__flat_building__in=accessible_buildings(self.request.user, "finance"))
        return form
    
    def form_valid(self, form):
        form.instance.user = self.request.user
        messages.success(self.request, 'Payment updated successfully!')
        return super().form_valid(form)

class PaymentListViewWeb(LoginRequiredMixin, ListView):
    model = Payment
    template_name = 'payments/payment_list.html'
    context_object_name = 'payments'
    
    def get_queryset(self):
        queryset = Payment.objects.filter(tenant__house__flat_building__in=accessible_buildings(self.request.user, "finance"))
        # Optional filter by tenant
        tenant_id = self.request.GET.get('tenant')
        if tenant_id:
            queryset = queryset.filter(tenant_id=tenant_id)
        return queryset.order_by('-paid_at')
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['tenants'] = Tenant.objects.filter(house__flat_building__in=accessible_buildings(self.request.user, "finance"))
        return context

class PaymentCreateViewWeb(LoginRequiredMixin, CreateView):
    model = Payment
    fields = [
        "tenant",
        "rent_charge",
        "amount",
        "payment_reference",
        "payment_method",
    ]
    template_name = 'payments/payment_form.html'
    success_url = reverse_lazy('payment_list')
    
    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        # Only show user's tenants
        form.fields['tenant'].queryset = Tenant.objects.filter(house__flat_building__in=accessible_buildings(self.request.user, "finance"))
        form.fields['rent_charge'].queryset = RentCharge.objects.filter(tenant__house__flat_building__in=accessible_buildings(self.request.user, "finance"))
        return form
    
    def form_valid(self, form):
        form.instance.user = self.request.user
        messages.success(self.request, 'Payment recorded successfully!')
        return super().form_valid(form)
    
class RentChargeCreateViewWeb(LoginRequiredMixin, CreateView):
    model = RentCharge
    fields = ['tenant', 'year', 'month', 'amount_due']
    template_name = 'rentcharges/rentcharge_form.html'
    success_url = reverse_lazy('rent_charge_list')

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        tenant_queryset = Tenant.objects.filter(
            house__flat_building__in=accessible_buildings(self.request.user, "finance")
        )
        form.fields['tenant'].queryset = tenant_queryset

        params = self.request.POST if self.request.method == "POST" else self.request.GET
        tenant_id = params.get("tenant")
        year = params.get("year")
        try:
            year = int(year)
            tenant_id = int(tenant_id)
        except (TypeError, ValueError):
            tenant_id = year = None

        used_months = set()
        if tenant_id and year and tenant_queryset.filter(pk=tenant_id).exists():
            used_months = set(
                RentCharge.objects.filter(tenant_id=tenant_id, year=year)
                .values_list("month", flat=True)
            )
        form.fields["month"].choices = [
            choice for choice in RentCharge.MONTH_CHOICES
            if choice[0] not in used_months
        ]
        return form

    def form_valid(self, form):
        form.instance.user = self.request.user
        try:
            return super().form_valid(form)
        except IntegrityError:
            form.add_error(None, "Rent charge already exists for this tenant/month/year.")
            return self.form_invalid(form)
 

class RentChargeDetailViewWeb(LoginRequiredMixin, DetailView):
    model = RentCharge
    template_name = 'rentcharges/rentcharge_detail.html'
    context_object_name = 'rentcharge'
    
    def get_queryset(self):
        return RentCharge.objects.filter(tenant__house__flat_building__in=accessible_buildings(self.request.user, "finance"))
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        return context
    


class RentChargeListViewWeb(LoginRequiredMixin, ListView):
    model = RentCharge
    template_name = 'rentcharges/rent_charge_list.html'
    context_object_name = 'rentcharges'

    # display only rent charges for current user
    def get_queryset(self):
        queryset = RentCharge.objects.filter(tenant__house__flat_building__in=accessible_buildings(self.request.user, "finance"))
        tenant_id = self.request.GET.get("tenant")
        if tenant_id:
            queryset = queryset.filter(tenant_id=tenant_id)
        return queryset.order_by('-year', '-month')
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['tenants'] = Tenant.objects.filter(house__flat_building__in=accessible_buildings(self.request.user, "finance"))
        return context


class RentChargeUpdateViewWeb(LoginRequiredMixin, UpdateView):
    model = RentCharge
    fields = ['tenant', 'year', 'month', 'amount_due']
    template_name = 'rentcharges/rentcharge_form.html'
    success_url = reverse_lazy('rent_charge_list')
    
    def get_queryset(self):
        return RentCharge.objects.filter(tenant__house__flat_building__in=accessible_buildings(self.request.user, "finance"))
    
    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        # Only show user's tenants
        form.fields['tenant'].queryset = Tenant.objects.filter(house__flat_building__in=accessible_buildings(self.request.user, "finance"))
        return form
    
    def form_valid(self, form):
        form.instance.user = self.request.user
        messages.success(self.request, 'Rent charge updated successfully!')
        try:
            return super().form_valid(form)
        except IntegrityError:
            form.add_error(None, "Rent charge already exists for this tenant/month/year.")
            return self.form_invalid(form)


@login_required
def bulk_create_rent_charges(request):
    current_year = timezone.now().year
    current_month = timezone.now().month
    selected_year = request.GET.get("year", current_year)
    selected_month = request.GET.get("month", "")
    try:
        selected_year = int(selected_year)
    except (TypeError, ValueError):
        selected_year = current_year

    # Filter by current user
    active_tenants = Tenant.objects.filter(
        house__flat_building__in=accessible_buildings(request.user, "finance"),
        is_active=True,
        house__isnull=False  # Only tenants with houses
    ).select_related("house")

    active_tenant_ids = list(active_tenants.values_list("pk", flat=True))
    charged_tenants_by_month = {}
    for month, tenant_id in RentCharge.objects.filter(
        tenant_id__in=active_tenant_ids,
        year=selected_year,
    ).values_list("month", "tenant_id"):
        charged_tenants_by_month.setdefault(month, set()).add(tenant_id)
    available_months = [
        choice for choice in RentCharge.MONTH_CHOICES
        if len(charged_tenants_by_month.get(choice[0], set())) < len(active_tenant_ids)
    ]
    try:
        selected_month_int = int(selected_month)
    except (TypeError, ValueError):
        selected_month_int = None

    if selected_month_int in {month for month, _ in RentCharge.MONTH_CHOICES}:
        tenants_with_charge = RentCharge.objects.filter(
            tenant__in=active_tenants,
            year=selected_year,
            month=selected_month_int,
        ).values_list("tenant_id", flat=True)
        active_tenants = active_tenants.exclude(pk__in=tenants_with_charge)

    active_tenants_count = active_tenants.count()

    # Calculate expected total rent safely
    total_rent = sum(
        tenant.house.house_rent_amount
        for tenant in active_tenants
        if tenant.house
    )

    if request.method == "POST":
        month = request.POST.get("month")
        year = request.POST.get("year")
        tenant_ids = request.POST.getlist("tenant_ids")

        if not month or not year:
            messages.error(request, "Please select month and year.")
            return redirect("rent_charge_bulk_create")  #  Fixed: use URL name

        if not tenant_ids:
            messages.warning(request, "No tenants selected.")
            return redirect("rent_charge_bulk_create")  #  Fixed: use URL name

        # Convert to integers
        try:
            month = int(month)
            year = int(year)
            tenant_ids = [int(tid) for tid in tenant_ids]
        except ValueError:
            messages.error(request, "Invalid month, year, or tenant selection.")
            return redirect("rent_charge_bulk_create")  #  Fixed: use URL name

        # Create rent charges
        created_count = 0
        skipped_count = 0
        error_count = 0

        with transaction.atomic():
            for tenant_id in tenant_ids:
                try:
                    tenant = Tenant.objects.get(
                        id=tenant_id,
                        house__flat_building__in=accessible_buildings(request.user, "finance"),
                    )
                    
                    # Check if already exists
                    if RentCharge.objects.filter(
                        tenant=tenant,
                        year=year,
                        month=month
                    ).exists():
                        skipped_count += 1
                        continue
                    
                    # Create rent charge
                    RentCharge.objects.create(
                        user=request.user,
                        tenant=tenant,
                        year=year,
                        month=month,
                        amount_due=tenant.house.house_rent_amount
                    )
                    created_count += 1
                    
                except Tenant.DoesNotExist:
                    error_count += 1
                    logger.error(f"Tenant {tenant_id} not found for user {request.user.id}")
                except Exception as e:
                    error_count += 1
                    logger.error(f"Error creating rent charge for tenant {tenant_id}: {str(e)}")

        # Success messages
        month_name = dict(RentCharge.MONTH_CHOICES).get(month, month)
        
        if created_count > 0:
            messages.success(
                request, 
                f" Successfully created {created_count} rent charge(s) for {month_name} {year}"
            )
        if skipped_count > 0:
            messages.info(
                request, 
                f" Skipped {skipped_count} - charges already exist"
            )
        if error_count > 0:
            messages.error(
                request, 
                f" Failed to create {error_count} charge(s)"
            )
        
        return redirect("rent_charge_bulk_create")  #  Fixed: use URL name

    context = {
        "current_year": current_year,
        "current_month": current_month,
        "selected_year": selected_year,
        "selected_month": selected_month_int,
        "available_months": available_months,
        "active_tenants": active_tenants,
        "active_tenants_count": active_tenants_count,
        "total_rent": total_rent,
        "months": RentCharge.MONTH_CHOICES,
        "years": range(current_year - 1, current_year + 2),
    }

    return render(request, "rentcharges/rentcharge_bulk_create.html", context)



@require_feature(Feature.SMS_RENT_REMINDERS)
@login_required
def send_rent_reminders(request):
    """Manual trigger for sending rent reminders"""
    if request.method == 'POST':
        notification_service = TwilioNotificationService()
        today = timezone.now().date()
        sent_count = 0
        failed_count = 0
        
        # Get all active tenants with SMS enabled
        active_tenants = Tenant.objects.filter(
            house__flat_building__in=accessible_buildings(request.user, "finance"),
            is_active=True, 
            sms_notifications=True
        )
        
        for tenant in active_tenants:
            days_until_due = (tenant.rent_due_date - today).days
            
            # Check if reminder should be sent
            if 0 <= days_until_due <= tenant.reminder_days_before:
                try:
                    rent_charge = RentCharge.objects.get(
                        tenant=tenant,
                        year=today.year,
                        month=today.month
                    )
                    
                    if not rent_charge.reminder_sent:
                        success, result = notification_service.send_rent_due_reminder(rent_charge)
                        if success:
                            sent_count += 1
                        else:
                            failed_count += 1
                            
                except RentCharge.DoesNotExist:
                    pass
        
        messages.success(request, f' Sent {sent_count} reminders. Failed: {failed_count}')
        return redirect('send_rent_reminders')
    
    # GET request - show preview
    today = timezone.now().date()
    tenants_to_remind = []
    
    active_tenants = Tenant.objects.filter(
        house__flat_building__in=accessible_buildings(request.user, "finance"),
        is_active=True, 
        sms_notifications=True
    )
    
    for tenant in active_tenants:
        days_until_due = (tenant.rent_due_date - today).days
        
        if 0 <= days_until_due <= tenant.reminder_days_before:
            try:
                rent_charge = RentCharge.objects.get(
                    tenant=tenant,
                    year=today.year,
                    month=today.month
                )
                
                if not rent_charge.reminder_sent:
                    tenants_to_remind.append({
                        'tenant': tenant,
                        'rent_charge': rent_charge,
                        'days_until_due': days_until_due,
                    })
            except RentCharge.DoesNotExist:
                pass
    
    context = {
        'tenants_to_remind': tenants_to_remind,
        'today': today,
    }

    return render(request, 'payments/send_sms.html', context)


# ============================================================================
# EXPENSE VIEWS
# ============================================================================
from tennants.models import Expense, MaintenanceBid, Worker
from tennants.forms import ExpenseForm
from django.db.models import Sum


@login_required
def expense_list(request):
    """List all expenses for the landlord's properties"""
    expenses = Expense.objects.filter(user=request.user).select_related(
        "flat_building", "house"
    ).order_by("-expense_date", "-created_at")

    building_id = request.GET.get("building")
    if building_id:
        expenses = expenses.filter(flat_building_id=building_id)

    category = request.GET.get("category")
    if category:
        expenses = expenses.filter(category=category)

    total = expenses.aggregate(total=Sum("amount"))["total"] or 0
    buildings = FlatBuilding.objects.filter(user=request.user)

    context = {
        "expenses": expenses,
        "total": total,
        "buildings": buildings,
        "expense_categories": Expense.EXPENSE_CATEGORIES,
    }
    return render(request, "expenses/expense_list.html", context)


@login_required
def expense_create(request):
    """Create a new expense"""
    if request.method == "POST":
        form = ExpenseForm(user=request.user, data=request.POST, files=request.FILES)
        if form.is_valid():
            expense = form.save(commit=False)
            expense.user = request.user
            expense.save()
            messages.success(request, f"Expense of M{expense.amount:,.2f} recorded!")
            return redirect("expense_list")
    else:
        form = ExpenseForm(user=request.user)

    context = {"form": form}
    return render(request, "expenses/expense_form.html", context)


@login_required
def expense_edit(request, pk):
    """Edit an expense"""
    expense = get_object_or_404(Expense, pk=pk, user=request.user)
    if request.method == "POST":
        form = ExpenseForm(user=request.user, data=request.POST, files=request.FILES, instance=expense)
        if form.is_valid():
            form.save()
            messages.success(request, "Expense updated successfully!")
            return redirect("expense_list")
    else:
        form = ExpenseForm(user=request.user, instance=expense)

    context = {"form": form, "expense": expense}
    return render(request, "expenses/expense_form.html", context)


@login_required
def expense_delete(request, pk):
    """Delete an expense"""
    expense = get_object_or_404(Expense, pk=pk, user=request.user)
    if request.method == "POST":
        expense.delete()
        messages.success(request, "Expense deleted.")
        return redirect("expense_list")
    return render(request, "expenses/expense_confirm_delete.html", {"expense": expense})


# ============================================================================
# BID REVIEW VIEWS (Landlord accepts/rejects worker bids)
# ============================================================================

@require_feature(Feature.VENDOR_BIDDING)
@login_required
def issue_bids(request, issue_id):
    """View all bids on a specific issue"""
    issue = get_object_or_404(Issue, pk=issue_id, tenant__house__flat_building__in=accessible_buildings(request.user, "maintenance"))
    bids = MaintenanceBid.objects.filter(issue=issue).select_related(
        "worker", "worker__user", "issue__work_order", "issue__work_order__worker"
    ).order_by("amount")  # lowest first

    context = {
        "issue": issue,
        "bids": bids,
    }
    return render(request, "expenses/issue_bids.html", context)


@require_feature(Feature.VENDOR_BIDDING)
@login_required
@require_POST
def accept_bid(request, bid_id):
    """Landlord accepts a bid"""
    bid = get_object_or_404(
        MaintenanceBid, pk=bid_id, issue__tenant__house__flat_building__in=accessible_buildings(request.user, "maintenance"), status="pending"
    )
    bid.accept()
    messages.success(
        request,
        f"Bid by {bid.worker.full_name} (M{bid.amount:,.2f}) accepted! "
        f"Issue status updated to 'In Progress'."
    )
    return redirect("issue_bids", issue_id=bid.issue_id)


# ============================================================================
# HOUSE IMAGES VIEWS (Property owners manage up to 5 pictures per house)
# ============================================================================

@login_required
def house_images(request, house_pk):
    """View and manage images for a house (up to 5 pictures)."""
    house = get_object_or_404(House, pk=house_pk, user=request.user)
    images = house.images.all().order_by("sort_order", "id")

    if request.method == "POST":
        action = request.POST.get("action")

        if action == "add":
            if images.count() >= HouseImage.MAX_IMAGES:
                messages.error(request, f"Maximum of {HouseImage.MAX_IMAGES} images allowed.")
                return redirect("house_images", house_pk=house.pk)

            form = HouseImageForm(house=house, data=request.POST, files=request.FILES)
            if form.is_valid():
                house_image = form.save(commit=False)
                house_image.house = house
                house_image.save()
                messages.success(request, "Image uploaded successfully!")
                return redirect("house_images", house_pk=house.pk)
            else:
                for error in form.errors.values():
                    messages.error(request, error.as_text())

        elif action == "delete":
            image_id = request.POST.get("image_id")
            if image_id:
                img = get_object_or_404(HouseImage, pk=image_id, house=house)
                img.delete()
                messages.success(request, "Image deleted.")

        return redirect("house_images", house_pk=house.pk)

    form = HouseImageForm(house=house)
    context = {
        "house": house,
        "images": images,
        "form": form,
        "remaining_slots": HouseImage.MAX_IMAGES - images.count(),
    }
    return render(request, "houses/house_images.html", context)


@login_required
def house_image_delete(request, house_pk, image_pk):
    """Delete a specific house image."""
    house = get_object_or_404(House, pk=house_pk, user=request.user)
    img = get_object_or_404(HouseImage, pk=image_pk, house=house)
    if request.method == "POST":
        img.delete()
        messages.success(request, "Image deleted successfully!")
    return redirect("house_images", house_pk=house.pk)


@require_feature(Feature.VENDOR_BIDDING)
@login_required
@require_POST
def reject_bid(request, bid_id):
    """Landlord rejects a bid"""
    bid = get_object_or_404(
        MaintenanceBid, pk=bid_id, issue__tenant__house__flat_building__in=accessible_buildings(request.user, "maintenance"), status="pending"
    )
    bid.reject()
    messages.info(request, f"Bid by {bid.worker.full_name} rejected.")
    return redirect("issue_bids", issue_id=bid.issue_id)
