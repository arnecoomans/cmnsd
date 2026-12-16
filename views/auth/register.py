import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.models import Group
from django.shortcuts import redirect, render
from django.apps import apps
from django.utils.translation import gettext as _

from cmnsd import mails, registration
from cmnsd.forms import RegistrationForm

logger = logging.getLogger(__name__)


def _on_registration(user, reason='', request=None):
  # Assign default groups (read + contribute; stack to allow downgrade by removing community-member)
  for group_name in getattr(settings, 'REGISTER_DEFAULT_GROUPS', []):
    try:
      user.groups.add(Group.objects.get(name=group_name))
    except Group.DoesNotExist:
      pass

  # Create preferences
  for model in apps.get_models():
    if model.__name__ in ('Preferences', 'UserPreferences'):
      model.objects.get_or_create(user=user)
      break

  # Notify admin (optional - REGISTRATION_NOTIFY_EMAIL; with approval on and
  # none set, a warning: cmnsd.auth.W003). A failing mail doesn't stop the
  # registration, but is logged - it went unnoticed before.
  notify_email = getattr(settings, 'REGISTRATION_NOTIFY_EMAIL', None)
  if notify_email:
    context = {'user': user, 'reason': reason, 'site_name': mails.site_name(request), 'url': request.build_absolute_uri('/') if request else ''}
    try:
      mails.send('registration_notify', context, [notify_email], settings.LANGUAGE_CODE)
    except Exception:
      logger.exception("The mail about new registration %s to %s didn't go out.", user.username, notify_email)
  else:
    logger.info("New registration %s - no REGISTRATION_NOTIFY_EMAIL, so nobody is mailed.", user.username)


def _answer(request):
  """What the visitor sees after registering, with approval on - the same
  whether an account was made or the address already had one."""
  messages.info(request, _("Thanks for registering - your account is pending approval before you can sign in. You'll get an email when you can."))
  return redirect('login')


def register(request):
  if request.user.is_authenticated:
    return redirect('/')
  if request.method == 'POST':
    form = RegistrationForm(request.POST)
    if form.is_valid():
      # An address that already has an account: no second one. Its owner
      # is mailed (cmnsd/registration.py send_registered_again) and the
      # visitor gets the usual answer - the form doesn't tell who has an
      # account. Without approval the usual answer is being signed in,
      # which can't be imitated: "check your email" then.
      existing = list(registration.accounts_with_email(form.cleaned_data['email']))
      if existing:
        for account in existing:
          registration.send_registered_again(request, account)
        if registration.requires_approval():
          return _answer(request)
        messages.info(request, _("Check your email - we've sent you a message about your account."))
        return redirect('login')
      user = form.save(commit=False)
      # CMNSD_REGISTRATION_REQUIRES_APPROVAL: gate new accounts behind
      # is_active instead of the User model's own default of True - Django's
      # own auth backends already refuse to authenticate an inactive user,
      # so this needs no other enforcement to take effect.
      user.is_active = not getattr(settings, 'CMNSD_REGISTRATION_REQUIRES_APPROVAL', False)
      user.save()
      form.save_reason(user)
      _on_registration(user, form.cleaned_data.get('reason', ''), request)
      if user.is_active:
        # The backend named, as login links do: with several configured
        # (cmnsd's ThrottleBackend first), login() can't pick one itself.
        login(request, user, backend='django.contrib.auth.backends.ModelBackend')
        return redirect(request.POST.get('next') or '/')
      return _answer(request)
  else:
    form = RegistrationForm()
  return render(request, 'auth/register.html', {'form': form})
