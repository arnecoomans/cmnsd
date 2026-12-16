"""
accounts/mails/ - the mails the site sends, for staff (auth.change_user,
as sending login links): each with who gets it and when, its subject, the
plain text and the html as it arrives - rendered by cmnsd/mails.py with
example data, through the same templates and code that send them. In any
of the site's languages (?lang=). Nothing is sent.
"""

from django.conf import settings
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.utils import translation
from django.views.decorators.clickjacking import xframe_options_sameorigin

from cmnsd import mails


@xframe_options_sameorigin   # its html shown in an iframe on the page itself
def mail_previews(request, key=None, part=None):
  if not (request.user.is_authenticated and request.user.is_staff and request.user.has_perm('auth.change_user')):
    raise Http404
  keys = [mail.key for mail in mails.MAILS]
  key = key or keys[0]
  if key not in keys:
    raise Http404
  languages = [code for code, _name in settings.LANGUAGES]
  language = request.GET.get('lang') if request.GET.get('lang') in languages else translation.get_language()
  mail, subject, text, html = mails.preview(key, request, language)
  if part == 'html':
    # The html on its own, for the page's iframe - as the mail has it.
    if not html:
      raise Http404
    response = HttpResponse(html)
    response['Content-Security-Policy'] = "default-src 'none'; style-src 'unsafe-inline'; img-src * data:"
    return response
  return render(request, 'auth/mails.html', {
    'mails': mails.MAILS, 'mail': mail, 'subject': subject, 'text': text, 'html': html,
    'languages': settings.LANGUAGES, 'language': language,
    'from_email': settings.DEFAULT_FROM_EMAIL,
  })
