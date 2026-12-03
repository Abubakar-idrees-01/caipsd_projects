import secrets
from datetime import time, timedelta
from pathlib import Path

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from accounts.models import User
from availability.models import AvailabilitySlot
from interns.models import InternProfile, InternSkill, Skill
from tasks.models import Task, TaskSkillRequirement
from teams.models import Team, TeamMembership


DEMO_ACCOUNTS = (
    ('admin.demo@caipsd.local', 'Admin Demo', 'admin'),
    ('lead.demo@caipsd.local', 'Lead Demo', 'lead'),
    ('intern.demo@caipsd.local', 'Intern Demo', 'intern'),
)
CREDENTIALS_FILE = Path.home() / '.config' / 'caipsd' / 'IOP_LOCAL_DEMO_CREDENTIALS.txt'


class Command(BaseCommand):
    help = 'Create a local demo team, accounts, availability, skill, and starter task.'

    def handle(self, *args, **options):
        passwords = {email: secrets.token_urlsafe(24) for email, _, _ in DEMO_ACCOUNTS}
        with transaction.atomic():
            users = {}
            for email, display_name, role in DEMO_ACCOUNTS:
                user, _ = User.objects.get_or_create(
                    email=email,
                    defaults={
                        'first_name': display_name.split()[0],
                        'last_name': 'Demo',
                        'is_staff': role == 'admin',
                        'is_superuser': role == 'admin',
                        'is_active': True,
                    },
                )
                user.first_name = display_name.split()[0]
                user.last_name = 'Demo'
                user.is_active = True
                if role == 'admin':
                    user.is_staff = True
                    user.is_superuser = True
                user.set_password(passwords[email])
                user.save()
                users[role] = user

            team, _ = Team.objects.get_or_create(
                name='Demo · AI & Technology',
                defaults={'description': 'Local-only sample team for platform walkthroughs.'},
            )
            team.is_active = True
            team.save(update_fields=('is_active',))
            TeamMembership.objects.update_or_create(
                user=users['lead'],
                team=team,
                defaults={'role': TeamMembership.Role.LEAD, 'is_active': True, 'left_at': None},
            )
            TeamMembership.objects.update_or_create(
                user=users['intern'],
                team=team,
                defaults={'role': TeamMembership.Role.INTERN, 'is_active': True, 'left_at': None},
            )

            profile, _ = InternProfile.objects.get_or_create(
                user=users['intern'],
                defaults={'default_weekly_capacity': 10, 'timezone': 'Asia/Karachi'},
            )
            profile.default_weekly_capacity = 10
            profile.timezone = 'Asia/Karachi'
            profile.save(update_fields=('default_weekly_capacity', 'timezone'))

            skill, _ = Skill.objects.get_or_create(name='Data analysis', defaults={'category': 'AI & Data'})
            skill.is_active = True
            skill.save(update_fields=('is_active',))
            InternSkill.objects.update_or_create(
                intern=profile,
                skill=skill,
                defaults={
                    'proficiency': 3,
                    'experience_months': 3,
                    'verification_status': InternSkill.VerificationStatus.VERIFIED,
                    'verified_by': users['lead'],
                    'verified_at': timezone.now(),
                },
            )
            for weekday in range(7):
                AvailabilitySlot.objects.get_or_create(
                    intern=profile,
                    weekday=weekday,
                    start_time=time(9),
                    end_time=time(17),
                    defaults={'is_active': True},
                )

            task, created = Task.objects.get_or_create(
                team=team,
                title='Review the sample data dashboard',
                defaults={
                    'created_by': users['lead'],
                    'description': 'Review a sample data dashboard and write down three clear observations for the team.',
                    'priority': Task.Priority.MEDIUM,
                    'scheduling_type': Task.SchedulingType.FLEXIBLE,
                    'deadline': timezone.now() + timedelta(days=7),
                    'required_interns': 1,
                    'hours_per_intern': 2,
                    'min_session_minutes': 60,
                    'status': Task.Status.OPEN,
                },
            )
            if not created:
                task.status = Task.Status.OPEN
                task.deadline = timezone.now() + timedelta(days=7)
                task.save(update_fields=('status', 'deadline', 'updated_at'))
            TaskSkillRequirement.objects.update_or_create(
                task=task,
                skill=skill,
                defaults={
                    'minimum_proficiency': 2,
                    'is_mandatory': True,
                    'require_verified': True,
                },
            )

            lines = [
                'CAIPSD Intern Platform — LOCAL DEMO CREDENTIALS',
                'Generated by: python manage.py seed_demo_data',
                'Local development only. These credentials are for sample data, never production.',
                'The command regenerates these passwords each time it runs.',
                '',
            ]
            for email, display_name, role in DEMO_ACCOUNTS:
                lines.extend((
                    f'{display_name} ({role})',
                    f'Email: {email}',
                    f'Password: {passwords[email]}',
                    '',
                ))
            CREDENTIALS_FILE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            CREDENTIALS_FILE.parent.chmod(0o700)
            CREDENTIALS_FILE.write_text('\n'.join(lines), encoding='utf-8')
            CREDENTIALS_FILE.chmod(0o600)

        self.stdout.write(self.style.SUCCESS('Local demo users and walkthrough data are ready.'))
        self.stdout.write('Credentials saved outside the repository at ~/.config/caipsd/IOP_LOCAL_DEMO_CREDENTIALS.txt.')
        self.stdout.write('Use the lead account to create tasks and run allocation; use the intern account to respond to offers.')
