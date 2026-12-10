"""
Management command to create an Administrator account cleanly (SRS 4.1.3).
Usage: python manage.py create_admin --email admin@giki.edu.pk --name "Campus Moderator" --password "..."
"""

from django.core.management.base import BaseCommand, CommandError

from core.models import User
from core.services import record_audit


class Command(BaseCommand):
    help = 'Create an Administrator account (only sanctioned server-side creation path).'

    def add_arguments(self, parser):
        parser.add_argument('--email', required=True, help='Administrator email address')
        parser.add_argument('--name', required=True, help='Administrator full name')
        parser.add_argument('--password', required=True, help='Password (minimum 8 characters)')

    def handle(self, *args, **options):
        email = options['email'].strip().lower()
        name = options['name'].strip()
        password = options['password']

        if len(password) < 8:
            raise CommandError('Password must be at least 8 characters long.')
        if User.objects.filter(email__iexact=email).exists():
            raise CommandError(f'A user with email {email} already exists.')

        admin_user = User.objects.create_superuser(
            email=email,
            name=name,
            password=password,
            role_admin=True,
            role_traveler=True,
            pilot_consent=True,
        )
        record_audit(
            admin_user,
            'ADMIN_CREATE',
            f'User #{admin_user.pk} ({admin_user.email})',
            reason='Created via server management command.',
        )
        self.stdout.write(self.style.SUCCESS(f'Administrator account created: {admin_user.email}'))
