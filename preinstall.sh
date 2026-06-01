#!/bin/sh
set -u

PLUGIN="roborock-coupler"
LBHOMEDIR="${LBHOMEDIR:-$(printf '/%s/%s' opt loxberry)}"
CONFIGDIR="$LBHOMEDIR/config/plugins/$PLUGIN"
PERSISTDIR="$LBHOMEDIR/data/system/$PLUGIN"
BACKUPDIR="$PERSISTDIR/upgrade-backup"

umask 077
mkdir -p "$BACKUPDIR"
chmod 0700 "$BACKUPDIR" 2>/dev/null || true
if [ -f "$PERSISTDIR/user.json" ]; then
  cp "$PERSISTDIR/user.json" "$BACKUPDIR/user.json"
  chmod 0600 "$BACKUPDIR/user.json" 2>/dev/null || true
fi
if [ -f "$CONFIGDIR/user.json" ]; then
  cp "$CONFIGDIR/user.json" "$BACKUPDIR/user.json"
  chmod 0600 "$BACKUPDIR/user.json" 2>/dev/null || true
fi
if [ -f "$CONFIGDIR/mqtt_subscriptions.cfg" ]; then
  cp "$CONFIGDIR/mqtt_subscriptions.cfg" "$BACKUPDIR/mqtt_subscriptions.cfg"
fi

exit 0
