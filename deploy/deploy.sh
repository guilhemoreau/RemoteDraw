#!/bin/sh
# Install or update RemoteDraw on one or more Pis, each known by its name (its hostname).
#   ./deploy/deploy.sh                  asks for the name
#   ./deploy/deploy.sh plotter-1 plotter-2
cd "$(dirname "$0")/.." || exit 1

if [ $# -eq 0 ]; then
  NAME=
  if [ -t 0 ]; then
    printf 'Name of this plotter [axidraw]: '
    read -r NAME
  fi
  set -- "${NAME:-axidraw}"
fi

for NAME in "$@"; do
  case "$NAME" in
    ''|-*|*-|*[!A-Za-z0-9-]*)
      echo "Not a valid name: \"$NAME\". Use letters, digits and hyphens, without .local." >&2
      exit 2;;
  esac
done

deploy() {
  rsync -a --delete --exclude tests --exclude docs --exclude .git --exclude .superpowers --exclude __pycache__ ./ "$1:axidraw-server/" \
  && ssh "$1" 'sudo install -m644 axidraw-server/deploy/axidraw-web.service /etc/systemd/system/ \
    && sudo systemctl daemon-reload && sudo systemctl enable axidraw-web && sudo systemctl restart axidraw-web'
}

STATUS=0
for NAME in "$@"; do
  if deploy "pi@$NAME.local"; then
    echo "Deployed: http://$NAME.local/"
  else
    echo "Failed: $NAME" >&2
    STATUS=1
  fi
done
exit $STATUS
