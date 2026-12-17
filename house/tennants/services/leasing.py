import calendar

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from tennants.models import House, Lease, LeaseChecklistItem, LeaseRenewal, RentalApplication, Tenant
from tennants.services.tenant_accounts import create_tenant_login_user


def _add_months(value, months):
    month_index = value.month - 1 + months
    year = value.year + month_index // 12
    month = month_index % 12 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def convert_application_to_lease(application, actor, id_number=None):
    """Convert an approved application into a tenant and draft lease once."""
    with transaction.atomic():
        locked_application = RentalApplication.objects.select_for_update().select_related(
            "house", "house__flat_building"
        ).get(pk=application.pk)
        if locked_application.status != "approved":
            raise ValidationError("Only approved applications can be converted.")
        if locked_application.tenant_id or locked_application.lease_id:
            raise ValidationError("This application has already been converted.")
        if not locked_application.desired_move_in_date:
            raise ValidationError("Set a move-in date before converting this application.")
        if locked_application.lease_term_months < 1:
            raise ValidationError("Lease term must be at least one month.")
        id_number = str(id_number or locked_application.id_number or "").strip()
        if not id_number:
            raise ValidationError("Tenant ID number is required before conversion.")

        house = House.objects.select_for_update().get(pk=locked_application.house_id)
        if house.occupation or house.tenants.filter(is_active=True).exists():
            raise ValidationError("This house is no longer vacant.")
        if Tenant.objects.filter(email__iexact=locked_application.email).exists():
            raise ValidationError("A tenant already uses this email address.")
        if Tenant.objects.filter(id_number__iexact=id_number).exists():
            raise ValidationError("A tenant already uses this ID number.")

        user, password = create_tenant_login_user(
            locked_application.full_name,
            email=locked_application.email,
            phone=locked_application.phone,
            id_number=id_number,
        )
        tenant = Tenant.objects.create(
            user=user,
            full_name=locked_application.full_name,
            email=locked_application.email,
            phone=locked_application.phone,
            id_number=id_number,
            house=house,
            rent_due_date=locked_application.desired_move_in_date,
        )
        lease = Lease.objects.create(
            house=house,
            tenant=tenant,
            created_by=actor,
            status="draft",
            commencement_date=locked_application.desired_move_in_date,
            termination_date=_add_months(
                locked_application.desired_move_in_date, locked_application.lease_term_months
            ),
            monthly_rent=house.house_rent_amount,
            security_deposit=house.deposit_amount,
            payment_methods=["mobile_money", "bank_transfer", "cash"],
        )
        create_move_in_checklist(lease)
        locked_application.tenant = tenant
        locked_application.lease = lease
        locked_application.save(update_fields=["tenant", "lease"])
        return tenant, lease, password


def create_move_in_checklist(lease):
    defaults = [
        "Confirm tenant identity and contact details",
        "Record meter readings and utility handover",
        "Complete condition report and photograph rooms",
        "Confirm security deposit and first rent payment",
        "Hand over keys and access devices",
    ]
    for sort_order, label in enumerate(defaults, start=1):
        LeaseChecklistItem.objects.get_or_create(
            lease=lease, label=label, defaults={"sort_order": sort_order}
        )


def request_lease_renewal(lease, actor, months=12, proposed_rent=None, note=""):
    if months < 1 or months > 60:
        raise ValidationError("Renewal term must be between 1 and 60 months.")
    start = lease.termination_date
    end = _add_months(start, months)
    return LeaseRenewal.objects.create(
        lease=lease,
        proposed_start_date=start,
        proposed_end_date=end,
        proposed_rent=proposed_rent or lease.monthly_rent,
        requested_by=actor,
        note=note[:2000],
    )
