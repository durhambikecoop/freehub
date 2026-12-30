#!/usr/bin/env bash
# Set up Freehub on a fresh Ubuntu 24.04 droplet (DEPLOY.md steps 2-7 and 9, in one go).
#
# Before running, upload two files to /tmp on the droplet:
#   /tmp/freehub-py.tgz   the app (see DEPLOY.md step 4 for the tar command)
#   /tmp/freehub.sql.gz   the database dump to load
# Then, as root on the droplet:
#   bash /tmp/setup_droplet.sh
#
# Safe to run again: it skips what is already done, and only loads the dump into an empty database.
# HTTPS is a separate, interactive step at the end (certbot asks you to accept Let's Encrypt's terms).
set -euo pipefail

DOMAIN=freehub.durhambikecoop.org
SERVER_IP=137.184.254.135
APP=/srv/freehub/app

[ "$(id -u)" = 0 ] || { echo "Run as root."; exit 1; }
[ -f /tmp/freehub-py.tgz ] || { echo "Upload /tmp/freehub-py.tgz first."; exit 1; }

echo "== Packages, timezone, firewall, swap"
apt-get update -q
DEBIAN_FRONTEND=noninteractive apt-get install -y -q python3-venv mysql-server nginx certbot python3-certbot-nginx
timedatectl set-timezone UTC
ufw allow OpenSSH >/dev/null && ufw allow 'Nginx Full' >/dev/null && ufw --force enable
if ! swapon --show | grep -q /swapfile; then
  [ -f /swapfile ] || { fallocate -l 1G /swapfile; chmod 600 /swapfile; mkswap /swapfile; }
  swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

echo "== MySQL"
# Behave like MySQL 5.5, which the data comes from (see the update plan, Part 3).
if [ ! -f /etc/mysql/mysql.conf.d/freehub.cnf ]; then
  printf '[mysqld]\nsql_mode=NO_ENGINE_SUBSTITUTION\n' > /etc/mysql/mysql.conf.d/freehub.cnf
  systemctl restart mysql
fi
# Ubuntu's MySQL lets the system root user in without a password. If root has a password, it is asked for.
if mysql -e 'SELECT 1' >/dev/null 2>&1; then MYSQL=(mysql); else MYSQL=(mysql -u root -p); fi

if [ -f /etc/freehub.env ]; then
  DB_PASS=$(sed -n 's|^DATABASE_URL=mysql+pymysql://freehub:\([^@]*\)@.*|\1|p' /etc/freehub.env)
else
  DB_PASS=$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')
fi
"${MYSQL[@]}" <<SQL
CREATE DATABASE IF NOT EXISTS freehub CHARACTER SET utf8 COLLATE utf8_unicode_ci;
CREATE USER IF NOT EXISTS 'freehub'@'localhost' IDENTIFIED BY '${DB_PASS}';
ALTER USER 'freehub'@'localhost' IDENTIFIED BY '${DB_PASS}';
GRANT ALL PRIVILEGES ON freehub.* TO 'freehub'@'localhost';
SQL

TABLES=$("${MYSQL[@]}" -N -e "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='freehub'")
if [ "$TABLES" = 0 ]; then
  [ -f /tmp/freehub.sql.gz ] || { echo "Upload /tmp/freehub.sql.gz first."; exit 1; }
  echo "   loading /tmp/freehub.sql.gz"
  zcat /tmp/freehub.sql.gz | "${MYSQL[@]}" freehub
else
  echo "   database already has $TABLES tables; not loading the dump"
fi

echo "== App"
id freehub >/dev/null 2>&1 || adduser --system --group --home /srv/freehub freehub
mkdir -p "$APP"
tar -xzf /tmp/freehub-py.tgz -C "$APP" --strip-components=1
rm -rf "$APP/instance"
[ -d "$APP/.venv" ] || python3 -m venv "$APP/.venv"
"$APP/.venv/bin/pip" install -q -r "$APP/requirements.txt"
chown -R root:freehub "$APP" && chmod -R g+rX,o-rwx "$APP"

if [ ! -f /etc/freehub.env ]; then
  cat > /etc/freehub.env <<EOF
SECRET_KEY=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
DATABASE_URL=mysql+pymysql://freehub:${DB_PASS}@localhost/freehub?charset=utf8&unix_socket=/var/run/mysqld/mysqld.sock
SITE_URL=http://${DOMAIN}
MAIL_TRANSPORT=log
MAIL_FROM=freehub@durhambikecoop.org
SMTP_HOST=
SMTP_PORT=2525
SMTP_STARTTLS=1
SMTP_USER=
SMTP_PASSWORD=
HOST=127.0.0.1
PORT=8000
EOF
  chown root:freehub /etc/freehub.env && chmod 640 /etc/freehub.env
fi

cat > /etc/systemd/system/freehub.service <<'EOF'
[Unit]
Description=Freehub
After=network.target mysql.service
Requires=mysql.service

[Service]
User=freehub
Group=freehub
WorkingDirectory=/srv/freehub/app
EnvironmentFile=/etc/freehub.env
ExecStart=/srv/freehub/app/.venv/bin/python run.py --production
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable freehub >/dev/null
systemctl restart freehub

echo "== nginx"
if [ ! -f /etc/nginx/sites-available/freehub ]; then
  cat > /etc/nginx/sites-available/freehub <<EOF
server {
    listen 80;
    server_name ${DOMAIN} ${SERVER_IP};
    client_max_body_size 5m;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host \$host;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
    }
}
EOF
fi
ln -sf /etc/nginx/sites-available/freehub /etc/nginx/sites-enabled/freehub
rm -f /etc/nginx/sites-enabled/default
nginx -t -q && systemctl reload nginx

echo "== Nightly backups"
mkdir -p /var/backups/freehub
cat > /etc/cron.d/freehub-backup <<'EOF'
30 3 * * * root mysqldump --single-transaction freehub | gzip > /var/backups/freehub/freehub-$(date +\%F).sql.gz && find /var/backups/freehub -name '*.sql.gz' -mtime +30 -delete
EOF

sleep 2
if curl -fsS -o /dev/null http://127.0.0.1:8000/; then
  echo
  echo "Freehub is running: http://${SERVER_IP}/  (and http://${DOMAIN}/ once DNS points here)"
else
  echo "The app did not answer; check: journalctl -u freehub -n 50"; exit 1
fi
cat <<EOF

Next, once ${DOMAIN} has an A record pointing to ${SERVER_IP}:
  certbot --nginx -d ${DOMAIN} --redirect
  sed -i 's|^SITE_URL=.*|SITE_URL=https://${DOMAIN}|' /etc/freehub.env
  echo SESSION_COOKIE_SECURE=1 >> /etc/freehub.env
  systemctl restart freehub
EOF
