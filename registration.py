"""
Registration settings and approval in one place (forms/registration.py,
views/auth/register.py, views/auth/login.py, checks/LoginChecks.py).

CMNSD_REGISTRATION_REASON - ask why someone wants an account:
  'required', 'optional' or False. Unset: 'required' when accounts need
  approval (CMNSD_REGISTRATION_REQUIRES_APPROVAL) - someone decides on
  it - else False: nobody would read it.
CMNSD_REGISTRATION_REASON_HELP - the hint under the field; a project's
  own wording (gettext_lazy in its settings, to translate it there).
"""

import logging

from django.conf import settings
from django.utils.translation import gettext_lazy as _

logger = logging.getLogger(__name__)

REQUIRED, OPTIONAL = 'required', 'optional'
REASON_MAX_LENGTH = 1000


def requires_approval():
  return bool(getattr(settings, 'CMNSD_REGISTRATION_REQUIRES_APPROVAL', False))


def reason_mode():
  """'required', 'optional' or None (not asked)."""
  value = getattr(settings, 'CMNSD_REGISTRATION_REASON', None)
  if value is None:
    return REQUIRED if requires_approval() else None
  return value if value in (REQUIRED, OPTIONAL) else None


def reason_help():
  return getattr(settings, 'CMNSD_REGISTRATION_REASON_HELP', None) or _("For example: who you are, and how you know us.")


def is_waiting(user):
  """Waiting for approval: inactive and never signed in - one switched off
  later has signed in before, and isn't waiting."""
  return user is not None and not user.is_active and user.last_login is None


def _language(user):
  """The user's chosen language, else the site's."""
  from django.conf import settings as conf
  chosen = getattr(getattr(user, 'preferences', None), 'language', '')
  return chosen or conf.LANGUAGE_CODE


def send_approved(request, user):
  """Tell someone their account is approved: they may sign in now - with a
  link to the sign-in page and their username. Call it where accounts are
  approved (approving in the admin, by ticking Active, sends nothing).
  Raises what the mail backend raises - logged here, the caller says so
  to staff."""
  from django.core.mail import EmailMultiAlternatives
  from django.template.loader import render_to_string
  from django.urls import reverse
  from django.utils import translation
  context = {
    'user': user, 'url': request.build_absolute_uri(reverse('login')),
    'site_name': getattr(settings, 'SITE_NAME', '') or request.get_host(),
  }
  with translation.override(_language(user)):
    subject = ' '.join(render_to_string('auth/mail/approved_subject.txt', context).split())
    mail = EmailMultiAlternatives(subject, render_to_string('auth/mail/approved.txt', context), settings.DEFAULT_FROM_EMAIL, [user.email])
    mail.attach_alternative(render_to_string('auth/mail/approved.html', context), 'text/html')
  try:
    mail.send()
  except Exception:
    # Staff see a message; the log says why.
    logger.exception("The approval mail to %s (%s) didn't go out.", user.username, user.email)
    raise
  logger.info("Approval mail sent to %s.", user.username)
