"""
Registration settings in one place (forms/registration.py, views/auth/
register.py, checks/LoginChecks.py).

CMNSD_REGISTRATION_REASON - ask why someone wants an account:
  'required', 'optional' or False. Unset: 'required' when accounts need
  approval (CMNSD_REGISTRATION_REQUIRES_APPROVAL) - someone decides on
  it - else False: nobody would read it.
CMNSD_REGISTRATION_REASON_HELP - the hint under the field; a project's
  own wording (gettext_lazy in its settings, to translate it there).
"""

from django.conf import settings
from django.utils.translation import gettext_lazy as _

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
