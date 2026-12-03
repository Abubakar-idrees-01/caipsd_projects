from django.core.management.base import BaseCommand

from assignments.services import expire_offers


class Command(BaseCommand):
    help = 'Expire outstanding assignment offers past their response deadline.'

    def handle(self, *args, **options):
        expired_count = expire_offers()
        self.stdout.write(self.style.SUCCESS(f'Expired {expired_count} offer(s).'))
