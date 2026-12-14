#!/bin/sh
# Bring one recorded Supabase release up or down by hand, from compose.yml.
#
#   ./dev.sh up 3.6.0      # starts every service of that release, healthy
#   ./dev.sh check 3.6.0   # the API answers, and each pooler mode runs a query
#   ./dev.sh down 3.6.0
#
# The services are the ones the platform starts in a cell, on a network of their own.
set -eu
cd "$(dirname "$0")"
action=$1
p="sb$(echo "$2" | tr . _)"
dc() { docker compose -p "supabase-$p" -f compose.yml "$@"; }
svc() { echo "supabase_$1_$p"; }

case "$action" in
up)  # in start order, each healthy before the next, as the platform starts a component's companions
  for s in db inbucket auth rest pooler kong; do dc up -d --wait --no-deps "$(svc "$s")"; done ;;
check)
  anon=$(python3 -c "import json; print(json.load(open('recordings/cli-$2.json'))['keys']['ANON_KEY'])")
  printf 'API: '
  dc exec -T "$(svc auth)" wget -q -S -O /dev/null --header "apikey: $anon" "http://$(svc kong):8000/rest/v1/" 2>&1 | awk '/HTTP\//{print $2}'
  for port in 5432 6543; do
    printf 'pooler %s: ' "$port"
    dc exec -T -e PGPASSWORD=postgres "$(svc db)" psql -h "$(svc pooler)" -p "$port" -U postgres.pooler-dev -d postgres -Atc 'select 1'
  done ;;
down)
  dc down -v --remove-orphans ;;
*)
  echo "usage: $0 up|check|down <cli version>" >&2; exit 2 ;;
esac
