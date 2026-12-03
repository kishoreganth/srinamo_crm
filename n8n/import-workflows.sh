#!/bin/sh
# Import and publish every generated WhatsApp workflow into n8n, then restart n8n.
#
#   sh n8n/import-workflows.sh                 # uses the compose service "n8n"
#   N8N_CONTAINER=my-n8n sh n8n/import-workflows.sh   # a plain docker container instead
#
# The workflow files are generated (backend/scripts/build_n8n_workflows.py) and
# mounted read-only at /workflows. Re-running is safe: each file has a fixed id,
# so an import replaces the earlier copy instead of adding a duplicate.
#
# The WhatsApp access token is stored as the n8n credential "WhatsApp Cloud API"
# (id WhatsAppCloudApi). The script creates it only if it does not exist yet,
# reading the token from WHATSAPP_TOKEN or asking for it. The token is passed
# on stdin, never written to .env or to the compose file.
set -eu
# Git Bash on Windows rewrites "/workflows" into a Windows path; keep container paths as written.
export MSYS_NO_PATHCONV=1
cd "$(dirname "$0")/.."

if [ -n "${N8N_CONTAINER:-}" ]; then
  n8n_exec() { docker exec -i "$N8N_CONTAINER" "$@"; }
  n8n_restart() { docker restart "$N8N_CONTAINER" >/dev/null; }
else
  n8n_exec() { docker compose exec -T n8n "$@"; }
  n8n_restart() { docker compose restart n8n >/dev/null; }
fi

echo "1/4 Importing workflows from /workflows"
n8n_exec n8n import:workflow --separate --input=/workflows | grep -v 'Error tracking' || true

echo "2/4 Publishing the WhatsApp workflows"
ids=$(n8n_exec n8n list:workflow | grep '|WhatsApp: ' | cut -d'|' -f1)
if [ -z "$ids" ]; then
  echo "No 'WhatsApp:' workflows found after import." >&2
  exit 1
fi
for id in $ids; do
  n8n_exec n8n publish:workflow --id="$id" | grep -v -e 'Error tracking' -e 'restart n8n' || true
done

echo "3/4 WhatsApp credential"
if n8n_exec n8n export:credentials --id=WhatsAppCloudApi >/dev/null 2>&1; then
  echo "    exists, left as it is (edit it in n8n to change the token)"
else
  token="${WHATSAPP_TOKEN:-}"
  if [ -z "$token" ]; then
    printf "    WhatsApp Cloud API access token (input hidden, Enter to skip): "
    stty -echo 2>/dev/null || true
    read -r token || token=""
    stty echo 2>/dev/null || true
    echo
  fi
  if [ -z "$token" ]; then
    echo "    skipped: create the credential later or re-run with WHATSAPP_TOKEN set." >&2
  else
    printf '[{"id":"WhatsAppCloudApi","name":"WhatsApp Cloud API","type":"httpHeaderAuth","data":{"name":"Authorization","value":"Bearer %s"}}]' "$token" \
      | n8n_exec sh -c 'cat > /tmp/wa-cred.json && n8n import:credentials --input=/tmp/wa-cred.json; status=$?; rm -f /tmp/wa-cred.json; exit $status' \
      | grep -v 'Error tracking' || true
  fi
fi

echo "4/4 Restarting n8n so published workflows go live"
n8n_restart
echo "Done. Check: n8n UI > Workflows shows 9 'WhatsApp:' workflows as published."
