"""Lease versioning, PDF generation, and tenant delivery workflows."""

import hashlib
import json

from django.core.files.base import ContentFile
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone

from tennants.models import Lease, LeaseAcknowledgement, LeaseVersion
from tennants.services.property_access import can_access_building, record_property_event


def lease_snapshot(lease):
    rules = lease.rules_snapshot or list(
        lease.house.flat_building.property_rules.filter(is_active=True).values("name", "description")
    )
    landlord = lease.house.flat_building.user
    return {
        "reference": lease.reference,
        "landlord": {
            "name": ((landlord.get_full_name() or landlord.username) if landlord else "Property owner"),
            "email": landlord.email if landlord else "",
        },
        "tenant": {"name": lease.tenant.full_name, "email": lease.tenant.email, "phone": str(lease.tenant.phone)},
        "property": {
            "building": lease.house.flat_building.building_name,
            "address": lease.house.flat_building.address,
            "unit": lease.house.house_number,
            "type": lease.house.house_size,
        },
        "financial": {
            "monthly_rent": str(lease.monthly_rent),
            "security_deposit": str(lease.security_deposit),
            "payment_due_day": lease.payment_due_day,
            "payment_methods": lease.payment_methods,
            "late_payment_terms": lease.late_payment_terms,
            "utilities_terms": lease.utilities_terms,
            "additional_charges": lease.additional_charges,
        },
        "duration": {
            "commencement_date": lease.commencement_date.isoformat(),
            "termination_date": lease.termination_date.isoformat(),
            "renewal_terms": lease.renewal_terms,
            "notice_period": lease.notice_period,
            "early_termination_terms": lease.early_termination_terms,
        },
        "rules": rules,
        "custom_clauses": lease.custom_clauses,
        "created_at": lease.created_at.isoformat() if lease.created_at else timezone.now().isoformat(),
    }


def issue_lease(lease, actor):
    if not can_access_building(actor, lease.house.flat_building, "leases"):
        raise PermissionError("You are not authorised to issue leases for this property.")
    with transaction.atomic():
        try:
            from weasyprint import HTML
        except ImportError as exc:
            raise RuntimeError("Lease PDF generation requires the WeasyPrint dependency.") from exc
        locked = Lease.objects.select_for_update().get(pk=lease.pk)
        snapshot = lease_snapshot(locked)
        pdf_html = render_to_string("leases/lease_pdf.html", {"snapshot": snapshot})
        pdf_bytes = HTML(string=pdf_html).write_pdf()
        digest = hashlib.sha256(pdf_bytes).hexdigest()
        version_number = (locked.versions.order_by("-version_number").values_list("version_number", flat=True).first() or 0) + 1
        version = LeaseVersion(
            lease=locked, version_number=version_number, snapshot=snapshot,
            content_hash=digest, created_by=actor,
        )
        version.pdf.save(f"{locked.reference}-v{version_number}.pdf", ContentFile(pdf_bytes), save=False)
        version.save()
        locked.status = "issued"
        locked.issued_at = timezone.now()
        locked.save(update_fields=["status", "issued_at", "updated_at"])
        LeaseAcknowledgement.objects.update_or_create(
            lease_version=version, tenant=locked.tenant,
            defaults={"status": "pending", "note": "", "reviewed_at": None},
        )
        record_property_event(actor, "lease_issued", locked.house.flat_building, lease_id=locked.pk, version=version_number)
        return version


def acknowledge_lease(version, tenant, status, note=""):
    if status not in {"accepted", "rejected"}:
        raise ValueError("Invalid lease acknowledgement status.")
    if version.lease.tenant_id != tenant.pk:
        raise PermissionError("This lease does not belong to the tenant.")
    acknowledgement, _ = LeaseAcknowledgement.objects.get_or_create(
        lease_version=version, tenant=tenant, defaults={"status": "pending"}
    )
    acknowledgement.status = status
    acknowledgement.note = note[:2000]
    acknowledgement.reviewed_at = timezone.now()
    acknowledgement.save(update_fields=["status", "note", "reviewed_at"])
    version.lease.status = "accepted" if status == "accepted" else "rejected"
    version.lease.save(update_fields=["status", "updated_at"])
    return acknowledgement
