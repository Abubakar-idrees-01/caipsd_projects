import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Create a timestamped SQLite or PostgreSQL database backup.'

    def add_arguments(self, parser):
        parser.add_argument('--output-dir', default=str(settings.BASE_DIR / 'backups'))

    def handle(self, *args, **options):
        output_dir = Path(options['output_dir']).resolve()
        output_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime('%Y%m%d-%H%M%S')
        database_url = os.getenv('DATABASE_URL', '')

        if database_url.startswith('postgresql://'):
            target = output_dir / f'caipsd-{timestamp}.dump'
            try:
                with target.open('wb') as backup_file:
                    subprocess.run(
                        ['pg_dump', '--format=custom', database_url],
                        stdout=backup_file,
                        check=True,
                    )
            except FileNotFoundError as error:
                target.unlink(missing_ok=True)
                raise CommandError('pg_dump is required for PostgreSQL backups.') from error
            except subprocess.CalledProcessError as error:
                target.unlink(missing_ok=True)
                raise CommandError(f'pg_dump failed with exit code {error.returncode}.') from error
        else:
            source = settings.DATABASES['default']['NAME']
            if not Path(source).exists():
                raise CommandError(f'SQLite database was not found: {source}')
            target = output_dir / f'caipsd-{timestamp}.sqlite3'
            shutil.copy2(source, target)

        target.chmod(0o600)
        self.stdout.write(self.style.SUCCESS(f'Backup created: {target}'))
