from django.db import migrations


PLANS = (
    ("Starter", "starter", "individual", "150.00", 5, 1, [
        "tenant_portal", "maintenance_work_orders", "lease_management",
    ]),
    ("Professional", "professional", "professional", "450.00", 25, 5, [
        "sms_rent_reminders", "tenant_portal", "maintenance_work_orders",
        "vendor_bidding", "advanced_reporting", "multi_staff", "lease_management",
        "marketplace_publish", "investment_analytics",
    ]),
    ("Enterprise", "enterprise", "enterprise", "1200.00", None, None, [
        "sms_rent_reminders", "tenant_portal", "maintenance_work_orders",
        "vendor_bidding", "advanced_reporting", "multi_staff", "lease_management",
        "marketplace_publish", "investment_analytics",
    ]),
    ("Marketplace", "marketplace", "marketplace", "300.00", 10, 2, [
        "tenant_portal", "maintenance_work_orders", "lease_management",
        "marketplace_publish", "investment_analytics",
    ]),
    ("Institutional", "institutional", "institutional", "2500.00", None, None, [
        "tenant_portal", "maintenance_work_orders", "vendor_bidding",
        "advanced_reporting", "multi_staff", "lease_management",
        "marketplace_publish", "investment_analytics",
    ]),
)


def seed_plans(apps, schema_editor):
    SubscriptionPlan = apps.get_model("tennants", "SubscriptionPlan")
    for name, slug, category, price, property_limit, user_limit, features in PLANS:
        SubscriptionPlan.objects.update_or_create(
            slug=slug,
            defaults={
                "name": name,
                "category": category,
                "price": price,
                "billing_cycle": "monthly",
                "property_limit": property_limit,
                "user_limit": user_limit,
                "features": features,
                "is_active": True,
            },
        )


class Migration(migrations.Migration):
    dependencies = [("tennants", "0031_subscription_billing_foundation")]
    operations = [migrations.RunPython(seed_plans, migrations.RunPython.noop)]
