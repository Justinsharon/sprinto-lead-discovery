#!/bin/sh
# Start the dashboard at once (the host's health check needs the port open). On a fresh disk, run
# the pipeline once in the background; the dashboard picks up leads.json when the run writes it.
set -e
mkdir -p "$LEADS_DATA_DIR"
if [ ! -f "$LEADS_DATA_DIR/leads.json" ] && [ "${LEADS_RUN_ON_START:-1}" = "1" ]; then
  (python -m sprinto_leads run > "$LEADS_DATA_DIR/first_run.log" 2>&1 || echo "first pipeline run failed; see first_run.log") &
fi
exec python -m sprinto_leads serve
