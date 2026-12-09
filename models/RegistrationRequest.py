"""
Why someone asked for an account: the reason given on the registration
form (CMNSD_REGISTRATION_REASON, cmnsd/registration.py) - for whoever
approves it, who may not know them. Kept after approval (why they asked),
gone with the account when it's declined.
"""

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class RegistrationRequest(models.Model):
  user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='registration_request')
  reason = models.TextField(_("reason"), max_length=1000)
  date_created = models.DateTimeField(auto_now_add=True)

  class Meta:
    verbose_name = _("registration request")
    verbose_name_plural = _("registration requests")

  def __str__(self):
    return str(self.user)
