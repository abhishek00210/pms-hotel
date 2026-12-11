#!/usr/bin/env bash
# PMS Nexus: create, delete or list hotels on a multi-hotel install.
# Each hotel gets its own site and database at <address>.<base domain>.
#
#   hotel.sh create <address> "<Hotel name>" <owner email> "<Owner name>"
#       Reads the owner's password from stdin (one line) when not run in a
#       terminal, otherwise asks for it twice. Never pass it as an argument.
#   hotel.sh delete <address>      (full backup first, then removes it)
#   hotel.sh list
#
# Env: INSTALL_DIR (default /opt/pms-nexus), NEXUS_BASE_DOMAIN
# (default pms.aunexus.in), NEXUS_TRIAL_DAYS (default 14).
set -euo pipefail

INSTALL_DIR="${INSTALL_DIR:-/opt/pms-nexus}"
ENVFILE="$INSTALL_DIR/kamra.env"
BASE_DOMAIN="${NEXUS_BASE_DOMAIN:-pms.aunexus.in}"
CONTAINER="${NEXUS_BACKEND_CONTAINER:-kamra-backend-1}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROVISION="$HERE/hotel_provision.py"
# Per-hotel HTTPS certificates: on when hotel-tls.sh has been set up here.
TLS="$HERE/hotel-tls.sh"
tls_enabled() { [ -x "$TLS" ] && [ -d "${NEXUS_NGINX_HOTELS_DIR:-/etc/nginx/pms-nexus-hotels}" ]; }
MIN_PASSWORD_LEN=10

# Addresses nobody may take (system names, our own subdomains).
RESERVED="www admin api app apps mail email smtp support billing help status docs
blog aunexus nexus pms signup login logout register account accounts dashboard
cloud control portal static assets files cdn ftp ns1 ns2 test demo staging dev"

die() { printf '\033[31merror: %s\033[0m\n' "$*" >&2; exit 1; }

[ -f "$ENVFILE" ] || die "no $ENVFILE: is PMS Nexus installed in $INSTALL_DIR?"
[ -f "$PROVISION" ] || die "missing $PROVISION"
docker inspect "$CONTAINER" >/dev/null 2>&1 || die "container $CONTAINER is not running"

run_provision() {
  # Values travel as environment variables (names only on the docker
  # command line), never as arguments, so nothing lands in a log.
  local env_args=()
  for v in $(compgen -e | grep '^NEXUS_'); do env_args+=(-e "$v"); done
  docker exec -i -w /home/frappe/frappe-bench/sites "${env_args[@]}" "$CONTAINER" \
    /home/frappe/frappe-bench/env/bin/python - < "$PROVISION"
}

validate_address() {
  local a="$1"
  [[ "$a" =~ ^[a-z0-9]([a-z0-9-]{1,28}[a-z0-9])$ ]] \
    || die "address must be 3-30 characters: a-z, 0-9 and '-', not starting or ending with '-'"
  [[ "$a" != *--* ]] || die "address must not contain '--'"
  for r in $RESERVED; do [ "$a" = "$r" ] && die "'$a' is reserved"; done
  return 0
}

cmd="${1:-}"; shift || true
case "$cmd" in
  create)
    [ $# -eq 4 ] || die 'usage: hotel.sh create <address> "<Hotel name>" <owner email> "<Owner name>"'
    address="$1"; hotel="$2"; email="$3"; owner="$4"
    validate_address "$address"
    [[ "$email" =~ ^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$ ]] || die "owner email looks wrong"
    [ -n "${hotel// }" ] || die "hotel name is empty"
    site="$address.$BASE_DOMAIN"
    if docker exec "$CONTAINER" test -e "sites/$site"; then die "$site already exists"; fi

    if [ "${NEXUS_PASSWORD_IS_HASH:-}" = 1 ]; then
      # Signup service: stdin carries a pbkdf2-sha256 hash, not a password.
      IFS= read -r pw_hash || true
      [[ "$pw_hash" == '$pbkdf2-sha256$'* ]] || die "stdin is not a password hash"
      pw="$(printf '%*s' "$MIN_PASSWORD_LEN" '')"  # satisfies the length check; unused
    elif [ -t 0 ]; then
      read -r -s -p "Owner password (min $MIN_PASSWORD_LEN chars): " pw; echo
      read -r -s -p "Confirm owner password: " pw2; echo
      [ "$pw" = "$pw2" ] || die "passwords do not match"
    else
      IFS= read -r pw || true
    fi
    [ "${#pw}" -ge "$MIN_PASSWORD_LEN" ] || die "password must be at least $MIN_PASSWORD_LEN characters"

    if [ -n "${pw_hash:-}" ]; then export NEXUS_OWNER_PASSWORD_HASH="$pw_hash"; pw=""; fi
    export NEXUS_ACTION=create NEXUS_SITE="$site" NEXUS_HOTEL_NAME="$hotel" \
      NEXUS_OWNER_EMAIL="$email" NEXUS_OWNER_NAME="$owner" NEXUS_OWNER_PASSWORD="$pw" \
      NEXUS_TRIAL_DAYS="${NEXUS_TRIAL_DAYS:-14}"
    NEXUS_DB_ROOT_PASSWORD="$(sed -n 's/^DB_PASSWORD=//p' "$ENVFILE" | head -1)"
    # Administrator password: random, shown to nobody. AU Nexus support resets
    # it with `bench --site <site> set-admin-password` when it is needed.
    NEXUS_ADMIN_PASSWORD="$(openssl rand -hex 24)"
    export NEXUS_DB_ROOT_PASSWORD NEXUS_ADMIN_PASSWORD
    unset pw pw2 pw_hash
    echo "Creating $site (about 2-3 minutes)…"
    run_provision | tee /dev/stderr | grep '^NEXUS_RESULT {"ok": true' >/dev/null \
      || die "creating $site failed"
    if tls_enabled; then
      # A failed certificate is not fatal: the *.pms wildcard block still
      # serves the hotel; run `hotel-tls.sh issue $site` again later.
      "$TLS" issue "$site" || echo "warning: no own certificate for $site yet" >&2
    fi
    ;;
  delete)
    [ $# -eq 1 ] || die "usage: hotel.sh delete <address>"
    validate_address "$1"
    site="$1.$BASE_DOMAIN"
    if [ -t 0 ]; then
      read -r -p "Delete $site? A full backup is taken first. Type the address to confirm: " ok
      [ "$ok" = "$1" ] || die "not confirmed"
    fi
    export NEXUS_ACTION=delete NEXUS_SITE="$site"
    NEXUS_DB_ROOT_PASSWORD="$(sed -n 's/^DB_PASSWORD=//p' "$ENVFILE" | head -1)"
    export NEXUS_DB_ROOT_PASSWORD
    run_provision
    if tls_enabled; then "$TLS" remove "$site" || true; fi
    # Web workers keep a deleted site's settings in memory (502 until they
    # restart). HUP makes gunicorn replace its workers gracefully: no downtime
    # for the other hotels.
    docker kill -s HUP "$CONTAINER" >/dev/null
    echo "Backup kept in sites/.archived/$site/private/backups"
    ;;
  list)
    export NEXUS_ACTION=list
    run_provision
    ;;
  *)
    sed -n '2,13p' "$0"; exit 2 ;;
esac
