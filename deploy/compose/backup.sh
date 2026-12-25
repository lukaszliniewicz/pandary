#!/usr/bin/env bash
# Backs up the Docker Compose installation that this file lies beside, or puts a backup back:
#
#   bash backup.sh
#   bash backup.sh restore backup/2026-12-24-203000
#
# Pandary stops while its files are copied. A backup holds the photos, the database and the keys
# that open saved passwords, so keep a copy on another machine and don't show it to anybody.
set -Eeuo pipefail
umask 077

die() { printf 'backup.sh: %s\n' "$*" >&2; exit 1; }
files() { docker compose run --rm --no-deps -T files "$@"; }

only_one() {
  exec 9<.
  flock --nonblock 9 || die "another backup or restore is running"
}

back_up() {
  local to partial
  [[ -f compose.yaml && -f .env ]] || die "put it in the folder with compose.yaml and .env"
  only_one
  to="backup/$(date +%Y-%m-%d-%H%M%S)"
  # A backup that was interrupted keeps a name that says so.
  partial="$to.incomplete"
  mkdir -p "$partial"
  cp compose.yaml .env "$partial/"

  # Whatever goes wrong, Pandary starts again.
  trap 'docker compose up -d' EXIT
  docker compose up -d --wait postgres
  docker compose stop api worker dispatcher maintenance web
  docker compose exec -T postgres pg_dump -U pandary -Fc pandary </dev/null >"$partial/database.dump"
  files --exclude=.asr-cache -cz run/secrets var/lib/pandary/media </dev/null >"$partial/files.tar.gz"
  # Reading all of it finds a cut or damaged copy; its table of contents alone would not.
  docker compose exec -T postgres pg_restore -f /dev/null <"$partial/database.dump"
  gzip --test "$partial/files.tar.gz"

  mv "$partial" "$to"
  trap - EXIT
  docker compose up -d
  printf 'Wrote %s\n' "$to"
}

restore() {
  local from="$1" name answer
  for name in compose.yaml .env database.dump files.tar.gz; do
    [[ -f "$from/$name" ]] || die "$from has no $name"
  done
  only_one
  gzip --test "$from/files.tar.gz" || die "files.tar.gz is damaged; nothing was changed"
  docker compose --project-directory . --file "$from/compose.yaml" --env-file "$from/.env" \
    run --rm --no-deps -T --entrypoint pg_restore postgres -f /dev/null <"$from/database.dump" ||
    die "database.dump is damaged; nothing was changed"
  printf 'This deletes everything Pandary holds here now, and puts back %s.\nType yes to go on: ' "$from"
  read -r answer
  [[ "$answer" == "yes" ]] || die "nothing was changed"

  cp "$from/compose.yaml" "$from/.env" .
  trap 'printf "backup.sh: the restore did not finish. The backup is unchanged, so run the same command again.\n" >&2' EXIT
  docker compose down --volumes --remove-orphans
  files -xz <"$from/files.tar.gz"
  docker compose up -d --wait postgres
  docker compose exec -T postgres pg_restore -U pandary -d pandary --clean --if-exists --single-transaction <"$from/database.dump"
  # Transaction numbers of the old database mean nothing in this one, and would hide evidence that
  # looks as if it came from the future. New cursors make every phone fetch the catalogue again.
  docker compose exec -T postgres psql -U pandary -d pandary -v ON_ERROR_STOP=1 -q <<'SQL'
UPDATE observations SET insert_xid = NULL WHERE insert_xid IS NOT NULL;
UPDATE observation_node_links SET insert_xid = NULL WHERE insert_xid IS NOT NULL;
UPDATE change_events SET cursor_id = gen_random_uuid();
SQL
  trap - EXIT
  docker compose up -d
  printf 'Restored %s\n' "$from"
}

here=$(dirname "$(realpath "${BASH_SOURCE[0]}")")
case "${1:-}" in
  "") cd "$here"; back_up ;;
  restore)
    [[ -d "${2:-}" ]] || die "restore needs the folder of a backup"
    folder=$(realpath "$2"); cd "$here"; restore "$folder" ;;
  *) die "use: bash backup.sh, or: bash backup.sh restore FOLDER" ;;
esac
