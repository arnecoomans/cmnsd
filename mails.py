"""
The mails cmnsd sends, in one place: rendered here for sending and for the
preview page for staff (views/auth/mails.py, accounts/mails/) - the same
templates and the same context, so what staff see is what goes out.

A mail is three templates under auth/mail/: <name>_subject.txt, <name>.txt
and <name>.html (the html optional) - a project overrides any of them by
putting its own at the same path. render() makes (subject, text, html) in
a language; send() mails it.

MAILS lists every mail for the preview, each with example data (sample()):
an unsaved user, example addresses - nothing is looked up or changed.
Django's own password reset mail is listed too (its templates live in
django.contrib.admin's registration/); it goes out through Django's
PasswordResetForm, not through send().
"""

from collections import namedtuple
from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template import TemplateDoesNotExist
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.translation import gettext_lazy as _


def site_name(request=None):
  return getattr(settings, 'SITE_NAME', '') or (request.get_host() if request else '')


def render(name, context, language=None):
  """(subject, text, html) of auth/mail/<name>* in `language` (else the
  active one); html None when the mail has no html template."""
  templates = TEMPLATES.get(name, (f'auth/mail/{name}_subject.txt', f'auth/mail/{name}.txt', f'auth/mail/{name}.html'))
  with translation.override(language or translation.get_language()):
    subject = ' '.join(render_to_string(templates[0], context).split())
    text = render_to_string(templates[1], context)
    try:
      html = render_to_string(templates[2], context) if templates[2] else None
    except TemplateDoesNotExist:
      html = None
  return subject, text, html


def send(name, context, to, language=None):
  """Render and mail auth/mail/<name>* to the addresses in `to`. Raises
  what the mail backend raises - the caller decides whether to say so."""
  subject, text, html = render(name, context, language)
  mail = EmailMultiAlternatives(subject, text, settings.DEFAULT_FROM_EMAIL, list(to))
  if html:
    mail.attach_alternative(html, 'text/html')
  mail.send()


# A mail whose templates aren't at auth/mail/<name>*: Django's password reset.
TEMPLATES = {
  'password_reset': ('registration/password_reset_subject.txt', 'registration/password_reset_email.html', None),
}


# The preview (accounts/mails/) - each mail, who gets it and when, and
# example data.

def _person(**fields):
  from django.contrib.auth import get_user_model
  defaults = {'username': 'anna', 'email': 'anna@example.com', 'first_name': 'Anna', 'last_name': 'Jansen'}
  return get_user_model()(**{**defaults, **fields})


def _login_link_sample(request, invite=False):
  return {
    'user': _person(), 'sender': request.user if invite else None,
    'message': _("Have a look at the photos of grandmother's house.") if invite else '',
    'purpose': 'invite' if invite else 'request',
    'url': request.build_absolute_uri(reverse('login_link', args=['example-token'])),
    'expires_at': timezone.now() + timedelta(days=7 if invite else 0, minutes=0 if invite else 15),
    'site_name': site_name(request),
  }


def _registered_again_sample(request, state='active'):
  from cmnsd import registration
  return registration.registered_again_context(request, _person(), state=state)


def _password_reset_sample(request):
  return {
    'email': 'anna@example.com', 'domain': request.get_host(), 'site_name': site_name(request),
    'uid': 'MQ', 'user': _person(), 'token': 'example-token', 'protocol': 'https' if request.is_secure() else 'http',
  }


Mail = namedtuple('Mail', 'key name template recipient when sample')

MAILS = (
  Mail('login_link', _("sign-in link"), 'login_link', _("the account"),
       _("Someone asks for a sign-in link on the sign-in page."), _login_link_sample),
  Mail('login_link_invite', _("invitation"), 'login_link', _("the account"),
       _("Staff send someone a sign-in link, with an optional message."), lambda request: _login_link_sample(request, invite=True)),
  Mail('registration_notify', _("new registration"), 'registration_notify', _("REGISTRATION_NOTIFY_EMAIL"),
       _("Someone registers - with the reason they gave, if asked."),
       lambda request: {'user': _person(), 'reason': _("I'm Anna, a granddaughter of Maria."), 'site_name': site_name(request),
                        'url': request.build_absolute_uri('/')}),
  Mail('approved', _("account approved"), 'approved', _("the account"),
       _("Staff approve a waiting account under Accounts."),
       lambda request: {'user': _person(), 'url': request.build_absolute_uri(reverse('login')), 'site_name': site_name(request)}),
  Mail('registered_again', _("registered again"), 'registered_again', _("the account"),
       _("Someone registers with an address that already has an account: no second account, this mail instead - at most one an hour."),
       _registered_again_sample),
  Mail('registered_again_waiting', _("registered again, still waiting"), 'registered_again', _("the account"),
       _("As above, for an account still waiting for approval."), lambda request: _registered_again_sample(request, 'waiting')),
  Mail('password_reset', _("new password"), 'password_reset', _("the account"),
       _("Someone asks for a new password (Django's own mail)."), _password_reset_sample),
)


def preview(key, request, language=None):
  """(Mail, subject, text, html) for the preview page, with example data."""
  mail = next(mail for mail in MAILS if mail.key == key)
  return (mail, *render(mail.template, mail.sample(request), language))
