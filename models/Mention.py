"""
Mentions (issue #470): an index of what a text refers to - a biography, a
description, a comment saying [Eric](person:<token>) (cmnsd/markdown/
mentions.py) - so "what mentions Eric" is a query, not a search through
every text. A shadow of the text: rebuilt from it on every save
(MentionableSourceMixin), never edited by hand.

What it records is what the text *says*, whoever may read it; who sees
which mention is decided when it's shown (mentioned_in(): the sources this
viewer may see). A mention of a token that doesn't exist isn't recorded;
rows go with their source or target (a delete removes them - a generic
link has no on_delete of its own).

No role here: the role of a person on an item is a link of its own
(issue #471), not a text's reference.
"""

import re
from contextvars import ContextVar

from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.db.models.signals import post_delete
from django.dispatch import receiver

# Mentions added during this request: [(source, {(type_pk, pk)})] - set by
# MentionNoticeMiddleware, read by mention_notices(). None outside a request.
_ADDED = ContextVar('cmnsd_mentions_added', default=None)

# [label](scheme:token) - in the stored text, before Markdown.
MENTION_IN_TEXT = re.compile(r'\]\((?P<scheme>[a-z]+):(?P<token>[A-Za-z0-9_-]+)\)')


class Mention(models.Model):
  source_content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE, related_name='+')
  source_id = models.PositiveIntegerField()
  source = GenericForeignKey('source_content_type', 'source_id')
  # Which of the source's text fields says it ("biography", "body").
  source_field = models.CharField(max_length=50)
  target_content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE, related_name='+')
  target_id = models.PositiveIntegerField()
  target = GenericForeignKey('target_content_type', 'target_id')
  date_created = models.DateTimeField(auto_now_add=True)

  class Meta:
    constraints = [
      models.UniqueConstraint(
        fields=['source_content_type', 'source_id', 'source_field', 'target_content_type', 'target_id'],
        name='cmnsd_mention_once',
      ),
    ]
    indexes = [
      models.Index(fields=['target_content_type', 'target_id'], name='cmnsd_mention_target'),
      models.Index(fields=['source_content_type', 'source_id'], name='cmnsd_mention_source'),
    ]

  def __str__(self):
    return f"{self.source_content_type.model} {self.source_id}.{self.source_field} → {self.target_content_type.model} {self.target_id}"


def mentions_in(text):
  """{(scheme, token)} the text refers to - for the mentionable kinds."""
  from cmnsd.markdown.mentions import mention_models
  kinds = mention_models()
  return {(m['scheme'], m['token']) for m in MENTION_IN_TEXT.finditer(text or '') if m['scheme'] in kinds}


def sync_mentions(source):
  """Bring source's Mention rows in line with its text fields
  (source.mention_fields): add what's new, remove what's gone - nothing
  when nothing changed. A token that doesn't exist isn't recorded; the
  source mentioning itself isn't either, nor what it says it belongs to:
  source.mention_excluded_targets() -> [(model, pks)], if it has one (a
  transcript's own item - "mentioned in the transcript of X" on X's page
  adds nothing)."""
  from cmnsd.markdown.mentions import mention_models
  kinds = mention_models()
  source_type = ContentType.objects.get_for_model(source)
  excluded = set()
  for model, pks in (source.mention_excluded_targets() if hasattr(source, 'mention_excluded_targets') else ()):
    model_type = ContentType.objects.get_for_model(model)
    excluded |= {(model_type.pk, pk) for pk in pks}
  wanted = set()
  for field in source.mention_fields:
    found = mentions_in(getattr(source, field, ''))
    by_scheme = {}
    for scheme, token in found:
      by_scheme.setdefault(scheme, set()).add(token)
    for scheme, tokens in by_scheme.items():
      model = kinds[scheme]
      target_type = ContentType.objects.get_for_model(model)
      for pk in model.objects.filter(token__in=tokens).values_list('pk', flat=True):
        if not (target_type == source_type and pk == source.pk) and (target_type.pk, pk) not in excluded:
          wanted.add((field, target_type.pk, pk))
  existing = {
    (row.source_field, row.target_content_type_id, row.target_id): row.pk
    for row in Mention.objects.filter(source_content_type=source_type, source_id=source.pk)
  }
  gone = [pk for key, pk in existing.items() if key not in wanted]
  if gone:
    Mention.objects.filter(pk__in=gone).delete()
  new = [key for key in wanted if key not in existing]
  if new:
    Mention.objects.bulk_create([
      Mention(source_content_type=source_type, source_id=source.pk, source_field=field, target_content_type_id=type_pk, target_id=pk)
      for field, type_pk, pk in new
    ])
    added = _ADDED.get()
    if added is not None:
      added.append((source, {(type_pk, pk) for _field, type_pk, pk in new}))


class MentionableSourceMixin(models.Model):
  """A model whose text fields may mention things: their mentions are
  indexed on every save (cmnsd.models.Mention).

    class Person(MentionableSourceMixin, ...):
      mention_fields = ('biography',)

  A save(update_fields=...) without any of them doesn't touch the index.
  Bulk updates (queryset.update) skip save() - rebuild with
  manage.py mentions_index."""

  mention_fields = ()

  class Meta:
    abstract = True

  def save(self, *args, **kwargs):
    super().save(*args, **kwargs)
    update_fields = kwargs.get('update_fields')
    if update_fields is not None and not set(update_fields) & set(self.mention_fields):
      return
    sync_mentions(self)


@receiver(post_delete)
def forget_mentions(sender, instance, **kwargs):
  """A deleted source or target takes its Mention rows along - only for the
  models that can be either, so other deletes cost nothing."""
  from cmnsd.markdown.mentions import mention_models
  if sender is Mention:
    return
  is_source = issubclass(sender, MentionableSourceMixin)
  is_target = sender in mention_models().values()
  if not (is_source or is_target):
    return
  kind = ContentType.objects.get_for_model(sender)
  query = models.Q()
  if is_source:
    query |= models.Q(source_content_type=kind, source_id=instance.pk)
  if is_target:
    query |= models.Q(target_content_type=kind, target_id=instance.pk)
  Mention.objects.filter(query).delete()


def mentioned_in(obj, request):
  """[{'source', 'fields', 'kind', 'excerpts', 'more'}] - the texts
  mentioning obj that this viewer may see (excerpts: the words around each
  mention, more: those beyond the shown ones - cmnsd.markdown.mentions.
  mention_excerpts): one query per kind of source. Visible by the source
  model's own rule - its mention_sources_for(queryset, request) if it has
  one (a comment only with a target the viewer may see too), else
  filter_accessible(). Without a request: none (fail closed, as the
  mentions themselves). Ordered by kind as in CMNSD_MENTION_MODELS, other
  sources (comments) last; within a kind by their own ordering. Kept on
  obj for the rest of the request (a section's count and its body)."""
  if request is None:
    return []
  cache = getattr(obj, '_mentioned_in', None)
  if cache is not None and cache[0] is request:
    return cache[1]
  from cmnsd.api.registry import API_REGISTRY
  from cmnsd.markdown.mentions import mention_models
  from cmnsd.markdown.mentions import mention_excerpts
  from cmnsd.models.access import filter_accessible
  target_type = ContentType.objects.get_for_model(obj)
  target_kind = API_REGISTRY.get(type(obj), {}).get('name') or obj._meta.model_name
  fields_of = {}
  for type_pk, source_pk, field in Mention.objects.filter(target_content_type=target_type, target_id=obj.pk).values_list('source_content_type', 'source_id', 'source_field'):
    fields_of.setdefault(type_pk, {}).setdefault(source_pk, []).append(field)
  order = list(mention_models())
  results = []
  for type_pk, sources in fields_of.items():
    model = ContentType.objects.get_for_id(type_pk).model_class()
    if model is None:
      continue
    queryset = model.objects.filter(pk__in=sources)
    hook = getattr(model, 'mention_sources_for', None)
    visible = hook(queryset, request) if hook else filter_accessible(queryset, request)
    kind = API_REGISTRY.get(model, {}).get('name') or model._meta.model_name
    rank = order.index(kind) if kind in order else len(order)
    for source in visible:
      fields = sorted(sources[source.pk])
      # What it says: the words around each mention, as this viewer may read them.
      excerpts, more = [], 0
      for field in fields:
        found, extra = mention_excerpts(getattr(source, field, ''), target_kind, obj.token, request)
        excerpts += found
        more += extra
      results.append({'source': source, 'fields': fields, 'kind': kind, 'rank': rank, 'excerpts': excerpts, 'more': more})
  results.sort(key=lambda row: row['rank'])
  obj._mentioned_in = (request, results)
  return results


# [label](scheme:token) with the label - for removing a link but not its words.
_MENTION_WITH_LABEL = r'\[(?P<label>(?:[^\]\\]|\\.)*)\]\({scheme}:{token}\)'


def mention_sources():
  """The models whose texts may mention (MentionableSourceMixin)."""
  from django.apps import apps
  return [model for model in apps.get_models() if issubclass(model, MentionableSourceMixin) and model.mention_fields]


def may_change_mentions(source, user):
  """Whether user may change source's text - to remove a mention's link:
  the source's own can_change_text(user) if it has one (a comment: its
  author or staff), else may edit it (cmnsd.edit.mode.can_edit)."""
  rule = getattr(source, 'can_change_text', None)
  if rule is not None:
    return bool(rule(user))
  from cmnsd.edit.mode import can_edit
  return can_edit(source, user)


def mention_problems():
  """[{'source', 'field', 'scheme', 'token', 'label', 'problem', 'target'}] -
  mentions in any text that lead nowhere: 'gone' (no such token - deleted
  for good, or never right), 'revoked' or 'deleted' (status r / x: most
  readers see only the words). From the texts themselves, not the index -
  the index doesn't keep unknown tokens. One query per kind of target.
  Housekeeping (staff): fix the text - remove the link, the words stay - or
  restore what it points to."""
  from cmnsd.markdown.mentions import mention_models
  kinds = mention_models()
  found = []
  for model in mention_sources():
    for source in model.objects.all().iterator():
      for field in source.mention_fields:
        for match in MENTION_IN_TEXT.finditer(getattr(source, field, '') or ''):
          if match['scheme'] in kinds:
            label = re.search(_MENTION_WITH_LABEL.format(scheme=re.escape(match['scheme']), token=re.escape(match['token'])), getattr(source, field))
            found.append({'source': source, 'field': field, 'scheme': match['scheme'], 'token': match['token'], 'label': label['label'] if label else ''})
  targets = {}
  for scheme in {row['scheme'] for row in found}:
    tokens = {row['token'] for row in found if row['scheme'] == scheme}
    for target in kinds[scheme].objects.filter(token__in=tokens):
      targets[(scheme, target.token)] = target
  problems = []
  for row in found:
    target = targets.get((row['scheme'], row['token']))
    status = getattr(target, 'status', None)
    problem = 'gone' if target is None else {'r': 'revoked', 'x': 'deleted'}.get(status)
    if problem:
      problems.append({**row, 'problem': problem, 'target': target})
  return problems


def unlink_mention(source, scheme, token):
  """Remove the link of every mention of (scheme, token) in source's texts -
  the words stay: [O. RIEDÉ](person:...) becomes O. RIEDÉ; an empty label
  becomes the target's name (or nothing, when it's gone). Saved, so the
  index follows. Returns how many links went."""
  from cmnsd.markdown.mentions import mention_models
  model = mention_models().get(scheme)
  target = model.objects.filter(token=token).first() if model else None
  pattern = re.compile(_MENTION_WITH_LABEL.format(scheme=re.escape(scheme), token=re.escape(token)))
  removed = 0
  changed = []
  for field in source.mention_fields:
    text = getattr(source, field, '') or ''
    new, count = pattern.subn(lambda m: m['label'] if m['label'].strip() else (str(target) if target else ''), text)
    if count:
      setattr(source, field, new)
      changed.append(field)
      removed += count
  if changed:
    source.save()
  return removed


# How far an object reaches - who may see it - for "not everyone reading
# this sees that link": (reach, owner, label). reach: WIDE (published, and
# public or community - everyone signed in), FAMILY (the owner's family) or
# OWNER (private, a draft, revoked or deleted: its owner and staff); label:
# a word for it, '' when wide.
OWNER, FAMILY, WIDE = 0, 1, 2


def mention_reach(obj):
  """obj's reach (above): its own mention_reach() if it has one (a private
  person), else from StatusMixin and VisibilityMixin - a model without
  either reaches wide."""
  from django.utils.translation import gettext as _
  own = getattr(obj, 'mention_reach', None)
  if own is not None:
    found = own()
    if found is not None:
      return found
  owner = getattr(obj, 'user_id', None)
  status = getattr(obj, 'status', 'p')
  if status != 'p':
    return (OWNER, owner, {'c': _("draft"), 'r': _("revoked"), 'x': _("deleted")}.get(status, ''))
  visibility = getattr(obj, 'visibility', 'p')
  if visibility == 'q':
    return (OWNER, owner, _("private"))
  if visibility == 'f':
    from cmnsd.models.mixins.VisibilityMixin import family_label
    return (FAMILY, owner, _("%(level)s only") % {'level': str(family_label()).lower()})
  return (WIDE, None, '')


def reaches_fewer(target, source):
  """Whether fewer people may see target than may read source - so some
  readers see only the words of its mention. The source's reach is its
  mention_reach_of()'s, if it has one (a transcript: its item's). The same
  narrow reach of another owner counts as fewer: a family's not another's."""
  holder = source.mention_reach_of() if hasattr(source, 'mention_reach_of') else source
  reach, owner, _label = mention_reach(target)
  source_reach, source_owner, _source_label = mention_reach(holder)
  return reach < source_reach or (reach == source_reach < WIDE and owner != source_owner)


def mention_notices(request):
  """A warning for each mention added during this request (sync_mentions)
  of something fewer may see than the text it's in: "not everyone sees
  that link". Only what the writer may see themselves - no name given away.
  Once: what's told is cleared. Called by api_response and
  MentionNoticeMiddleware, so the messages land in this response or the
  next page."""
  added = _ADDED.get()
  if not added:
    return
  pending = list(added)
  added.clear()
  from django.contrib import messages
  from django.utils.translation import gettext as _
  from cmnsd.models.access import filter_accessible
  by_type = {}
  for source, keys in pending:
    for type_pk, pk in keys:
      by_type.setdefault(type_pk, set()).add(pk)
  targets = {}
  for type_pk, pks in by_type.items():
    model = ContentType.objects.get_for_id(type_pk).model_class()
    if model is None:
      continue
    for target in filter_accessible(model.objects.filter(pk__in=pks), request):
      targets[(type_pk, target.pk)] = target
  told = set()
  for source, keys in pending:
    for key in sorted(keys):
      target = targets.get(key)
      if target is None or key in told or not reaches_fewer(target, source):
        continue
      told.add(key)
      messages.warning(request, _("You mentioned “%(name)s” (%(reach)s): not everyone who reads this sees that link - only the words.") % {
        'name': target, 'reach': mention_reach(target)[2],
      })
