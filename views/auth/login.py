import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.views import LoginView
from django.shortcuts import redirect
from django.utils.translation import gettext as _

from cmnsd import login_links, login_throttle, registration

logger = logging.getLogger(__name__)


class RedirectAuthenticatedLoginView(LoginView):
  template_name = 'auth/login.html'

  def dispatch(self, request, *args, **kwargs):
    if request.user.is_authenticated:
      messages.info(request, _('You are already signed in.'))
      return redirect(getattr(settings, 'LOGIN_REDIRECT_URL', '/'))
    return super().dispatch(request, *args, **kwargs)

  def get_context_data(self, **kwargs):
    # "Mail me a login link" next to the password (CMNSD_LOGIN_LINKS);
    # "No account yet? Register" (CMNSD_REGISTRATION_LINK).
    return {
      **super().get_context_data(**kwargs),
      'login_links': login_links.enabled(),
      'registration_link': getattr(settings, 'CMNSD_REGISTRATION_LINK', False),
    }

  def form_valid(self, form):
    response = super().form_valid(form)
    messages.success(self.request, _('You have been signed in.'))
    logger.info(f"Login success: {form.get_user()} from {login_throttle.client_ip(self.request)}")
    return response

  def form_invalid(self, form):
    logger.warning(f"Login failure: {form.data.get('username')} from {login_throttle.client_ip(self.request)}")
    if getattr(self.request, 'login_throttled', False):
      # Too many guesses (cmnsd/login_throttle.py): said, not only "wrong
      # password" - and the way in that stays open.
      message = _("Too many attempts to sign in. Try again in a while.")
      if login_links.enabled():
        message = f"{message} {_('Or mail yourself a login link.')}"
      messages.error(self.request, message)
    elif self.waiting(form):
      # The right password, but the account still waits for approval:
      # said so, not "wrong password" - only to whoever knows the password.
      form.errors['__all__'] = form.error_class([_("Your account is waiting for approval. You'll get an email when you can sign in.")])
    return super().form_invalid(form)

  @staticmethod
  def waiting(form):
    """Whether these credentials are right for an account that waits for
    approval (cmnsd/registration.py) - Django's backends refuse an inactive
    account before the password is looked at."""
    from django.contrib.auth import get_user_model
    User = get_user_model()
    username, password = form.data.get('username'), form.data.get('password')
    if not username or not password:
      return False
    user = User._default_manager.filter(**{User.USERNAME_FIELD: username}).first()
    return registration.is_waiting(user) and user.check_password(password)
