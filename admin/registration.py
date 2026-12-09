"""
The reason given at registration (RegistrationRequest), on the user in the
admin - read-only: it's what they wrote.

- RegistrationUserAdminMixin: for the project's UserAdmin - compose it
  before admin's UserAdmin, as LoginLinkUserAdminMixin.
"""

from django.contrib import admin
from django.utils.translation import gettext_lazy as _

from cmnsd.models import RegistrationRequest


class RegistrationRequestInline(admin.StackedInline):
  model = RegistrationRequest
  fields = ('reason', 'date_created')
  readonly_fields = fields
  extra = 0
  max_num = 1
  can_delete = False
  verbose_name_plural = _("registration")

  def has_add_permission(self, request, obj=None):
    return False   # given when registering - nothing to add here


class RegistrationUserAdminMixin:
  """For a project's UserAdmin: the reason, when there is one."""

  def get_inlines(self, request, obj):
    inlines = list(super().get_inlines(request, obj))
    if obj and RegistrationRequest.objects.filter(user=obj).exists():
      inlines.append(RegistrationRequestInline)
    return inlines
