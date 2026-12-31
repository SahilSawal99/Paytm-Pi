# Put RiskShield on a server

Everything runs on one Linux server: the dashboard, the API, both databases, HTTPS, daily backups,
alerts, messages to your payment system, and AI summaries. Use made-up data only, as on your own
computer.

## What you need

- A server with 2 GB of memory and Ubuntu, such as AWS Lightsail or a DigitalOcean Droplet
- A domain name, with an **A record** that points to the server's IPv4 address
- Ports 22, 80 and 443 open in the provider's firewall, and all others closed

Don't add an AAAA (IPv6) record. Docker would hide those visitors' addresses, and the limits for
each address would then treat them all as one.

To try the whole setup on your own computer first, without a server or a domain:

```bash
uv run server/check/check.py
```

## Prepare the server once

On the server:

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER"

# Extra room for building, which needs more memory than running.
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile
sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab

# A place that your computer can send the code to.
git init -b main riskshield
git -C riskshield config receive.denyCurrentBranch updateInstead
```

Sign out of the server and in again, so that Docker works without `sudo`.

On your computer, from the repository root, with your server's user and address:

```bash
git remote add server ubuntu@203.0.113.10:riskshield
git push server main
```

## Start it

On the server:

```bash
cd riskshield

# Creates .env with random passwords. Does nothing if you already have one.
[ -f .env ] || perl -pe 's/=change-me/"=".substr(`openssl rand -hex 24`,0,48)/e' .env.server.example > .env
chmod 600 .env
nano .env    # set DOMAIN

mkdir -p backups && sudo chown 1000:1000 backups && sudo chmod 700 backups

docker compose up --detach --build --wait
docker compose run --rm seed
```

The first start takes a few minutes. Then open `https://` and your domain. The certificate can
take up to a minute more. The sign-in details are the `SEED_` lines in `.env`. Save a copy of
that file in a password manager, because backups don't include it.

The `seed` step also adds 200 made-up customers with past payments, for the simulator.

To send made-up traffic from your computer:

```bash
SEED_API_KEY=the-key-from-the-server uv run simulator/run.py --url https://your-domain
```

## Copy the backups elsewhere

A backup is made every day and kept for 14 days in the `backups` folder. If the server is lost,
those are lost too, so keep a second copy in Cloudflare R2 or similar storage:

1. Create a private bucket, with a rule that deletes files after 30 days.
2. Create an access key that can read and write only that bucket.
3. Fill in the four `BACKUP_` lines at the end of `.env`. For R2, the endpoint is
   `https://ACCOUNT_ID.r2.cloudflarestorage.com`.
4. Run `docker compose up --detach`, then `docker compose logs backup`. It should say
   "Copied to the other storage".

Storage other than R2 also needs `BACKUP_PROVIDER`, with a name from
[rclone's list](https://rclone.org/s3/).

The files aren't encrypted by RiskShield, and they hold password hashes.

## Get alerts in Slack

The program that looks for alerts always runs here, and **Alerts** in the dashboard shows what it
found. To get them in Slack too:

1. Make an address for your channel, as the README describes under
   [Alerts](../README.md#alerts).
2. Put it in `.env` after `SLACK_WEBHOOK_URL=`.
3. Run `docker compose up --detach --wait`.
4. Send a test message: `docker compose exec alerts python -m app.alerts --test`

## Tell your payment system when to ask

Your payment system can always ask what staff decided about a held payment. The README explains
[how to ask, and what the messages are](../README.md#ask-what-staff-decided). To send the messages
from here:

1. Make a secret with `echo "whsec_$(openssl rand -base64 32)"`, and give your payment system the
   same one.
2. Put it in `.env` after `PAYMENT_SYSTEM_SECRET=`, and your payment system's address after
   `PAYMENT_SYSTEM_URL=`. The address has to start with `https://`.
3. Run `docker compose up --detach --wait`.
4. Send a test message: `docker compose exec messages python -m app.messages --test`

`docker compose logs messages` shows when messages were sent and what went wrong.

## Let AI summarise cases

This is off until you add a key, because every summary costs a little money. The README explains
[what Claude gets, what it costs, and how to make a key](../README.md#let-ai-summarise-cases).

1. Put the key in `.env` after `CLAUDE_API_KEY=`.
2. Run `docker compose up --detach --wait`.
3. Write a summary of two made-up payments, which costs less than a cent:
   `docker compose exec summaries python -m app.summaries --test`

`docker compose logs summaries` shows when summaries were written and what went wrong.

## Look after it

Run these on the server, in the `riskshield` folder:

| To | Command |
| --- | --- |
| See if everything is healthy | `docker compose ps` |
| Read what happened | `docker compose logs --tail 100 api` |
| Give someone a temporary password | `docker compose exec api python -m app.reset_password EMAIL` |
| Make a backup now | `docker compose exec backup python -m app.backup` |
| Update the databases and the proxy | `docker compose pull --ignore-buildable`, then the next one |
| Rebuild and restart what changed | `docker compose up --detach --build --wait` |
| Update Ubuntu | `sudo apt update && sudo apt upgrade` |

To update RiskShield, make a backup, run `git push server main` on your computer, then
`docker compose up --detach --build --wait` on the server. The database is brought up to date
by itself.

**Nobody is told when the server breaks.** Alerts are about payments. If RiskShield is down, they
stop too. Look at `docker compose ps` now and then. `backup` turns "unhealthy" when there has been
no complete backup for 26 hours, `alerts` when nothing is looking for alerts, `messages` when
nothing is sending messages, and `summaries` when nothing is writing summaries. A free uptime
service can watch `https://your-domain/health` for the rest.

## Restore a backup

```bash
docker compose stop api alerts messages summaries
docker compose run --rm backup python -m app.restore /app/backups/FILE.dump
docker compose up --detach --wait
```

It shows what is in the backup and what is there now, and asks before it changes anything. It also
warns you about customers who stopped their payments since the backup, and lists them at the end.
The staff, their passwords and the API keys stay as they are now.

RiskShield forgets which answers it gave your payment system since the backup, so it may tell it to
ask about the same payment again, and say yes again. Your payment system has to
[remember what it has sent](../README.md#back-up-and-restore).

On a new server, start RiskShield with your saved `.env`, then fetch the copies before restoring:

```bash
docker compose run --rm backup rclone copy elsewhere:YOUR_BUCKET /app/backups
```

There, the staff, passwords and API keys come from the backup. Restore the newest one. If you restored
an older one first, add `--with-staff` for the newest, or you keep the older passwords and keys.
Check **Settings** afterwards, because anyone who was disabled after the backup can sign in again.

## How it is protected

- Only the proxy can be reached from outside, on ports 80 and 443. The databases can't be
  reached, and can't reach the internet.
- HTTPS certificates come from Let's Encrypt and renew by themselves.
- Each visitor's IP address has a limit: 10 sign-ins and password changes at once and then 1 per
  second, 200 dashboard requests at once and then 50 per second, and twice what one API key may do
  for `/v1/`.
  Requests to stop a customer's payments are counted separately, so a flood of payments can't get
  them refused. Change the limits in `server/routes.yml`.
- The API's documentation pages aren't public.

This is one server, so RiskShield is down while the server is.

## Measure the speed there

A small server is slower than most laptops. After sending some traffic:

```bash
docker compose exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```

Then paste:

```sql
SELECT count(*) AS decisions,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms) AS half_under_ms,
       percentile_cont(0.99) WITHIN GROUP (ORDER BY latency_ms) AS most_under_ms
FROM decisions WHERE created_at > now() - interval '1 hour';
```
