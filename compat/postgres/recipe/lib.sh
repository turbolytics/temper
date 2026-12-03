# Shared by the compat host scripts (isolate.sh, confirm.sh). Source it from
# compat/postgres.

# dc PROJECT ARGS...: docker compose on this folder's compose.yml, as PROJECT.
dc() {
	_project=$1
	shift
	docker compose -p "$_project" -f compose.yml "$@"
}

# need_disk PROJECT GB: fail below GB of free Docker disk. A one-shot oracle
# container of PROJECT reads it, so it is the Docker VM's disk, not the host's.
need_disk() {
	_have=$(dc "$1" run --rm --no-deps -T --entrypoint df oracle -Pk / 2>/dev/null | awk 'NR == 2 { print int($4 / 1048576) }')
	if [ -z "$_have" ]; then
		echo "couldn't read free Docker disk" >&2
		return 1
	fi
	if [ "$_have" -lt "$2" ]; then
		echo "need $2 GB of free Docker disk, have $_have" >&2
		return 1
	fi
}
