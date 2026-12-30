# Deploying Freehub on a DigitalOcean droplet

This guide starts from a new, empty droplet. It ends with Freehub served by nginx on port 80 (and HTTPS if you have
a domain name), the app itself running under systemd, and MySQL on the same droplet holding the data from the
old server.

**Apache is not needed.** The old server doesn't use it either: it runs nginx with Phusion Passenger. Here, nginx
sits in front of the app and handles ports 80 and 443 and HTTPS, and the app runs on waitress, a Python web server
already in `requirements.txt`.

## Quick path: the setup script

`scripts/setup_droplet.sh` does steps 2 to 7 and step 9 below in one run, for the Durham Bike Coop droplet
(`freehub.durhambikecoop.org`, `137.184.254.135`; edit the lines at its top for another server). It gets the code
from GitHub (`durhambikecoop/freehub`, branch `python-rewrite` until the rewrite is merged into `master`).

Upload the database dump from `F:\freehub` on your computer:

```sh
scp freehub_for_all_development.20261229-231510.sql.gz root@137.184.254.135:/tmp/freehub.sql.gz
```

Then on the droplet, as root:

```sh
apt-get install -y git
git clone -b python-rewrite https://github.com/durhambikecoop/freehub.git /srv/freehub/repo
bash /srv/freehub/repo/freehub-py/scripts/setup_droplet.sh
```

It creates the app's own MySQL user with a random password, which is stored only in `/etc/freehub.env`. Email
starts in log mode (step 5 explains how to set up a mail service). It ends by printing the HTTPS commands for
step 8. Running it again updates the app (see Updating the app later). The steps below explain what it does, and
are the way to set up a server by hand.

## 1. Create the droplet

- **Image:** Ubuntu 24.04 LTS. It ships Python 3.12 and MySQL 8.0, both supported.
- **Size:** the smallest Basic droplet with 1 GB of RAM is enough for one organization's data (about 50,000 visits).
  Step 2 adds swap so MySQL has headroom.
- **Authentication:** an SSH key.
- **Backups:** turn on DigitalOcean's weekly backups; step 9 adds nightly database dumps as well.

Log in as root and create a regular admin user, then do the rest as that user:

```sh
adduser deploy && usermod -aG sudo deploy
rsync --archive --chown=deploy:deploy ~/.ssh /home/deploy
```

## 2. Base packages, firewall and swap

```sh
sudo apt update && sudo apt upgrade -y
sudo apt install -y python3-venv mysql-server nginx git
sudo timedatectl set-timezone UTC                  # the database stores times in UTC; the app converts per organization

sudo ufw allow OpenSSH && sudo ufw allow 'Nginx Full' && sudo ufw enable

sudo fallocate -l 1G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

## 3. Database

Make MySQL 8 behave like the MySQL 5.5 the app was written for. 5.5 had no strict SQL mode, and the old data and
queries rely on that:

```sh
printf '[mysqld]\nsql_mode=NO_ENGINE_SUBSTITUTION\n' | sudo tee /etc/mysql/mysql.conf.d/freehub.cnf
sudo systemctl restart mysql
```

Create the database and a user for the app. Pick your own password and keep it for step 5:

```sh
sudo mysql <<'SQL'
CREATE DATABASE freehub CHARACTER SET utf8 COLLATE utf8_unicode_ci;
CREATE USER 'freehub'@'localhost' IDENTIFIED BY 'CHOOSE-A-PASSWORD';
GRANT ALL PRIVILEGES ON freehub.* TO 'freehub'@'localhost';
SQL
```

Load a dump from the old server. Take a fresh one at cutover time (step 10). For a trial run, the existing dump works:

```sh
# on your computer
scp freehub_for_all_development.*.sql.gz deploy@NEW-DROPLET-IP:/tmp/
# on the droplet
zcat /tmp/freehub_for_all_development.*.sql.gz | sudo mysql freehub
rm /tmp/freehub_for_all_development.*.sql.gz
```

## 4. Install the app

The code comes from GitHub. The repository holds the old Rails app too; the Python app is its `freehub-py` folder.

```sh
sudo adduser --system --group --home /srv/freehub freehub
sudo git clone -b python-rewrite https://github.com/durhambikecoop/freehub.git /srv/freehub/repo
cd /srv/freehub/repo/freehub-py
sudo python3 -m venv .venv
sudo .venv/bin/pip install -r requirements.txt
sudo chown -R root:freehub /srv/freehub/repo && sudo chmod -R g+rX,o-rwx /srv/freehub/repo
```

The app runs as the `freehub` system user, which can read the code but not change it. Use branch `master`
instead of `python-rewrite` once the rewrite is merged.

## 5. Configuration

Create `/etc/freehub.env`. Only root and the app can read it, because it holds passwords:

```sh
sudo tee /etc/freehub.env >/dev/null <<EOF
SECRET_KEY=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
DATABASE_URL=mysql+pymysql://freehub:CHOOSE-A-PASSWORD@localhost/freehub?charset=utf8&unix_socket=/var/run/mysqld/mysqld.sock
SITE_URL=http://NEW-DROPLET-IP
MAIL_TRANSPORT=smtp
SMTP_HOST=smtp.example.com
SMTP_PORT=2525
SMTP_STARTTLS=1
SMTP_USER=
SMTP_PASSWORD=
MAIL_FROM=freehub@your-domain.org
HOST=127.0.0.1
PORT=8000
EOF
sudo chown root:freehub /etc/freehub.env && sudo chmod 640 /etc/freehub.env
```

| Setting | What it is |
| --- | --- |
| `SECRET_KEY` | Signs login sessions. Generated once above; keep it the same across restarts, or everyone is logged out. |
| `DATABASE_URL` | The MySQL user and password from step 3. It connects through MySQL's local socket, which MySQL 8's default login method needs when no TLS is set up. |
| `SITE_URL` | The address people use, put into account emails (activation and password-reset links). Change it to `https://your-domain` once HTTPS is set up. |
| `MAIL_*`, `SMTP_*` | Outgoing email; see below. |
| `HOST`, `PORT` | Where the app listens. nginx forwards to it, so it only listens on the droplet itself. |
| `SESSION_COOKIE_SECURE=1` | Add this after HTTPS works (step 8), so login cookies are only sent over HTTPS. |

**Email:** Freehub sends account emails (signup with activation link, forgot password, password reset).
DigitalOcean blocks the standard mail ports (25, 465 and 587) on droplets, so neither a local mail server nor a
normal SMTP connection will deliver ([DigitalOcean: Why is SMTP blocked?](https://docs.digitalocean.com/support/why-is-smtp-blocked/)).
Use an email delivery service that also accepts SMTP on port 2525, such as SendGrid, Mailgun, Postmark or
SMTP2GO:

1. Sign up with the service and verify the domain you'll send from. The service gives you DNS records (SPF and
   DKIM) to add at your domain's DNS host, so the emails aren't marked as spam.
2. Put the service's SMTP host, port 2525 and SMTP login in `/etc/freehub.env`, with `SMTP_STARTTLS=1`.
3. Set `MAIL_FROM` to an address on that verified domain.
4. Restart the app and test with the Forgot password page.

Until it's configured, set `MAIL_TRANSPORT=log`: the emails are written to the app log (`journalctl -u freehub`)
instead of being sent.

## 6. Run the app under systemd

```sh
sudo tee /etc/systemd/system/freehub.service >/dev/null <<'EOF'
[Unit]
Description=Freehub
After=network.target mysql.service
Requires=mysql.service

[Service]
User=freehub
Group=freehub
WorkingDirectory=/srv/freehub/repo/freehub-py
EnvironmentFile=/etc/freehub.env
ExecStart=/srv/freehub/repo/freehub-py/.venv/bin/python run.py --production
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --now freehub
curl -sI http://127.0.0.1:8000/ | head -1        # expect: HTTP/1.1 200 OK
```

Logs: `journalctl -u freehub -f`.

## 7. nginx

```sh
sudo tee /etc/nginx/sites-available/freehub >/dev/null <<'EOF'
server {
    listen 80;
    server_name _;                      # replace _ with your domain name, if you have one
    client_max_body_size 5m;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
EOF
sudo ln -s /etc/nginx/sites-available/freehub /etc/nginx/sites-enabled/
sudo rm /etc/nginx/sites-enabled/default
sudo nginx -t && sudo systemctl reload nginx
```

Freehub is now at `http://NEW-DROPLET-IP/`. Log in with an existing account from the old site.

To keep the old address style with `:3000` on the end, add a second `listen 3000;` line and run `sudo ufw allow 3000`.
The IP address changes anyway, because the old server's IP belongs to the old droplet.

## 8. HTTPS (needs a domain name)

Point a domain or subdomain (for example `freehub.your-domain.org`) at the droplet's IP with an A record. Put that
name in `server_name` in step 7, then:

```sh
sudo apt install -y certbot python3-certbot-nginx
sudo certbot --nginx -d freehub.your-domain.org      # also sets up automatic renewal
```

Then in `/etc/freehub.env` set `SITE_URL=https://freehub.your-domain.org`, add `SESSION_COOKIE_SECURE=1`, and run
`sudo systemctl restart freehub`.

A domain name also means the address never has to change again, even if the droplet is replaced.

## 9. Nightly database backups

```sh
sudo mkdir -p /var/backups/freehub
sudo tee /etc/cron.d/freehub-backup >/dev/null <<'EOF'
30 3 * * * root mysqldump --single-transaction freehub | gzip > /var/backups/freehub/freehub-$(date +\%F).sql.gz && find /var/backups/freehub -name '*.sql.gz' -mtime +30 -delete
EOF
```

This keeps 30 days of dumps on the droplet. DigitalOcean's backups (step 1) copy them off the droplet weekly. For
daily copies elsewhere, `scp` or `rclone` them to another machine.

## 10. Cutover from the old server

1. Do a trial run first: steps 1 to 8 with the existing dump. Log in, check a few person pages, a day's visits
   and the reports against the old site.
2. At a quiet time, tell volunteers the site will be down for about 15 minutes.
3. On the old server, stop the app so nothing changes during the copy, then take a fresh dump:
   `mysqldump --single-transaction freehub_for_all_development | gzip > freehub-cutover.sql.gz`
   (use the database name and credentials from the old app's `config/database.yml`).
4. On the new droplet, empty the trial database and load the fresh dump:
   ```sh
   sudo systemctl stop freehub
   sudo mysql -e "DROP DATABASE freehub; CREATE DATABASE freehub CHARACTER SET utf8 COLLATE utf8_unicode_ci;"
   zcat freehub-cutover.sql.gz | sudo mysql freehub
   sudo systemctl start freehub
   ```
5. Check the latest visits match what the old site showed, then give volunteers the new address.
6. Leave the old droplet switched off but not deleted for a few weeks, in case anything needs checking.

Everyone has to log in once on the new site. Passwords are unchanged.

## Updating the app later

Push the change to GitHub, then on the droplet run the setup script again:

```sh
bash /srv/freehub/repo/freehub-py/scripts/setup_droplet.sh
```

It pulls the latest code on its branch, installs any new dependencies and restarts the app; everything else it
finds already done. Take a database backup first for any update that comes with migration scripts.

To update by hand instead:

```sh
cd /srv/freehub/repo && sudo git pull --ff-only
sudo freehub-py/.venv/bin/pip install -r freehub-py/requirements.txt
sudo systemctl restart freehub
```

## Checking on it

| What | Command |
| --- | --- |
| Is it running? | `systemctl status freehub` |
| App log, live | `journalctl -u freehub -f` |
| nginx errors | `sudo tail -f /var/log/nginx/error.log` |
| Restart | `sudo systemctl restart freehub` |

To set someone's password from the command line, for example if the only super admin is locked out
(`manage_user.py` also creates users and changes their access; run it without arguments for the list):

```sh
cd /srv/freehub/repo/freehub-py
sudo -u freehub env $(grep -v '^#' /etc/freehub.env | xargs) .venv/bin/python scripts/manage_user.py password LOGIN
```
