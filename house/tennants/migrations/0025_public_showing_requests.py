from django.db import migrations, models
import django.db.models.deletion
import phonenumber_field.modelfields


def copy_application_houses(apps, schema_editor):
    ShowingRequest = apps.get_model("tennants", "ShowingRequest")
    for showing in ShowingRequest.objects.select_related("application").filter(
        application__isnull=False, house__isnull=True
    ):
        showing.house_id = showing.application.house_id
        showing.save(update_fields=["house"])


class Migration(migrations.Migration):
    dependencies = [("tennants", "0024_issue_workorder")]

    operations = [
        migrations.AddField(
            model_name="showingrequest",
            name="house",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="showing_requests",
                to="tennants.house",
            ),
        ),
        migrations.AddField(
            model_name="showingrequest",
            name="full_name",
            field=models.CharField(blank=True, max_length=120),
        ),
        migrations.AddField(
            model_name="showingrequest",
            name="email",
            field=models.EmailField(blank=True, max_length=254),
        ),
        migrations.AddField(
            model_name="showingrequest",
            name="phone",
            field=phonenumber_field.modelfields.PhoneNumberField(blank=True, max_length=128),
        ),
        migrations.RunPython(copy_application_houses, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="showingrequest",
            name="application",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="showings",
                to="tennants.rentalapplication",
            ),
        ),
    ]
