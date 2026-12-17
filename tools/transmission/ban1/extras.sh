#!/usr/bin/env bash
# Usage: ./extras.sh stop|start [--yes]
# Stops or starts the newh-events local Supabase stack on ban-1 so it does not share the
# machine with a measured run. Without --yes it only prints what it would run.
# NEWH_EVENTS_DIR overrides the project search (~/newh-events, ~/dev/newh-events, ~/projects/newh-events).
set -euo pipefail

action="${1:-}"
case "$action" in stop | start) ;; *) echo "usage: $0 stop|start [--yes]" >&2; exit 2 ;; esac
yes="${2:-}"

project=""
for d in ${NEWH_EVENTS_DIR:-} "$HOME/newh-events" "$HOME/dev/newh-events" "$HOME/projects/newh-events"; do
  if [ -f "$d/supabase/config.toml" ]; then project="$d"; break; fi
done
if [ -z "$project" ]; then echo "newh-events Supabase project not present; nothing to $action"; exit 0; fi
if ! command -v supabase >/dev/null; then echo "supabase CLI not present; nothing to $action"; exit 0; fi

echo "would run: (cd $project && supabase $action)"
if [ "$yes" = "--yes" ]; then
  (cd "$project" && supabase "$action")
else
  echo "dry run; re-run with --yes to execute"
fi
