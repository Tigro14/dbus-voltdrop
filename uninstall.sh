#!/bin/bash
# dbus-voltdrop : retrait (le dossier /data/dbus-voltdrop est conservé, config et état inclus)
set -u
PKG=/data/dbus-voltdrop
NAME=dbus-voltdrop
if [ -L /service/$NAME ]; then
    svc -d /service/$NAME 2>/dev/null
    svc -d /service/$NAME/log 2>/dev/null
    sleep 2
    rm -f /service/$NAME
fi
pkill -f "$PKG/dbus_voltdrop.py" 2>/dev/null
[ -f /data/rc.local ] && sed -i "\#$PKG/install.sh#d" /data/rc.local
bash $PKG/plugin.sh remove
echo "[uninstall] fait. Pour tout supprimer : rm -rf $PKG"
