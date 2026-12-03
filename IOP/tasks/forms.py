from django import forms
from django.forms import BaseInlineFormSet, inlineformset_factory
from django.utils import timezone

from interns.models import Skill
from teams.models import Team
from teams.models import TeamMembership

from .models import Task, TaskSkillRequirement, TaskTimeSlot


class TaskForm(forms.ModelForm):
    class Meta:
        model = Task
        fields = (
            'team', 'title', 'description', 'priority', 'scheduling_type', 'start_at', 'deadline',
            'required_interns', 'hours_per_intern', 'min_session_minutes', 'needs_continuous_block', 'is_training', 'status',
        )
        widgets = {
            'description': forms.Textarea(attrs={'rows': 4}),
            'start_at': forms.DateTimeInput(attrs={'type': 'datetime-local'}),
            'deadline': forms.DateTimeInput(attrs={'type': 'datetime-local'}),
        }

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['team'].queryset = Team.objects.filter(
            memberships__user=user,
            memberships__role=TeamMembership.Role.LEAD,
            memberships__is_active=True,
            is_active=True,
        )
        self.fields['team'].empty_label = 'Choose a team'
        self.fields['status'].choices = [(Task.Status.DRAFT, 'Draft'), (Task.Status.OPEN, 'Open')]

    def clean(self):
        cleaned = super().clean()
        start_at = cleaned.get('start_at')
        deadline = cleaned.get('deadline')
        scheduling_type = cleaned.get('scheduling_type')
        if scheduling_type == Task.SchedulingType.FIXED and not start_at:
            self.add_error('start_at', 'Fixed-time tasks need a start date and time.')
        if start_at and deadline and start_at >= deadline:
            self.add_error('deadline', 'Deadline must be after the start time.')
        if cleaned.get('status') == Task.Status.OPEN and deadline and deadline <= timezone.now():
            self.add_error('deadline', 'An open task must have a future deadline.')
        return cleaned


class TaskTimeSlotForm(forms.ModelForm):
    class Meta:
        model = TaskTimeSlot
        fields = ('start_at', 'end_at', 'required')
        widgets = {
            'start_at': forms.DateTimeInput(attrs={'type': 'datetime-local'}),
            'end_at': forms.DateTimeInput(attrs={'type': 'datetime-local'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['start_at'].required = False
        self.fields['end_at'].required = False

    def clean(self):
        cleaned = super().clean()
        start_at = cleaned.get('start_at')
        end_at = cleaned.get('end_at')
        if bool(start_at) != bool(end_at):
            raise forms.ValidationError('Enter both a session start and end time.')
        if start_at and end_at and start_at >= end_at:
            raise forms.ValidationError('The session must end after it starts.')
        return cleaned


class TaskTimeSlotFormSetBase(BaseInlineFormSet):
    def save_new_objects(self, commit=True):
        self.new_objects = []
        for form in self.extra_forms:
            if form.cleaned_data.get('DELETE') or not form.cleaned_data.get('start_at'):
                continue
            self.new_objects.append(self.save_new(form, commit=commit))
        return self.new_objects


TaskTimeSlotFormSet = inlineformset_factory(
    Task,
    TaskTimeSlot,
    form=TaskTimeSlotForm,
    fields=('start_at', 'end_at', 'required'),
    formset=TaskTimeSlotFormSetBase,
    extra=3,
    can_delete=True,
)


class TaskSkillRequirementForm(forms.ModelForm):
    class Meta:
        model = TaskSkillRequirement
        fields = ('skill', 'minimum_proficiency', 'is_mandatory', 'require_verified')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['skill'].queryset = Skill.objects.filter(is_active=True)
        self.fields['skill'].required = False
        self.fields['minimum_proficiency'].required = False

    def clean(self):
        cleaned = super().clean()
        skill = cleaned.get('skill')
        proficiency = cleaned.get('minimum_proficiency')
        has_flags = cleaned.get('is_mandatory') or cleaned.get('require_verified')
        if skill and proficiency is None:
            cleaned['minimum_proficiency'] = 1
        elif not skill and (proficiency is not None or has_flags):
            raise forms.ValidationError('Choose a skill for this requirement.')
        return cleaned


class TaskSkillRequirementFormSetBase(BaseInlineFormSet):
    def save_new_objects(self, commit=True):
        self.new_objects = []
        for form in self.extra_forms:
            if form.cleaned_data.get('DELETE') or not form.cleaned_data.get('skill'):
                continue
            self.new_objects.append(self.save_new(form, commit=commit))
        return self.new_objects


TaskSkillRequirementFormSet = inlineformset_factory(
    Task,
    TaskSkillRequirement,
    form=TaskSkillRequirementForm,
    fields=('skill', 'minimum_proficiency', 'is_mandatory', 'require_verified'),
    formset=TaskSkillRequirementFormSetBase,
    extra=3,
    can_delete=True,
)
