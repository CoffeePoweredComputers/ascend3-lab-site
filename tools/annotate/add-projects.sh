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

# One connection for the whole run: the steps below would otherwise open
# several in a few seconds, which a server that limits new connections refuses.
control=$(mktemp -d)
via=(-o ControlMaster=auto -o "ControlPath=$control/ssh" -o ControlPersist=120)
trap 'ssh "${via[@]}" -O exit "$host" 2>/dev/null || true; rm -rf "$control"' EXIT

echo "== Converting (only what is new is converted)"
(cd "$here" && "$python" -m annotate.prepare_projects "$sheet" "$files" --out "$out")

echo "== Copying the bundle to $host"
ssh "${via[@]}" "$host" "mkdir -p '$remote'"
rsync -a --delete -e "ssh -o ControlPath=$control/ssh" "$out/bundle/" "$host:$remote/"

# Quoted for the server's shell: the title and term may hold spaces.
load=$(printf '%q ' docker exec ascend-tool-annotate python -m annotate.import_projects "/data/incoming/$dataset" \
  --dataset "$dataset" --title "$title" --term "$term" "${only[@]}")

if [ "$go" = 0 ]; then
  echo "== What would be loaded"
  ssh "${via[@]}" "$host" "$load --dry-run"
  echo "Nothing was loaded. Run this again with --go to load it."
else
  echo "== Loading"
  ssh "${via[@]}" "$host" "$load"
  ssh "${via[@]}" "$host" "rm -rf '$remote'"
  echo "Loaded. The server's copy of the bundle has been removed."
fi
