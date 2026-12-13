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
`/data` (Books, Networks and Saved PGNs). It leaves out the Engine repository mirrors,
which the instance clones again when it next needs them. Run it while the instance
is up:

```sh
docker compose exec -T app plyforge backup > plyforge-$(date +%F).tar
```

`--no-pgns` leaves Saved PGNs out, to keep the archive small. After restoring such
a backup, the tests that saved PGNs show "PGNs deleted".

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
from standard input. Stop the app first, then run the restore in a one-off container:

```sh
docker compose stop app
docker compose run --rm -T app plyforge restore < plyforge-2026-12-13.tar
docker compose up -d
```

To move an instance to a new host, install it there as usual, then restore onto it.
The restore replaces whatever the new instance had. A backup from an older version of
Plyforge is migrated forward as it is restored. One from a newer version is refused,
and nothing is changed: restore it with that version or a later one.

## Upgrading

```sh
docker compose pull
docker compose up -d
```

`compose.yml` follows a major version (`PLYFORGE_VERSION=0`), so this brings minor and
patch releases but never a breaking one. At startup, if the new version has database
migrations to run, the app first dumps the database to `/data/pre-migration/`, keeping
the newest three dumps. If that dump fails, it doesn't migrate and doesn't start. An
instance never starts on a database that a newer version of Plyforge has migrated.

To undo an upgrade that went wrong, go back to the previous image and load the dump
taken before it, from the `data` volume. The file is named
`<time>-<old schema revision>.dump`:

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

Then set `PLYFORGE_VERSION` in `.env` to the previous release, and run
`docker compose up -d`.

### Upgrading Postgres

The bundled `postgres` image changes major version only in a major Plyforge release.
A new major version of Postgres can't read the old one's files, so move the data
across with a backup:

```sh
docker compose exec -T app plyforge backup > before-postgres-upgrade.tar
docker compose down
docker volume rm plyforge_db        # the database's volume; the backup holds it
# edit compose.yml, or pull the new release's, for the new postgres image
docker compose up -d db
docker compose run --rm -T app plyforge restore < before-postgres-upgrade.tar
docker compose up -d
```

Keep the backup until the instance is running again on the new version.
