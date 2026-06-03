#!/bin/sh
set -u

# $3 = actual installed plugin folder (may include LoxBerry suffix like _e6a)
# $5 = LBHOMEDIR passed by the LoxBerry installer
LBHOMEDIR="${5:-${LBHOMEDIR:-$(printf '/%s/%s' opt loxberry)}}"
PLUGIN="${3:-roborock-coupler}"
BINDIR="$LBHOMEDIR/bin/plugins/$PLUGIN"
DATADIR="$LBHOMEDIR/data/plugins/$PLUGIN"
LOGDIR="$LBHOMEDIR/log/plugins/$PLUGIN"
HTMLAUTHDIR="$LBHOMEDIR/webfrontend/htmlauth/plugins/$PLUGIN"
DAEMONHOOK="$LBHOMEDIR/system/daemons/plugins/$PLUGIN"
VENVDIR="$DATADIR/venv"
LOGFILE="$LOGDIR/postinstall.log"
CONFIGDIR="$LBHOMEDIR/config/plugins/$PLUGIN"
PERSISTDIR="$LBHOMEDIR/data/system/$PLUGIN"
BACKUPDIR="$PERSISTDIR/upgrade-backup"
REQFILE="$BINDIR/requirements-roborock.txt"

mkdir -p "$DATADIR/cache" "$LOGDIR" "$PERSISTDIR"
chown -R loxberry:loxberry "$DATADIR" "$LOGDIR" "$PERSISTDIR" 2>/dev/null || true

if [ -f "$BACKUPDIR/user.json" ]; then
  cp "$BACKUPDIR/user.json" "$PERSISTDIR/user.json"
  chmod 0600 "$PERSISTDIR/user.json" 2>/dev/null || true
  chown loxberry:loxberry "$PERSISTDIR/user.json" 2>/dev/null || true
fi
if [ -f "$BACKUPDIR/mqtt_subscriptions.cfg" ]; then
  cp "$BACKUPDIR/mqtt_subscriptions.cfg" "$CONFIGDIR/mqtt_subscriptions.cfg"
  chown loxberry:loxberry "$CONFIGDIR/mqtt_subscriptions.cfg" 2>/dev/null || true
fi

# daemon/daemon is the authoritative daemon control script.
# LoxBerry's plugin installer copies it to $DAEMONHOOK before this script runs.
# Do not duplicate its content here; edit daemon/daemon directly.

chmod 0755 "$HTMLAUTHDIR/index.cgi" 2>/dev/null || true
chmod 0755 "$BINDIR/$PLUGIN.py" 2>/dev/null || true
chmod 0755 "$DAEMONHOOK" 2>/dev/null || true
chown root:root "$DAEMONHOOK" 2>/dev/null || true

{
  echo "Roborock Coupler postinstall started"
  date
  if command -v python3 >/dev/null 2>&1; then
    if [ -f "$VENVDIR/pyvenv.cfg" ] && grep -qi '^include-system-site-packages *= *true' "$VENVDIR/pyvenv.cfg"; then
      echo "Recreating plugin-local Python venv without system site packages"
      case "$VENVDIR" in
        "$DATADIR"/venv) rm -rf "$VENVDIR" ;;
        *) echo "WARNING: Refusing to remove unexpected venv path: $VENVDIR" ;;
      esac
    fi
    if [ ! -x "$VENVDIR/bin/python" ]; then
      echo "Creating plugin-local Python venv at $VENVDIR"
      python3 -m venv "$VENVDIR" || true
      chown -R loxberry:loxberry "$VENVDIR" 2>/dev/null || true
    fi
    if [ -x "$VENVDIR/bin/python" ] && [ -f "$REQFILE" ]; then
      echo "Installing pinned Roborock Python dependencies from $REQFILE"
      "$VENVDIR/bin/python" -m pip install --disable-pip-version-check --no-input --only-binary=:all: -r "$REQFILE" || \
        echo "WARNING: Could not install pinned Roborock dependencies. Configure demo mode or install them manually before standalone Roborock use."
      chown -R loxberry:loxberry "$VENVDIR" 2>/dev/null || true
    elif [ ! -f "$REQFILE" ]; then
      echo "WARNING: Requirements file not found: $REQFILE"
    fi
  else
    echo "WARNING: python3 not available"
  fi
  echo "Roborock Coupler postinstall finished"
} >>"$LOGFILE" 2>&1

case "$BACKUPDIR" in
  "$PERSISTDIR"/upgrade-backup) rm -rf "$BACKUPDIR" 2>/dev/null || true ;;
  *) echo "WARNING: Refusing to remove unexpected backup path: $BACKUPDIR" >>"$LOGFILE" 2>&1 ;;
esac

exit 0
