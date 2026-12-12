from django.conf import settings
from django.core.checks import register, Warning

from cmnsd import login_throttle, registration


@register()
def check_login_throttle(app_configs, **kwargs):
  """Password guesses are only limited when ThrottleBackend is asked first
  (cmnsd/login_throttle.py) - a site that leaves it out has no limit, and
  nothing else would say so."""
  if not (login_throttle.per_account() or login_throttle.per_ip()):
    return []
  backends = list(getattr(settings, 'AUTHENTICATION_BACKENDS', []))
  if backends[:1] != [login_throttle.BACKEND]:
    return [Warning(
      "Password guesses aren't limited: cmnsd's ThrottleBackend isn't first in AUTHENTICATION_BACKENDS.",
      hint=f"AUTHENTICATION_BACKENDS = ['{login_throttle.BACKEND}', 'django.contrib.auth.backends.ModelBackend'] - "
           "or set CMNSD_LOGIN_ATTEMPTS_PER_ACCOUNT and CMNSD_LOGIN_ATTEMPTS_PER_IP to 0.",
      id='cmnsd.auth.W001',
    )]
  return []


@register()
def check_registration_reason(app_configs, **kwargs):
  """A reason asked at registration that nobody reads: accounts don't wait
  for approval, so nobody decides on it - and the form is longer for nothing."""
  if getattr(settings, 'CMNSD_REGISTRATION_REASON', None) and registration.reason_mode() and not registration.requires_approval():
    return [Warning(
      "A reason is asked at registration, but accounts don't need approval: nobody reads it.",
      hint="Set CMNSD_REGISTRATION_REQUIRES_APPROVAL = True, or leave CMNSD_REGISTRATION_REASON unset (it follows approval).",
      id='cmnsd.auth.W002',
    )]
  return []


@register()
def check_registration_notify(app_configs, **kwargs):
  """Accounts wait for approval, but nobody hears of a new one: someone
  registers and waits, and nobody knows to look."""
  if registration.requires_approval() and not getattr(settings, 'REGISTRATION_NOTIFY_EMAIL', None):
    return [Warning(
      "Accounts need approval, but nobody is mailed about a new registration.",
      hint="Set REGISTRATION_NOTIFY_EMAIL to who approves accounts.",
      id='cmnsd.auth.W003',
    )]
  return []
