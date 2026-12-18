#!/bin/bash
# Upgrade script for Django applications: lists outdated packages, upgrades
# them in the project's virtual environment, raises the minimum versions in
# the requirements files to what is now installed, and runs the checks and
# tests. Meant for development: commit the changed requirements files and
# update.sh installs the same versions on the server, as it installs
# requirements whenever a requirements file changed.
#
# Usage: ./upgrade.sh [--list] [--major] [--yes] [--no-tests] [package ...]
#   --list      only list what is outdated, change nothing
#   --major     include major upgrades (e.g. 12.x -> 13.x), which are
#               skipped by default as they may need code changes
#   --yes       don't ask for confirmation
#   --no-tests  skip the test suite (manage.py check still runs)
#   package     only these packages; a named package also gets a major upgrade
#
# Only packages named in a requirements file are upgraded: requirements.txt
# and the files it includes with -r (such as cmnsd/requirements.txt). Their
# dependencies follow as far as pip needs them to. Each minimum version is
# raised in the file that names the package - for cmnsd's requirements that
# is the cmnsd submodule, which is committed and pushed first.
#
# Before upgrading, pip freeze is saved in .venv/, and the command to go
# back is printed at the end.
#
# Author: Arne Coomans
# Version: 1.0.0

cd "$(git rev-parse --show-toplevel)" || {
  echo "Error: could not determine repository root."
  exit 1
}
if [ ! -x ".venv/bin/python" ]; then
  echo "Error: .venv not found - run this in the project's development checkout."
  exit 1
fi
if [ ! -f "requirements.txt" ]; then
  echo "Error: no requirements.txt in $(pwd)."
  exit 1
fi

PY=$(cat <<'EOF'
import json, re, subprocess, sys, time
from pathlib import Path
try:
  from packaging.version import Version, InvalidVersion
  from packaging.utils import canonicalize_name
except ImportError:
  from pip._vendor.packaging.version import Version, InvalidVersion
  from pip._vendor.packaging.utils import canonicalize_name

args = sys.argv[1:]
flags = {a for a in args if a.startswith('--')}
known = {'--list', '--major', '--yes', '--no-tests'}
if flags - known:
  sys.exit(f"Unknown option: {', '.join(sorted(flags - known))}")
only = {canonicalize_name(a) for a in args if not a.startswith('--')}
PYTHON = sys.executable

# "Name[extras] >= 1.2.3  # comment" - the lines whose minimum can be raised.
LINE = re.compile(r'^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)(?P<extras>\[[^\]]*\])?(?P<sep>\s*>=\s*)(?P<version>[^\s#;,]+)(?P<rest>.*)$')


def requirement_files(path, seen=None):
  seen = seen if seen is not None else []
  path = Path(path)
  if path in seen or not path.exists():
    return seen
  seen.append(path)
  for line in path.read_text().splitlines():
    m = re.match(r'^\s*-r\s+(\S+)', line)
    if m:
      requirement_files(path.parent / m.group(1), seen)
  return seen


def declared():
  """{canonical name: (file, name as written, extras, minimum)}"""
  out = {}
  for f in requirement_files('requirements.txt'):
    for line in f.read_text().splitlines():
      m = LINE.match(line.strip())
      if m:
        out[canonicalize_name(m['name'])] = (f, m['name'], m['extras'] or '', m['version'])
  return out


def pip(*cmd, capture=False):
  return subprocess.run([PYTHON, '-m', 'pip', *cmd], check=True, text=True,
                        capture_output=capture).stdout


def installed():
  return {canonicalize_name(p['name']): p['version'] for p in json.loads(pip('list', '--format=json', capture=True))}


def major(v):
  """The part of a version that a breaking release changes: 13 for 13.0.0, 0.3 for 0.3.8."""
  r = Version(v).release
  return r[:2] if r[0] == 0 and len(r) > 1 else r[:1]


def next_major(v):
  m = major(v)
  return '.'.join(map(str, m[:-1] + (m[-1] + 1,)))


reqs = declared()
print("Checking for outdated packages...")
outdated = {canonicalize_name(p['name']): p for p in json.loads(pip('list', '--outdated', '--format=json', capture=True))}
if not outdated:
  print("Everything is up to date.")

plan, skipped, indirect = [], [], []
for name, p in sorted(outdated.items()):
  try:
    is_major = major(p['latest_version']) != major(p['version'])
  except InvalidVersion:
    is_major = True
  if name == 'pip':  # calendar versioned: a new "major" every year
    is_major = False
  kind = 'major' if is_major else 'minor'
  row = (name, p['version'], p['latest_version'], kind)
  if name not in reqs:
    indirect.append(row)
  elif only and name not in only:
    skipped.append(row + ('not named',))
  elif is_major and '--major' not in flags and name not in only:
    skipped.append(row + ('major: use --major or name it',))
  else:
    plan.append(row)


def table(title, rows):
  if rows:
    print(f"\n{title}")
    for r in rows:
      print(f"  {r[0]:<24} {r[1]:>12} -> {r[2]:<12} {r[3]:<6} {r[4] if len(r) > 4 else ''}")


table("To upgrade:", plan)
table("Skipped:", skipped)
table("Dependencies of other packages (follow as needed, not upgraded here):", indirect)
missing = only - set(reqs)
if missing:
  print(f"\nNot in a requirements file: {', '.join(sorted(missing))}")

if '--list' in flags:
  sys.exit(0)

before = installed()
if plan:
  if '--yes' not in flags:
    if not sys.stdin.isatty() or input("\nUpgrade these? [y/N] ").strip().lower() != 'y':
      sys.exit("Nothing changed.")
  backup = Path('.venv') / f"freeze-{time.strftime('%Y%m%d-%H%M%S')}.txt"
  backup.write_text(pip('freeze', capture=True))
  print(f"\nSaved the current versions in {backup}")
  specs = []
  for name, current, latest, kind in plan:
    _, written, extras, _ = reqs[name]
    bound = '' if kind == 'major' else f"<{next_major(current)}"
    specs.append(f"{written}{extras}{bound}")
  print("Upgrading...")
  pip('install', '--upgrade', *specs)
else:
  backup = None
  print("\nNothing to upgrade.")

# Raise each minimum to the installed version, so the server gets what was
# tested here - also for packages upgraded earlier by hand.
now = installed()
raised = []
for f in requirement_files('requirements.txt'):
  lines, changed = f.read_text().splitlines(keepends=True), False
  for i, line in enumerate(lines):
    m = LINE.match(line.strip())
    if not m:
      continue
    name = canonicalize_name(m['name'])
    version = now.get(name)
    if version and Version(version) > Version(m['version']):
      indent = line[:len(line) - len(line.lstrip())]
      end = '\n' if line.endswith('\n') else ''
      lines[i] = f"{indent}{m['name']}{m['extras'] or ''}{m['sep']}{version}{m['rest']}{end}"
      raised.append((str(f), m['name'], m['version'], version))
      changed = True
  if changed:
    f.write_text(''.join(lines))

table("Minimum versions raised:", [(f"{n} ({f})", old, new, '') for f, n, old, new in raised])
if not raised:
  print("\nThe requirements files already match what is installed.")

changed_deps = sorted((n, before[n], v) for n, v in now.items() if n in before and before[n] != v and n not in reqs)
table("Dependencies that changed along:", [(n, a, b, '') for n, a, b in changed_deps])

if backup:
  print(f"\nTo go back: .venv/bin/python -m pip install -r {backup} && git checkout -- {' '.join(sorted({f for f, *_ in raised})) or 'requirements.txt'}")
EOF
)

.venv/bin/python -c "$PY" "$@" || exit $?

case " $* " in
  *" --list "*) exit 0 ;;
esac

echo
echo "Running the system checks..."
.venv/bin/python manage.py check || exit 1

case " $* " in
  *" --no-tests "*)
    echo "Skipping the tests (--no-tests)."
    ;;
  *)
    echo "Running the tests..."
    if [ -f "pytest.ini" ] || [ -f "conftest.py" ] || grep -qs '\[tool.pytest' pyproject.toml; then
      .venv/bin/python -m pytest -q || { echo "Tests failed - see above. The requirements files are changed but not committed."; exit 1; }
    else
      .venv/bin/python manage.py test || { echo "Tests failed - see above. The requirements files are changed but not committed."; exit 1; }
    fi
    ;;
esac

echo
echo "Done. Changed files:"
git status --short -- '*requirements*.txt'
git -C cmnsd status --short -- '*requirements*.txt' 2>/dev/null | sed 's/^/cmnsd: /'
echo "Commit cmnsd first if its requirements changed, then the project, and deploy with update.sh."
