# Deploying an instance

`compose.yml` and `.env.example` run an instance with Docker Compose: the `app` and a
`db` Postgres. The comments in both explain the settings. This page covers what
happens around them: putting a reverse proxy in front, backups, restores and upgrades.

Commands run in the folder holding `compose.yml` and `.env`.

## Behind a reverse proxy

The app serves plain HTTP on `PLYFORGE_PORT` (8000 by default). For HTTPS, put a
reverse proxy in front of it and set `PLYFORGE_URL` to the `https://` address people
open. An `https://` URL also makes the session cookie Secure.

Live updates use server-sent events. The app turns off nginx's response buffering for
them itself, and the setups below pass them through as they come.

### Trusting the proxy

Sign-in throttling counts attempts per client address. Behind a proxy every request
comes from the proxy, so everyone shares one limit until the app is told to believe
the proxy's `X-Forwarded-For` header: set `PLYFORGE_TRUSTED_PROXIES` in `.env` to the
address the app sees the proxy connect from. Only trust a proxy that replaces the
client's own `X-Forwarded-For` rather than appending to it; each setup below does.
[ADR 0006](adr/0006-password-sign-in-throttling.md) explains why.

That address depends on where the proxy runs:

- **A proxy on the host**, such as nginx or Apache, reaches the app through the
  published port, so the app sees the Compose network's gateway.
- **A proxy in a container on the same Compose network**, such as the Caddy setup
  below, has its own address on that network.

Docker picks the network's addresses when it creates it, so pin them with a
`compose.override.yml` next to `compose.yml`. Compose reads it automatically. Choose a
subnet no other network on the host uses:

```yaml
# compose.override.yml
networks:
  default:
    ipam:
      config:
        - subnet: 172.30.71.0/24
          gateway: 172.30.71.1
```

Then, for a proxy on the host, set these in `.env`. Publishing the port on loopback
keeps everyone else from reaching the app around the proxy:

```sh
PLYFORGE_PORT=127.0.0.1:8000
PLYFORGE_TRUSTED_PROXIES=172.30.71.1
```

Run `docker compose down` and `docker compose up -d` after adding the override, so
Compose creates the network again with those addresses. `down` keeps your data: it
removes containers and the network, not volumes.

### nginx

```nginx
server {
    listen 443 ssl;
    server_name plyforge.example.com;
    # ssl_certificate and ssl_certificate_key as usual

    # Books and Networks can be large; the app applies its own upload limits.
    client_max_body_size 0;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        # Replace whatever the client sent, rather than appending to it.
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 1h;  # keep live-update streams open
    }
}
```

### Apache

Enable `mod_proxy`, `mod_proxy_http` and `mod_headers`.

```apache
<VirtualHost *:443>
    ServerName plyforge.example.com
    # SSLEngine and certificates as usual

    ProxyPreserveHost On
    # Books and Networks can be large; the app applies its own upload limits.
    LimitRequestBody 0
    # mod_proxy appends to X-Forwarded-For: drop the client's own first.
    RequestHeader unset X-Forwarded-For early
    RequestHeader set X-Forwarded-Proto "https"
    # flushpackets passes live-update events through as they come.
    ProxyPass        / http://127.0.0.1:8000/ flushpackets=on timeout=3600
    ProxyPassReverse / http://127.0.0.1:8000/
</VirtualHost>
```

### Caddy, with automatic HTTPS

On a host with nothing on ports 80 and 443, Caddy can run beside the app and get a
Let's Encrypt certificate by itself. Point your domain's DNS at the host, then add
Caddy to `compose.override.yml`, with the pinned network from above:

```yaml
# compose.override.yml
services:
  caddy:
    image: caddy:2
    restart: unless-stopped
    ports:
      - "80:80"
      - "443:443"
      - "443:443/udp"
    volumes:
      - ./Caddyfile:/etc/caddy/Caddyfile:ro
      - caddy_data:/data
      - caddy_config:/config
    networks:
      default:
        ipv4_address: 172.30.71.10

networks:
  default:
    ipam:
      config:
        - subnet: 172.30.71.0/24
          gateway: 172.30.71.1

volumes:
  caddy_data:
  caddy_config:
```

A `Caddyfile` beside it:

```caddyfile
plyforge.example.com {
    reverse_proxy app:8000
}
```

Caddy replaces any `X-Forwarded-For` a client sends, and sets `X-Forwarded-Proto`.
In `.env`, set:

```sh
PLYFORGE_URL=https://plyforge.example.com
PLYFORGE_TRUSTED_PROXIES=172.30.71.10
# Only Caddy needs to reach the app; this keeps the port off the network.
PLYFORGE_PORT=127.0.0.1:8000
```

## Backups

`plyforge backup` writes one tar archive to standard output: the database, and
`/data` (Books, Networks and Saved PGNs). It leaves out Training data unless you ask for
it, and the Engine repository mirrors, which the instance clones again when it next needs
them. Run it while the instance is up:

```sh
docker compose exec -T app plyforge backup > plyforge-$(date +%F).tar
```

`--no-pgns` leaves Saved PGNs out, to keep the archive small. After restoring such
a backup, the tests that saved PGNs show "PGNs deleted".

`--with-training-data` includes Training data, which can be many GB: a Datagen run's
positions take about 4 bytes each. Restoring a backup taken without it keeps every
Datagen run's record, but:

- Runs that had Training data when the backup was taken show it as deleted.
- Those of them that were still queued, running or paused are cancelled, because the
  positions they had counted are gone. Create a new run to generate the data again.
- Runs that had no Training data yet carry on.

The archive holds the whole database, which includes the instance's secrets: the
session secret, the GitHub sign-in client secret, Engine Read credentials and webhook
secrets. A `--no-pgns` archive holds them too. Keep every copy as safe as those
secrets.

With an external `DATABASE_URL`, the same command works: the image carries
`pg_dump` for Postgres 18, which backs up servers of version 18 or older.

There is no built-in schedule. A cron line that takes a backup every night and keeps
two weeks of them:

```cron
0 3 * * * cd /srv/plyforge && docker compose exec -T app plyforge backup > backups/plyforge-$(date +\%F).tar && find backups -name 'plyforge-*.tar' -mtime +14 -delete
```

Create the `backups` folder first, and copy backups off the host as well.

## Restoring

`plyforge restore` replaces the instance's database and `/data` with a backup read
from standard input. A backup from an older version of Plyforge is migrated forward as
it is restored. One from a newer version is refused, and nothing is changed: restore it
with that version or a later one.

How you restore depends on whether the backup is the instance as it is now, or as it
was at an earlier point in time.

### Moving an instance to a new host

To move an instance, back it up with the app stopped, so nothing changes after the
backup is taken. Restore it on the new host, where it replaces whatever the new
instance had. Accounts, sessions, tokens and links carry over as they are, so people
stay signed in and workers keep their tokens. `--with-training-data` moves Training data
too; without it, the Datagen runs that have some lose it, and those still going are
cancelled:

```sh
# On the old host
docker compose stop app
docker compose run --rm -T app plyforge backup --with-training-data > plyforge-move.tar

# On the new host, installed as usual
docker compose stop app
docker compose run --rm -T app plyforge restore < plyforge-move.tar
docker compose up -d
```

Stop the old instance for good once the new one is running, and point workers and DNS
at the new host.

### Going back to an earlier point in time

A backup from earlier, like the dump taken before an upgrade, also brings back
accounts and access as they were then. Changes made since are undone: a deactivated
account is active again, a demoted admin is an admin again, revoked API and worker
tokens work again, a used Invite can be used again, a password changed since is the
old one again, a rejected account is pending again, and sessions that signed out are
signed in again. Accounts that joined since are gone, and their members join again.
The audit log goes back too, so the restored instance can't show what happened since.

Training data goes back as well, and a Datagen run that carries on may add to it in
another order than before. **After going back, download a Datagen run's Training data again
from the start** rather than fetching only the bytes after the copy you have, or the two
parts may not match. After `plyforge restore`, a client that sends the `ETag` of its
earlier download as `If-Range`, as browsers do, gets the whole file by itself. After
loading a dump taken before an upgrade, no client does.

So check access before anyone can use the instance again. The `plyforge access`
commands run in a one-off container while the app is stopped. `docker compose run`
doesn't publish the app's port, so the instance stays private until you start it.

1. **Save what access is now**, if the instance you're replacing still has its
   database:

   ```sh
   # With the app running
   docker compose exec -T app plyforge access report > access-now.txt
   # With the app stopped
   docker compose run --rm -T app plyforge access report > access-now.txt
   ```

   While it's running, look at its audit log too, filtered to Accounts, Invites, API
   tokens and Worker tokens. Note the changes made since the backup, especially password
   changes and resets, which the report doesn't show.

2. **Restore, and leave the app stopped:**

   ```sh
   docker compose stop app
   docker compose run --rm -T app plyforge restore < plyforge-2026-12-01.tar
   ```

3. **Compare access with what it was:**

   ```sh
   docker compose run --rm -T app plyforge access report > access-restored.txt
   diff access-now.txt access-restored.txt
   ```

   The report lists each account with its role, the datagen
   permission if an admin granted it, its status, how it signs in (a
   password, a linked GitHub account or both) and how many sessions it has. Then it
   lists the API and worker tokens that aren't revoked, the unused Invites, the
   password-reset links, and whether a first-admin setup link is waiting. Its first
   line is the time of the latest audit entry, which shows how far back the backup
   goes.

4. **Take back what came back.** Run each command with
   `docker compose run --rm -T app plyforge access …`.

   Always run `sign-out` first. It ends every session, and everyone signs in again.
   Neither the report nor the audit log can show a session that was signed out since
   the backup: signing out isn't recorded, and the account's session count looks the
   same if its member signed in again afterwards. Then:

   | What the diff or the audit log shows | Command |
   |---|---|
   | Accounts deactivated since | `deactivate USERNAME …` |
   | An account whose role was lowered, whose datagen permission was revoked, whose GitHub account was unlinked, or whose password was changed or reset since | `deactivate USERNAME …` for now. Put it right in step 5 |
   | Tokens that were revoked since | `revoke-tokens`, which revokes every API and worker token. Members make new ones and give their workers the new worker tokens |
   | Invites used, revoked or expired since, or password-reset links used since | `revoke-links`, which revokes every unused Invite and password-reset link. Admins make new ones for whoever still needs them |

   `deactivate` ends the account's sessions and revokes its tokens, as deactivating
   it in the app does. It refuses to leave the instance without an active admin, and
   changes nothing when it refuses. If every admin there is now had been demoted since,
   keep the one you trust and deactivate the rest. Each command is recorded in the audit
   log as done by the Instance. An account approved or rejected since is pending again:
   it can sign in but do nothing until an approver approves it, so reject it again if
   it had been rejected.

5. **Put right the accounts you deactivated for now**, with the instance
   [started privately](#starting-the-instance-privately):
   - **Role lowered since:** reactivate the account and set its role in the same
     change.
   - **Datagen permission revoked since:** turn it off on the Users page, then
     reactivate the account.
   - **Password changed or reset since, or GitHub unlinked since:** leave it
     deactivated. Its restored password or GitHub account signs in again as soon as it
     is reactivated, so do that later, with its member at hand. Reactivate it and,
     straight away, either give it a password-reset link that the member uses, or have
     the member unlink GitHub from their Account page and then use **Sign out
     everywhere**. Unlinking doesn't end the sessions that GitHub account already has.

   Skip this step if you deactivated nobody for now.

6. **Open the instance:** turn the proxy route back on, or set `PLYFORGE_PORT` back,
   and run `docker compose up -d`. The accounts still deactivated stay out until an
   admin reactivates them.

**When you don't know what changed since the backup**, for example because the
instance is gone, assume access did change:

```sh
docker compose run --rm -T app plyforge access sign-out
docker compose run --rm -T app plyforge access revoke-tokens
docker compose run --rm -T app plyforge access revoke-links
docker compose run --rm -T app plyforge access report
```

Go through the report's accounts with your team. Deactivate the ones nobody can vouch
for, and the admins and approvers who shouldn't be, before you start the instance.
Passwords and linked GitHub accounts are the backup's too. Deactivate any account whose
password or GitHub account may have been changed since because it leaked. Put it right
as in step 5, with its member at hand. After the instance opens, ask everyone else who
changed their password since the backup to change it again.

#### Starting the instance privately

To change things in the app before anyone else can reach it, start it where only you
can reach it:

1. Stop public traffic reaching the app. A proxy on the host, such as nginx or Apache,
   forwards to `127.0.0.1:8000`, so disable its site for Plyforge and reload it. For
   Caddy in `compose.override.yml`, run `docker compose stop caddy`. Without a proxy,
   set `PLYFORGE_PORT=127.0.0.1:8000` in `.env`.
2. Start the app with `docker compose up -d app`. It starts the database but not
   Caddy.
3. From your machine, open an SSH tunnel with `ssh -L 8000:127.0.0.1:8000 host`.
   Then open <http://localhost:8000> in Chrome or Firefox, which accept the
   instance's secure session cookie on `localhost`.
4. Sign in as an admin with a password. GitHub sign-in sends you back to the public
   address.

To open it again, undo step 1 and run `docker compose up -d`.

### When a backup may have been exposed

A backup holds the instance's session secret. Sessions, tokens and links are stored as
keyed hashes made with it, and GitHub sign-in's cookies are signed with it. The hashes
can't be turned back into tokens, but whoever has a copy of a backup could forge GitHub
sign-in's cookies. Replace the secret with the app stopped,
on the instance and on any instance restored from that backup:

```sh
docker compose stop app
docker compose run --rm -T app plyforge access replace-secret
docker compose up -d
```

Nothing the old secret vouched for works afterwards, so `replace-secret` also does what
`sign-out`, `revoke-tokens` and `revoke-links` do:

- Everyone signs in again. Passwords and linked GitHub accounts still work.
- Every API token and worker token is revoked. Members make new ones, and each worker
  needs its new token before it connects again.
- Unused Invites and password-reset links stop working, and GitHub sign-ins in progress
  start over. An instance waiting for its first admin prints a new setup link when it
  starts.

The backup holds other secrets that `replace-secret` doesn't change. Replace them too:

- **Passwords:** the backup holds each account's password hash. Ask members to change
  their passwords.
- **GitHub sign-in:** make a new client secret in the GitHub OAuth app and enter it in
  the instance's Settings.
- **Engine Read credentials:** revoke each one at its git host and set a new one on the
  Engine.
- **Webhook secrets:** regenerate each webhook's secret and give the receiver the new
  one.

## Upgrading

```sh
docker compose pull
docker compose up -d
```

`compose.yml` follows a major version, so this brings minor and patch releases but never
a breaking one. To move to a new major version, read its release notes, then take that
release's `compose.yml` or set `PLYFORGE_VERSION` in `.env` to the new major version,
such as `2`. A `PLYFORGE_VERSION` in `.env` overrides `compose.yml`, so remove it again
once `compose.yml` names the version you want. At startup, if the new version has database
migrations to run, the app first dumps the database to `/data/pre-migration/`, keeping
the newest three dumps. If that dump fails, it doesn't migrate and doesn't start. An
instance never starts on a database that a newer version of Plyforge has migrated.

To undo an upgrade that went wrong, go back to the previous image and load the dump
taken before it, from the `data` volume. That returns the instance to an earlier point
in time, with accounts and access as they were before the upgrade. So first, while the
upgraded instance still has its database, save its access report as in step 1 of
[going back to an earlier point in time](#going-back-to-an-earlier-point-in-time). Do
it with the image you're leaving: once the dump is loaded, that image's `plyforge
access` refuses the older schema.

Then load the dump. The file is named `<time>-<old schema revision>.dump`:

```sh
docker compose stop app
docker compose run --rm app sh -c '
  psql "$PLYFORGE_DATABASE_URL" -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;" &&
  pg_restore --no-owner --no-privileges --exit-on-error --dbname="$PLYFORGE_DATABASE_URL" \
    /data/pre-migration/<file>.dump'
```

This replaces everything in the database with the dump, including what changed since
the upgrade. With an external `DATABASE_URL`, write it as `postgresql://…` for these
tools, which don't read the `postgresql+psycopg://` form.

Then set `PLYFORGE_VERSION` in `.env` to the previous release, and follow steps 3 to 6.

A release from before the `plyforge access` commands doesn't have them. In that case,
[start it privately](#starting-the-instance-privately) and take back access in the app
before you open it. The app has no everyone-at-once actions, so deactivate accounts and
revoke tokens and Invites one by one. To end an account's sessions, have its member
use **Sign out everywhere** on their Account page, or deactivate the account, which
also revokes its tokens.

### Upgrading Postgres

The bundled `postgres` image changes major version only in a major Plyforge release.
A new major version of Postgres can't read the old one's files, so move the data
across with a backup. `--with-training-data` matters here: the restore replaces `/data`,
so Training data the backup leaves out is lost.

```sh
docker compose exec -T app plyforge backup --with-training-data > before-postgres-upgrade.tar
docker compose down
docker volume rm plyforge_db        # the database's volume; the backup holds it
# edit compose.yml, or pull the new release's, for the new postgres image
docker compose up -d db
docker compose run --rm -T app plyforge restore < before-postgres-upgrade.tar
docker compose up -d
```

Keep the backup until the instance is running again on the new version.
