# Running the studio on a server

`handwrite serve` runs the studio for several people, each with their own account. It needs Python 3.11 or newer, a
folder for its data, and a web server in front of it that handles HTTPS. The files in [`deploy/`](../deploy) are
starting points: replace `hand.example.com` in them and read them before use.

## Install

```sh
sudo useradd --system --home-dir /var/lib/handwriting --shell /usr/sbin/nologin handwriting
sudo python3 -m venv /opt/handwriting
sudo /opt/handwriting/bin/pip install git+https://github.com/smolkapps/handwriting-generator
sudo cp deploy/handwriting-studio.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now handwriting-studio
curl http://127.0.0.1:8765/api/me
```

The last command should print a line of JSON containing `"mode":"accounts"`. If it doesn't, look in
`journalctl -u handwriting-studio`.

Then put [`nginx.conf`](../deploy/nginx.conf) or [`Caddyfile`](../deploy/Caddyfile) in front. Whichever you use:

- Give the address people open as `--public-url`. Links are built from it, and `https` there is what makes the sign-in
  cookie secure.
- Give the proxy's own address as `--proxy`, so that rate limits see each visitor instead of one very busy proxy. Only
  name addresses you control, because their `X-Forwarded-For` is believed.
- Leave access logs off. Addresses contain one-time links and pieces of the text people are writing. The studio's own
  log has the name of each action, its status and how long it took, and nothing about who or what.

Without HTTPS, `serve` only starts for addresses on the same machine. `--insecure` overrides that, and then passwords
cross the network readable by anyone on it.

## Accounts

There's no admin page. Run these on the server, as the service's user, because files created by root would lock the
service out:

```sh
alias studio-accounts='sudo -u handwriting /opt/handwriting/bin/handwrite accounts --data /var/lib/handwriting'

studio-accounts invite                    # a link that creates one account, good for 7 days
studio-accounts list
studio-accounts reset ann@example.com     # a link that sets a new password, good for 24 hours
studio-accounts disable ann@example.com   # signs them out everywhere, keeps their handwriting
studio-accounts enable ann@example.com
studio-accounts delete ann@example.com    # deletes their handwriting too, and asks first
```

The studio sends no email, so you pass the links on yourself. Start `serve` with `--signup open` to let anyone create
an account, or `--signup closed` to stop invitations as well. With open sign-up, trying to register an address shows
whether it already has an account, because the form has to say so.

## How much machine it needs

Learning and rendering run in worker processes, one fewer than the number of cores, plus up to four small ones for the
little images on each page. They start as they're needed. On Linux each worker is limited to 3 GB, and a call that runs
too long is stopped (45 seconds for learning, 30 for rendering). `MemoryMax` in the unit file caps all of it together.

When it's busy, accounts take turns however much each has asked for, and with two or more workers no account can hold
all of them. Two cores leave one worker, so give it four if more than a few people will use it at once.

Each account can store 500 MB of handwriting, which `--storage-mb` changes. Uploaded photos come on top of that, up to
ten per account at 30 MB each. While the studio is running they are deleted after an hour or as soon as they've been
learned from.

Run one server per data folder. Rate limits and work limits live in its memory, so a second one would double them.

## Backups

Everything is in the data folder: `studio.sqlite3` holds accounts and sessions, and `accounts/` holds the handwriting.
Leave the photos out, since people were told those are gone within the hour. This works while the studio is running, and
needs the `sqlite3` command. In a root shell (`sudo -i`):

```sh
cd /var/lib/handwriting
sudo -u handwriting sqlite3 studio.sqlite3 ".backup backup.sqlite3"
tar -czf /var/backups/handwriting.tar.gz --exclude='accounts/*/photos' backup.sqlite3 accounts
rm backup.sqlite3
```

The archive is private: it has everyone's handwriting, their email addresses and their password hashes.

To restore, stop the studio, unpack into an empty data folder, and rename the database. Again as root:

```sh
systemctl stop handwriting-studio
tar -xzf /var/backups/handwriting.tar.gz -C /var/lib/handwriting
mv /var/lib/handwriting/backup.sqlite3 /var/lib/handwriting/studio.sqlite3
chown -R handwriting: /var/lib/handwriting
systemctl start handwriting-studio
```

Accounts deleted since the backup come back with it, so delete them again.

## Upgrades

Back up first, because an older version refuses data that a newer one has changed.

```sh
sudo /opt/handwriting/bin/pip install --upgrade git+https://github.com/smolkapps/handwriting-generator
sudo systemctl restart handwriting-studio
```

A restart lets running requests finish for up to 10 seconds. People stay signed in.
