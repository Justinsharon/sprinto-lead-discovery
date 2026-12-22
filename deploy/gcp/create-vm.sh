#!/bin/bash
# Run in Google Cloud Shell, in your own project: bash create-vm.sh
# Creates a small always-on VM in Mumbai with a fixed IP, opens ports 80 and 443, and turns on the
# Gmail and Calendar APIs for the sign-in. Safe to run again: it skips what already exists.
set -euo pipefail
NAME=${NAME:-sprinto-leads}
REGION=${REGION:-asia-south1}
ZONE=${ZONE:-asia-south1-a}
PROJECT=$(gcloud config get-value project 2>/dev/null)
[ -n "$PROJECT" ] || { echo "Pick a project first: gcloud config set project YOUR_PROJECT_ID"; exit 1; }
echo "Project: $PROJECT, zone: $ZONE"

gcloud services enable compute.googleapis.com gmail.googleapis.com calendar-json.googleapis.com

gcloud compute addresses describe "$NAME-ip" --region "$REGION" >/dev/null 2>&1 ||
  gcloud compute addresses create "$NAME-ip" --region "$REGION"
IP=$(gcloud compute addresses describe "$NAME-ip" --region "$REGION" --format='value(address)')

gcloud compute firewall-rules describe "$NAME-web" >/dev/null 2>&1 ||
  gcloud compute firewall-rules create "$NAME-web" --allow tcp:80,tcp:443 --target-tags "$NAME-web"

gcloud compute instances describe "$NAME" --zone "$ZONE" >/dev/null 2>&1 ||
  gcloud compute instances create "$NAME" --zone "$ZONE" --machine-type e2-small \
    --image-family debian-12 --image-project debian-cloud --boot-disk-size 20GB \
    --address "$IP" --tags "$NAME-web"

HOST="${IP//./-}.sslip.io"
cat <<EOF

VM ready. Its address will be:  https://$HOST
Google sign-in redirect URI:    https://$HOST/oauth/google/callback

Next, open a shell on the VM:
  gcloud compute ssh $NAME --zone $ZONE
and follow deploy/gcp/README.md from step 3, with HOST=$HOST
EOF
