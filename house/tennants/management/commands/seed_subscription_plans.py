from django.core.management.base import BaseCommand
from django.db import transaction

from tennants.models import SubscriptionPlan


PLANS = (
    {
        "name": "Starter",
        "slug": "starter",
        "category": "individual",
        "price": "150.00",
        "billing_cycle": "monthly",
        "property_limit": 5,
        "user_limit": 1,
        "features": [
            "tenant_portal",
            "maintenance_work_orders",
            "lease_management",
        ],
    },
    {
        "name": "Professional",
        "slug": "professional",
        "category": "professional",
        "price": "450.00",
        "billing_cycle": "monthly",
        "property_limit": 25,
        "user_limit": 5,
        "features": [
            "sms_rent_reminders",
            "tenant_portal",
            "maintenance_work_orders",
            "vendor_bidding",
            "advanced_reporting",
            "multi_staff",
            "lease_management",
            "marketplace_publish",
            "investment_analytics",
        ],
    },
    {
        "name": "Enterprise",
        "slug": "enterprise",
        "category": "enterprise",
        "price": "1200.00",
        "billing_cycle": "monthly",
        "property_limit": None,
        "user_limit": None,
        "features": [
            "sms_rent_reminders",
            "tenant_portal",
            "maintenance_work_orders",
            "vendor_bidding",
            "advanced_reporting",
            "multi_staff",
            "lease_management",
            "marketplace_publish",
            "investment_analytics",
        ],
    },
    {
        "name": "Marketplace",
        "slug": "marketplace",
        "category": "marketplace",
        "price": "300.00",
        "billing_cycle": "monthly",
        "property_limit": 10,
        "user_limit": 2,
        "features": [
            "tenant_portal",
            "maintenance_work_orders",
            "lease_management",
            "marketplace_publish",
            "investment_analytics",
        ],
    },
    {
        "name": "Institutional",
        "slug": "institutional",
        "category": "institutional",
        "price": "2500.00",
        "billing_cycle": "monthly",
        "property_limit": None,
        "user_limit": None,
        "features": [
            "tenant_portal",
            "maintenance_work_orders",
            "vendor_bidding",
            "advanced_reporting",
            "multi_staff",
            "lease_management",
            "marketplace_publish",
            "investment_analytics",
        ],
    },
)


class Command(BaseCommand):
    help = "Create or update the standard PropertyEmpire subscription plans."

    @transaction.atomic
    def handle(self, *args, **options):
        for plan_data in PLANS:
            slug = plan_data["slug"]
            plan, created = SubscriptionPlan.objects.update_or_create(
                slug=slug,
                defaults=plan_data,
            )
            action = "Created" if created else "Updated"
            self.stdout.write(self.style.SUCCESS(f"{action} {plan.name} ({plan.slug})"))
