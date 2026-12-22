'''
  Queryset narrowing for the CMNSD API - shared by the generic list
  endpoint (cmnsd/views/api/object_list.py) and any HTML view that lists
  the same model (e.g. people's PersonListView), so a page and its API
  always return the same objects for the same query string.

  Explicit allowlist, not "any model field": a filter parameter is only
  honored for a stored field exposed via @api_field or named in
  @api_model(filter_fields=[...]), and free-text search only covers
  @api_model(search_fields=[...]). The only __ lookups are a range on an
  allowed date, time or number field (__gt, __gte, __lt, __lte) - no
  relation traversal: an open filter lets a caller ask yes/no questions
  about data they can't see (e.g. ?related_user__email__startswith=a),
  even though the objects themselves are visibility-filtered.
'''

import datetime

from django.conf import settings
from django.core.exceptions import FieldDoesNotExist, ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone

from cmnsd.api.registry import API_REGISTRY
from cmnsd.models.search import contains

# Query parameters with a meaning of their own, never treated as filters.
_RESERVED_PARAMS = {'format'}

# A range: ?date_created__gte=2026-10-01&date_created__lt=2026-11-01 - on
# fields with an order that means something (not text, not a choice).
RANGE_LOOKUPS = ('gt', 'gte', 'lt', 'lte')
RANGE_FIELDS = (
  models.DateField, models.DateTimeField, models.TimeField,
  models.IntegerField, models.FloatField, models.DecimalField,
)


def search_character():
  return getattr(settings, 'CMNSD_SEARCH_CHARACTER', 'q')


def visible_queryset(model_cls, entry, request, queryset=None):
  """Status/visibility filtering, applied before anything is returned -
  the single place both the field and list endpoints get this from.
  apply_default_logic gates whether CMNSD's own filter_status()/
  filter_visibility() semantics apply - a capability present with
  apply_default_logic=False means the model opted out of the default
  interpretation, so this leaves it alone rather than guessing a
  replacement."""
  if queryset is None:
    queryset = model_cls.objects.all()
  status_cap = entry['capabilities'].get('status')
  if status_cap and status_cap['apply_default_logic']:
    queryset = model_cls.filter_status(queryset, request)
  visibility_cap = entry['capabilities'].get('visibility')
  if visibility_cap and visibility_cap['apply_default_logic']:
    queryset = model_cls.filter_visibility(queryset, request)
  return queryset


def filterable_fields(model_cls, entry):
  """Stored fields exposed via @api_field or named in filter_fields - the
  only names a filter parameter may use. Methods exposed via @api_field
  aren't filterable: they have no column to filter on."""
  names = {}
  for name in [*entry['fields'], *entry.get('filter_fields', [])]:
    try:
      names[name] = model_cls._meta.get_field(name)
    except FieldDoesNotExist:
      continue
  return names


def _filter_value(field, raw):
  """The field's own conversion; a timestamp given without a zone (a bare
  date: 2026-10-12 is its midnight) is read in the site's time zone."""
  value = field.to_python(raw)
  if isinstance(value, datetime.datetime) and settings.USE_TZ and timezone.is_naive(value):
    value = timezone.make_aware(value)
  return value


def filter_queryset(model_cls, entry, queryset, params, request=None):
  """Narrow queryset by params (a QueryDict, e.g. request.GET).

  - ?<search character>=jan bakker: every whitespace-separated term must
    match (icontains, accents ignored where the database can -
    cmnsd.models.search) at least one of the model's search_fields, or be
    exactly an object's token - or the
    model's own api_search_q(term, request), if it defines one: an opt-in
    for searching related data the model vets itself (e.g. an event by the
    names of the people the viewer may see). It's the model's job to only
    search what the viewer may see.
  - ?<field>=value: exact match on an allowed stored field (filterable_
    fields), value converted via the field's own to_python(), and checked
    against the field's choices if it has any. An empty value means no
    filter.
  - ?<field>__gte=value (__gt, __lt, __lte): a range on an allowed date,
    time or number field - "added in October" is date_created__gte=
    2026-10-01&date_created__lt=2026-11-01. A timestamp's bare date is its
    midnight in the site's time zone.
  - ?<name>=value the model filters on itself: its api_filter_q(name,
    value, request) returns a Q for a parameter it knows - one that's no
    single field (a person's family name: last name or married name) -
    an empty Q() for an empty value (no filter), None for a parameter it
    doesn't know (reported as unknown).

  Returns (queryset, query, errors). Unknown or invalid parameters are
  ignored and reported, not fatal - same partial-success stance as the
  field endpoint's unknown_fields."""
  errors = {}
  q_char = search_character()
  query = params.get(q_char, '').strip()

  if query:
    search_fields = entry.get('search_fields') or []
    extra = getattr(model_cls, 'api_search_q', None)
    if search_fields or extra:
      # A term that *is* an object's token finds that object too - a token
      # from an address, pasted into a search or after @ (cmnsd.js
      # mentions.js). Exact only; visibility applies as to any result.
      has_token = any(field.name == 'token' for field in model_cls._meta.fields)
      for term in query.split():
        term_q = Q(token=term) if has_token else Q()
        for field in search_fields:
          term_q |= Q(**{contains(field): term})
        if extra:
          term_q |= extra(term, request)
        # Each term in a subquery of its own: filtered in place, every
        # term's related lookups (an event's people, its places) would join
        # again - five words, five sets of joins multiplied into each other.
        queryset = queryset.filter(pk__in=model_cls._base_manager.filter(term_q).values('pk'))
    else:
      errors['search'] = f"'{entry['name']}' is not searchable."

  allowed = filterable_fields(model_cls, entry)
  own_filter = getattr(model_cls, 'api_filter_q', None)
  unknown, invalid = [], []
  for key in params:
    if key in _RESERVED_PARAMS or key == q_char:
      continue
    if own_filter and key not in allowed:
      own_q = own_filter(key, (params.get(key) or '').strip(), request)
      if own_q is not None:
        if own_q:   # Q(): known, but empty - no filter
          queryset = queryset.filter(own_q).distinct()
        continue
    name, _sep, lookup = key.partition('__')
    field = allowed.get(name)
    if field is None or (lookup and (lookup not in RANGE_LOOKUPS or not isinstance(field, RANGE_FIELDS))):
      unknown.append(key)
      continue
    raw = params.get(key)
    if raw in ('', None):
      continue  # ?field= means "no filter on field" (e.g. an "All" option)
    try:
      value = _filter_value(field, raw)
    except ValidationError:
      invalid.append(key)
      continue
    if not lookup and field.choices and value not in {choice for choice, _label in field.flatchoices}:
      invalid.append(key)
      continue
    queryset = queryset.filter(**{key: value})
  if unknown:
    errors['unknown_filters'] = unknown
  if invalid:
    errors['invalid_filters'] = invalid

  return queryset, query, errors


def build_list(model_cls, request, queryset=None, params=None):
  """Visible + filtered objects for a list, ready to render.

  After filtering, a queryset method for_list() is applied if the model
  defines one - the hook for list-specific batching (e.g. Person attaches
  birth/death events in one query instead of one per row). It may return
  a list, so it runs last.

  Returns dict(objects, query, errors)."""
  entry = API_REGISTRY[model_cls]
  qs = visible_queryset(model_cls, entry, request, queryset)
  qs, query, errors = filter_queryset(model_cls, entry, qs, request.GET if params is None else params, request)
  objects = qs.for_list() if hasattr(qs, 'for_list') else qs
  return {'objects': objects, 'query': query, 'errors': errors}


def list_context(model_cls, result, request):
  """Template context for <model>/<model>_list.html - one shape for the
  HTML view and the API, so the same template renders in both."""
  name = API_REGISTRY[model_cls]['name']
  return {f'{name}_list': result['objects'], 'search_query': result['query'], 'request': request}
