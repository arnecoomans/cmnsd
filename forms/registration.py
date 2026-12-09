from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User
from django.utils.translation import gettext_lazy as _
from django.utils.text import capfirst

from cmnsd import registration


class RegistrationForm(UserCreationForm):
  email = forms.EmailField(required=True, label=capfirst(_('email address')), widget=forms.EmailInput(attrs={'autofocus': True}))
  first_name = forms.CharField(required=False, label=capfirst(_('first name')), max_length=150)
  last_name = forms.CharField(required=False, label=capfirst(_('last name')), max_length=150)

  class Meta:
    model = User
    fields = ('email', 'first_name', 'last_name', 'username', 'password1', 'password2')
    widgets = {
      'username': forms.TextInput(attrs={'autofocus': False}),
    }

  def __init__(self, *args, **kwargs):
    super().__init__(*args, **kwargs)
    # Why they want an account (CMNSD_REGISTRATION_REASON, cmnsd/registration.py):
    # for whoever approves it. Required means at least one character - a
    # CharField strips, so only spaces count as empty.
    mode = registration.reason_mode()
    if mode:
      self.fields['reason'] = forms.CharField(
        required=mode == registration.REQUIRED,
        max_length=registration.REASON_MAX_LENGTH,
        label=capfirst(_('why would you like an account?')),
        help_text=registration.reason_help(),
        widget=forms.Textarea(attrs={'rows': 3}),
      )

  def save(self, commit=True):
    user = super().save(commit=False)
    user.email = self.cleaned_data['email']
    user.first_name = self.cleaned_data.get('first_name', '')
    user.last_name = self.cleaned_data.get('last_name', '')
    if commit:
      user.save()
      self.save_reason(user)
    return user

  def save_reason(self, user):
    """The reason, when one was given - with the saved user."""
    from cmnsd.models import RegistrationRequest
    reason = self.cleaned_data.get('reason')
    if reason:
      RegistrationRequest.objects.update_or_create(user=user, defaults={'reason': reason})
