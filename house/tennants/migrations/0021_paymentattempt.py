import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("tennants", "0020_subscriptionplan_subscription_and_more"),
    ]

    operations = [
        migrations.CreateModel(
            name="PaymentAttempt",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("provider", models.CharField(choices=[("mpesa", "M-Pesa"), ("ecocash", "EcoCash"), ("bank", "Bank transfer"), ("manual", "Manual verification")], max_length=20)),
                ("status", models.CharField(choices=[("pending", "Pending"), ("succeeded", "Succeeded"), ("failed", "Failed"), ("cancelled", "Cancelled")], db_index=True, default="pending", max_length=20)),
                ("amount", models.DecimalField(decimal_places=2, max_digits=10)),
                ("currency", models.CharField(default="LSL", max_length=3)),
                ("idempotency_key", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("external_reference", models.CharField(blank=True, db_index=True, max_length=160)),
                ("failure_reason", models.CharField(blank=True, max_length=255)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("completed_at", models.DateTimeField(blank=True, null=True)),
                ("payment_request", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="attempt", to="tennants.paymentrequest")),
            ],
            options={"ordering": ("-created_at",)},
        ),
        migrations.AddField(
            model_name="paymentrequest",
            name="payment_provider",
            field=models.CharField(choices=[("mpesa", "M-Pesa"), ("ecocash", "EcoCash"), ("bank", "Bank transfer"), ("manual", "Manual verification")], default="manual", max_length=20),
        ),
        migrations.AddConstraint(
            model_name="paymentattempt",
            constraint=models.UniqueConstraint(
                condition=~models.Q(external_reference=""),
                fields=("provider", "external_reference"),
                name="unique_payment_provider_reference",
            ),
        ),
    ]
