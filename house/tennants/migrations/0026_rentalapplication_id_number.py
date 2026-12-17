from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("tennants", "0025_public_showing_requests")]

    operations = [
        migrations.AddField(
            model_name="rentalapplication",
            name="id_number",
            field=models.CharField(blank=True, max_length=10, null=True),
        ),
    ]
