#!/bin/sh
# Bring one recorded Supabase release up or down by hand, from compose.yml.
#
#   ./dev.sh up 3.6.0      # starts every service of that release, healthy
#   ./dev.sh check 3.6.0   # the API answers, and each pooler mode runs a query
#   ./dev.sh run 3.6.0 nextjs-quickstart   # one run of a scenario, as a platform cell runs it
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
run)  # the runner image (RUNNER, default dbt-runner) with this worktree's oracle, like a platform app cell
  out=${OUT:-/tmp/supabase-run}/$p-$3; mkdir -p "$out"
  img=${RUNNER:-dbt-runner}
  docker run --rm -v "$PWD:/supabase:ro" --entrypoint python "$img" /supabase/record/cell_spec.py \
    "/supabase/scenarios/$3.yml" "/supabase/subjects/supabase-$2.yml" > "$out/spec.json"
  dc down -v --remove-orphans >/dev/null 2>&1; "$0" up "$2" >/dev/null  # fresh services, as each platform execution gets
  docker run --rm --network "supabase-${p}_default" --tmpfs /tmp:rw,size=2g --tmpfs /runner:rw,size=16m \
    --cap-drop ALL --security-opt no-new-privileges -e HOME=/tmp/home \
    -v "$PWD/../dbt/recipe/oracle:/oracle:ro" -v "$out:/results:rw" "$img" cell --spec /results/spec.json --out /results
  python3 -c "import json,sys; r=json.loads(open(sys.argv[1]).readline()); print(r['ending']); [print(' ', k, v.get('equal'), v.get('difference') or '') for k,v in r.get('outputs',{}).items()]; [print('  step', k, v) for k,v in r.get('evidence',{}).items()]" "$out/ledger.jsonl" ;;
down)
  dc down -v --remove-orphans ;;
*)
  echo "usage: $0 up|check|down <cli version>" >&2; exit 2 ;;
esac
