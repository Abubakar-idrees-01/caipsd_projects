from django import forms
from django.forms import BaseInlineFormSet, inlineformset_factory

from interns.models import InternProfile

from .models import AvailabilityException, AvailabilitySlot, WeeklyCapacityOverride


class AvailabilitySlotForm(forms.ModelForm):
    class Meta:
        model = AvailabilitySlot
        fields = ('weekday', 'start_time', 'end_time', 'effective_from', 'effective_until', 'is_active')
        widgets = {
            'weekday': forms.Select(choices=[(index, day) for index, day in enumerate(
                ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'),
            )]),
            'start_time': forms.TimeInput(attrs={'type': 'time'}),
            'end_time': forms.TimeInput(attrs={'type': 'time'}),
            'effective_from': forms.DateInput(attrs={'type': 'date'}),
            'effective_until': forms.DateInput(attrs={'type': 'date'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['weekday'].required = False
        self.fields['start_time'].required = False
        self.fields['end_time'].required = False
        if not self.instance.pk:
            self.fields['is_active'].initial = True

    def clean(self):
        cleaned = super().clean()
        start_time = cleaned.get('start_time')
        end_time = cleaned.get('end_time')
        effective_from = cleaned.get('effective_from')
        effective_until = cleaned.get('effective_until')
        has_slot_value = any((cleaned.get('weekday') is not None, start_time is not None, end_time is not None))
        if has_slot_value and not all((cleaned.get('weekday') is not None, start_time is not None, end_time is not None)):
            raise forms.ValidationError('Choose a weekday and enter both start and end times.')
        if start_time and end_time and start_time >= end_time:
            self.add_error('end_time', 'End time must be after start time. Overnight slots should be entered as two weekday slots.')
        if effective_from and effective_until and effective_until < effective_from:
            self.add_error('effective_until', 'End date must be on or after the start date.')
        return cleaned


class AvailabilitySlotFormSetBase(BaseInlineFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        slots = []
        for form in self.forms:
            data = getattr(form, 'cleaned_data', {})
            if not data or data.get('DELETE') or not data.get('is_active', True):
                continue
            if not all(data.get(field) is not None for field in ('weekday', 'start_time', 'end_time')):
                continue
            slots.append(data)
        for index, current in enumerate(slots):
            for other in slots[index + 1:]:
                if current['weekday'] != other['weekday']:
                    continue
                current_start = current.get('effective_from')
                current_end = current.get('effective_until')
                other_start = other.get('effective_from')
                other_end = other.get('effective_until')
                date_ranges_overlap = (
                    (current_end is None or other_start is None or other_start <= current_end)
                    and (other_end is None or current_start is None or current_start <= other_end)
                )
                time_ranges_overlap = current['start_time'] < other['end_time'] and other['start_time'] < current['end_time']
                if date_ranges_overlap and time_ranges_overlap:
                    raise forms.ValidationError('Active availability slots on the same weekday cannot overlap.')

    def save_new_objects(self, commit=True):
        self.new_objects = []
        for form in self.extra_forms:
            data = getattr(form, 'cleaned_data', {})
            if data.get('DELETE') or not data.get('start_time') or not data.get('end_time'):
                continue
            self.new_objects.append(self.save_new(form, commit=commit))
        return self.new_objects


AvailabilitySlotFormSet = inlineformset_factory(
    InternProfile,
    AvailabilitySlot,
    form=AvailabilitySlotForm,
    formset=AvailabilitySlotFormSetBase,
    fields=('weekday', 'start_time', 'end_time', 'effective_from', 'effective_until', 'is_active'),
    extra=4,
    can_delete=True,
)


class AvailabilityExceptionForm(forms.ModelForm):
    class Meta:
        model = AvailabilityException
        fields = ('start_at', 'end_at', 'exception_type', 'reason')
        widgets = {
            'start_at': forms.DateTimeInput(attrs={'type': 'datetime-local'}),
            'end_at': forms.DateTimeInput(attrs={'type': 'datetime-local'}),
            'reason': forms.TextInput(attrs={'maxlength': 240, 'placeholder': 'Optional note'}),
        }

    def clean(self):
        cleaned = super().clean()
        start_at = cleaned.get('start_at')
        end_at = cleaned.get('end_at')
        if start_at and end_at and end_at <= start_at:
            self.add_error('end_at', 'End time must be after start time.')
        return cleaned


class WeeklyCapacityOverrideForm(forms.ModelForm):
    class Meta:
        model = WeeklyCapacityOverride
        fields = ('week_start', 'maximum_hours', 'reason')
        widgets = {
            'week_start': forms.DateInput(attrs={'type': 'date'}),
            'maximum_hours': forms.NumberInput(attrs={'min': '0', 'max': '20', 'step': '0.5'}),
            'reason': forms.TextInput(attrs={'maxlength': 240, 'placeholder': 'Why is this week different?'}),
        }

    def __init__(self, *args, intern=None, **kwargs):
        self.intern = intern
        super().__init__(*args, **kwargs)

    def clean_week_start(self):
        week_start = self.cleaned_data['week_start']
        if week_start.weekday() != 0:
            raise forms.ValidationError('Choose a Monday as the start of the week.')
        return week_start

    def clean_maximum_hours(self):
        hours = self.cleaned_data['maximum_hours']
        if hours > 20:
            raise forms.ValidationError('The current platform maximum is 20 hours per week.')
        return hours

    def clean(self):
        cleaned = super().clean()
        week_start = cleaned.get('week_start')
        if week_start and self.intern:
            duplicate = WeeklyCapacityOverride.objects.filter(intern=self.intern, week_start=week_start)
            if self.instance.pk:
                duplicate = duplicate.exclude(pk=self.instance.pk)
            if duplicate.exists():
                self.add_error('week_start', 'A capacity override already exists for that week.')
        return cleaned
