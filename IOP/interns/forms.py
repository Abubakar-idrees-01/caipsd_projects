from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django import forms
from django.forms import BaseInlineFormSet, inlineformset_factory

from .models import InternProfile, InternSkill, Skill


class InternProfileForm(forms.ModelForm):
    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150, required=False)

    class Meta:
        model = InternProfile
        fields = ('bio', 'experience_level', 'default_weekly_capacity', 'timezone', 'interests')
        widgets = {
            'bio': forms.Textarea(attrs={'rows': 4, 'placeholder': 'A short introduction about your experience and what you enjoy working on.'}),
            'interests': forms.Textarea(attrs={'rows': 3, 'placeholder': 'Topics or projects you would like to explore.'}),
            'default_weekly_capacity': forms.NumberInput(attrs={'min': '0', 'max': '20', 'step': '0.5'}),
            'timezone': forms.TextInput(attrs={'placeholder': 'Asia/Karachi'}),
        }

    def __init__(self, *args, user, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        self.fields['first_name'].initial = user.first_name
        self.fields['last_name'].initial = user.last_name

    def clean_timezone(self):
        value = self.cleaned_data['timezone'].strip()
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise forms.ValidationError('Enter a valid IANA timezone, for example Asia/Karachi or America/New_York.')
        return value

    def clean_default_weekly_capacity(self):
        capacity = self.cleaned_data['default_weekly_capacity']
        if capacity > 20:
            raise forms.ValidationError('The current platform maximum is 20 hours per week.')
        return capacity

    def save(self, commit=True):
        profile = super().save(commit=False)
        self.user.first_name = self.cleaned_data['first_name'].strip()
        self.user.last_name = self.cleaned_data['last_name'].strip()
        if commit:
            self.user.save(update_fields=('first_name', 'last_name'))
            profile.save()
        return profile


class InternSkillForm(forms.ModelForm):
    class Meta:
        model = InternSkill
        fields = ('skill', 'proficiency', 'experience_months')
        widgets = {
            'proficiency': forms.Select(choices=[(level, f'{level} / 5') for level in range(1, 6)]),
            'experience_months': forms.NumberInput(attrs={'min': '0', 'max': '1200'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['skill'].queryset = Skill.objects.filter(is_active=True)
        self.fields['skill'].required = False
        self.fields['proficiency'].required = False
        self.fields['experience_months'].required = False

    def clean(self):
        cleaned = super().clean()
        skill = cleaned.get('skill')
        proficiency = cleaned.get('proficiency')
        months = cleaned.get('experience_months')
        if skill and proficiency is None:
            cleaned['proficiency'] = 1
        elif not skill and (proficiency is not None or months is not None):
            raise forms.ValidationError('Choose a skill before entering proficiency or experience.')
        return cleaned


class InternSkillFormSetBase(BaseInlineFormSet):
    def save_new_objects(self, commit=True):
        self.new_objects = []
        for form in self.extra_forms:
            if form.cleaned_data.get('DELETE') or not form.cleaned_data.get('skill'):
                continue
            skill = self.save_new(form, commit=False)
            skill.verification_status = InternSkill.VerificationStatus.SELF
            skill.verified_by = None
            skill.verified_at = None
            if commit:
                skill.save()
            self.new_objects.append(skill)
        return self.new_objects

    def save_existing(self, form, instance, commit=True):
        skill = super().save_existing(form, instance, commit=False)
        if form.has_changed():
            skill.verification_status = InternSkill.VerificationStatus.SELF
            skill.verified_by = None
            skill.verified_at = None
        if commit:
            skill.save()
        return skill


InternSkillFormSet = inlineformset_factory(
    InternProfile,
    InternSkill,
    form=InternSkillForm,
    formset=InternSkillFormSetBase,
    fields=('skill', 'proficiency', 'experience_months'),
    extra=4,
    can_delete=True,
)
