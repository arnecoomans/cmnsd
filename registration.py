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
  from django.urls import reverse
  from cmnsd import mails
  context = {'user': user, 'url': request.build_absolute_uri(reverse('login')), 'site_name': mails.site_name(request)}
  try:
    mails.send('approved', context, [user.email], _language(user))
  except Exception:
    # Staff see a message; the log says why.
    logger.exception("The approval mail to %s (%s) didn't go out.", user.username, user.email)
    raise
  logger.info("Approval mail sent to %s.", user.username)


# Registering with an address that already has an account: no second
# account - the account's address is told instead, and the visitor gets
# the usual answer (views/auth/register.py), so the form never says which
# addresses have an account. At most one such mail an hour per account:
# the form can't be used to flood someone's inbox.
REGISTERED_AGAIN_INTERVAL = 60 * 60
ACTIVE, WAITING, SWITCHED_OFF = 'active', 'waiting', 'switched_off'


def accounts_with_email(email):
  """Accounts with this address, capitals aside."""
  from django.contrib.auth import get_user_model
  if not email:
    return get_user_model().objects.none()
  return get_user_model().objects.filter(email__iexact=email.strip())


def account_state(user):
  if user.is_active:
    return ACTIVE
  return WAITING if is_waiting(user) else SWITCHED_OFF


def registered_again_context(request, user, state=None):
  from django.urls import NoReverseMatch, reverse
  from cmnsd import login_links, mails
  try:
    link_url = request.build_absolute_uri(reverse('login_link_request')) if login_links.enabled() else ''
  except NoReverseMatch:
    link_url = ''
  return {
    'user': user, 'state': state or account_state(user), 'site_name': mails.site_name(request),
    'url': request.build_absolute_uri(reverse('login')),
    'reset_url': request.build_absolute_uri(reverse('password_reset')),
    'link_url': link_url,
  }


def send_registered_again(request, user):
  """Mail an account's address that someone tried to register with it -
  unless one went out in the past hour. Returns whether one was sent. A
  failing mail is logged, not raised: the visitor's answer is the same."""
  from django.core.cache import cache
  from cmnsd import mails
  if not user.email or not cache.add(f'cmnsd:registered-again:{user.pk}', 1, REGISTERED_AGAIN_INTERVAL):
    logger.info("Registration with the address of %s - mailed in the past hour, not again.", user.username)
    return False
  try:
    mails.send('registered_again', registered_again_context(request, user), [user.email], _language(user))
  except Exception:
    logger.exception("The mail about registering again to %s (%s) didn't go out.", user.username, user.email)
    return False
  logger.info("Registration with the address of %s: no new account, %s mailed.", user.username, user.username)
  return True
