# -*- coding: utf-8 -*-
"""Faux GX : services battery 512, vebus 276, solarcharger 279/280 sur le bus de session,
tensions calculées avec des résistances connues. Courants changés toutes les 3-8 s.
FAULT_AT=<s> : ajoute FAULT_MOHM (défaut 4) sur la branche MPPT 280 après <s> secondes.
usage : python3.12 test/fakegx.py
"""
import os
import random
import sys
import time

sys.path.insert(0, os.environ.get("VELIB", os.path.join(os.path.dirname(__file__), "..", "..", "velib_python")))
import dbus                                    # noqa: E402
from dbus.mainloop.glib import DBusGMainLoop   # noqa: E402
from gi.repository import GLib                 # noqa: E402
from vedbus import VeDbusService               # noqa: E402

DBusGMainLoop(set_as_default=True)
random.seed(2)

R = {"vebus": 1.2e-3, "mppt279": 1.6e-3, "mppt280": 2.2e-3, "common": 1.9e-3}
OFF = {"vebus": -0.05, "mppt279": 0.03, "mppt280": -0.02, "bat": 0.01}
FAULT_AT = float(os.environ.get("FAULT_AT", "0") or 0)
FAULT_MOHM = float(os.environ.get("FAULT_MOHM", "4"))


def mk(name, inst, product):
    s = VeDbusService(name, dbus.SessionBus(private=True), register=False)
    s.add_path('/DeviceInstance', inst)
    s.add_path('/ProductName', product)
    s.add_path('/CustomName', product)
    s.add_path('/Dc/0/Voltage', 52.0)
    s.add_path('/Dc/0/Current', 0.0)
    s.register()
    return s


svc = {
    "bat": mk("com.victronenergy.battery.ttyUSB0", 512, "JK-BMS"),
    "vebus": mk("com.victronenergy.vebus.ttyS3", 276, "MultiPlus-II"),
    "mppt279": mk("com.victronenergy.solarcharger.ttyS5", 279, "SmartSolar 150/60"),
    "mppt280": mk("com.victronenergy.solarcharger.ttyS6", 280, "SmartSolar 150/45"),
}
cur = {"vebus": -10.0, "mppt279": 20.0, "mppt280": 15.0}
nxt = {k: 0.0 for k in cur}
t0 = time.time()
faulted = False


def step():
    global faulted
    t = time.time() - t0
    if FAULT_AT and not faulted and t >= FAULT_AT:
        R["mppt280"] += FAULT_MOHM * 1e-3
        faulted = True
        print("fakegx: défaut +%.1f mΩ sur mppt280 à t=%.0f s" % (FAULT_MOHM, t), flush=True)
    for k in cur:
        if t >= nxt[k]:
            nxt[k] = t + random.uniform(3, 8)
            cur[k] = -random.uniform(2, 90) if k == "vebus" else random.uniform(0, 55)
    wg = 0.0
    ib = sum(cur.values()) + wg
    vb = 52.0 + 0.004 * ib
    for k, i in cur.items():
        v = vb + R[k] * i + R["common"] * ib + OFF[k] + random.gauss(0, 0.004)
        svc[k]['/Dc/0/Voltage'] = round(v, 2)
        svc[k]['/Dc/0/Current'] = round(i, 1)
    svc["bat"]['/Dc/0/Voltage'] = round(vb + OFF["bat"] + random.gauss(0, 0.004), 2)
    svc["bat"]['/Dc/0/Current'] = round(ib, 1)
    return True


GLib.timeout_add(500, step)
print("fakegx prêt", flush=True)
GLib.MainLoop().run()
