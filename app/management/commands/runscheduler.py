import re
import time
from datetime import timedelta
from django.core.management.base import BaseCommand
from django.utils import timezone
from django.db import transaction

from app.models import ScheduledTask
from app.tasks import execute_task_instance

POLL_SECONDS = 15
MAX_ATTEMPTS = 3

_RETRY_DELAY_RE = re.compile(r"retry_in:(\d+)")


def _parse_retry_delay(detail: str | None) -> int | None:
    if not detail:
        return None
    match = _RETRY_DELAY_RE.search(str(detail))
    if not match:
        return None
    try:
        return int(match.group(1))
    except ValueError:
        return None

class Command(BaseCommand):
    help = "Runs a simple scheduler loop to execute due ScheduledTask items."

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS("Scheduler started. Polling every %ss" % POLL_SECONDS))
        while True:
            try:
                self.process_due_tasks()
            except Exception as e:
                self.stderr.write(self.style.ERROR(f"Scheduler loop error: {e}"))
            time.sleep(POLL_SECONDS)

    def process_due_tasks(self):
        now = timezone.now()
        # Fetch a small batch of due tasks
        due = list(ScheduledTask.objects.filter(status="scheduled", run_at__lte=now).order_by("run_at")[:20])
        if not due:
            return

        for task in due:
            # Try to atomically claim the task (avoid races if multiple schedulers run)
            claimed = self._claim_task(task.id)
            if not claimed:
                continue

            self.stdout.write(f"Running task #{task.id}: {task.action} @ {task.run_at}")
            ok, detail = execute_task_instance(task)

            # Reload (to see freshest attempts/status)
            task.refresh_from_db()

            retry_delay = _parse_retry_delay(detail)
            if not ok and retry_delay is not None:
                task.run_at = timezone.now() + timedelta(minutes=retry_delay)
                task.status = "scheduled"
                task.last_error = detail
                task.save(update_fields=["run_at", "status", "last_error", "updated_at"])
                self.stderr.write(self.style.WARNING(f"Task #{task.id} deferred {retry_delay}m: {detail}"))
                continue

            if ok:
                task.status = "done"
                task.attempts = task.attempts + 1
                task.last_error = None
                task.save(update_fields=["status", "attempts", "last_error", "updated_at"])
                self.stdout.write(self.style.SUCCESS(f"Task #{task.id} done: {detail}"))
            else:
                task.attempts = task.attempts + 1
                if task.attempts >= MAX_ATTEMPTS:
                    task.status = "failed"
                    task.last_error = detail
                    task.save(update_fields=["status", "attempts", "last_error", "updated_at"])
                    self.stderr.write(self.style.ERROR(f"Task #{task.id} failed permanently: {detail}"))
                else:
                    # simple exponential backoff: 1, 2, 4 minutes…
                    delay_min = 2 ** (task.attempts - 1)
                    task.run_at = timezone.now() + timedelta(minutes=delay_min)
                    task.status = "scheduled"
                    task.last_error = detail
                    task.save(update_fields=["run_at", "status", "attempts", "last_error", "updated_at"])
                    self.stderr.write(self.style.WARNING(f"Task #{task.id} retry in {delay_min}m: {detail}"))

    def _claim_task(self, task_id: int) -> bool:
        # transition scheduled -> running atomically (returns True if this process won)
        with transaction.atomic():
            updated = ScheduledTask.objects.filter(id=task_id, status="scheduled").update(status="running")
            return updated == 1
import time
from datetime import timedelta
from django.core.management.base import BaseCommand
from django.utils import timezone
from django.db import transaction

from app.models import ScheduledTask
from app.tasks import execute_task_instance

POLL_SECONDS = 15
MAX_ATTEMPTS = 3

class Command(BaseCommand):
    help = "Runs a simple scheduler loop to execute due ScheduledTask items."

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS("Scheduler started. Polling every %ss" % POLL_SECONDS))
        while True:
            try:
                self.process_due_tasks()
            except Exception as e:
                self.stderr.write(self.style.ERROR(f"Scheduler loop error: {e}"))
            time.sleep(POLL_SECONDS)

    def process_due_tasks(self):
        now = timezone.now()
        # Fetch a small batch of due tasks
        due = list(ScheduledTask.objects.filter(status="scheduled", run_at__lte=now).order_by("run_at")[:20])
        if not due:
            return

        for task in due:
            # Try to atomically claim the task (avoid races if multiple schedulers run)
            claimed = self._claim_task(task.id)
            if not claimed:
                continue

            self.stdout.write(f"Running task #{task.id}: {task.action} @ {task.run_at}")
            ok, detail = execute_task_instance(task)

            # Reload (to see freshest attempts/status)
            task.refresh_from_db()

            retry_delay = _parse_retry_delay(detail)
            if not ok and retry_delay is not None:
                task.run_at = timezone.now() + timedelta(minutes=retry_delay)
                task.status = "scheduled"
                task.last_error = detail
                task.save(update_fields=["run_at", "status", "last_error", "updated_at"])
                self.stderr.write(self.style.WARNING(f"Task #{task.id} deferred {retry_delay}m: {detail}"))
                continue

            if ok:
                task.status = "done"
                task.attempts = task.attempts + 1
                task.last_error = None
                task.save(update_fields=["status", "attempts", "last_error", "updated_at"])
                self.stdout.write(self.style.SUCCESS(f"Task #{task.id} done: {detail}"))
            else:
                task.attempts = task.attempts + 1
                if task.attempts >= MAX_ATTEMPTS:
                    task.status = "failed"
                    task.last_error = detail
                    task.save(update_fields=["status", "attempts", "last_error", "updated_at"])
                    self.stderr.write(self.style.ERROR(f"Task #{task.id} failed permanently: {detail}"))
                else:
                    # simple exponential backoff: 1, 2, 4 minutes…
                    delay_min = 2 ** (task.attempts - 1)
                    task.run_at = timezone.now() + timedelta(minutes=delay_min)
                    task.status = "scheduled"
                    task.last_error = detail
                    task.save(update_fields=["run_at", "status", "attempts", "last_error", "updated_at"])
                    self.stderr.write(self.style.WARNING(f"Task #{task.id} retry in {delay_min}m: {detail}"))

    def _claim_task(self, task_id: int) -> bool:
        # transition scheduled -> running atomically (returns True if this process won)
        with transaction.atomic():
            updated = ScheduledTask.objects.filter(id=task_id, status="scheduled").update(status="running")
            return updated == 1
