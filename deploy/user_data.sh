#!/bin/bash
# CampusHub EC2 user data (Amazon Linux 2023). Paste into Launch Template -> Advanced details -> User data.
# Fill in the 7 values marked <...> first. The instance needs IAM instance profile: LabInstanceProfile.
set -e
dnf install -y python3-pip git
git clone https://github.com/<your-team>/campushub.git /opt/app
pip3 install -r /opt/app/requirements.txt

cat > /opt/app/.env <<'EOF'
DB_ENGINE=mysql
DB_HOST=<rds-endpoint>
DB_USER=admin
DB_PASS=<rds-password>
DB_NAME=campushub
BUCKET=<bucket-name>
ALERTS_ARN=<campushub-alerts-topic-arn>
AWS_DEFAULT_REGION=us-east-1
SECRET_KEY=<any-long-random-text-same-on-every-server>
EOF

cat > /etc/systemd/system/campushub.service <<'EOF'
[Unit]
Description=CampusHub
After=network-online.target

[Service]
WorkingDirectory=/opt/app
ExecStart=/usr/bin/env python3 -m gunicorn -w 3 -b 0.0.0.0:80 app:app
Restart=always

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now campushub
