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
