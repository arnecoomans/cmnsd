"""
The change log (Django's LogEntry) as one list in the admin - read-only.

Every change made on the site's pages is written there (cmnsd/edit/log.py),
next to the admin's own; Django shows it only per object (its History) and
as the start page's last ten of your own. This lists all of it: who, what,
when - filter by user, kind of object and action, drill down by date,
search the object's name and the message.

Nothing can be added, changed or deleted here: it's a record. Seeing it
needs the view permission on log entries (admin.view_logentry) - a
superuser has it.
"""

from django.contrib import admin
from django.contrib.admin.models import ADDITION, CHANGE, DELETION, LogEntry
from django.urls import NoReverseMatch
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _

ACTION_ICONS = {ADDITION: '+', CHANGE: '~', DELETION: '×'}


@admin.register(LogEntry)
class LogEntryAdmin(admin.ModelAdmin):
  list_display = ('action_time', 'user', 'content_type', 'object_link', 'action', 'message')
  list_display_links = ('action_time',)
  list_filter = ('user', 'content_type', 'action_flag')
  list_select_related = ('user', 'content_type')
  date_hierarchy = 'action_time'
  search_fields = ('object_repr', 'change_message')
  ordering = ('-action_time',)
  list_per_page = 100
  fields = ('action_time', 'user', 'content_type', 'object_id', 'object_link', 'action_flag', 'message')
  readonly_fields = fields

  def has_add_permission(self, request):
    return False

  def has_change_permission(self, request, obj=None):
    return False

  def has_delete_permission(self, request, obj=None):
    return False

  @admin.display(description=_("object"), ordering='object_repr')
  def object_link(self, entry):
    """The object's name, linked to its admin page - as it was named then;
    unlinked when it's gone (deleted) or has no admin page."""
    if entry.action_flag != DELETION and entry.content_type_id and entry.object_id:
      try:
        url = entry.get_admin_url()
      except NoReverseMatch:
        url = None
      if url:
        return format_html('<a href="{}">{}</a>', url, entry.object_repr)
    return entry.object_repr

  @admin.display(description=_("action"), ordering='action_flag')
  def action(self, entry):
    return format_html('<span title="{}">{}</span>', entry.get_action_flag_display(), ACTION_ICONS.get(entry.action_flag, '?'))

  @admin.display(description=_("message"))
  def message(self, entry):
    """The site's plain text as written; the admin's own (JSON) as Django
    words it ("Changed name.")."""
    return entry.get_change_message()
