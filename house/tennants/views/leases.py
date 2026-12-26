from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import FileResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.views.decorators.http import require_POST

from tennants.forms import LeaseForm, LeaseReviewForm, LeaseTemplateForm, PropertyRuleForm
from tennants.models import Lease, LeaseAcknowledgement, LeaseChecklistItem, LeaseTemplate, LeaseVersion, PropertyRule, Tenant
from tennants.services.leasing import request_lease_renewal
from tennants.services.leases import acknowledge_lease, issue_lease
from tennants.services.property_access import accessible_buildings, can_access_building
from tennants.decorators import require_feature
from tennants.services.features import Feature


def _owner_leases(user):
    return Lease.objects.filter(
        house__flat_building__in=accessible_buildings(user, "leases")
    ).select_related("house", "house__flat_building", "tenant", "template")


def _configure_lease_form(form, user):
    buildings = accessible_buildings(user, "leases")
    form.fields["house"].queryset = form.fields["house"].queryset.filter(flat_building__in=buildings)
    form.fields["tenant"].queryset = Tenant.objects.filter(house__flat_building__in=buildings, is_active=True)
    form.fields["template"].queryset = LeaseTemplate.objects.filter(owner_user=user, is_active=True)
    return form


@require_feature(Feature.LEASE_MANAGEMENT)
@login_required
def lease_list(request):
    return render(request, "leases/lease_list.html", {"leases": _owner_leases(request.user)})


@require_feature(Feature.LEASE_MANAGEMENT)
@login_required
def lease_create(request):
    form = _configure_lease_form(LeaseForm(request.POST or None), request.user)
    if request.method == "POST" and form.is_valid():
        lease = form.save(commit=False)
        if not can_access_building(request.user, lease.house.flat_building, "leases"):
            return HttpResponseForbidden("You are not authorised to create leases for this property.")
        lease.created_by = request.user
        template = lease.template
        if template:
            lease.custom_clauses = lease.custom_clauses or template.clauses
            lease.rules_snapshot = template.rules or []
        lease.save()
        messages.success(request, f"Lease {lease.reference} saved as a draft.")
        return redirect("lease_detail", pk=lease.pk)
    return render(request, "leases/lease_form.html", {"form": form, "title": "Create lease"})


@login_required
def lease_detail(request, pk):
    lease = get_object_or_404(Lease, pk=pk)
    is_owner = _owner_leases(request.user).filter(pk=pk).exists()
    tenant = Tenant.objects.filter(user=request.user, pk=lease.tenant_id).first()
    if not is_owner and tenant is None:
        return HttpResponseForbidden("You are not authorised to view this lease.")
    return render(request, "leases/lease_detail.html", {
        "lease": lease,
        "versions": lease.versions.all(),
        "latest_version": lease.latest_version,
        "acknowledgement": LeaseAcknowledgement.objects.filter(
            lease_version__lease=lease, tenant=lease.tenant
        ).select_related("lease_version").order_by("-lease_version__version_number").first(),
        "is_owner": is_owner,
        "review_form": LeaseReviewForm(),
        "checklist_items": lease.checklist_items.all(),
        "renewals": lease.renewals.select_related("requested_by", "reviewed_by"),
    })


@require_feature(Feature.LEASE_MANAGEMENT)
@login_required
@require_POST
def lease_issue(request, pk):
    lease = get_object_or_404(_owner_leases(request.user), pk=pk)
    try:
        issue_lease(lease, request.user)
    except (PermissionError, ValueError) as exc:
        return HttpResponseForbidden(str(exc))
    messages.success(request, f"Lease {lease.reference} was issued as a new version.")
    return redirect("lease_detail", pk=lease.pk)


@login_required
def lease_pdf(request, version_pk):
    version = get_object_or_404(LeaseVersion.objects.select_related("lease", "lease__tenant"), pk=version_pk)
    is_owner = _owner_leases(request.user).filter(pk=version.lease_id).exists()
    is_tenant = Tenant.objects.filter(user=request.user, pk=version.lease.tenant_id).exists()
    if not is_owner and not is_tenant:
        return HttpResponseForbidden("You are not authorised to download this lease.")
    response = FileResponse(version.pdf.open("rb"), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{version.lease.reference}-v{version.version_number}.pdf"'
    return response


@login_required
def tenant_leases(request):
    tenant = get_object_or_404(Tenant, user=request.user)
    leases = Lease.objects.filter(tenant=tenant).prefetch_related("versions")
    return render(request, "leases/tenant_leases.html", {"tenant": tenant, "leases": leases})


@login_required
@require_POST
def tenant_review_lease(request, version_pk, decision):
    tenant = get_object_or_404(Tenant, user=request.user)
    version = get_object_or_404(LeaseVersion.objects.select_related("lease"), pk=version_pk)
    if version.lease.tenant_id != tenant.pk or decision not in {"accept", "reject"}:
        return HttpResponseForbidden("You are not authorised to review this lease.")
    form = LeaseReviewForm(request.POST)
    if form.is_valid():
        acknowledge_lease(version, tenant, "accepted" if decision == "accept" else "rejected", form.cleaned_data["note"])
        messages.success(request, "Lease acknowledgement recorded for this version.")
    return redirect("tenant_leases")


@require_feature(Feature.LEASE_MANAGEMENT)
@login_required
def lease_template_create(request):
    form = LeaseTemplateForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        template = form.save(commit=False)
        template.owner_user = request.user
        template.save()
        return redirect("lease_create")
    return render(request, "leases/lease_template_form.html", {"form": form})


@login_required
def property_rule_create(request, building_pk):
    building = get_object_or_404(accessible_buildings(request.user, "leases"), pk=building_pk)
    form = PropertyRuleForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        rule = form.save(commit=False)
        rule.building = building
        rule.created_by = request.user
        rule.save()
        return redirect("building_detail", pk=building.pk)
    return render(request, "leases/property_rule_form.html", {"form": form, "building": building})


@login_required
@require_POST
def lease_checklist_update(request, item_pk):
    item = get_object_or_404(LeaseChecklistItem.objects.select_related("lease", "lease__house__flat_building"), pk=item_pk)
    is_owner = can_access_building(request.user, item.lease.house.flat_building, "leases")
    is_tenant = item.lease.tenant.user_id == request.user.id
    if not is_owner and not is_tenant:
        return HttpResponseForbidden("You are not authorised to update this checklist.")
    item.status = "completed" if request.POST.get("status") == "completed" else "pending"
    item.notes = request.POST.get("notes", "").strip()[:2000]
    item.completed_by = request.user if item.status == "completed" else None
    item.completed_at = timezone.now() if item.status == "completed" else None
    item.save(update_fields=["status", "notes", "completed_by", "completed_at"])
    return redirect("lease_detail", pk=item.lease_id)


@login_required
@require_POST
def lease_renew(request, pk):
    lease = get_object_or_404(Lease.objects.select_related("house__flat_building"), pk=pk)
    if not can_access_building(request.user, lease.house.flat_building, "leases") and lease.tenant.user_id != request.user.id:
        return HttpResponseForbidden("You are not authorised to request this renewal.")
    try:
        months = int(request.POST.get("months", "12"))
        rent = request.POST.get("rent") or None
        renewal = request_lease_renewal(lease, request.user, months=months, proposed_rent=rent, note=request.POST.get("note", ""))
    except (TypeError, ValueError, ValidationError) as exc:
        messages.error(request, str(exc))
        return redirect("lease_detail", pk=pk)
    messages.success(request, f"Renewal request {renewal.pk} submitted.")
    return redirect("lease_detail", pk=pk)
