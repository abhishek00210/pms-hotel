#!/usr/bin/env bash
# PMS Nexus: one HTTPS certificate per hotel address (Let's Encrypt, HTTP-01).
# Called by hotel.sh; certbot's own timer renews the certificates.
#
#   hotel-tls.sh setup            one time: shared nginx snippet + folder
#   hotel-tls.sh issue  <site>    get a certificate, add the hotel's nginx block
#   hotel-tls.sh remove <site>    drop the hotel's nginx block and certificate
#   hotel-tls.sh domain-add <domain> <site>   a hotel's own domain (CNAME/A to us)
#   hotel-tls.sh domain-remove <domain>
#
# Each hotel gets its own `server` block with fixed certificate paths, so nginx
# loads the keys as root at reload: no key permissions are loosened. An exact
# server_name beats the *.pms wildcard block, which stays as the fallback.
set -euo pipefail

HOTELS_DIR="${NEXUS_NGINX_HOTELS_DIR:-/etc/nginx/pms-nexus-hotels}"
SNIPPET="${NEXUS_NGINX_SNIPPET:-/etc/nginx/snippets/pms-nexus-proxy.conf}"
WEBROOT="${NEXUS_ACME_WEBROOT:-/var/www/pms-nexus-acme}"
UPSTREAM="${NEXUS_UPSTREAM:-http://127.0.0.1:8096}"

die() { printf '\033[31merror: %s\033[0m\n' "$*" >&2; exit 1; }
[ "$(id -u)" = 0 ] || die "run as root"

valid_site() {
  [[ "$1" =~ ^[a-z0-9-]+(\.[a-z0-9-]+)+$ ]] || die "bad site name: $1"
}

reload_nginx() {
  nginx -t -q || return 1
  systemctl reload nginx
}

case "${1:-}" in
  setup)
    mkdir -p "$HOTELS_DIR" "$(dirname "$SNIPPET")" "$WEBROOT"
    cat > "$SNIPPET" <<EOF
# Shared by every hotel's server block (written by hotel-tls.sh setup).
client_max_body_size 50m;
add_header Strict-Transport-Security "max-age=31536000" always;
access_log /var/log/nginx/pms-nexus-access.log;
error_log /var/log/nginx/pms-nexus-error.log;
location / {
    proxy_pass ${UPSTREAM};
    proxy_http_version 1.1;
    proxy_set_header Host \$host;
    proxy_set_header X-Real-IP \$remote_addr;
    proxy_set_header X-Forwarded-For \$remote_addr;
    proxy_set_header X-Forwarded-Proto \$scheme;
    proxy_set_header Upgrade \$http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_read_timeout 120s;
}
EOF
    echo "Ready. Add to the http context once (e.g. in the PMS site file):"
    echo "  include ${HOTELS_DIR}/*.conf;"
    ;;

  issue)
    site="${2:-}"; valid_site "$site"
    [ -f "$SNIPPET" ] || die "run: hotel-tls.sh setup"
    certbot certonly --webroot -w "$WEBROOT" -d "$site" --cert-name "$site" \
      --non-interactive --agree-tos --keep-until-expiring --quiet \
      || die "certificate for $site failed (the *.pms wildcard block still serves it)"
    conf="$HOTELS_DIR/$site.conf"
    cat > "$conf" <<EOF
# ${site}: written by hotel-tls.sh, removed when the hotel is deleted.
server {
    listen 443 ssl;
    listen [::]:443 ssl;
    server_name ${site};
    ssl_certificate /etc/letsencrypt/live/${site}/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/${site}/privkey.pem;
    include /etc/letsencrypt/options-ssl-nginx.conf;
    ssl_dhparam /etc/letsencrypt/ssl-dhparams.pem;
    include ${SNIPPET};
}
EOF
    if ! reload_nginx; then
      rm -f "${conf:?}"
      reload_nginx || true
      die "nginx rejected the config for $site; removed it again"
    fi
    echo "HTTPS certificate for $site installed (auto-renews)."
    ;;

  remove)
    site="${2:-}"; valid_site "$site"
    rm -f "${HOTELS_DIR:?}/${site:?}.conf"
    reload_nginx || die "nginx config test failed after removing $site"
    if [ -d "/etc/letsencrypt/live/$site" ]; then
      certbot delete --cert-name "$site" --non-interactive --quiet || true
    fi
    echo "HTTPS certificate for $site removed."
    ;;

  domain-add)
    domain="${2:-}"; site="${3:-}"; valid_site "$domain"; valid_site "$site"
    [ -f "$SNIPPET" ] || die "run: hotel-tls.sh setup"
    me="$(curl -s4 -m 10 https://api.ipify.org || hostname -I | awk '{print $1}')"
    ips="$(getent ahostsv4 "$domain" | awk '{print $1}' | sort -u | tr '\n' ' ')"
    [[ " $ips " == *" $me "* ]] || die "$domain does not point to this server ($me) yet; it resolves to: ${ips:-nothing}"
    conf="$HOTELS_DIR/$domain.conf"
    # 1. plain HTTP first, so Let's Encrypt can check the domain
    cat > "$conf" <<EOF
# ${domain} -> ${site}: custom domain, written by hotel-tls.sh
server {
    listen 80;
    listen [::]:80;
    server_name ${domain};
    location ^~ /.well-known/acme-challenge/ { root ${WEBROOT}; }
    location / { return 301 https://\$host\$request_uri; }
}
EOF
    reload_nginx || { rm -f "${conf:?}"; reload_nginx || true; die "nginx rejected the config for $domain"; }
    certbot certonly --webroot -w "$WEBROOT" -d "$domain" --cert-name "$domain" \
      --non-interactive --agree-tos --keep-until-expiring --quiet \
      || { rm -f "${conf:?}"; reload_nginx || true; die "certificate for $domain failed"; }
    # 2. HTTPS, served as the hotel's site
    cat >> "$conf" <<EOF
server {
    listen 443 ssl;
    listen [::]:443 ssl;
    server_name ${domain};
    ssl_certificate /etc/letsencrypt/live/${domain}/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/${domain}/privkey.pem;
    include /etc/letsencrypt/options-ssl-nginx.conf;
    ssl_dhparam /etc/letsencrypt/ssl-dhparams.pem;
    client_max_body_size 50m;
    add_header Strict-Transport-Security "max-age=31536000" always;
    location / {
        proxy_pass ${UPSTREAM};
        proxy_http_version 1.1;
        proxy_set_header Host ${site};
        proxy_set_header X-Forwarded-Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$remote_addr;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_read_timeout 120s;
    }
}
EOF
    reload_nginx || { rm -f "${conf:?}"; reload_nginx || true; die "nginx rejected the HTTPS config for $domain"; }
    echo "https://$domain now opens $site (certificate auto-renews)."
    ;;

  domain-remove)
    domain="${2:-}"; valid_site "$domain"
    rm -f "${HOTELS_DIR:?}/${domain:?}.conf"
    reload_nginx || die "nginx config test failed after removing $domain"
    [ -d "/etc/letsencrypt/live/$domain" ] && certbot delete --cert-name "$domain" --non-interactive --quiet || true
    echo "Custom domain $domain removed."
    ;;

  *)
    sed -n '2,11p' "$0"; exit 2 ;;

esac
