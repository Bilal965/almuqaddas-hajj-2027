"""Run Django migrations safely against every active tenant database."""
from django.core.management.base import BaseCommand, CommandError

from platform_core.database_management import backup_tenant_database, run_tenant_migrations
from platform_core.db_safety import DatabaseIntegrityError, verify_runtime_databases
from platform_core.models import Company


class Command(BaseCommand):
    help = 'Verify and migrate all active READY tenant databases (backing up SQLite DBs first by default).'

    def add_arguments(self, parser):
        parser.add_argument(
            '--skip-backup',
            action='store_true',
            help='Skip pre-migration backup of tenant SQLite databases.',
        )
        parser.add_argument(
            '--company',
            type=str,
            default='',
            help='Optional company slug to migrate a single tenant.',
        )

    def handle(self, *args, **options):
        try:
            verify_runtime_databases(check_tenants=True, run_quick_check=False)
        except DatabaseIntegrityError as exc:
            raise CommandError(str(exc)) from exc

        qs = Company.objects.select_related('db_config').filter(
            status=Company.STATUS_ACTIVE,
            provisioning_status=Company.PROVISION_READY,
        )
        slug = (options.get('company') or '').strip()
        if slug:
            qs = qs.filter(slug=slug)
            if not qs.exists():
                raise CommandError(f'No active READY company found with slug "{slug}".')

        migrated = 0
        for company in qs.order_by('id'):
            if not options['skip_backup']:
                record = backup_tenant_database(
                    company,
                    notes='Pre-migration automated safety snapshot',
                )
                self.stdout.write(f'Backed up [{company.slug}] -> {record.file_path} ({record.file_size} bytes)')
            alias = run_tenant_migrations(company)
            migrated += 1
            self.stdout.write(self.style.SUCCESS(f'Migrated tenant [{company.slug}] ({alias}).'))

        self.stdout.write(self.style.SUCCESS(f'Completed tenant migrations for {migrated} company database(s).'))
