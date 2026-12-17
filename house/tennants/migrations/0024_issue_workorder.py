import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("tennants", "0023_leasechecklistitem_leaserenewal")]

    operations = [
        migrations.AddField(model_name="issue", name="category", field=models.CharField(choices=[("plumbing", "Plumbing"), ("electrical", "Electrical"), ("structural", "Structural"), ("appliance", "Appliance"), ("security", "Security"), ("other", "Other")], db_index=True, default="other", max_length=20)),
        migrations.AddField(model_name="issue", name="is_emergency", field=models.BooleanField(db_index=True, default=False)),
        migrations.AddField(model_name="issue", name="photo", field=models.ImageField(blank=True, null=True, upload_to="maintenance/")),
        migrations.AddField(model_name="issue", name="priority", field=models.CharField(choices=[("low", "Low"), ("normal", "Normal"), ("high", "High"), ("emergency", "Emergency")], db_index=True, default="normal", max_length=20)),
        migrations.CreateModel(
            name="MaintenanceWorkOrder",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("status", models.CharField(choices=[("assigned", "Assigned"), ("scheduled", "Scheduled"), ("in_progress", "In progress"), ("completed", "Completed"), ("cancelled", "Cancelled")], db_index=True, default="assigned", max_length=20)),
                ("scheduled_for", models.DateTimeField(blank=True, null=True)),
                ("approved_amount", models.DecimalField(blank=True, decimal_places=2, max_digits=10, null=True)),
                ("actual_amount", models.DecimalField(blank=True, decimal_places=2, max_digits=10, null=True)),
                ("vendor_reference", models.CharField(blank=True, max_length=160)),
                ("completion_notes", models.TextField(blank=True)),
                ("started_at", models.DateTimeField(blank=True, null=True)),
                ("completed_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("issue", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="work_order", to="tennants.issue")),
                ("worker", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="work_orders", to="tennants.worker")),
            ],
            options={"ordering": ("-created_at",)},
        ),
    ]
