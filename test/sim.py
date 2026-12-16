# -*- coding: utf-8 -*-
"""Simulation hors ligne de vdrop_core : installation 3 MPPT + Multi + courant non mesuré
(type Whispergen) sur busbar, batterie 48 V. Échantillonnage asynchrone des appareils,
quantification 10 mV, offsets et erreurs de gain. Dégradations injectées.

usage : python3 test/sim.py [jours]
"""
import math
import random
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from vdrop_core import Segment, Monitor, STATE_TEXT

random.seed(1)
DAYS = float(sys.argv[1]) if len(sys.argv) > 1 else 5.0
DT = 0.5                     # pas de simulation physique (s)
POLL = 1.0                   # période de lecture D-Bus du service

R_TRUE = {"mppt1": 1.5e-3, "mppt2": 2.0e-3, "mppt3": 2.5e-3, "multi": 1.2e-3, "common": 1.8e-3}
FAULTS = [  # (jour, nom, +ΔR)
    (3.5, "mppt2", 3.0e-3),
    (4.5, "common", 2.0e-3),
]
REF_AT_DAY = 2.0
SIGN_MULTI = float(os.environ.get("SIGN_MULTI", "1"))   # -1 : signe faux (test diagnostic)
if os.environ.get("NOFAULT"):
    FAULTS = []

OFFS = {"mppt1": 0.030, "mppt2": -0.040, "mppt3": 0.020, "multi": -0.060, "bat": 0.010}
GAIN = {"mppt1": 0.001, "mppt2": -0.0008, "mppt3": 0.0005, "multi": 0.0012, "bat": -0.0005}
PERIOD = {"mppt1": 1.0, "mppt2": 1.0, "mppt3": 1.0, "multi": 2.0, "bat": 1.0}
PHASE = {k: random.uniform(0, PERIOD[k]) for k in PERIOD}
NOISE = 0.004
Q = 0.01

names = ["mppt1", "mppt2", "mppt3", "multi"]
nodes = [Segment(n, "branch", 35, 3.0, 4, 0.1e-3, 0.0, 60 if n.startswith("mppt") else 120) for n in names]
common = Segment("common", "common", 70, 3.0, 6, 0.1e-3, 0.5e-3, 150)
mon = Monitor(nodes, common)
print("R prior (mΩ) :", ["%.2f" % (s.r_prior * 1e3) for s in nodes + [common]])
print("R vraies (mΩ):", ["%.2f" % (R_TRUE[n] * 1e3) for n in names + ["common"]])

def pv_shape(t):
    h = (t % 86400) / 3600.0
    if h < 8 or h > 17:
        return 0.0
    return math.sin(math.pi * (h - 8) / 9.0) ** 1.5

cloud = 1.0
load = -8.0
load_until = 0.0
wg = 0.0
soc = 0.6
held = {k: None for k in PERIOD}
next_upd = {k: PHASE[k] for k in PERIOD}
next_poll = 0.0
r = dict(R_TRUE)
fault_i = 0
ref_done = False
log_every = 3600 * 6
next_log = log_every
states_seen = {}
first_detect = {}

t = 0.0
T = DAYS * 86400
while t < T:
    while fault_i < len(FAULTS) and t >= FAULTS[fault_i][0] * 86400:
        _, n, dr = FAULTS[fault_i]
        r[n] += dr
        print("t=%.2f j : défaut injecté %s +%.1f mΩ" % (t / 86400, n, dr * 1e3))
        fault_i += 1
    # physique
    if random.random() < DT / 120:
        cloud = min(1.0, max(0.15, cloud + random.gauss(0, 0.35)))
    pv = pv_shape(t) * cloud
    i_m = [62 * pv, 41 * pv, 50 * pv]
    i_m = [max(0.0, x * (1 + random.gauss(0, 0.01))) for x in i_m]
    if t >= load_until:
        load = -random.choice([5, 8, 12, 25, 40, 70, 95])
        load_until = t + random.uniform(60, 1200)
    h = (t % 86400) / 3600.0
    wg = 18.0 if (19 <= h < 23) else 0.0
    i_multi = load + random.gauss(0, 0.3)
    i_b = sum(i_m) + i_multi + wg
    soc = min(1.0, max(0.1, soc + i_b * DT / 3600 / 300))
    v_bat = 51.0 + 3.0 * (soc - 0.5) + 0.004 * i_b
    v_true = {"bat": v_bat}
    for n, i in zip(names, i_m + [i_multi]):  # noqa
        v_true[n] = v_bat + r[n] * i + r["common"] * i_b
    i_true = {"mppt1": i_m[0], "mppt2": i_m[1], "mppt3": i_m[2], "multi": i_multi * SIGN_MULTI, "bat": i_b}
    # échantillonnage appareils (maintien)
    for k in PERIOD:
        if t >= next_upd[k]:
            v = v_true[k] * (1 + GAIN[k]) + OFFS[k] + random.gauss(0, NOISE)
            held[k] = (round(v / Q) * Q, round(i_true[k] * 10) / 10)
            next_upd[k] += PERIOD[k]
    # lecture service
    if t >= next_poll:
        next_poll += POLL
        if all(held[k] is not None for k in held):
            vb, ib = held["bat"]
            o = mon.step(t, vb, ib, [held[n] for n in names])
            if not ref_done and t >= REF_AT_DAY * 86400:
                mon.set_reference()
                ref_done = True
                print("t=%.2f j : référence mémorisée %s" % (t / 86400, ["%.2f" % (x * 1e3) for x in mon.r_ref]))
            for j, s in enumerate(o["seg"]):
                if states_seen.get(s["name"]) != s["state"]:
                    states_seen[s["name"]] = s["state"]
                    print("t=%.3f j : %-6s -> %-14s (slow Δ%+.2f, fast Δ%+.2f±%.2f mΩ, Pfast %.1f W)" % (
                        t / 86400, s["name"], STATE_TEXT[s["state"]], s["dr"] * 1e3, s["dr_fast"] * 1e3,
                        s["dr_fast_std"] * 1e3, s["p_fast"]))
            if t >= next_log:
                next_log += log_every
                print("t=%.2f j  acc=%d%%  sigma=%.1f mV fast=%s | " % (t / 86400, 100 * o["accepted"] / max(1, o["total"]), o["sigma_mv"], o["fast_active"]) +
                      " ".join("%s %.2f±%.2f(fast%+.2f slow%+.2f P%.1fW)" % (s["name"], s["r"] * 1e3, s["r_std"] * 1e3, s["dr_fast"] * 1e3,
                               (s["dr"] * 1e3) if s["dr"] == s["dr"] else float('nan'),
                               s["p_nom"] if s["p_nom"] == s["p_nom"] else float('nan')) for s in o["seg"]))
    t += DT

print("\nFin. R vraies finales (mΩ):", {n: round(v * 1e3, 2) for n, v in r.items()})
