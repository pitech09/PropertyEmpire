from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from tennants.models import (
    Expense,
    FlatBuilding,
    House,
    Payment,
    PropertyOwnership,
    PropertyValuation,
    RentCharge,
    Tenant,
)
from tennants.services.investment_metrics import property_metrics


class InvestmentMetricsTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user("owner", password="pass12345")
        self.building = FlatBuilding.objects.create(
            user=self.owner, building_name="Main", address="Maseru", number_of_houses=2
        )
        PropertyOwnership.objects.create(building=self.building, owner_user=self.owner)
        self.house = House.objects.create(
            user=self.owner, flat_building=self.building, house_number="1", house_rent_amount=1000
        )
        House.objects.create(
            user=self.owner, flat_building=self.building, house_number="2", house_rent_amount=1200
        )
        self.tenant = Tenant.objects.create(
            user=self.owner, full_name="Tenant One", email="tenant@example.com",
            phone="+12025550101", id_number="TENANT001", house=self.house,
        )
        charge = RentCharge.objects.create(
            user=self.owner, tenant=self.tenant, year=2026, month=1, amount_due=1000
        )
        Payment.objects.create(
            user=self.owner, tenant=self.tenant, rent_charge=charge, amount=800,
            payment_method="cash",
        )
        Expense.objects.create(
            user=self.owner, flat_building=self.building, category="maintenance",
            amount=100, description="Repair",
        )

    def test_metrics_distinguish_occupancy_collection_and_noi_assumption(self):
        PropertyValuation.objects.create(
            building=self.building, value=Decimal("120000"), valuation_date=date(2026, 1, 1),
            created_by=self.owner, is_verified=True,
        )
        metrics = property_metrics(self.building)
        self.assertEqual(metrics["total_units"], 2)
        self.assertEqual(metrics["occupied_units"], 1)
        self.assertEqual(metrics["collection_rate"], Decimal("80.00"))
        self.assertEqual(metrics["annual_gross_income"], Decimal("12000"))
        self.assertEqual(metrics["annual_noi"], Decimal("11900"))
        self.assertEqual(metrics["gross_yield"], Decimal("10.00"))
        self.assertEqual(metrics["net_yield"], Decimal("9.92"))

    def test_missing_valuation_does_not_invent_yield(self):
        metrics = property_metrics(self.building)
        self.assertIsNone(metrics["property_value"])
        self.assertEqual(metrics["gross_yield"], Decimal("0.00"))
        self.assertEqual(metrics["net_yield"], Decimal("0.00"))
