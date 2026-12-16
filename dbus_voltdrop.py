#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
dbus-voltdrop : surveillance des chutes de tension DC (prévention points chauds).

Lit sur D-Bus la tension/courant de chaque appareil (MPPT, onduleur/chargeur…) et
de la batterie (BMS), estime la résistance de chaque branche et du tronçon commun
(voir vdrop_core.py), publie le tout sur com.victronenergy.voltdrop.dc.

  python3 dbus_voltdrop.py            service
  python3 dbus_voltdrop.py --scan     liste les appareils D-Bus utilisables
                                      (sections [node:...] prêtes à copier)
"""

import configparser
import json
import logging
import os
import signal
import sys
import time

sys.path.insert(1, '/opt/victronenergy/dbus-systemcalc-py/ext/velib_python')
sys.path.insert(1, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'ext', 'velib_python'))

import dbus                                         # noqa: E402
from gi.repository import GLib                      # noqa: E402
from dbus.mainloop.glib import DBusGMainLoop        # noqa: E402

from vdrop_core import Segment, Monitor, STATE_TEXT  # noqa: E402

VERSION = "1.0"
BASE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(BASE, "config.ini")
SETTINGS = os.path.join(BASE, "settings.json")
SERVICE_NAME = "com.victronenergy.voltdrop.dc"

log = logging.getLogger("voltdrop")


def _bus():
    return dbus.SessionBus() if 'DBUS_SESSION_BUS_ADDRESS' in os.environ else dbus.SystemBus()


def _unwrap(v):
    if isinstance(v, dbus.Array) and len(v) == 0:
        return None          # convention Victron : tableau vide = invalide
    if isinstance(v, (dbus.Double,)):
        return float(v)
    if isinstance(v, (dbus.Int16, dbus.Int32, dbus.Int64, dbus.UInt16, dbus.UInt32, dbus.UInt64, dbus.Byte)):
        return int(v)
    if isinstance(v, dbus.String):
        return str(v)
    return v


class Reader(object):
    """Lecture GetValue de chemins D-Bus, services retrouvés par type + DeviceInstance."""

    def __init__(self, bus):
        self.bus = bus
        self.cache = {}      # (type, instance) -> nom de service
        self.methods = {}    # (service, path) -> méthode GetValue

    def _get(self, service, path, timeout=0.5):
        key = (service, path)
        m = self.methods.get(key)
        if m is None:
            obj = self.bus.get_object(service, path, introspect=False)
            m = obj.get_dbus_method('GetValue', 'com.victronenergy.BusItem')
            self.methods[key] = m
        return _unwrap(m(timeout=timeout))

    def services(self, prefix):
        return [n for n in self.bus.list_names() if str(n).startswith(prefix)]

    def find(self, typ, instance):
        key = (typ, instance)
        svc = self.cache.get(key)
        if svc:
            return svc
        for n in self.services("com.victronenergy.%s." % typ):
            try:
                if self._get(n, "/DeviceInstance") == instance:
                    self.cache[key] = str(n)
                    return str(n)
            except dbus.DBusException:
                continue
        return None

    def value(self, typ, instance, path):
        svc = self.find(typ, instance)
        if not svc:
            return None
        try:
            v = self._get(svc, path)
        except dbus.DBusException:
            # service disparu : on oublie le cache, il sera recherché au prochain tour
            self.cache.pop((typ, instance), None)
            for k in [k for k in self.methods if k[0] == svc]:
                self.methods.pop(k, None)
            return None
        return float(v) if isinstance(v, (int, float)) else None


# ----------------------------------------------------------------------------------------
# configuration

class Node(object):
    def __init__(self, sec, c):
        g = c[sec]
        self.key = sec.split(":", 1)[1]
        self.name = g.get("name", self.key)
        self.typ = g.get("type")
        self.instance = g.getint("instance")
        self.vpath = g.get("voltage_path", "/Dc/0/Voltage")
        self.ipath = g.get("current_path", "/Dc/0/Current")
        self.sign = g.getfloat("sign", 1.0)
        self.segment = _segment(self.name, "branch", g)


def _segment(name, kind, g):
    return Segment(name, kind,
                   g.getfloat("section_mm2", 35.0), g.getfloat("length_m", 2.0),
                   g.getint("joints", 4), g.getfloat("r_joint_mohm", 0.05) * 1e-3,
                   g.getfloat("r_extra_mohm", 0.0) * 1e-3, g.getfloat("i_nom", 50.0))


def load_config(path=CONFIG):
    c = configparser.ConfigParser(inline_comment_prefixes=(";", "#"))
    c.optionxform = str
    if not c.read(path, encoding="utf-8"):
        raise SystemExit("config absente : %s" % path)
    nodes = [Node(s, c) for s in c.sections() if s.startswith("node:")]
    if not nodes:
        raise SystemExit("aucune section [node:...] dans %s" % path)
    b = c["battery"]
    bat = {"typ": b.get("type", "battery"), "instance": b.getint("instance"),
           "vpath": b.get("voltage_path", "/Dc/0/Voltage"),
           "ipath": b.get("current_path", "/Dc/0/Current"), "sign": b.getfloat("sign", 1.0)}
    common = _segment(c["common"].get("name", "Commun"), "common", c["common"])
    params = {}
    if c.has_section("estimator"):
        for k, v in c["estimator"].items():
            if k not in Monitor.DEFAULTS:
                log.warning("paramètre [estimator] inconnu ignoré : %s", k)
                continue
            d = Monitor.DEFAULTS[k]
            if isinstance(d, bool):
                params[k] = c["estimator"].getboolean(k)
            elif isinstance(d, int) and not isinstance(d, bool):
                params[k] = int(v)
            else:
                params[k] = float(v)
    temp = None
    if c.has_section("temperature") and c["temperature"].getboolean("enabled", False):
        t = c["temperature"]
        temp = {"typ": t.get("type", "temperature"), "instance": t.getint("instance"),
                "path": t.get("path", "/Temperature")}
    gen = c["general"] if c.has_section("general") else {}
    general = {
        "device_instance": int(gen.get("device_instance", 60)),
        "period": float(gen.get("period", 1.0)),
        "save_every": float(gen.get("save_every", 600)),
    }
    return general, bat, nodes, common, params, temp


# ----------------------------------------------------------------------------------------

def _num(v):
    """NaN / None -> [] (invalide côté Victron)."""
    if v is None:
        return []
    if isinstance(v, float) and v != v:
        return []
    return v


class VoltDropService(object):
    def __init__(self, bus, general, bat, nodes, common, params, temp):
        from vedbus import VeDbusService
        self.bus = bus
        self.general = general
        self.bat = bat
        self.nodes = nodes
        self.temp = temp
        self.reader = Reader(bus)
        self.mon = Monitor([n.segment for n in nodes], common, params)
        self.t0 = time.monotonic()
        self.last_save = self.t0
        self.last_cmd = ""
        self._load_state()

        try:
            self.svc = VeDbusService(SERVICE_NAME, bus, register=False)
            late_register = True
        except TypeError:          # velib ancien
            self.svc = VeDbusService(SERVICE_NAME, bus)
            late_register = False
        s = self.svc
        s.add_path('/Mgmt/ProcessName', __file__)
        s.add_path('/Mgmt/ProcessVersion', VERSION)
        s.add_path('/Mgmt/Connection', 'D-Bus (MPPT/onduleur/BMS)')
        s.add_path('/DeviceInstance', general["device_instance"])
        s.add_path('/ProductId', 0xFFFF)
        s.add_path('/ProductName', 'Voltage drop monitor')
        s.add_path('/CustomName', 'Chutes de tension')
        s.add_path('/FirmwareVersion', VERSION)
        s.add_path('/HardwareVersion', None)
        s.add_path('/Connected', 1)
        s.add_path('/Status', 0)
        s.add_path('/StatusText', '')
        s.add_path('/Alarms/VoltageDrop', 0)
        s.add_path('/Accepted', [])
        s.add_path('/SigmaMv', [])
        s.add_path('/FastActive', 0)
        s.add_path('/HasRef', 0)
        s.add_path('/SigmaRefMv', [])
        s.add_path('/ModelWarning', 0)
        s.add_path('/Temperature', [])
        s.add_path('/Battery/Voltage', [])
        s.add_path('/Battery/Current', [])
        s.add_path('/Segments/Count', len(self.mon.segments))
        for j, seg in enumerate(self.mon.segments):
            p = '/Segment/%d/' % j
            s.add_path(p + 'Name', seg.name)
            s.add_path(p + 'Kind', seg.kind)
            s.add_path(p + 'Section', seg.section)
            s.add_path(p + 'Length', seg.length)
            s.add_path(p + 'INom', seg.i_nom)
            s.add_path(p + 'RPrior', round(seg.r_prior * 1e3, 4))
            for leaf in ('Voltage', 'Current', 'Dv', 'R', 'RStd', 'RRef', 'DR', 'PNom', 'PAct',
                         'DRFast', 'DRFastStd', 'PFast', 'Resid', 'ExciteH'):
                s.add_path(p + leaf, [])
            s.add_path(p + 'State', 0)
            s.add_path(p + 'StateNow', 0)
            s.add_path(p + 'Latched', -1)
            s.add_path(p + 'StateText', '')
        s.add_path('/Control/Cmd', '', writeable=True, onchangecallback=self._on_cmd)
        s.add_path('/Control/LastCmd', '')
        if late_register:
            s.register()
        log.info("service %s enregistré, %d branches + commun", SERVICE_NAME, len(self.nodes))

    # --- commandes "<seq>:<cmd>:<valeur>"
    def _on_cmd(self, path, value):
        v = str(value)
        if not v:
            return True
        parts = v.split(":")
        cmd = parts[1] if len(parts) >= 2 else parts[0]
        cmd = cmd.strip().lower()
        if cmd == "ref":
            self.mon.set_reference()
            log.info("référence mémorisée : %s mΩ, sigma %.1f mV",
                     [round(r * 1e3, 3) for r in self.mon.r_ref], (self.mon.sigma_ref or 0) * 1e3)
        elif cmd == "clearref":
            self.mon.clear_reference()
            log.info("référence effacée (retour au prior config)")
        elif cmd == "ack":
            self.mon.ack()
            log.info("alertes acquittées")
        elif cmd == "reset":
            self.mon.reset()
            log.info("estimateur réinitialisé")
        else:
            log.warning("commande inconnue : %s", v)
            return False
        self.last_cmd = v
        self.svc['/Control/LastCmd'] = v
        self._save_state()
        GLib.idle_add(self._publish)
        GLib.idle_add(self._clear_cmd)   # une commande identique pourra être renvoyée
        return True

    def _clear_cmd(self):
        self.svc['/Control/Cmd'] = ''
        return False

    # --- persistance
    def _load_state(self):
        try:
            with open(SETTINGS, encoding="utf-8") as f:
                st = json.load(f)
        except (IOError, OSError, ValueError):
            return
        if self.mon.from_state(st.get("monitor")):
            log.info("état restauré (%d échantillons, réf=%s mΩ)", self.mon.est.n_samples,
                     [None if r is None else round(r * 1e3, 3) for r in self.mon.r_ref])
        else:
            log.info("état sauvegardé incompatible avec la config (segments modifiés) : ignoré")

    def _save_state(self):
        tmp = SETTINGS + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"version": VERSION, "saved": time.time(),
                           "monitor": self.mon.to_state()}, f)
            os.replace(tmp, SETTINGS)
        except (IOError, OSError) as e:
            log.error("sauvegarde impossible : %s", e)

    # --- boucle
    def tick(self):
        try:
            self._tick()
        except Exception:                      # le service ne doit pas mourir sur une lecture
            log.exception("erreur dans tick")
        return True

    def _tick(self):
        r = self.reader
        b = self.bat
        vb = r.value(b["typ"], b["instance"], b["vpath"])
        ib = r.value(b["typ"], b["instance"], b["ipath"])
        if ib is not None:
            ib *= b["sign"]
        node_vi = []
        for n in self.nodes:
            v = r.value(n.typ, n.instance, n.vpath)
            i = r.value(n.typ, n.instance, n.ipath)
            node_vi.append((v, i * n.sign) if (v is not None and i is not None) else None)
        temp_c = None
        if self.temp:
            temp_c = r.value(self.temp["typ"], self.temp["instance"], self.temp["path"])
        now = time.monotonic()
        self.mon.step(now - self.t0, vb, ib, node_vi, temp_c)
        self.svc['/Temperature'] = _num(temp_c)
        self._publish()
        if now - self.last_save >= self.general["save_every"]:
            self.last_save = now
            self._save_state()

    def _publish(self):
        o = self.mon.out
        s = self.svc
        s['/Status'] = o["status"]
        s['/StatusText'] = STATE_TEXT[o["status"]] + (" (modèle : sigma anormale)" if o["model_warn"] else "")
        s['/Alarms/VoltageDrop'] = o["alarm"]
        s['/Accepted'] = round(100.0 * o["accepted"] / o["total"], 1) if o["total"] else []
        s['/SigmaMv'] = _num(round(o["sigma_mv"], 2) if o["sigma_mv"] == o["sigma_mv"] else None)
        s['/FastActive'] = 1 if o["fast_active"] else 0
        s['/HasRef'] = 1 if o["has_ref"] else 0
        s['/SigmaRefMv'] = _num(round(o["sigma_ref_mv"], 2) if o["sigma_ref_mv"] == o["sigma_ref_mv"] else None)
        s['/ModelWarning'] = 1 if o["model_warn"] else 0
        s['/Battery/Voltage'] = _num(o["vb"])
        s['/Battery/Current'] = _num(o["ib"])

        def mohm(x):
            return [] if (x is None or x != x) else round(x * 1e3, 4)

        def w(x):
            return [] if (x is None or x != x) else round(x, 2)

        for j, sg in enumerate(o["seg"]):
            p = '/Segment/%d/' % j
            s[p + 'Voltage'] = _num(sg["v"])
            s[p + 'Current'] = _num(sg["i"])
            s[p + 'Dv'] = _num(round(sg["dv"], 4) if sg.get("dv") is not None else None)
            s[p + 'R'] = mohm(sg["r"])
            s[p + 'RStd'] = mohm(sg["r_std"])
            s[p + 'RRef'] = mohm(sg["r_ref"])
            s[p + 'DR'] = mohm(sg["dr"])
            s[p + 'PNom'] = w(sg["p_nom"])
            s[p + 'PAct'] = w(sg["p_act"])
            s[p + 'DRFast'] = mohm(sg["dr_fast"])
            s[p + 'DRFastStd'] = mohm(sg["dr_fast_std"])
            s[p + 'PFast'] = w(sg["p_fast"])
            s[p + 'Resid'] = _num(round(sg["resid"] * 1e3, 2) if (sg["kind"] == "branch" and sg["resid"] == sg["resid"]) else None)
            s[p + 'ExciteH'] = round(sg["excite_h"], 2)
            s[p + 'State'] = sg["state"]
            s[p + 'StateNow'] = sg["state_now"]
            s[p + 'Latched'] = -1 if sg["latched"] is None else sg["latched"]
            s[p + 'StateText'] = STATE_TEXT[sg["state"]]
        return False

    def stop(self):
        self._save_state()


# ----------------------------------------------------------------------------------------

def scan():
    """Liste batteries / MPPT / onduleurs avec instance, tension et courant."""
    bus = _bus()
    rd = Reader(bus)
    for typ in ("battery", "solarcharger", "vebus", "inverter", "multi", "dcsource", "dcload", "alternator"):
        for n in sorted(rd.services("com.victronenergy.%s." % typ)):
            try:
                inst = rd._get(n, "/DeviceInstance")
                name = rd._get(n, "/CustomName") or rd._get(n, "/ProductName")
            except dbus.DBusException:
                continue
            try:
                v = rd._get(n, "/Dc/0/Voltage")
                i = rd._get(n, "/Dc/0/Current")
            except dbus.DBusException:
                v = i = None
            print("; %-45s instance %-4s V=%s I=%s  (%s)" % (n, inst, v, i, name))
            if typ != "battery":
                print("[node:%s%s]\nname = %s\ntype = %s\ninstance = %s\n" % (typ, inst, name, typ, inst))


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    DBusGMainLoop(set_as_default=True)
    if "--scan" in sys.argv:
        scan()
        return
    general, bat, nodes, common, params, temp = load_config()
    bus = _bus()
    srv = VoltDropService(bus, general, bat, nodes, common, params, temp)
    loop = GLib.MainLoop()

    def _quit(*_):
        log.info("arrêt : sauvegarde de l'état")
        srv.stop()
        loop.quit()

    signal.signal(signal.SIGTERM, _quit)
    signal.signal(signal.SIGINT, _quit)
    GLib.timeout_add(int(general["period"] * 1000), srv.tick)
    loop.run()


if __name__ == "__main__":
    main()
