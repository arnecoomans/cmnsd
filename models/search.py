"""
Free-text matching for searches: "riede" finds Riedé and "riedé" finds
Riede. Both sides of the comparison lose their accents:
- PostgreSQL with django.contrib.postgres installed: UNACCENT() (the
  extension is created by cmnsd's migration 0002);
- SQLite: CMNSD_FOLD(), fold() below, registered on every connection
  (CmnsdConfig.ready connects register_sqlite_fold) - Python per row,
  fine for a small site's tables;
- anywhere else: plain icontains, so accents have to match.

  from cmnsd.models.search import contains
  Q(**{contains('last_name'): term})
"""

import unicodedata

from django.apps import apps
from django.db import connection
from django.db.models import CharField, TextField, Transform


def fold(value):
  """`value` without accents, case folded: 'José' -> 'jose'. Letters that
  aren't a base letter plus an accent (æ, ø, ß) stay as they are, folded."""
  if value is None:
    return None
  decomposed = unicodedata.normalize('NFKD', str(value))
  return ''.join(char for char in decomposed if not unicodedata.combining(char)).casefold()


class Fold(Transform):
  """`<field>__fold`: the field through CMNSD_FOLD() - on both sides of
  the lookup that follows (bilateral), as UNACCENT does. SQLite only."""
  lookup_name = 'fold'
  function = 'CMNSD_FOLD'
  bilateral = True


CharField.register_lookup(Fold)
TextField.register_lookup(Fold)


def register_sqlite_fold(sender, connection, **kwargs):
  """connection_created receiver: gives an SQLite connection CMNSD_FOLD()."""
  if connection.vendor == 'sqlite':
    connection.connection.create_function('CMNSD_FOLD', 1, fold, deterministic=True)


def ignores_accents():
  """Whether contains() lookups match regardless of accents here."""
  if connection.vendor == 'postgresql':
    return apps.is_installed('django.contrib.postgres')
  return connection.vendor == 'sqlite'


def contains(path):
  """The case-insensitive 'contains' lookup for `path` (a field or a
  relation path), ignoring accents where the database can."""
  if connection.vendor == 'sqlite':
    return f'{path}__fold__icontains'
  if ignores_accents():
    return f'{path}__unaccent__icontains'
  return f'{path}__icontains'
