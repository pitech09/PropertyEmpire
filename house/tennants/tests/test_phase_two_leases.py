from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase

from tennants.models import (
    FlatBuilding,
    House,
    Lease,
    LeaseAcknowledgement,
    LeaseVersion,
    Tenant,
)
from tennants.services.leases import acknowledge_lease


class LeaseWorkflowTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user("owner", password="pass12345")
        self.tenant_user = User.objects.create_user("tenant", password="pass12345")
        self.other_user = User.objects.create_user("other", password="pass12345")
        building = FlatBuilding.objects.create(
            user=self.owner, building_name="Main", address="Maseru", number_of_houses=1
        )
        house = House.objects.create(
            user=self.owner, flat_building=building, house_number="1", house_rent_amount=1000
        )
        self.tenant = Tenant.objects.create(
            user=self.tenant_user, full_name="Tenant One", email="tenant@example.com",
            phone="+12025550101", id_number="TENANT001", house=house,
        )
        self.lease = Lease.objects.create(
            house=house, tenant=self.tenant, created_by=self.owner,
            commencement_date=date(2026, 1, 1), termination_date=date(2026, 12, 31),
            monthly_rent=Decimal("1000"), security_deposit=Decimal("1000"),
        )

    def test_lease_rejects_wrong_dates(self):
        self.lease.termination_date = date(2025, 12, 31)
        with self.assertRaises(ValidationError):
            self.lease.full_clean()

    def test_tenant_can_acknowledge_only_own_lease_version(self):
        version = LeaseVersion.objects.create(
            lease=self.lease, version_number=1, snapshot={},
            pdf="leases/test.pdf", content_hash="hash", created_by=self.owner,
        )
        acknowledgement = acknowledge_lease(version, self.tenant, "accepted", "Reviewed")
        self.assertEqual(acknowledgement.status, "accepted")
        self.assertEqual(LeaseAcknowledgement.objects.count(), 1)
        self.lease.refresh_from_db()
        self.assertEqual(self.lease.status, "accepted")

    def test_other_user_cannot_acknowledge_lease(self):
        version = LeaseVersion.objects.create(
            lease=self.lease, version_number=1, snapshot={},
            pdf="leases/test.pdf", content_hash="hash", created_by=self.owner,
        )
        other_tenant = Tenant.objects.create(
            user=self.other_user, full_name="Other Tenant", email="other@example.com",
            phone="+12025550102", id_number="TENANT002", house=None, is_active=False,
        )
        with self.assertRaises(PermissionError):
            acknowledge_lease(version, other_tenant, "accepted")
