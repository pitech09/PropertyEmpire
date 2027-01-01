from django.db import migrations, models


STARTER_FEATURES = ["tenant_portal", "maintenance_work_orders", "lease_management"]
STANDARD_FEATURES = [
    "sms_rent_reminders", "tenant_portal", "maintenance_work_orders",
    "vendor_bidding", "advanced_reporting", "multi_staff", "lease_management",
]
PROFESSIONAL_FEATURES = STANDARD_FEATURES + ["marketplace_publish", "investment_analytics"]


def standardize_plans(apps, schema_editor):
    SubscriptionPlan = apps.get_model("tennants", "SubscriptionPlan")
    plans = (
        ("Starter", "starter", "starter", "150.00", 5, 1, STARTER_FEATURES),
        ("Standard", "standard", "standard", "300.00", 10, 3, STANDARD_FEATURES),
        ("Professional", "professional", "professional", "450.00", 25, 5, PROFESSIONAL_FEATURES),
    )
    active_slugs = {slug for _, slug, *_ in plans}
    SubscriptionPlan.objects.exclude(slug__in=active_slugs).update(is_active=False)
    for name, slug, category, price, property_limit, user_limit, features in plans:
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
    dependencies = [("tennants", "0032_seed_subscription_plans")]
    operations = [
        migrations.AlterField(
            model_name="subscriptionplan",
            name="category",
            field=models.CharField(
                choices=[
                    ("starter", "Starter"),
                    ("standard", "Standard"),
                    ("individual", "Individual landlord"),
                    ("professional", "Professional manager"),
                    ("enterprise", "Enterprise"),
                    ("marketplace", "Marketplace"),
                    ("institutional", "Institutional"),
                ],
                max_length=20,
            ),
        ),
        migrations.RunPython(standardize_plans, migrations.RunPython.noop),
    ]
