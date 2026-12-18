#!/bin/bash
# dbus-voltdrop : plugin gui-v2 "VDrop" (Settings > Integrations > UI Plugins > VDrop).
# Écran local + Remote Console LAN/VRM sans recompiler : le WASM charge les plugins par MQTT.
#
#   bash plugin.sh apply [force]   installe plugin/VDrop.json si la version Venus est validée
#                                  (table GUI_FOR_VENUS) ; "force" : sans vérifier la version
#   bash plugin.sh remove
#   bash plugin.sh status
#
#   Code retour de apply : 0 inchangé / non applicable, 10 installé ou mis à jour, 1 erreur
set -u

PKG=/data/dbus-voltdrop
SRC=$PKG/plugin/VDrop.json
APP=/data/apps/available/VDrop
LINK=/data/apps/enabled/VDrop
GUI_FOR_VENUS="v3.90=v1.4.0"     # Venus OS -> gui-v2 ; le plugin est compilé pour v1.4.0..v1.4.99 (API Victron.GuiPlugins, apparue en v1.4.0 / Venus v3.90)

log() { echo "[plugin] $*"; }
venus_version() { head -n 1 /opt/victronenergy/version 2>/dev/null; }

version_ok() {
    local v pair
    v=$(venus_version)
    for pair in $GUI_FOR_VENUS; do
        [ "${pair%%=*}" = "$v" ] && return 0
    done
    log "Venus OS $v non validé (table : $GUI_FOR_VENUS) : plugin non installé."
    log "Si 'Victron gui version' (console F12 du navigateur) est en v1.4.x : bash $0 apply force"
    return 1
}

restart_gui() {
    [ -d /service/start-gui ] && svc -t /service/start-gui && log "GUI local redémarré"
    return 0
}

do_apply() {
    [ "${1:-}" = "force" ] || version_ok || return 0
    [ -f "$SRC" ] || { log "absent : $SRC"; return 1; }
    mkdir -p "$APP/gui-v2" /data/apps/enabled
    [ -L "$LINK" ] || ln -s "$APP" "$LINK"
    if cmp -s "$SRC" "$APP/gui-v2/VDrop.json"; then
        log "plugin déjà à jour."
        return 0
    fi
    cp "$SRC" "$APP/gui-v2/VDrop.json" || return 1
    log "plugin installé : $APP/gui-v2/VDrop.json"
    return 10
}

do_remove() {
    rm -f "$LINK"
    rm -rf "$APP"
    log "plugin retiré."
    restart_gui
}

do_status() {
    local v
    v=$(venus_version)
    echo "Venus OS : ${v:-?}   table : $GUI_FOR_VENUS"
    if version_ok >/dev/null 2>&1; then echo "version validée : oui"; else echo "version validée : non"; fi
    if [ -f "$APP/gui-v2/VDrop.json" ]; then
        if cmp -s "$SRC" "$APP/gui-v2/VDrop.json"; then echo "plugin : installé, à jour"; else echo "plugin : installé, DIFFÉRENT du paquet"; fi
    else
        echo "plugin : non installé"
    fi
    [ -L "$LINK" ] && echo "lien enabled : présent" || echo "lien enabled : absent"
}

case "${1:-}" in
    apply)
        do_apply "${2:-}"; rc=$?
        [ $rc -eq 10 ] && restart_gui
        exit $rc ;;
    remove) do_remove ;;
    status) do_status ;;
    *) echo "usage : $0 apply [force] | remove | status"; exit 1 ;;
esac
