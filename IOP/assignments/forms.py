from django import forms

from .models import CompletionFeedback


class CompletionFeedbackForm(forms.ModelForm):
    class Meta:
        model = CompletionFeedback
        fields = ('rating', 'on_time', 'comment', 'suggested_proficiency_change')
        widgets = {
            'rating': forms.Select(choices=[(value, f'{value} / 5') for value in range(1, 6)]),
            'on_time': forms.Select(choices=((True, 'Yes'), (False, 'No'))),
            'comment': forms.Textarea(attrs={'rows': 3, 'maxlength': 2000, 'placeholder': 'Share specific feedback that will help the intern grow.'}),
            'suggested_proficiency_change': forms.Select(choices=(('', 'No suggestion'), (-1, 'Suggest reducing by one level'), (0, 'Keep current level'), (1, 'Suggest increasing by one level'))),
        }
