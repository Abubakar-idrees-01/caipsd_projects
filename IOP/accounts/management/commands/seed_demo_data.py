import secrets
import random
from datetime import time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from accounts.models import User
from allocation.engine import approve_recommendation, run_allocation
from availability.models import AvailabilitySlot
from assignments.models import AssignmentWeeklyHours, TaskAssignment
from assignments.services import post_progress, respond_to_offer
from interns.models import InternProfile, InternSkill, Skill
from notifications.models import Notification
from tasks.models import Task, TaskSkillRequirement
from teams.models import Team, TeamMembership


TEAM_DEMOS = (
    {
        'slug': 'ai',
        'name': 'Demo · AI & Technology',
        'lead_email': 'lead.demo@caipsd.local',
        'lead_name': 'Alex Morgan',
        'skills': [('Data analysis', 'AI & Data'), ('Python', 'AI & Data'), ('Machine learning', 'AI & Data')],
        'task_titles': ('Explore a sample dataset', 'Write model evaluation notes', 'Build a data cleaning script'),
    },
    {
        'slug': 'design',
        'name': 'Demo · Graphic Design',
        'lead_email': 'design.lead.demo@caipsd.local',
        'lead_name': 'Samira Khan',
        'skills': [('Visual design', 'Design'), ('Figma', 'Design'), ('Brand design', 'Design')],
        'task_titles': ('Prepare a social media pack', 'Review the event poster', 'Create campaign thumbnails'),
    },
    {
        'slug': 'video',
        'name': 'Demo · Video Editing',
        'lead_email': 'video.lead.demo@caipsd.local',
        'lead_name': 'Omar Siddiqui',
        'skills': [('Video editing', 'Video'), ('Motion graphics', 'Video'), ('Audio editing', 'Video')],
        'task_titles': ('Edit the course introduction', 'Add captions to a short clip', 'Prepare a project highlight reel'),
    },
    {
        'slug': 'marketing',
        'name': 'Demo · Digital Marketing',
        'lead_email': 'marketing.lead.demo@caipsd.local',
        'lead_name': 'Noor Ahmed',
        'skills': [('Digital marketing', 'Marketing'), ('Copywriting', 'Marketing'), ('Social media', 'Marketing')],
        'task_titles': ('Draft a launch campaign', 'Review social engagement', 'Write a newsletter outline'),
    },
)
ADMIN_ACCOUNT = ('admin.demo@caipsd.local', 'Platform Admin')
CREDENTIALS_FILE = Path.home() / '.config' / 'caipsd' / 'demo_credentials.txt'
TEAM_MEMBERSHIP_ROLE = TeamMembership.Role


class Command(BaseCommand):
    help = 'Create four demo teams with leads, 3–5 interns each, sample tasks, offers, and private local credentials.'

    def handle(self, *args, **options):
        passwords = {}
        randomizer = random.SystemRandom()
        with transaction.atomic():
            admin = self._ensure_user(*ADMIN_ACCOUNT, password_store=passwords, is_staff=True, is_superuser=True)
            all_intern_count = 0

            for team_data in TEAM_DEMOS:
                lead = self._ensure_user(
                    team_data['lead_email'],
                    team_data['lead_name'],
                    password_store=passwords,
                )
                team, _ = Team.objects.get_or_create(
                    name=team_data['name'],
                    defaults={'description': f"Local demonstration team for {team_data['name'].removeprefix('Demo · ')}."},
                )
                team.is_active = True
                team.save(update_fields=('is_active',))
                TeamMembership.objects.update_or_create(
                    user=lead,
                    team=team,
                    defaults={'role': TEAM_MEMBERSHIP_ROLE.LEAD, 'is_active': True, 'left_at': None},
                )

                skills = []
                for skill_name, category in team_data['skills']:
                    skill, _ = Skill.objects.get_or_create(name=skill_name, defaults={'category': category})
                    if not skill.is_active or skill.category != category:
                        skill.is_active = True
                        skill.category = category
                        skill.save(update_fields=('is_active', 'category'))
                    skills.append(skill)

                existing_profiles = list(InternProfile.objects.filter(
                    user__memberships__team=team,
                    user__memberships__role=TEAM_MEMBERSHIP_ROLE.INTERN,
                    user__memberships__is_active=True,
                    user__is_active=True,
                ).select_related('user').distinct())
                desired_count = len(existing_profiles) if 3 <= len(existing_profiles) <= 5 else randomizer.randint(3, 5)
                interns = existing_profiles[:desired_count]
                for surplus_profile in existing_profiles[desired_count:]:
                    TeamMembership.objects.filter(
                        user=surplus_profile.user,
                        team=team,
                        role=TEAM_MEMBERSHIP_ROLE.INTERN,
                        is_active=True,
                    ).update(is_active=False, left_at=timezone.now())

                if team_data['slug'] == 'ai' and not any(p.user.email == 'intern.demo@caipsd.local' for p in interns):
                    legacy_intern = self._ensure_user('intern.demo@caipsd.local', 'Taylor Intern', password_store=passwords)
                    profile = self._ensure_intern(legacy_intern, lead, skills[0])
                    TeamMembership.objects.update_or_create(
                        user=legacy_intern,
                        team=team,
                        defaults={'role': TEAM_MEMBERSHIP_ROLE.INTERN, 'is_active': True, 'left_at': None},
                    )
                    interns.append(profile)
                    desired_count = max(3, desired_count, len(interns))
                elif team_data['slug'] == 'ai':
                    legacy_intern = next(p.user for p in interns if p.user.email == 'intern.demo@caipsd.local')
                else:
                    legacy_intern = None

                index = 1
                while len(interns) < desired_count:
                    email = f"intern.{team_data['slug']}.{index}.demo@caipsd.local"
                    if any(profile.user.email == email for profile in interns):
                        index += 1
                        continue
                    user = self._ensure_user(email, f"{team_data['slug'].title()} Intern {index}", password_store=passwords)
                    profile = self._ensure_intern(user, lead, skills[(index - 1) % len(skills)])
                    TeamMembership.objects.update_or_create(
                        user=user,
                        team=team,
                        defaults={'role': TEAM_MEMBERSHIP_ROLE.INTERN, 'is_active': True, 'left_at': None},
                    )
                    interns.append(profile)
                    index += 1

                interns.sort(key=lambda profile: profile.user.email)
                all_intern_count += len(interns)
                for intern_index, profile in enumerate(interns):
                    intern_skill = profile.skills.filter(skill__in=skills).order_by('skill__name').first()
                    if intern_skill is None:
                        intern_skill = self._ensure_intern(profile.user, lead, skills[intern_index % len(skills)]).skills.get(skill=skills[intern_index % len(skills)])
                    skill = intern_skill.skill
                    task_title = team_data['task_titles'][intern_index % len(team_data['task_titles'])]
                    if len(interns) > len(team_data['task_titles']):
                        task_title = f'{task_title} · {intern_index + 1}'
                    task, _ = Task.objects.get_or_create(
                        team=team,
                        title=task_title,
                        defaults={
                            'created_by': lead,
                            'description': f'{task_title}. Complete the work, share your progress, and add a short handover note for the team.',
                            'priority': (Task.Priority.MEDIUM, Task.Priority.HIGH, Task.Priority.LOW)[intern_index % 3],
                            'scheduling_type': Task.SchedulingType.FLEXIBLE,
                            'deadline': timezone.now() + timedelta(days=7 + intern_index % 4),
                            'required_interns': 1,
                            'hours_per_intern': 2,
                            'min_session_minutes': 60,
                            'status': Task.Status.OPEN,
                        },
                    )
                    task.created_by = lead
                    task.status = Task.Status.OPEN
                    task.deadline = timezone.now() + timedelta(days=7 + intern_index % 4)
                    task.save(update_fields=('created_by', 'status', 'deadline', 'updated_at'))
                    TaskSkillRequirement.objects.update_or_create(
                        task=task,
                        skill=skill,
                        defaults={
                            'minimum_proficiency': min(3, intern_skill.proficiency),
                            'is_mandatory': True,
                            'require_verified': True,
                        },
                    )

                    run = run_allocation(task, initiated_by=lead)
                    recommendation = run.recommendations.filter(intern=profile, eligible=True).first()
                    if recommendation is None:
                        self.stderr.write(self.style.WARNING(
                            f"Skipped task assignment for {profile.user.email}: {run.status}; review {task.title}."
                        ))
                        continue
                    existing = TaskAssignment.objects.filter(task=task, intern=profile).exclude(
                        status__in=(TaskAssignment.Status.DECLINED, TaskAssignment.Status.EXPIRED, TaskAssignment.Status.CANCELLED),
                    ).first()
                    if existing:
                        assignment = existing
                        if assignment.task.status != Task.Status.ASSIGNED:
                            assignment.task.status = Task.Status.ASSIGNED
                            assignment.task.save(update_fields=('status', 'updated_at'))
                    else:
                        assignment = approve_recommendation(
                            recommendation.pk,
                            approved_by=lead,
                            override_reason='Curated demo assignment to show this intern’s team workflow.',
                        )
                    assignment.assigned_at = timezone.now()
                    if not assignment.weekly_hours.exists():
                        AssignmentWeeklyHours.objects.create(
                            assignment=assignment,
                            week_start=timezone.localdate() - timedelta(days=timezone.localdate().weekday()),
                            hours=2,
                        )
                    if intern_index % 3 == 1 and assignment.status == TaskAssignment.Status.OFFERED:
                        respond_to_offer(assignment.pk, user=profile.user, accept=True)
                        assignment.refresh_from_db()
                    elif intern_index % 3 == 2 and assignment.status == TaskAssignment.Status.OFFERED:
                        respond_to_offer(assignment.pk, user=profile.user, accept=True)
                        post_progress(
                            assignment.pk,
                            user=profile.user,
                            progress_percentage=35,
                            hours_spent=1,
                            comment='Reviewed the brief and completed the first draft.',
                        )
                    if assignment.status == TaskAssignment.Status.OFFERED:
                        assignment.offer_expires_at = timezone.now() + timedelta(hours=36)
                        assignment.save(update_fields=('offer_expires_at',))
                    Notification.objects.get_or_create(
                        recipient=profile.user,
                        title='Demo workspace is ready',
                        defaults={
                            'notification_type': Notification.Type.SYSTEM,
                            'message': 'Your sample team and assignments are ready to explore.',
                        },
                    )
                    Notification.objects.get_or_create(
                        recipient=lead,
                        title='Demo team is ready',
                        defaults={
                            'notification_type': Notification.Type.SYSTEM,
                            'message': f'{len(interns)} sample interns and their task assignments are ready to review.',
                        },
                    )

            lines = [
                'CAIPSD INTERN PLATFORM — LOCAL DEMO CREDENTIALS',
                f'Generated: {timezone.now().astimezone(ZoneInfo("Asia/Karachi")):%Y-%m-%d %H:%M %Z}',
                'LOCAL DEVELOPMENT ONLY. Never reuse these sample passwords in production.',
                'Running `python manage.py seed_demo_data` again generates fresh passwords.',
                '',
                'SIGN IN: http://127.0.0.1:8000/accounts/login/',
                '',
                f'ADMIN — {ADMIN_ACCOUNT[1]}',
                f'Email: {ADMIN_ACCOUNT[0]}',
                f'Password: {passwords[ADMIN_ACCOUNT[0]]}',
                '',
                'TEAM LEADS',
                '',
            ]
            for team_data in TEAM_DEMOS:
                lines.extend((f"{team_data['name'].removeprefix('Demo · ')}", f"Email: {team_data['lead_email']}",
                              f"Password: {passwords[team_data['lead_email']]}", ''))
            lines.extend(('INTERNS', ''))
            for team_data in TEAM_DEMOS:
                team = Team.objects.get(name=team_data['name'])
                lines.append(f"{team_data['name'].removeprefix('Demo · ')}")
                for membership in TeamMembership.objects.filter(
                    team=team,
                    role=TEAM_MEMBERSHIP_ROLE.INTERN,
                    is_active=True,
                    user__is_active=True,
                ).select_related('user').order_by('user__email'):
                    email = membership.user.email
                    if email not in passwords:
                        passwords[email] = secrets.token_urlsafe(24)
                        membership.user.set_password(passwords[email])
                        membership.user.save(update_fields=('password',))
                    lines.extend((f"Email: {email}", f"Password: {passwords[email]}"))
                lines.append('')
            lines.extend((
                'DEMO DATA',
                f'Teams: {len(TEAM_DEMOS)}',
                f'Team leads: {len(TEAM_DEMOS)}',
                f'Active interns: {all_intern_count}',
                f'Active demo assignments: {TaskAssignment.objects.filter(task__team__name__startswith="Demo · ").exclude(status__in=(TaskAssignment.Status.DECLINED, TaskAssignment.Status.EXPIRED, TaskAssignment.Status.CANCELLED)).count()}',
                '',
                'This credentials file is stored outside the Git repository.',
            ))
            CREDENTIALS_FILE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            CREDENTIALS_FILE.parent.chmod(0o700)
            CREDENTIALS_FILE.write_text('\n'.join(lines), encoding='utf-8')
            CREDENTIALS_FILE.chmod(0o600)

        self.stdout.write(self.style.SUCCESS('Created four demo teams with team leads, 3–5 interns per team, and task offers.'))
        active_assignments = TaskAssignment.objects.filter(
            task__team__name__startswith='Demo · ',
        ).exclude(status__in=(TaskAssignment.Status.DECLINED, TaskAssignment.Status.EXPIRED, TaskAssignment.Status.CANCELLED)).count()
        self.stdout.write(f'Active demo interns: {all_intern_count}; active demo assignments: {active_assignments}.')
        self.stdout.write('All passwords are in ~/.config/caipsd/demo_credentials.txt outside the Git repository.')

    @staticmethod
    def _ensure_user(email, full_name, *, password_store, is_staff=False, is_superuser=False):
        first_name, *last_names = full_name.split()
        user, _ = User.objects.get_or_create(
            email=email,
            defaults={
                'first_name': first_name,
                'last_name': ' '.join(last_names),
                'is_staff': is_staff,
                'is_superuser': is_superuser,
                'is_active': True,
            },
        )
        user.first_name = first_name
        user.last_name = ' '.join(last_names)
        user.is_active = True
        user.is_staff = is_staff or user.is_staff
        user.is_superuser = is_superuser or user.is_superuser
        password = secrets.token_urlsafe(24)
        user.set_password(password)
        user.save()
        password_store[email] = password
        return user

    @staticmethod
    def _ensure_intern(user, lead, skill):
        profile, _ = InternProfile.objects.get_or_create(
            user=user,
            defaults={'default_weekly_capacity': 10, 'timezone': 'Asia/Karachi'},
        )
        profile.default_weekly_capacity = 10
        profile.timezone = 'Asia/Karachi'
        profile.save(update_fields=('default_weekly_capacity', 'timezone'))
        InternSkill.objects.update_or_create(
            intern=profile,
            skill=skill,
            defaults={
                'proficiency': 3,
                'experience_months': 3,
                'verification_status': InternSkill.VerificationStatus.VERIFIED,
                'verified_by': lead,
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
        return profile
