"""Centralized Phase 1 property ownership and manager authorization."""

from django.db.models import Q
from django.utils import timezone

from tennants.models import (
    FlatBuilding,
    OrganisationMembership,
    PropertyAuditEvent,
    PropertyManagerAssignment,
    PropertyManagerInvitation,
    PropertyOwnership,
    UserRole,
)


CAPABILITY_FIELDS = {
    "property": "can_manage_property",
    "tenants": "can_manage_tenants",
    "leases": "can_manage_leases",
    "finance": "can_manage_finance",
    "expenses": "can_manage_expenses",
    "maintenance": "can_manage_maintenance",
    "reports": "can_view_reports",
}


def ensure_role(user, role):
    """Make a role explicit without removing any existing roles."""
    if user and user.is_authenticated:
        UserRole.objects.get_or_create(user=user, role=role)


def owner_buildings(user):
    """Return buildings owned by a user, including legacy records."""
    return FlatBuilding.objects.filter(
        Q(ownership_record__owner_user=user) | Q(user=user)
    ).distinct()


def organisation_admin_buildings(user):
    return FlatBuilding.objects.filter(
        ownership_record__organisation__memberships__user=user,
        ownership_record__organisation__memberships__role__in=("owner", "admin"),
        ownership_record__organisation__memberships__is_active=True,
    ).distinct()


def assigned_buildings(user, capability="property"):
    field = CAPABILITY_FIELDS.get(capability, CAPABILITY_FIELDS["property"])
    return FlatBuilding.objects.filter(
        manager_assignments__manager=user,
        manager_assignments__status="accepted",
        **{f"manager_assignments__{field}": True},
    ).distinct()


def accessible_buildings(user, capability="property"):
    if not user or not user.is_authenticated:
        return FlatBuilding.objects.none()
    if user.is_superuser:
        return FlatBuilding.objects.all()
    return (owner_buildings(user) | organisation_admin_buildings(user) | assigned_buildings(user, capability)).distinct()


def can_access_building(user, building, capability="property"):
    return accessible_buildings(user, capability).filter(pk=building.pk).exists()


def can_manage_assignment(user, building):
    return owner_buildings(user).filter(pk=building.pk).exists() or organisation_admin_buildings(user).filter(pk=building.pk).exists()


def record_property_event(actor, action, building=None, **metadata):
    return PropertyAuditEvent.objects.create(
        actor=actor, building=building, action=action, metadata=metadata
    )


def expire_pending_invitations():
    return PropertyManagerInvitation.objects.filter(
        status="pending", expires_at__lt=timezone.now()
    ).update(status="expired")


def assignment_for(user, building):
    return PropertyManagerAssignment.objects.filter(
        manager=user, building=building, status="accepted"
    ).first()
