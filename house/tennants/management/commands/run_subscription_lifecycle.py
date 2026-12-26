from django.core.management.base import BaseCommand

from tennants.tasks import (
    expire_past_due_subscriptions,
    process_renewals,
    process_trial_expirations,
)


class Command(BaseCommand):
    help = "Run the three subscription lifecycle tasks once, in order."

    def handle(self, *args, **options):
        for label, task in (
            ("process_trial_expirations", process_trial_expirations),
            ("process_renewals", process_renewals),
            ("expire_past_due_subscriptions", expire_past_due_subscriptions),
        ):
            counts = task.run()
            self.stdout.write(f"{label}: {counts}")
