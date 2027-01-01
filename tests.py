from unittest import mock, skipUnless

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.db import connection
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import translation

from cmnsd.middleware.user_language import UserLanguageMiddleware

# The project's concrete Preferences (BasePreferences subclass), found via
# the user relation - cmnsd's tests don't import a project app.
Preferences = get_user_model().preferences.related.related_model


class UserLanguageMiddlewareTests(TestCase):
  def setUp(self):
    self.user = get_user_model().objects.create(username='someone')
    self.seen = None

  def run_middleware(self, user):
    def view(request):
      self.seen = translation.get_language()
      return None
    request = RequestFactory().get('/')
    request.user = user
    with translation.override('en'):
      UserLanguageMiddleware(view)(request)
    return self.seen

  def test_without_preferences_keeps_default(self):
    self.assertEqual(self.run_middleware(self.user), 'en')

  def test_preferred_language_is_activated(self):
    Preferences.objects.create(user=self.user, language='nl')
    self.user.refresh_from_db()
    self.assertEqual(self.run_middleware(self.user), 'nl')

  def test_anonymous_untouched(self):
    self.assertEqual(self.run_middleware(AnonymousUser()), 'en')

  def test_other_errors_are_not_swallowed(self):
    Preferences.objects.create(user=self.user, language='nl')
    self.user.refresh_from_db()
    with mock.patch.object(Preferences, 'language', new_callable=mock.PropertyMock, side_effect=RuntimeError('bug')):
      with self.assertRaises(RuntimeError):
        self.run_middleware(self.user)


class EditModeTests(TestCase):
  """The edit-mode switch (cmnsd/edit/mode.py, cmnsd_ui:edit_mode): only
  for users with a change permission, kept in the session, and the
  per-object check (can_edit) stays separate from the switch."""

  def setUp(self):
    from django.contrib.auth.models import Permission
    self.editor = get_user_model().objects.create(username='editor')
    self.editor.user_permissions.add(Permission.objects.get(codename='change_permission'))
    self.member = get_user_model().objects.create(username='member')

  def login(self, user):
    from django.test import Client
    client = Client()
    user.save()
    client.force_login(user)
    return client

  def switch(self, client, on, next_url='/accounts/'):
    return client.post('/ui/edit/', {'on': '1' if on else '0', 'next': next_url})

  def test_editor_switches_on_and_off_and_returns(self):
    client = self.login(self.editor)
    response = self.switch(client, True, '/accounts/profile/')
    self.assertRedirects(response, '/accounts/profile/', fetch_redirect_response=False)
    self.assertTrue(client.session.get('cmnsd_edit_mode'))
    self.switch(client, False)
    self.assertIsNone(client.session.get('cmnsd_edit_mode'))

  def test_member_without_change_permission_is_refused(self):
    client = self.login(self.member)
    self.assertEqual(self.switch(client, True).status_code, 403)
    self.assertIsNone(client.session.get('cmnsd_edit_mode'))

  def test_signed_out_is_refused(self):
    from django.test import Client
    self.assertEqual(self.switch(Client(), True).status_code, 403)

  def test_only_same_site_redirects(self):
    response = self.switch(self.login(self.editor), True, 'https://example.com/')
    self.assertRedirects(response, '/', fetch_redirect_response=False)

  def test_get_not_allowed(self):
    self.assertEqual(self.login(self.editor).get('/ui/edit/').status_code, 405)

  def test_context_processor(self):
    from cmnsd.context_processors.edit_mode import edit_mode
    client = self.login(self.editor)
    self.switch(client, True)
    request = RequestFactory().get('/')
    request.user = self.editor
    request.session = client.session
    self.assertEqual(edit_mode(request), {'can_edit_mode': True, 'edit_mode': True})
    request.user = AnonymousUser()
    self.assertEqual(edit_mode(request), {'can_edit_mode': False, 'edit_mode': False})

  def test_losing_the_permission_ends_edit_mode(self):
    client = self.login(self.editor)
    self.switch(client, True)
    self.editor.user_permissions.clear()
    editor = get_user_model().objects.get(pk=self.editor.pk)   # fresh: permissions are cached per instance
    from cmnsd.edit.mode import is_edit_mode
    request = RequestFactory().get('/')
    request.user, request.session = editor, client.session
    self.assertFalse(is_edit_mode(request))

  def test_can_edit_is_per_model(self):
    from django.contrib.auth.models import Group, Permission
    from cmnsd.edit.mode import can_edit
    editor = get_user_model().objects.get(pk=self.editor.pk)
    self.assertTrue(can_edit(Permission.objects.first(), editor))   # holds change_permission
    self.assertFalse(can_edit(Group(name='x'), editor))              # but not change_group
    self.assertFalse(can_edit(Group(name='x'), AnonymousUser()))


class ApiResponseShapeTests(TestCase):
  """Every cmnsd API endpoint answers in one shape (cmnsd/views/api/
  response.py): ok + messages always, model/token when known, error +
  errors on an error - also a 404 or 405, never an HTML page."""

  def setUp(self):
    from django.contrib.auth.models import Permission
    from django.test import Client
    from cmnsd.api.registry import API_REGISTRY
    # A registered model with objects and a token - found through the
    # registry, so this test doesn't import a project app.
    self.user = get_user_model().objects.create(username='shape', is_staff=True, is_superuser=True)
    self.user.save()
    self.client = Client()
    self.client.force_login(self.user)
    self.model = None
    for model_cls, entry in API_REGISTRY.items():
      obj = model_cls.objects.exclude(token='').first() if hasattr(model_cls, 'token') else None
      if obj is not None:
        self.model, self.obj = entry['name'], obj
        break

  def assert_shape(self, response, status, ok):
    self.assertEqual(response.status_code, status)
    self.assertEqual(response['Content-Type'], 'application/json')
    data = response.json()
    self.assertIs(data['ok'], ok)
    self.assertIn('messages', data)
    if not ok:
      self.assertTrue(data.get('error'))
      self.assertIsInstance(data.get('errors'), dict)
    return data

  def test_not_found_is_json_everywhere(self):
    for url in ('/api/nosuchmodel/', '/api/nosuchmodel/abc/', '/api/nosuchmodel/suggest/x/',
                '/api/nosuchmodel/abc/form/x/'):
      with self.subTest(url=url):
        data = self.assert_shape(self.client.get(url), 404, False)
        self.assertEqual(data['errors'], {'not_found': True})

  def test_wrong_method_is_json(self):
    self.assert_shape(self.client.post('/api/nosuchmodel/'), 405, False)

  def test_unknown_action_and_hidden_object(self):
    if not self.model:
      self.skipTest('no registered model with objects')
    self.assert_shape(self.client.post(f'/api/{self.model}/{self.obj.token}/no_such_action/'), 404, False)
    self.assert_shape(self.client.get(f'/api/{self.model}/zzzzzzzzzz/'), 404, False)


class UiStateResponseTests(TestCase):
  """The UI-state endpoints (cmnsd/views/ui.py) read their body with the
  shared request_data() and answer in the API response shape."""

  def setUp(self):
    from django.test import Client
    self.user = get_user_model().objects.create(username='ui')
    self.user.save()
    self.client = Client()
    self.client.force_login(self.user)

  def post(self, url, body, content_type='application/json', client=None):
    return (client or self.client).post(url, body, content_type=content_type)

  def test_saved_in_the_shape(self):
    data = self.post('/ui/section/', '{"key": "person.content", "open": false}').json()
    self.assertEqual((data['ok'], data['key'], data['open']), (True, 'person.content', False))
    self.assertIn('messages', data)
    data = self.post('/ui/sort/', '{"key": "person.content", "value": "date"}').json()
    self.assertEqual((data['ok'], data['value']), (True, 'date'))

  def test_malformed_body_is_a_400_in_the_shape(self):
    for body in ('not json', '[1, 2]'):
      with self.subTest(body=body):
        response = self.post('/ui/section/', body)
        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertFalse(data['ok'])
        self.assertIn('request', data['errors'])

  def test_signed_out_is_a_403_in_the_shape(self):
    from django.test import Client
    response = self.post('/ui/sort/', '{"key": "a", "value": "b"}', client=Client())
    self.assertEqual(response.status_code, 403)
    self.assertEqual(response.json()['errors'], {'permission': 'sign_in'})


class RegistrationLinkTests(TestCase):
  """The sign-in page links to registration only with CMNSD_REGISTRATION_LINK.
  By its sentence, not the URL: a project's header may link it as well."""

  @override_settings(CMNSD_REGISTRATION_LINK=False)
  def test_off(self):
    self.assertNotContains(self.client.get(reverse('login')), 'No account yet?')

  @override_settings(CMNSD_REGISTRATION_LINK=True)
  def test_on(self):
    self.assertContains(self.client.get(reverse('login')), 'No account yet?')


class ContainsLookupTests(TestCase):
  """cmnsd.models.search.contains: accent-free on PostgreSQL (UNACCENT)
  and SQLite (CMNSD_FOLD, a Python function), plain icontains elsewhere."""

  def test_plain_icontains_elsewhere(self):
    from cmnsd.models.search import contains
    with mock.patch('cmnsd.models.search.connection') as conn:
      conn.vendor = 'mysql'
      self.assertEqual(contains('last_name'), 'last_name__icontains')

  def test_fold_on_sqlite(self):
    from cmnsd.models.search import contains
    with mock.patch('cmnsd.models.search.connection') as conn:
      conn.vendor = 'sqlite'
      self.assertEqual(contains('places__name'), 'places__name__fold__icontains')

  def test_fold_strips_accents_and_case(self):
    from cmnsd.models.search import fold
    self.assertEqual(fold('José'), 'jose')
    self.assertEqual(fold('RIEDÉ Ærø'), 'riede ærø')
    self.assertIsNone(fold(None))

  @skipUnless(connection.vendor == 'sqlite', 'SQLite only')
  def test_sqlite_search_ignores_accents_both_ways(self):
    from cmnsd.models.search import contains
    users = get_user_model().objects
    users.create(username='josé')
    users.create(username='riede')
    self.assertTrue(users.filter(**{contains('username'): 'jose'}).exists())
    self.assertTrue(users.filter(**{contains('username'): 'JOSÉ'}).exists())
    self.assertTrue(users.filter(**{contains('username'): 'riedé'}).exists())
    self.assertFalse(users.filter(**{contains('username'): 'josef'}).exists())
    # A wildcard in the search is a character, not a pattern.
    self.assertFalse(users.filter(**{contains('username'): 'j%'}).exists())

  def test_unaccent_on_postgresql(self):
    from cmnsd.models.search import contains
    with mock.patch('cmnsd.models.search.connection') as conn:
      conn.vendor = 'postgresql'
      self.assertEqual(contains('places__name'), 'places__name__unaccent__icontains')
      # The lookup exists and wraps both sides in UNACCENT().
      sql = str(get_user_model().objects.filter(**{contains('username'): 'riedé'}).query)
      self.assertEqual(sql.count('UNACCENT('), 2)


class RangeFilterTests(TestCase):
  """cmnsd.api.filtering.filter_queryset: ?<field>__gte= (and __gt, __lt,
  __lte) on an allowed date, time or number field - a timestamp's bare
  date read in the site's time zone; nothing else gets a lookup."""

  ENTRY = {'name': 'user', 'fields': {}, 'filter_fields': ['date_joined', 'username'], 'search_fields': []}

  def setUp(self):
    from datetime import datetime
    from django.utils import timezone
    User = get_user_model()
    self.users = {}
    for name, day, hour in (('sep', (2026, 9, 30), 23), ('oct', (2026, 10, 12), 0), ('nov', (2026, 11, 1), 0)):
      user = User.objects.create(username=name)
      User.objects.filter(pk=user.pk).update(date_joined=timezone.make_aware(datetime(*day, hour, 30)))
      self.users[name] = user

  def names(self, query):
    from django.http import QueryDict
    from cmnsd.api.filtering import filter_queryset
    qs, _query, errors = filter_queryset(get_user_model(), self.ENTRY, get_user_model().objects.all(), QueryDict(query))
    return sorted(qs.values_list('username', flat=True)), errors

  def test_a_month(self):
    names, errors = self.names('date_joined__gte=2026-10-01&date_joined__lt=2026-11-01')
    self.assertEqual((names, errors), (['oct'], {}))   # 23:30 on 30 Sep and 00:30 on 1 Nov, local time, stay out

  def test_each_lookup(self):
    self.assertEqual(self.names('date_joined__gt=2026-10-12')[0], ['nov', 'oct'])    # oct joined at 00:30
    self.assertEqual(self.names('date_joined__lte=2026-10-12')[0], ['sep'])
    self.assertEqual(self.names('date_joined__lt=2026-10-13T00:00')[0], ['oct', 'sep'])
    self.assertEqual(self.names('date_joined__gte=')[0], ['nov', 'oct', 'sep'])       # empty: no filter

  def test_refused(self):
    _names, errors = self.names('username__gte=m')                       # text has no range
    self.assertEqual(errors, {'unknown_filters': ['username__gte']})
    _names, errors = self.names('date_joined__year=2026&date_joined__in=1&is_staff=1')   # other lookups, an unlisted field
    self.assertEqual(errors, {'unknown_filters': ['date_joined__year', 'date_joined__in', 'is_staff']})
    _names, errors = self.names('date_joined__gte=morgen')
    self.assertEqual(errors, {'invalid_filters': ['date_joined__gte']})
    self.assertEqual(self.names('username=oct')[0], ['oct'])             # exact match on a filter field


class RegistrationReasonTests(TestCase):
  """CMNSD_REGISTRATION_REASON: why someone wants an account - asked when
  accounts need approval (unless set otherwise), kept with the account,
  in the notification mail; required means at least one character."""

  def post(self, **extra):
    data = {'email': 'anna@example.com', 'username': 'anna', 'password1': 'een-lang-wachtwoord-7', 'password2': 'een-lang-wachtwoord-7', **extra}
    return self.client.post(reverse('register'), data)

  @override_settings(CMNSD_REGISTRATION_REQUIRES_APPROVAL=True, REGISTRATION_NOTIFY_EMAIL='beheer@example.com')
  def test_follows_approval(self):
    from django.core import mail
    from cmnsd.models import RegistrationRequest
    self.assertIn('id_reason', self.client.get(reverse('register')).content.decode())
    self.post(reason='   ')                                   # only spaces: empty
    self.assertFalse(get_user_model().objects.filter(username='anna').exists())
    self.post(reason='Dochter van Eric')
    user = get_user_model().objects.get(username='anna')
    self.assertFalse(user.is_active)
    self.assertEqual(RegistrationRequest.objects.get(user=user).reason, 'Dochter van Eric')
    self.assertIn('Dochter van Eric', mail.outbox[0].body)
    user.delete()                                            # declined: the reason goes with it
    self.assertFalse(RegistrationRequest.objects.exists())

  @override_settings(CMNSD_REGISTRATION_REQUIRES_APPROVAL=False)
  def test_not_asked_without_approval(self):
    from cmnsd.models import RegistrationRequest
    self.assertNotIn('id_reason', self.client.get(reverse('register')).content.decode())
    self.post(reason='ignored')
    self.assertTrue(get_user_model().objects.filter(username='anna').exists())
    self.assertFalse(RegistrationRequest.objects.exists())

  @override_settings(CMNSD_REGISTRATION_REQUIRES_APPROVAL=True, CMNSD_REGISTRATION_REASON='optional')
  def test_optional(self):
    from cmnsd.models import RegistrationRequest
    self.post()
    self.assertTrue(get_user_model().objects.filter(username='anna').exists())
    self.assertFalse(RegistrationRequest.objects.exists())

  def test_check(self):
    from cmnsd.checks import check_registration_reason
    with override_settings(CMNSD_REGISTRATION_REQUIRES_APPROVAL=False, CMNSD_REGISTRATION_REASON='required'):
      self.assertEqual([w.id for w in check_registration_reason(None)], ['cmnsd.auth.W002'])
    with override_settings(CMNSD_REGISTRATION_REQUIRES_APPROVAL=True, CMNSD_REGISTRATION_REASON='required'):
      self.assertEqual(check_registration_reason(None), [])
    with override_settings(CMNSD_REGISTRATION_REQUIRES_APPROVAL=False):
      self.assertEqual(check_registration_reason(None), [])



class RegistrationMailTests(TestCase):
  """The mails around registering - a failure doesn't stop anything, but
  is logged (it went unnoticed before), and nobody to notify is a warning."""

  data = {'email': 'anna@example.com', 'username': 'anna', 'password1': 'een-lang-wachtwoord-7', 'password2': 'een-lang-wachtwoord-7'}

  @override_settings(CMNSD_REGISTRATION_REQUIRES_APPROVAL=True, CMNSD_REGISTRATION_REASON=False, REGISTRATION_NOTIFY_EMAIL='beheer@example.com')
  def test_a_failing_notification_is_logged(self):
    from unittest import mock
    with mock.patch('cmnsd.mails.EmailMultiAlternatives.send', side_effect=OSError('connection refused')), \
         self.assertLogs('cmnsd.views.auth.register', 'ERROR') as logged:
      self.client.post(reverse('register'), self.data)
    self.assertTrue(get_user_model().objects.filter(username='anna').exists())   # registered all the same
    self.assertIn('beheer@example.com', logged.output[0])

  @override_settings(CMNSD_REGISTRATION_REQUIRES_APPROVAL=True, CMNSD_REGISTRATION_REASON=False, REGISTRATION_NOTIFY_EMAIL=None)
  def test_nobody_to_notify_is_logged(self):
    with self.assertLogs('cmnsd.views.auth.register', 'INFO') as logged:
      self.client.post(reverse('register'), self.data)
    self.assertIn('no REGISTRATION_NOTIFY_EMAIL', logged.output[0])

  def test_a_failing_approval_mail_is_logged_and_raised(self):
    from unittest import mock
    from django.test import RequestFactory
    from cmnsd import registration
    user = get_user_model().objects.create_user('anna', email='anna@example.com')
    with mock.patch('django.core.mail.EmailMultiAlternatives.send', side_effect=OSError('connection refused')), \
         self.assertLogs('cmnsd.registration', 'ERROR') as logged:
      with self.assertRaises(OSError):
        registration.send_approved(RequestFactory().get('/'), user)
    self.assertIn('anna@example.com', logged.output[0])

  def test_check(self):
    from cmnsd.checks import check_registration_notify
    with override_settings(CMNSD_REGISTRATION_REQUIRES_APPROVAL=True, REGISTRATION_NOTIFY_EMAIL=None):
      self.assertEqual([w.id for w in check_registration_notify(None)], ['cmnsd.auth.W003'])
    with override_settings(CMNSD_REGISTRATION_REQUIRES_APPROVAL=True, REGISTRATION_NOTIFY_EMAIL='beheer@example.com'):
      self.assertEqual(check_registration_notify(None), [])
    with override_settings(CMNSD_REGISTRATION_REQUIRES_APPROVAL=False, REGISTRATION_NOTIFY_EMAIL=None):
      self.assertEqual(check_registration_notify(None), [])


class WaitingForApprovalTests(TestCase):
  """Signing in while the account waits for approval: with the right
  password it says so; with a wrong one the usual answer."""

  def setUp(self):
    self.user = get_user_model().objects.create_user('wachter', password='een-lang-wachtwoord-7', is_active=False)

  def test_signing_in_while_waiting(self):
    page = self.client.post(reverse('login'), {'username': 'wachter', 'password': 'een-lang-wachtwoord-7'}).content.decode()
    self.assertIn('waiting for approval', page)
    page = self.client.post(reverse('login'), {'username': 'wachter', 'password': 'fout'}).content.decode()
    self.assertNotIn('waiting for approval', page)
    # Switched off after signing in before: not waiting - the usual answer.
    get_user_model().objects.filter(pk=self.user.pk).update(last_login='2026-01-01T00:00:00Z')
    page = self.client.post(reverse('login'), {'username': 'wachter', 'password': 'een-lang-wachtwoord-7'}).content.decode()
    self.assertNotIn('waiting for approval', page)

  @override_settings(CMNSD_REGISTRATION_REQUIRES_APPROVAL=True, CMNSD_REGISTRATION_REASON=False)
  def test_after_registering(self):
    data = {'email': 'anna@example.com', 'username': 'anna', 'password1': 'een-lang-wachtwoord-7', 'password2': 'een-lang-wachtwoord-7'}
    page = self.client.post(reverse('register'), data, follow=True).content.decode()
    self.assertIn("get an email when you can", page.replace('&#x27;', "'"))


class LogEntryAdminTests(TestCase):
  """The change log as one list in the admin (cmnsd/admin/log.py): every
  entry, readable - and nothing to add, change or delete."""

  def setUp(self):
    from django.contrib.admin.models import CHANGE, DELETION, LogEntry
    self.admin = get_user_model().objects.create_superuser('beheer', 'beheer@example.com', 'een-lang-wachtwoord-7')
    self.other = get_user_model().objects.create_user('anna', 'anna@example.com', 'een-lang-wachtwoord-7')
    self.admin.save()   # Django 6: save before force_login
    self.client.force_login(self.admin)
    self.changed = LogEntry.objects.log_actions(self.other.pk, [self.other], CHANGE, change_message="Changed biography (on the page)", single_object=True)
    self.gone = LogEntry.objects.log_actions(self.admin.pk, [self.admin], DELETION, change_message="", single_object=True)

  def test_the_list_shows_every_entry(self):
    page = self.client.get(reverse('admin:admin_logentry_changelist')).content.decode()
    self.assertIn("Changed biography (on the page)", page)
    self.assertIn(reverse('admin:auth_user_change', args=[self.other.pk]), page)   # linked to the object

  def test_filtered_by_user(self):
    page = self.client.get(reverse('admin:admin_logentry_changelist'), {'user__id__exact': self.admin.pk}).content.decode()
    self.assertNotIn("Changed biography", page)

  def test_read_only(self):
    from django.contrib.admin.models import LogEntry
    self.assertEqual(self.client.get(reverse('admin:admin_logentry_add')).status_code, 403)
    self.assertEqual(self.client.get(reverse('admin:admin_logentry_change', args=[self.changed.pk])).status_code, 200)   # a view, no form
    self.client.post(reverse('admin:admin_logentry_delete', args=[self.changed.pk]), {'post': 'yes'})
    self.assertTrue(LogEntry.objects.filter(pk=self.changed.pk).exists())

  def test_not_for_staff_without_the_permission(self):
    staff = get_user_model().objects.create_user('staf', 'staf@example.com', 'een-lang-wachtwoord-7', is_staff=True)
    staff.save()
    self.client.force_login(staff)
    self.assertEqual(self.client.get(reverse('admin:admin_logentry_changelist')).status_code, 403)


APPROVAL = dict(CMNSD_REGISTRATION_REQUIRES_APPROVAL=True, CMNSD_REGISTRATION_REASON=False, REGISTRATION_NOTIFY_EMAIL='beheer@example.com')


@override_settings(**APPROVAL)
class RegisteredAgainTests(TestCase):
  """Registering with an address that already has an account: no second
  account, a mail to that address, and the usual answer - the form doesn't
  tell who has an account."""

  data = {'email': 'Anna@Example.com', 'username': 'anna2', 'password1': 'een-lang-wachtwoord-7', 'password2': 'een-lang-wachtwoord-7'}

  def setUp(self):
    from django.core.cache import cache
    cache.clear()
    self.anna = get_user_model().objects.create_user('anna', email='anna@example.com', password='een-lang-wachtwoord-7')

  def register(self, **changes):
    from django.core import mail
    mail.outbox = []
    response = self.client.post(reverse('register'), {**self.data, **changes}, follow=True)
    return response.content.decode().replace('&#x27;', "'"), list(mail.outbox)

  def test_no_second_account_the_owner_is_mailed(self):
    page, outbox = self.register()
    self.assertFalse(get_user_model().objects.filter(username='anna2').exists())
    self.assertEqual([m.to for m in outbox], [['anna@example.com']])          # only the owner - no "new registration" to staff
    self.assertIn('already have an account', outbox[0].subject)
    self.assertIn('Your username: anna', outbox[0].body)
    self.assertIn(reverse('password_reset'), outbox[0].body)
    self.assertIn("pending approval", page)                                     # the usual answer

  def test_the_same_answer_as_a_new_account(self):
    again, _outbox = self.register()
    new, _outbox = self.register(email='bram@example.com', username='bram')
    import re
    strip = lambda html: re.sub(r'csrfmiddlewaretoken[^>]*', '', html)                 # a token per request
    self.assertEqual(strip(again).replace('anna2', ''), strip(new).replace('bram', ''))

  def test_at_most_one_mail_an_hour(self):
    self.register()
    _page, outbox = self.register(username='anna3')
    self.assertEqual(outbox, [])
    self.assertFalse(get_user_model().objects.filter(username='anna3').exists())

  def test_still_waiting(self):
    self.anna.is_active = False
    self.anna.save()
    _page, outbox = self.register()
    self.assertIn('still waiting for approval', outbox[0].body)
    self.assertNotIn(reverse('password_reset'), outbox[0].body)

  @override_settings(CMNSD_REGISTRATION_REQUIRES_APPROVAL=False)
  def test_without_approval_not_signed_in(self):
    page, outbox = self.register()
    self.assertIn('Check your email', page)
    self.assertNotIn('_auth_user_id', self.client.session)
    self.assertEqual(len(outbox), 1)

  def test_the_profile_refuses_an_address_in_use(self):
    from cmnsd.forms.profile import ProfileForm
    bram = get_user_model().objects.create_user('bram', email='bram@example.com')
    form = ProfileForm({'email': 'ANNA@example.com'}, instance=bram)
    self.assertIn('email', form.errors)
    self.assertTrue(ProfileForm({'email': 'Bram@example.com'}, instance=bram).is_valid())   # its own, in other capitals


class MailPreviewTests(TestCase):
  """accounts/mails/ - every mail the site sends, with example data, for
  staff; nothing is sent."""

  def setUp(self):
    from django.contrib.auth.models import Permission
    self.staff = get_user_model().objects.create_user('beheer', email='beheer@example.com', is_staff=True)
    self.staff.user_permissions.add(Permission.objects.get(codename='change_user'))
    self.staff.save()

  def test_every_mail_in_every_language(self):
    from django.conf import settings
    from django.core import mail
    from cmnsd.mails import MAILS
    self.client.force_login(self.staff)
    for item in MAILS:
      for code, _name in settings.LANGUAGES:
        response = self.client.get(reverse('mail_preview', args=[item.key]), {'lang': code})
        self.assertEqual(response.status_code, 200, (item.key, code))
        self.assertTrue(response.context['subject'], (item.key, code))
        self.assertTrue(response.context['text'].strip(), (item.key, code))
    self.assertEqual(mail.outbox, [])
    self.assertFalse(get_user_model().objects.filter(username='anna').exists())

  def test_the_html_on_its_own(self):
    self.client.force_login(self.staff)
    response = self.client.get(reverse('mail_preview_html', args=['approved']), {'lang': 'en'})
    self.assertEqual(response.status_code, 200)
    self.assertIn('approved', response.content.decode())
    self.assertEqual(self.client.get(reverse('mail_preview_html', args=['registration_notify'])).status_code, 404)   # plain text only

  @override_settings(SITE_NAME="Anna's Archive")
  def test_a_subject_is_not_html(self):
    from django.test import RequestFactory
    from cmnsd import mails
    for key in ('approved', 'login_link', 'registered_again', 'registration_notify'):
      subject = mails.preview(key, self._request(), 'en')[1]
      self.assertIn("Anna's Archive", subject, key)

  def _request(self):
    from django.test import RequestFactory
    request = RequestFactory().get('/')
    request.user = self.staff
    return request

  def test_the_same_templates_as_sending(self):
    from django.test import RequestFactory
    from cmnsd import mails, registration
    request = RequestFactory().get('/')
    user = get_user_model().objects.create_user('anna', email='anna@example.com')
    preview = mails.render('registered_again', registration.registered_again_context(request, user), 'en')
    self.assertIn('Your username: anna', preview[1])
    self.assertIn('<a href=', preview[2])

  def test_not_for_others(self):
    self.assertEqual(self.client.get(reverse('mail_previews')).status_code, 404)
    plain = get_user_model().objects.create_user('lezer', is_staff=True)
    plain.save()
    self.client.force_login(plain)
    self.assertEqual(self.client.get(reverse('mail_previews')).status_code, 404)
