from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Count, ExpressionWrapper, F, IntegerField, Q
from django.http import HttpResponseForbidden, HttpResponseRedirect
from django.urls import reverse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from tennants.forms import ManagerInvitationForm, StaffInvitationForm, WorkerAssignmentForm
from tennants.models import (
    FlatBuilding,
    PropertyManagerAssignment,
    PropertyManagerInvitation,
    PropertyOwnership,
    PropertyWorkerAssignment,
    Worker,
)
from tennants.services.property_access import (
    accessible_buildings,
    can_manage_assignment,
    can_invite_staff,
    can_revoke_staff,
    ensure_role,
    record_property_event,
)
from tennants.services.subscriptions import current_subscription, within_plan_limits
from tennants.decorators import require_feature
from tennants.services.features import Feature


def _staff_limit_redirect(request, building):
    if request.user.is_staff or request.user.is_superuser:
        return None
    subscription = current_subscription(request.user)
    existing = PropertyManagerAssignment.objects.filter(
        building=building, status__in=("pending", "accepted")
    ).values("manager_id").distinct().count()
    if not subscription or not within_plan_limits(subscription, users=existing + 1):
        return HttpResponseRedirect(f"{reverse('subscription_dashboard')}?limit=users")
    return None


@login_required
def manager_dashboard(request):
    occupied_count = Count(
        "houses",
        filter=Q(houses__occupation=True),
        distinct=True,
    )
    house_count = Count("houses", distinct=True)
    buildings = accessible_buildings(request.user, "property").annotate(
        house_count=house_count,
        occupied_house_count=occupied_count,
        vacant_house_count=ExpressionWrapper(
            F("number_of_houses") - occupied_count,
            output_field=IntegerField(),
        ),
    )
    portfolio_totals = buildings.aggregate(
        total_houses=Count("houses", distinct=True),
        occupied_houses=Count(
            "houses",
            filter=Q(houses__occupation=True),
            distinct=True,
        ),
    )
    total_houses = portfolio_totals["total_houses"] or 0
    occupied_houses = portfolio_totals["occupied_houses"] or 0
    assignments = PropertyManagerAssignment.objects.filter(
        manager=request.user, building__in=buildings, status="accepted"
    ).select_related("building")
    invitations = PropertyManagerInvitation.objects.filter(
        invited_user=request.user, status="pending", expires_at__gte=timezone.now()
    ).select_related("building", "invited_by")
    context = {
        "buildings": buildings,
        "assignments": assignments,
        "total_houses": total_houses,
        "occupied_houses": occupied_houses,
        "vacant_houses": total_houses - occupied_houses,
        "occupancy_rate": round(occupied_houses / total_houses * 100, 1) if total_houses else 0,
        "is_manager": assignments.exists(),
        "invitations": invitations,
    }
    return render(request, "management/manager_dashboard.html", context)


@login_required
def management_assignments(request):
    buildings = accessible_buildings(request.user).filter(
        Q(ownership_record__owner_user=request.user)
        | Q(ownership_record__organisation__memberships__user=request.user,
            ownership_record__organisation__memberships__role__in=("owner", "admin"))
        | Q(user=request.user)
        | Q(manager_assignments__manager=request.user, manager_assignments__status="accepted")
    ).distinct()
    assignments = PropertyManagerAssignment.objects.filter(
        building__in=buildings
    ).select_related("building", "manager", "invited_by")
    worker_assignments = PropertyWorkerAssignment.objects.filter(
        building__in=buildings, status="active"
    ).select_related("building", "worker", "manager")
    invitations = PropertyManagerInvitation.objects.filter(
        building__in=buildings, status="pending", expires_at__gte=timezone.now()
    ).select_related("building", "invited_by")
    for building in buildings:
        building.can_invite_manager = can_manage_assignment(request.user, building)
        building.can_invite_staff = can_invite_staff(request.user, building)
    return render(request, "management/assignments.html", {
        "buildings": buildings,
        "assignments": assignments,
        "worker_assignments": worker_assignments,
        "invitations": invitations,
    })


@require_feature(Feature.MULTI_STAFF)
@login_required
def invite_manager(request, building_pk):
    building = get_object_or_404(FlatBuilding, pk=building_pk)
    if not can_manage_assignment(request.user, building):
        return HttpResponseForbidden("Only the property owner can invite managers.")
    limit_response = _staff_limit_redirect(request, building)
    if limit_response:
        return limit_response

    form = ManagerInvitationForm(request.POST or None, building=building)
    if request.method == "POST" and form.is_valid():
        manager = User.objects.get(email__iexact=form.cleaned_data["manager_email"])
        with transaction.atomic():
            assignment, _ = PropertyManagerAssignment.objects.update_or_create(
                building=building,
                manager=manager,
                defaults={
                    "invited_by": request.user,
                    "assignment_type": "manager",
                    "status": "pending",
                    **{field: form.cleaned_data[field] for field in (
                        "can_manage_property", "can_manage_tenants", "can_manage_leases",
                        "can_manage_finance", "can_manage_expenses", "can_manage_maintenance",
                        "can_view_reports",
                    )},
                },
            )
            invitation = PropertyManagerInvitation.objects.create(
                building=building,
                invited_by=request.user,
                invited_user=manager,
                invited_email=manager.email,
                expires_at=timezone.now() + timedelta(days=14),
            )
            record_property_event(
                request.user, "manager_invited", building,
                manager_id=manager.pk, invitation_id=invitation.pk,
            )
        messages.success(request, f"Invitation sent to {manager.email}.")
        return redirect("management_assignments")

    return render(request, "management/invite_manager.html", {"form": form, "building": building})


@require_feature(Feature.MULTI_STAFF)
@login_required
def invite_staff(request, building_pk):
    building = get_object_or_404(FlatBuilding, pk=building_pk)
    if not can_invite_staff(request.user, building):
        return HttpResponseForbidden("Only the property owner or an assigned manager can invite staff.")
    limit_response = _staff_limit_redirect(request, building)
    if limit_response:
        return limit_response

    form = StaffInvitationForm(request.POST or None, building=building)
    if request.method == "POST" and form.is_valid():
        staff_user = User.objects.get(email__iexact=form.cleaned_data["manager_email"])
        with transaction.atomic():
            assignment, _ = PropertyManagerAssignment.objects.update_or_create(
                building=building,
                manager=staff_user,
                defaults={
                    "invited_by": request.user,
                    "assignment_type": "staff",
                    "status": "pending",
                    **{field: form.cleaned_data[field] for field in (
                        "can_manage_property", "can_manage_tenants", "can_manage_leases",
                        "can_manage_finance", "can_manage_expenses", "can_manage_maintenance",
                        "can_view_reports",
                    )},
                },
            )
            invitation = PropertyManagerInvitation.objects.create(
                building=building,
                invited_by=request.user,
                invited_user=staff_user,
                invited_email=staff_user.email,
                invitation_type="staff",
                expires_at=timezone.now() + timedelta(days=14),
            )
            record_property_event(
                request.user, "staff_invited", building,
                staff_id=staff_user.pk, invitation_id=invitation.pk,
            )
        messages.success(request, f"Staff invitation sent to {staff_user.email}.")
        return redirect("management_assignments")

    return render(request, "management/invite_manager.html", {
        "form": form,
        "building": building,
        "invite_staff": True,
    })


@require_feature(Feature.MULTI_STAFF)
@login_required
def assign_worker(request, building_pk):
    building = get_object_or_404(FlatBuilding, pk=building_pk)
    if not can_invite_staff(request.user, building):
        return HttpResponseForbidden("Only the property owner or an assigned manager can add workers.")
    limit_response = _staff_limit_redirect(request, building)
    if limit_response:
        return limit_response

    form = WorkerAssignmentForm(request.POST or None, building=building)
    if request.method == "POST" and form.is_valid():
        worker = get_object_or_404(
            Worker,
            email__iexact=form.cleaned_data["worker_email"],
            is_active=True,
        )
        with transaction.atomic():
            assignment, _ = PropertyWorkerAssignment.objects.update_or_create(
                building=building,
                worker=worker,
                defaults={"manager": request.user, "status": "active", "revoked_at": None},
            )
            record_property_event(
                request.user, "worker_assigned", building,
                worker_id=worker.pk, assignment_id=assignment.pk,
            )
        messages.success(request, f"{worker.full_name} can now see maintenance issues for {building.building_name}.")
        return redirect("management_assignments")

    return render(request, "management/assign_worker.html", {"form": form, "building": building})


@login_required
@require_POST
def respond_to_invitation(request, token, response):
    invitation = get_object_or_404(PropertyManagerInvitation, token=token)
    if invitation.invited_user_id != request.user.pk:
        return HttpResponseForbidden("This invitation belongs to another account.")
    if not invitation.is_open:
        messages.error(request, "This invitation is no longer open.")
        return redirect("manager_dashboard")
    if response not in {"accept", "decline"}:
        return redirect("manager_dashboard")

    assignment = get_object_or_404(
        PropertyManagerAssignment,
        building=invitation.building,
        manager=request.user,
    )
    now = timezone.now()
    invitation.status = "accepted" if response == "accept" else "declined"
    invitation.responded_at = now
    assignment.status = "accepted" if response == "accept" else "declined"
    assignment.accepted_at = now if response == "accept" else None
    with transaction.atomic():
        invitation.save(update_fields=["status", "responded_at"])
        assignment.save(update_fields=["status", "accepted_at"])
        if response == "accept":
            ensure_role(request.user, "staff" if invitation.invitation_type == "staff" else "manager")
        record_property_event(request.user, f"manager_invitation_{invitation.status}", invitation.building)
    messages.success(request, "Property assignment accepted." if response == "accept" else "Invitation declined.")
    return redirect("manager_dashboard")


@login_required
@require_POST
def revoke_assignment(request, assignment_pk):
    assignment = get_object_or_404(PropertyManagerAssignment, pk=assignment_pk)
    if not can_revoke_staff(request.user, assignment):
        return HttpResponseForbidden("You are not authorised to revoke this assignment.")
    assignment.status = "revoked"
    assignment.revoked_at = timezone.now()
    assignment.save(update_fields=["status", "revoked_at"])
    record_property_event(request.user, "manager_assignment_revoked", assignment.building, manager_id=assignment.manager_id)
    messages.success(request, "Manager access revoked.")
    return redirect("management_assignments")


@login_required
@require_POST
def revoke_worker_assignment(request, assignment_pk):
    assignment = get_object_or_404(
        PropertyWorkerAssignment.objects.select_related("building"), pk=assignment_pk
    )
    if not can_invite_staff(request.user, assignment.building) or assignment.manager_id != request.user.pk:
        return HttpResponseForbidden("You are not authorised to revoke this worker.")
    assignment.status = "revoked"
    assignment.revoked_at = timezone.now()
    assignment.save(update_fields=["status", "revoked_at"])
    record_property_event(request.user, "worker_assignment_revoked", assignment.building, worker_id=assignment.worker_id)
    messages.success(request, "Worker access revoked.")
    return redirect("management_assignments")
