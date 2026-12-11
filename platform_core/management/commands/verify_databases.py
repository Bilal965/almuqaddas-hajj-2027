"""Verify Master and Tenant databases cleanly without auto-creating empty SQLite files."""
from django.core.management.base import BaseCommand, CommandError

from platform_core.db_safety import DatabaseIntegrityError, verify_runtime_databases


class Command(BaseCommand):
    help = 'Verify Master DB and all active Tenant databases exist, are valid, and match configured paths.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--quick-check',
            action='store_true',
            help='Run SQLite PRAGMA quick_check on every SQLite database file.',
        )
        parser.add_argument(
            '--strict-external',
            action='store_true',
            help='Fail if databases, media, logs, or backups resolve inside the Git repository directory.',
        )

    def handle(self, *args, **options):
        try:
            report = verify_runtime_databases(
                check_tenants=True,
                run_quick_check=options['quick_check'],
                strict_external=options['strict_external'],
            )
        except DatabaseIntegrityError as exc:
            raise CommandError(str(exc)) from exc

        master = report['master']
        self.stdout.write(self.style.SUCCESS(f'Master DB OK: {master}'))
        for tenant in report['tenants']:
            self.stdout.write(self.style.SUCCESS(f"Tenant [{tenant['slug']}] OK: {tenant}"))
        for warn in report['warnings']:
            self.stdout.write(self.style.WARNING(warn))
