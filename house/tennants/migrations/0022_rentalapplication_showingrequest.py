import django.db.models.deletion
import uuid
from django.conf import settings
from django.db import migrations, models
import phonenumber_field.modelfields
from django.utils import timezone


class Migration(migrations.Migration):
    dependencies = [("tennants", "0021_paymentattempt")]

    operations = [
        migrations.CreateModel(
            name="RentalApplication",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("reference", models.CharField(editable=False, max_length=32, unique=True)),
                ("full_name", models.CharField(max_length=120)),
                ("email", models.EmailField(max_length=254)),
                ("phone", phonenumber_field.modelfields.PhoneNumberField(max_length=128, region=None)),
                ("income_amount", models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True)),
                ("occupants", models.PositiveSmallIntegerField(default=1)),
                ("desired_move_in_date", models.DateField(blank=True, null=True)),
                ("lease_term_months", models.PositiveSmallIntegerField(default=12)),
                ("message", models.TextField(blank=True)),
                ("status", models.CharField(choices=[("submitted", "Submitted"), ("under_review", "Under review"), ("approved", "Approved"), ("rejected", "Rejected"), ("withdrawn", "Withdrawn")], db_index=True, default="submitted", max_length=20)),
                ("decision_note", models.TextField(blank=True)),
                ("submitted_at", models.DateTimeField(auto_now_add=True)),
                ("reviewed_at", models.DateTimeField(blank=True, null=True)),
                ("applicant_user", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="rental_applications", to=settings.AUTH_USER_MODEL)),
                ("house", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="rental_applications", to="tennants.house")),
                ("reviewed_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="rental_applications_reviewed", to=settings.AUTH_USER_MODEL)),
                ("lease", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="rental_application", to="tennants.lease")),
                ("tenant", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="rental_application", to="tennants.tenant")),
            ],
            options={"ordering": ("-submitted_at",)},
        ),
        migrations.CreateModel(
            name="ShowingRequest",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("requested_for", models.DateTimeField()),
                ("status", models.CharField(choices=[("requested", "Requested"), ("confirmed", "Confirmed"), ("completed", "Completed"), ("cancelled", "Cancelled")], db_index=True, default="requested", max_length=20)),
                ("notes", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("application", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="showings", to="tennants.rentalapplication")),
                ("reviewed_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ("requested_for", "-created_at")},
        ),
        migrations.AddConstraint(
            model_name="rentalapplication",
            constraint=models.UniqueConstraint(condition=models.Q(("status__in", ("submitted", "under_review", "approved"))), fields=("house", "email"), name="one_active_application_per_house_email"),
        ),
    ]
