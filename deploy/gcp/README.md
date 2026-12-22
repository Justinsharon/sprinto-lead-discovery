# Run it on Google Cloud (a Compute Engine VM)

One small always-on VM in Mumbai runs the same Docker image as Render, with the data on the VM's disk
and Caddy in front for HTTPS. The address is free and needs no domain: `https://34-93-10-20.sslip.io`
(your VM's IP, with dashes). Cost: an e2-small and a fixed IP, roughly $15–20 a month.

Keep the Render service running until the VM works. It is the fallback.

## 1. Create the VM (Cloud Shell, about 3 minutes)

Open Cloud Shell in your own project, then:

```bash
git clone https://github.com/Justinsharon/sprinto-lead-discovery && bash sprinto-lead-discovery/deploy/gcp/create-vm.sh
```

It prints the address (`HOST`) and the Google sign-in redirect URI. Keep both.

## 2. Google sign-in for Gmail and Calendar (console, about 10 minutes)

In the same project, under *APIs & Services*:

1. *OAuth consent screen:* External, in Testing. Add the scopes `gmail.send`, `gmail.readonly` and
   `calendar.events`, and add your Gmail under **Test users**.
2. *Credentials → Create credentials → OAuth client ID → Web application.* Authorized redirect URI:
   `https://HOST/oauth/google/callback`.

The client ID and secret go into the settings file in step 4.

## 3. Your keys

- **Anthropic:** an API key with a few dollars of credit.
- **Calendly:** a personal access token (Integrations → API and webhooks).
- **HubSpot:** a service key (or private app) with read and write on companies, contacts, deals and
  their properties, plus `crm.objects.owners.read`. A missing scope shows in the dashboard header.

Hunter.io is not needed: the demo uses the leads already researched.

## 4. The settings file (on the VM)

```bash
gcloud compute ssh sprinto-leads --zone asia-south1-a
```

```bash
sudo mkdir -p /etc/sprinto && sudo nano /etc/sprinto/env
```

Paste [env.example](env.example), fill it in, and save. Keys go in this file only.

## 5. Start it, copying the data from the Render dashboard

```bash
curl -fsSLO https://raw.githubusercontent.com/Justinsharon/sprinto-lead-discovery/main/deploy/gcp/vm.sh && sudo bash vm.sh HOST https://sprinto-leads.onrender.com
```

It installs Docker, builds the app and, because the disk is empty, copies from the Render dashboard every
lead with its evidence, the drafts, and the reviews with their lessons. Nothing changes on Render. The
Gmail and HubSpot connections and the reply conversations stay behind, and the test emails go back to
approved, as **Reset this test** does. It then gets the HTTPS certificate and prints
`live: https://HOST/dashboard/`.

## 6. Connect

Open the dashboard and press **Connect Gmail**; sign in with your Gmail and allow every box. HubSpot
creates its pipeline in your account and syncs on its own.

(If the old dashboard cannot be reached, `GET /api/export` with `LEADS_EXPORT_TOKEN` on the old host gives a
file to put at `/opt/sprinto/export.tgz` before running `vm.sh`.)

## Later

- **Deploy a new commit:** `sudo bash /opt/sprinto/app/deploy/gcp/vm.sh HOST`. Pushing to `main` does not
  deploy by itself, as Render did.
- **Change a setting:** edit `/etc/sprinto/env`, then run the same command.
- **Logs:** `sudo docker logs -f sprinto-app` (Caddy: `sudo docker logs sprinto-caddy`).
