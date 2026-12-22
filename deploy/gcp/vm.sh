#!/bin/bash
# Run on the VM: sudo bash vm.sh HOST   (HOST from create-vm.sh, e.g. 34-93-10-20.sslip.io)
# Installs Docker, builds the app from GitHub, and runs it behind Caddy, which gets the HTTPS
# certificate by itself. Run it again to deploy the latest commit on main; the data stays.
set -euo pipefail
HOST=${1:?usage: sudo bash vm.sh HOST}
REPO=${REPO:-https://github.com/Justinsharon/sprinto-lead-discovery}
APP=/opt/sprinto/app DATA=/var/lib/sprinto/data CERTS=/var/lib/sprinto/caddy ENV=/etc/sprinto/env
[ "$(id -u)" = 0 ] || { echo "run it with sudo"; exit 1; }
[ -s "$ENV" ] || { echo "missing $ENV: copy deploy/gcp/env.example there and fill it in first"; exit 1; }
chmod 600 "$ENV"

command -v docker >/dev/null || { apt-get update -q && apt-get install -yq docker.io git; }
command -v git >/dev/null || apt-get install -yq git
mkdir -p "$DATA" "$CERTS" /opt/sprinto
chmod 700 "$DATA"
if [ -d "$APP/.git" ]; then git -C "$APP" pull -q --ff-only; else git clone -q "$REPO" "$APP"; fi
echo "code: $(git -C "$APP" log -1 --format='%h %s')"

# the data copied from Render, if it was downloaded to /opt/sprinto/export.tgz and the disk is still empty
if [ -f /opt/sprinto/export.tgz ] && [ ! -f "$DATA/leads.json" ]; then
  docker rm -f sprinto-app >/dev/null 2>&1 || true          # nothing may write while the data is replaced
  rm -f "$DATA"/sequence2.sqlite-wal "$DATA"/sequence2.sqlite-shm   # a stale journal would damage the copy
  tar -xzf /opt/sprinto/export.tgz -C "$DATA" --no-same-owner
  echo "data restored: $(find "$DATA" -type f | wc -l) files"
fi

docker build -q -t sprinto-leads "$APP" >/dev/null
docker network inspect sprinto >/dev/null 2>&1 || docker network create sprinto >/dev/null
docker rm -f sprinto-app >/dev/null 2>&1 || true
docker run -d --name sprinto-app --restart unless-stopped --network sprinto \
  --env-file "$ENV" -e "LEADS_PUBLIC_URL=https://$HOST" -v "$DATA:/data" sprinto-leads >/dev/null

printf '%s {\n\treverse_proxy sprinto-app:8000\n}\n' "$HOST" > /opt/sprinto/Caddyfile
if ! docker inspect sprinto-caddy >/dev/null 2>&1; then
  docker run -d --name sprinto-caddy --restart unless-stopped --network sprinto -p 80:80 -p 443:443 \
    -v /opt/sprinto/Caddyfile:/etc/caddy/Caddyfile:ro -v "$CERTS:/data" caddy:2 >/dev/null
else
  docker restart sprinto-caddy >/dev/null
fi

for _ in $(seq 1 30); do
  if curl -fsS "https://$HOST/healthz" >/dev/null 2>&1; then echo "live: https://$HOST/dashboard/"; exit 0; fi
  sleep 4
done
echo "not answering on https://$HOST yet. Logs: sudo docker logs sprinto-app ; sudo docker logs sprinto-caddy"
exit 1
