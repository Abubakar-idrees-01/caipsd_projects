from django import forms

from accounts.models import User
from .models import Team, TeamMembership


class AddTeamInternForm(forms.Form):
    email = forms.EmailField(label='Intern account email', widget=forms.EmailInput(attrs={
        'autocomplete': 'email',
        'placeholder': 'intern@example.org',
    }))

    def __init__(self, *args, team: Team, **kwargs):
        self.team = team
        self.intern_user = None
        super().__init__(*args, **kwargs)

    def clean_email(self):
        email = User.objects.normalize_email(self.cleaned_data['email'].strip())
        user = User.objects.filter(email__iexact=email, is_active=True, is_staff=False, is_superuser=False).first()
        if user is None:
            raise forms.ValidationError('No active intern account matches that email. Ask an administrator to create the account first.')

        existing = TeamMembership.objects.filter(user=user, team=self.team).first()
        if existing and existing.is_active:
            raise forms.ValidationError('This person is already an active member of this team.')
        if existing and existing.role == TeamMembership.Role.LEAD:
            raise forms.ValidationError('A team lead account cannot be changed into an intern membership.')

        self.intern_user = user
        return user.email
