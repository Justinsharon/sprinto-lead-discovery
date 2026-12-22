#!/bin/sh
# Start the dashboard at once (the host's health check needs the port open). With
# LEADS_RUN_ON_START=1 a fresh disk also runs the pipeline once in the background. It is off by default,
# because a run spends Hunter.io and model credits; without it a fresh disk shows the fictional demo.
set -e
mkdir -p "$LEADS_DATA_DIR"
if [ ! -f "$LEADS_DATA_DIR/leads.json" ] && [ "${LEADS_RUN_ON_START:-0}" = "1" ]; then
  (python -m sprinto_leads run > "$LEADS_DATA_DIR/first_run.log" 2>&1 || echo "first pipeline run failed; see first_run.log") &
fi
exec python -m sprinto_leads serve
