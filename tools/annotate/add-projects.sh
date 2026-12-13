#!/usr/bin/env bash
# Load project submissions into the projects study on the server, from a
# developer's machine. Safe to run again: only new submissions are added.
#
#   ./add-projects.sh HOST SHEET.xlsx FILES.zip [--coding-only "Project 3"] [--go]
#
# Without --go it converts, copies the bundle to the server and shows what
# would be loaded. With --go it loads it and removes the server's copy.
# A later project is loaded with --coding-only, so nobody is asked to read it.
#
# Submissions with no slides are not loaded. New submissions are held for a
# lead until their slides are reviewed: after loading, the server runs the
# scrub pipeline (annotate.scrub run), which reads the new slides, covers what
# it finds, and masks the links and README text. Then, on the server,
# annotate.scrub review: each held submission is let in once its pages are
# all reviewed.
# The names list is SCRUB_NAMES on the server (default below).
#
# HOST is how you reach the server over ssh (user@host or an ssh alias). The
# study's name is set below, or by ANNOTATE_DATASET, ANNOTATE_TITLE and ANNOTATE_TERM.
set -euo pipefail

if [ $# -lt 3 ]; then
  sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'
  exit 2
fi
host=$1 sheet=$2 files=$3
shift 3
go=0 only=()
while [ $# -gt 0 ]; do
  case $1 in
    --go) go=1 ;;
    --coding-only) only+=(--coding-only "$2"); shift ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done

dataset=${ANNOTATE_DATASET:-projects}
title=${ANNOTATE_TITLE:-Course projects}
term=${ANNOTATE_TERM:-}
here=$(cd "$(dirname "$0")" && pwd)
out=$here/data/incoming/$dataset
remote=ascend-tools-data/annotate/incoming/$dataset
python=$here/.venv/bin/python
# On the server, relative to the home folder.
names=${SCRUB_NAMES:-ascend-tools-data/scrub-names.txt}
tool=${ANNOTATE_HOST_TOOL:-ascend3-lab-site/tools/annotate}

# One connection for the whole run: the steps below would otherwise open
# several in a few seconds, which a server that limits new connections refuses.
control=$(mktemp -d)
via=(-o ControlMaster=auto -o "ControlPath=$control/ssh" -o ControlPersist=120)
trap 'ssh "${via[@]}" -O exit "$host" 2>/dev/null || true; rm -rf "$control"' EXIT

echo "== Checking the server has the names list for the scrub"
ssh "${via[@]}" "$host" "test -s '$names' && test -x '$tool/.venv/bin/python'" || {
  echo "The server needs ~/$names (a line per student) and the tool's venv at ~/$tool/.venv." >&2
  echo "Nothing was converted or loaded." >&2
  exit 1
}

echo "== Converting (only what is new is converted)"
(cd "$here" && "$python" -m annotate.prepare_projects "$sheet" "$files" --out "$out")

echo "== Copying the bundle to $host"
ssh "${via[@]}" "$host" "mkdir -p '$remote'"
rsync -a --delete -e "ssh -o ControlPath=$control/ssh" "$out/bundle/" "$host:$remote/"

# Quoted for the server's shell: the title and term may hold spaces.
load=$(printf '%q ' docker exec ascend-tool-annotate python -m annotate.import_projects "/data/incoming/$dataset" \
  --dataset "$dataset" --title "$title" --term "$term" --hold-for-scrub "${only[@]}")
scrub=$(printf '%q ' .venv/bin/python -m annotate.scrub --dataset "$dataset")  # run from inside $tool

if [ "$go" = 0 ]; then
  echo "== What would be loaded"
  ssh "${via[@]}" "$host" "$load --dry-run"
  echo "Nothing was loaded. Run this again with --go to load it."
else
  echo "== Loading"
  ssh "${via[@]}" "$host" "$load"
  ssh "${via[@]}" "$host" "rm -rf '$remote'"
  echo "Loaded. The server's copy of the bundle has been removed."
  echo "== Scrubbing on the server: reading the new slides, covering what is found, masking links and README text"
  ssh "${via[@]}" "$host" "cd '$tool' && $scrub run ~/'$names'"
  echo
  echo "New submissions are held from coders until their slides are reviewed. On the server:"
  echo "  cd ~/$tool && .venv/bin/python -m annotate.scrub --dataset $dataset review"
  echo "Each submission is let in once all its pages are reviewed there."
fi
