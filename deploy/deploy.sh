#!/bin/sh
# Copy the app to the Pi and (re)start the service.
set -e
cd "$(dirname "$0")/.."
HOST=${HOST:-pi@axidraw.local}
rsync -a --delete --exclude tests --exclude docs --exclude .git --exclude .superpowers --exclude __pycache__ ./ "$HOST:axidraw-server/"
ssh "$HOST" 'sudo install -m644 axidraw-server/deploy/axidraw-web.service /etc/systemd/system/ \
  && sudo systemctl daemon-reload && sudo systemctl enable axidraw-web && sudo systemctl restart axidraw-web'
echo "Deployed: http://${HOST#*@}/"
