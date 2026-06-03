#!/bin/sh
set -u

# $3 = actual installed plugin folder (may include LoxBerry suffix like _e6a)
# $5 = LBHOMEDIR passed by the LoxBerry installer
LBHOMEDIR="${5:-${LBHOMEDIR:-$(printf '/%s/%s' opt loxberry)}}"
PLUGIN="${3:-roborock-coupler}"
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
