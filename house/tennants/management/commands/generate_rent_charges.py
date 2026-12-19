from datetime import date

from django.core.management.base import BaseCommand, CommandError

from tennants.services.rent_charges import generate_due_rent_charges


class Command(BaseCommand):
    help = (
        "Create RentCharges automatically for every active tenant whose rent "
        "due date has arrived. Idempotent - safe to run daily via cron."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--date",
            dest="run_date",
            help="Use YYYY-MM-DD instead of today; useful for controlled catch-up runs.",
        )

    def handle(self, *args, **options):
        run_date = options.get("run_date")
        if run_date:
            try:
                run_date = date.fromisoformat(run_date)
            except ValueError as exc:
                raise CommandError("--date must use YYYY-MM-DD format") from exc

        created = generate_due_rent_charges(today=run_date)
        self.stdout.write(
            self.style.SUCCESS(f"Created {len(created)} rent charge(s).")
        )
        for charge in created:
            self.stdout.write(
                f"  - {charge.tenant.full_name}: {charge.get_month_display()} "
                f"{charge.year} (M{charge.amount_due})"
            )
