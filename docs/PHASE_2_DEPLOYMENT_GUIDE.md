# DevSignal — Phase 2 Deployment Guide

> **Retired.** The backend now targets Cloud Run and Supabase. Follow [STAGING.md](STAGING.md). This Oracle guide is kept for history and describes parts that no longer exist, including Telegram alerts.

**Oracle Cloud Always Free → Production**

This is a step-by-step runbook. Follow it top to bottom. Each section ends with a verification check — don't move to the next section until it passes.

Two explicit decisions are made up front, since Phase 2 asked for them:

- **Postgres & Redis: native install, not Docker.** Simpler backups (`pg_dump` direct), lower memory overhead on a free-tier VM, one less layer to debug.
- **n8n → replaced with a systemd timer calling `POST /run-pipeline` directly.** n8n adds a second Docker runtime + Node.js process for a single scheduled HTTP call. A systemd timer does the same job with near-zero overhead and removes an entire attack surface (n8n's UI, `N8N_BLOCK_ENV_ACCESS_IN_NODE: "false"`). If you later want n8n's richer workflow UI (e.g. conditional retries, multi-step orchestration), it can be reintroduced as a Docker service without touching this design — but it's not needed to hit Phase 2's success criteria.

---

## 0. Prerequisites checklist

- [ ] Phase 1 complete: Streamlit removed, `db_sync.py` retired, `opportunities` view drop migration drafted
- [ ] Alembic confirmed as the single migration mechanism (Phase 0 decision)
- [ ] A domain or DuckDNS subdomain you control
- [ ] `GROQ_API_KEY`, `HUNTER_API_KEY`, `SERPER_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` on hand

---

## 1. Provision the VM

1. Oracle Cloud Console → **Compute → Instances → Create Instance**
2. Shape: **Ampere A1 (Arm)**, Always Free eligible — 4 OCPU / 24GB RAM is the max free allocation; 2 OCPU / 12GB is plenty for this workload and leaves headroom to run two free-tier instances if you ever want to split services.
3. Image: **Ubuntu 24.04 LTS (Minimal)**
4. Add your SSH public key during creation (don't use password auth at all).
5. Note the public IP.

### Lock down SSH

```bash
ssh ubuntu@<VM_PUBLIC_IP>

sudo nano /etc/ssh/sshd_config
```

Set/confirm:
```
PasswordAuthentication no
PermitRootLogin no
```

```bash
sudo systemctl restart ssh
```

### Update the system + enable unattended upgrades

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y unattended-upgrades
sudo dpkg-reconfigure -plow unattended-upgrades   # choose "Yes"
```

**✅ Verify:** `ssh ubuntu@<VM_PUBLIC_IP>` works with key only; password login is rejected.

---

## 2. System dependencies

```bash
sudo apt install -y python3.12 python3.12-venv python3-pip \
    build-essential libpq-dev git curl ufw
```

### Firewall

```bash
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw limit 22/tcp      # rate-limited SSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw enable
sudo ufw status verbose
```

Confirm 8000 (FastAPI), 5432 (Postgres), 6379 (Redis) are **not** in the allowed list — they must only be reachable via `127.0.0.1`.

**✅ Verify:** `sudo ufw status` shows only 22, 80, 443 allowed.

---

## 3. PostgreSQL (native)

```bash
sudo apt install -y postgresql postgresql-contrib
sudo systemctl enable --now postgresql
```

### Create database + least-privilege role

```bash
sudo -u postgres psql
```

```sql
CREATE ROLE devsignal_app WITH LOGIN PASSWORD 'CHANGE_ME_STRONG_PASSWORD';
CREATE DATABASE devsignal OWNER devsignal_app;
\c devsignal
GRANT ALL PRIVILEGES ON SCHEMA public TO devsignal_app;
\q
```

Confirm Postgres only listens on localhost (default for a native install — check `/etc/postgresql/16/main/postgresql.conf`, `listen_addresses = 'localhost'`).

### Apply schema via Alembic

```bash
git clone https://github.com/sahanmaiti/devsignal.git ~/devsignal
cd ~/devsignal
python3.12 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
pip install alembic

# Production .env (see section 6 below) must exist before this step —
# DATABASE_URL needs to point at devsignal_app@localhost/devsignal
alembic upgrade head
```

This runs `0001_rename_to_jobs_fix_applications.py` (and whatever the squash migration from Phase 2's dependency, Phase 0/1, produced). Confirm the `opportunities` view exists as a compatibility shim per that migration — do **not** drop it yet unless Phase 1's drop-view migration has been separately verified against a staging copy first.

**✅ Verify:**
```bash
sudo -u postgres psql -d devsignal -c "\dt"
```
Shows `jobs`, `applications`, `users`, `api_keys`, `device_tokens`, `scrape_runs`, `companies_watchlist`.

---

## 4. Redis (native)

```bash
sudo apt install -y redis-server
```

Edit `/etc/redis/redis.conf`:
```
bind 127.0.0.1 ::1
supervised systemd
appendonly yes
```

`appendonly yes` gives you AOF persistence — the ARQ queue and `/stats` cache survive a reboot cleanly. This is a smooth-restart convenience, not a durability guarantee (per Phase 2's own framing — Redis loss here is fully recoverable, nothing is lost that matters).

```bash
sudo systemctl restart redis-server
sudo systemctl enable redis-server
redis-cli ping   # should return PONG
```

**✅ Verify:** `redis-cli ping` → `PONG`, and `redis-cli config get bind` shows only loopback addresses.

---

## 5. Environment variables

```bash
sudo mkdir -p /etc/devsignal
sudo nano /etc/devsignal/.env
```

```bash
# Database
DATABASE_URL=postgresql://devsignal_app:CHANGE_ME_STRONG_PASSWORD@localhost:5432/devsignal

# Redis
REDIS_URL=redis://localhost:6379/0

# AI
GROQ_API_KEY=gsk_xxxxxxxxxxxxxxxxxxxxxxxxxxxx

# Telegram
TELEGRAM_BOT_TOKEN=xxxxxxxxxx:xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
TELEGRAM_CHAT_ID=xxxxxxxxxx

# Enrichment
HUNTER_API_KEY=xxxxxxxxxxxxxxxx
SERPER_API_KEY=xxxxxxxxxxxxxxxx

# Pipeline auth (generate once, never rotate on deploy)
PIPELINE_API_KEY=<python -c "import secrets; print(secrets.token_hex(32))">

# Auth
JWT_SECRET=<python -c "import secrets; print(secrets.token_hex(32))">
JWT_EXPIRE_MINUTES=60

# App mode
APP_ENV=production

# CORS — the iOS app authenticates via X-API-Key, not browser CORS, so no
# origin ever legitimately needs cross-origin access. Set the real domain
# anyway (rather than leaving it empty) purely to suppress the startup
# warning in config/settings.py — an empty ALLOWED_ORIGINS list in
# production still works correctly (all cross-origin browser requests are
# rejected, which is what you want), but it's cleaner not to ship with a
# warning firing on every boot.
ALLOWED_ORIGINS=https://yourdomain.duckdns.org
```

```bash
sudo chown ubuntu:ubuntu /etc/devsignal/.env
sudo chmod 600 /etc/devsignal/.env
```

Symlink it into the project so local tooling (`load_dotenv()`) picks it up the same way it does in dev:
```bash
ln -s /etc/devsignal/.env ~/devsignal/.env
```

**✅ Verify:** `ls -l /etc/devsignal/.env` shows `-rw------- ubuntu ubuntu`.

---

## 6. FastAPI application service

Create the systemd unit:

```bash
sudo nano /etc/systemd/system/devsignal-api.service
```

```ini
[Unit]
Description=DevSignal FastAPI server
After=network.target postgresql.service redis-server.service
Wants=postgresql.service redis-server.service

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/home/ubuntu/devsignal
EnvironmentFile=/etc/devsignal/.env
ExecStart=/home/ubuntu/devsignal/venv/bin/uvicorn api.main:app --host 127.0.0.1 --port 8000
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

Note: **no `--reload`**, and bound to `127.0.0.1` only — Nginx is the sole internet-facing surface.

### ARQ worker service

```bash
sudo nano /etc/systemd/system/devsignal-worker.service
```

```ini
[Unit]
Description=DevSignal ARQ background worker
After=network.target postgresql.service redis-server.service
Wants=postgresql.service redis-server.service

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/home/ubuntu/devsignal
EnvironmentFile=/etc/devsignal/.env
ExecStart=/home/ubuntu/devsignal/venv/bin/arq api.worker.WorkerSettings
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

This is a brand-new deployment surface — nothing in the repo previously ran `arq` as a managed process. This closes that gap.

### Pipeline scheduler (systemd timer, replaces n8n)

```bash
sudo nano /etc/systemd/system/devsignal-pipeline.service
```

```ini
[Unit]
Description=DevSignal — trigger pipeline run
After=devsignal-api.service

[Service]
Type=oneshot
EnvironmentFile=/etc/devsignal/.env
ExecStart=/usr/bin/curl -sf -X POST http://127.0.0.1:8000/run-pipeline \
    -H "X-Api-Key: ${PIPELINE_API_KEY}"
```

```bash
sudo nano /etc/systemd/system/devsignal-pipeline.timer
```

```ini
[Unit]
Description=Run DevSignal pipeline every 12 hours

[Timer]
OnCalendar=*-*-* 00,12:00:00
Persistent=true

[Install]
WantedBy=timers.target
```

`Persistent=true` means if the VM was down at the scheduled time, the timer fires once on next boot instead of silently skipping — important on a free-tier VM that may occasionally reboot for host maintenance.

### Enable everything

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now devsignal-api.service
sudo systemctl enable --now devsignal-worker.service
sudo systemctl enable --now devsignal-pipeline.timer
```

**✅ Verify:**
```bash
sudo systemctl status devsignal-api devsignal-worker devsignal-pipeline.timer
curl http://127.0.0.1:8000/health
systemctl list-timers | grep devsignal
```

---

## 7. Nginx + HTTPS

```bash
sudo apt install -y nginx certbot python3-certbot-nginx
```

```bash
sudo nano /etc/nginx/sites-available/devsignal
```

```nginx
server {
    listen 80;
    server_name yourdomain.duckdns.org;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

```bash
sudo ln -s /etc/nginx/sites-available/devsignal /etc/nginx/sites-enabled/
sudo rm /etc/nginx/sites-enabled/default
sudo nginx -t
sudo systemctl reload nginx
```

Point your DuckDNS/domain A record at the VM's public IP before running Certbot.

```bash
sudo certbot --nginx -d yourdomain.duckdns.org
sudo certbot renew --dry-run
```

Certbot's own systemd timer (installed automatically) handles renewal — no extra config needed.

> **n8n note:** since Phase 2 replaces n8n with a systemd timer, there is no n8n UI to proxy. If you reintroduce n8n later, put it behind Nginx on a separate subdomain with HTTP basic auth or an IP allowlist — never expose it directly given `N8N_BLOCK_ENV_ACCESS_IN_NODE: "false"`.

**✅ Verify:** `https://yourdomain.duckdns.org/health` returns `{"status":"ok",...}` over HTTPS with a valid cert.

---

## 8. Backups

```bash
sudo mkdir -p /var/backups/devsignal
sudo nano /usr/local/bin/devsignal-backup.sh
```

```bash
#!/bin/bash
set -e
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
BACKUP_DIR=/var/backups/devsignal
pg_dump -U devsignal_app -h localhost devsignal | gzip > "$BACKUP_DIR/devsignal_$TIMESTAMP.sql.gz"

# Retain 7 daily + 4 weekly
find "$BACKUP_DIR" -name "devsignal_*.sql.gz" -mtime +7 \
    ! -name "*_00_$(date +%d)*" -delete
```

```bash
sudo chmod +x /usr/local/bin/devsignal-backup.sh
```

```bash
sudo nano /etc/systemd/system/devsignal-backup.service
```
```ini
[Unit]
Description=DevSignal daily Postgres backup

[Service]
Type=oneshot
Environment=PGPASSWORD=CHANGE_ME_STRONG_PASSWORD
ExecStart=/usr/local/bin/devsignal-backup.sh
```

```bash
sudo nano /etc/systemd/system/devsignal-backup.timer
```
```ini
[Unit]
Description=Run DevSignal backup daily

[Timer]
OnCalendar=*-*-* 03:00:00
Persistent=true

[Install]
WantedBy=timers.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now devsignal-backup.timer
```

**Copy backups off the VM.** A free-tier VM is not itself backed up by Oracle. Use `rclone` to sync `/var/backups/devsignal` to any free object storage (Backblaze B2, Cloudflare R2, or Oracle's own free-tier Object Storage bucket) on a weekly cron — pick whichever you already have an account for.

### Test the restore — this is not optional

```bash
sudo -u postgres createdb devsignal_restore_test
gunzip -c /var/backups/devsignal/devsignal_<latest>.sql.gz | sudo -u postgres psql devsignal_restore_test
sudo -u postgres psql -d devsignal_restore_test -c "SELECT COUNT(*) FROM jobs;"
sudo -u postgres dropdb devsignal_restore_test
```

**✅ Verify:** the restore test above completes and returns a sane row count.

---

## 9. Monitoring

No code changes needed — `print()` calls in the pipeline are already captured by journald under each systemd unit:

```bash
journalctl -u devsignal-api -f
journalctl -u devsignal-worker -f
journalctl -u devsignal-pipeline -n 50
```

### Uptime check + Telegram alert

```bash
sudo nano /usr/local/bin/devsignal-healthcheck.sh
```
```bash
#!/bin/bash
source /etc/devsignal/.env
if ! curl -sf https://yourdomain.duckdns.org/health > /dev/null; then
    curl -s -X POST "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/sendMessage" \
        -d chat_id="${TELEGRAM_CHAT_ID}" \
        -d text="⚠️ DevSignal /health check failed at $(date)"
fi
```
```bash
sudo chmod +x /usr/local/bin/devsignal-healthcheck.sh
```

Add a timer identical in shape to the backup timer above, running every 5–10 minutes. This reuses the existing `TelegramBot`/Telegram API path already in the codebase (`notifications/telegram_bot.py` has the same `sendMessage` call pattern) — no new integration, just a new caller.

**✅ Verify:** temporarily `sudo systemctl stop devsignal-api`, confirm the Telegram alert fires, then `sudo systemctl start devsignal-api`.

---

## 10. Deployment checklist (use for every future deploy)

1. `ssh` into the VM, `cd ~/devsignal`
2. `git pull origin main`
3. `source venv/bin/activate && pip install -r requirements.txt` (only if `requirements.txt` changed)
4. `alembic upgrade head` (only if new migrations exist)
5. Check nothing is mid-run: `curl -H "X-Api-Key: $PIPELINE_API_KEY" https://yourdomain.duckdns.org/pipeline/status/pipeline_singleton`
6. `sudo systemctl restart devsignal-api devsignal-worker`
7. `curl https://yourdomain.duckdns.org/health`

Never restart both services mid-pipeline-run without checking step 5 first — a killed ARQ worker mid-run leaves a `scrape_runs` row with `finished_at IS NULL`.

---

## 11. Recovery procedures

| Scenario | Action |
|---|---|
| VM reboots unexpectedly | All `devsignal-*` systemd units are `enable`d — they self-heal on boot. Verify with `systemctl status devsignal-api devsignal-worker` after. |
| Postgres data corrupted | Restore latest `/var/backups/devsignal/*.sql.gz` per section 8. |
| Redis lost | No action needed — ARQ resumes from an empty queue, `/stats` cache repopulates on next request. Nothing in the system of record is affected. |
| Pipeline hangs mid-run | `sudo -u postgres psql -d devsignal -c "SELECT * FROM scrape_runs WHERE finished_at IS NULL;"` — then check `GET /pipeline/status/{job_id}` for the ARQ job state. If genuinely stuck, `sudo systemctl restart devsignal-worker` and manually close out the stale `scrape_runs` row. |

---

## 12. iOS app update

In `iOS/DevSignal/Core/AppConfig.swift.swift`:

```swift
static let productionURL = "https://yourdomain.duckdns.org"
static let apiKey = "<the PIPELINE_API_KEY from /etc/devsignal/.env>"
```

Rebuild, then re-run the Phase 0 verification checklist against production:
- `/health` reachable
- Discover tab loads jobs
- Run Pipeline button triggers `/run-pipeline` and eventually reflects new data
- Tracker Kanban moves persist
- Analytics tab populates

---

## Final Phase 2 sign-off checklist

- [ ] `https://yourdomain.duckdns.org/health` returns 200 over valid HTTPS
- [ ] `devsignal-api`, `devsignal-worker` running under systemd, survive `sudo reboot`
- [ ] `devsignal-pipeline.timer` fires and a full pipeline run completes with `scrape_runs.finished_at` set and `errors = ''`
- [ ] Backup + restore test both completed successfully
- [ ] Ports 8000 / 5432 / 6379 unreachable from outside the VM (`nmap <VM_IP>` from another machine confirms only 22/80/443 open)
- [ ] iOS app rebuilt against production URL, full Phase 0 checklist re-passed
- [ ] `api/pipeline_server.py` marked deprecated in a header comment, not deleted yet
