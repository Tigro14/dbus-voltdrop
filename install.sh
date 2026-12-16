#!/bin/bash
# dbus-voltdrop : installation / relance au démarrage (appelé par /data/rc.local)
set -u
PKG=/data/dbus-voltdrop
NAME=dbus-voltdrop
RCLOCAL=/data/rc.local
RCLINE="bash $PKG/install.sh > /dev/null 2>&1 &"

chmod +x $PKG/*.sh $PKG/dbus_voltdrop.py $PKG/service/run $PKG/service/log/run 2>/dev/null

# config utilisateur : jamais écrasée par une mise à jour
if [ ! -f $PKG/config.ini ]; then
    cp $PKG/config.sample.ini $PKG/config.ini
    echo "[install] config.ini créé depuis config.sample.ini : à compléter (python3 $PKG/dbus_voltdrop.py --scan)"
fi

mkdir -p /var/log/$NAME
[ -L /service/$NAME ] || ln -s $PKG/service /service/$NAME

# relance au démarrage (ligne non bloquante)
[ -f $RCLOCAL ] || { echo "#!/bin/bash" > $RCLOCAL; chmod 755 $RCLOCAL; }
grep -qF "$PKG/install.sh" $RCLOCAL || echo "$RCLINE" >> $RCLOCAL

bash $PKG/plugin.sh apply
rc=$?
[ $rc -eq 1 ] && echo "[install] erreur plugin (le service tourne quand même)"
echo "[install] service : svstat /service/$NAME ; log : tail -F /var/log/$NAME/current | tai64nlocal"
exit 0
