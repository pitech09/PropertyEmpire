from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("tennants", "0026_rentalapplication_id_number")]

    operations = [
        migrations.AddField(
            model_name="propertymanagerassignment",
            name="assignment_type",
            field=models.CharField(
                choices=[("manager", "Property manager"), ("staff", "Property staff")],
                db_index=True,
                default="manager",
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="propertymanagerinvitation",
            name="invitation_type",
            field=models.CharField(
                choices=[("manager", "Property manager"), ("staff", "Property staff")],
                db_index=True,
                default="manager",
                max_length=20,
            ),
        ),
        migrations.AlterField(
            model_name="userrole",
            name="role",
            field=models.CharField(
                choices=[
                    ("owner", "Property owner"),
                    ("manager", "Property manager"),
                    ("staff", "Property staff"),
                    ("tenant", "Tenant"),
                    ("investor", "Investor"),
                    ("institutional", "Institutional user"),
                ],
                max_length=20,
            ),
        ),
    ]
