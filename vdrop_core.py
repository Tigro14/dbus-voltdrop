# -*- coding: utf-8 -*-
"""
vdrop_core : estimation des résistances de liaison DC à partir des tensions
remontées par les appareils (MPPT, onduleur/chargeur) et par le BMS.

Topologie (étoile) :

    appareil k --[ R_k branche ]--+
                                  | busbar
    appareil j --[ R_j branche ]--+--[ R_c commun ]-- batterie (BMS)

Courants orientés positifs VERS la batterie (I_k du côté appareil, I_b = courant BMS,
positif en charge). Pour chaque nœud k :

    d_k = V_k - V_b = c_k + R_k * I_k + R_c * I_b  (+ g_k * (V_b - V_nom) en option)

c_k absorbe l'offset de calibration (V_k et V_b) ; la pente donne la résistance.
Les inconnues de tous les nœuds sont estimées ensemble par moindres carrés à oubli
exponentiel (constante tau), avec un prior faible (R attendue = rho*L/S + jonctions).

Pas de numpy (absent de Venus OS) : système de petite taille, Cholesky en Python pur.
Compatible Python 3.8+.
"""

import math

RHO_CU = 0.0172e-6     # Ω·m (Ω·mm²/m * 1e-6 m²/mm²) à 20 °C
ALPHA_CU = 0.00393     # 1/K

ST_LEARN, ST_OK, ST_WARN, ST_ALARM, ST_INCOH = 0, 1, 2, 3, 4
STATE_TEXT = {
    ST_LEARN: "apprentissage",
    ST_OK: "OK",
    ST_WARN: "avertissement",
    ST_ALARM: "ALARME",
    ST_INCOH: "incohérent (signe/topologie ?)",
}


def r_expected(section_mm2, length_m, joints, r_joint, r_extra):
    """Résistance attendue d'un tronçon (Ω). length_m = longueur totale parcourue
    par le courant (aller + retour si le négatif est dans le même tronçon)."""
    r = 0.0
    if section_mm2 > 0 and length_m > 0:
        r += RHO_CU * length_m / (section_mm2 * 1e-6)
    return r + joints * r_joint + r_extra


class Segment(object):
    def __init__(self, name, kind, section_mm2, length_m, joints, r_joint, r_extra, i_nom):
        self.name = name
        self.kind = kind                    # 'branch' | 'common'
        self.section = float(section_mm2)
        self.length = float(length_m)
        self.joints = int(joints)
        self.r_joint = float(r_joint)
        self.r_extra = float(r_extra)
        self.i_nom = float(i_nom)
        self.r_prior = r_expected(self.section, self.length, self.joints, self.r_joint, self.r_extra)


def _cholesky_solve(a, b):
    """Résout a x = b (a symétrique définie positive). Retourne (x, a_inv_diag)."""
    n = len(b)
    l = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i + 1):
            s = a[i][j]
            for k in range(j):
                s -= l[i][k] * l[j][k]
            if i == j:
                if s <= 0.0:
                    raise ValueError("matrice non définie positive")
                l[i][i] = math.sqrt(s)
            else:
                l[i][j] = s / l[j][j]
    # x
    y = [0.0] * n
    for i in range(n):
        s = b[i]
        for k in range(i):
            s -= l[i][k] * y[k]
        y[i] = s / l[i][i]
    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        s = y[i]
        for k in range(i + 1, n):
            s -= l[k][i] * x[k]
        x[i] = s / l[i][i]
    # diag(a^-1) = somme des carrés des colonnes de L^-1
    linv = [[0.0] * n for _ in range(n)]
    for j in range(n):
        linv[j][j] = 1.0 / l[j][j]
        for i in range(j + 1, n):
            s = 0.0
            for k in range(j, i):
                s -= l[i][k] * linv[k][j]
            linv[i][j] = s / l[i][i]
    diag = [sum(linv[i][j] ** 2 for i in range(n)) for j in range(n)]
    return x, diag


def _rss_sigma2(a, b, yy, wsum, theta):
    """Variance résiduelle pondérée pour theta : (Σwy² - 2θ·b + θᵀAθ) / Σw."""
    if wsum <= 0:
        return 0.0
    n = len(b)
    rss = yy
    for i in range(n):
        rss -= 2.0 * theta[i] * b[i]
        ai = a[i]
        s = 0.0
        for j in range(n):
            s += ai[j] * theta[j]
        rss += theta[i] * s
    return max(rss, 0.0) / wsum


SIGMA_NODATA = 0.05   # V : sigma prudente tant que les données ne suffisent pas


def _ls_sigma2(a, b, yy, wsum, ridge, w_now):
    """sigma² mesurée sur l'ajustement moindres carrés quasi non régularisé (ridge
    minime) : évite la boucle prior fort -> résidus forts -> sigma fort -> prior fort.
    Correction des degrés de liberté : RSS / (Σw - p·w_now)."""
    n = len(b)
    dof_w = wsum - 2.0 * n * w_now
    if dof_w <= 0:
        return SIGMA_NODATA ** 2
    aa = [list(row) for row in a]
    for i in range(n):
        aa[i][i] += ridge[i]
    try:
        th, _ = _cholesky_solve(aa, list(b))
    except ValueError:
        return SIGMA_NODATA ** 2
    return _rss_sigma2(a, b, yy, wsum, th) * wsum / dof_w


class Estimator(object):
    """Moindres carrés joints à oubli exponentiel, structure creuse exploitée.

    Paramètres : [c_0..c_{N-1}, R_0..R_{N-1}, R_c, (g_0..g_{N-1})]
    Accumulation pondérée par w = exp(t/tau) (renormalisée), pour éviter de
    multiplier toute la matrice à chaque échantillon.
    """

    def __init__(self, n_nodes, r_priors, r_common_prior, tau_s,
                 prior_sigma_r=2e-3, prior_sigma_c=0.2, prior_sigma_g=0.02,
                 gain_term=False, v_nom=52.0):
        self.n = n_nodes
        self.gain = bool(gain_term)
        self.v_nom = float(v_nom)
        self.tau = float(tau_s)
        self.np = 2 * n_nodes + 1 + (n_nodes if self.gain else 0)
        self.prior = [0.0] * n_nodes + list(r_priors) + [r_common_prior] + \
                     ([0.0] * n_nodes if self.gain else [])
        self.prior_w = [1.0 / prior_sigma_c ** 2] * n_nodes + \
                       [1.0 / prior_sigma_r ** 2] * (n_nodes + 1) + \
                       ([1.0 / prior_sigma_g ** 2] * n_nodes if self.gain else [])
        self.reset()

    def reset(self):
        n = self.np
        self.a = [[0.0] * n for _ in range(n)]
        self.b = [0.0] * n
        self.w = 1.0          # poids courant (croît avec le temps)
        self.t = 0.0          # temps cumulé des échantillons acceptés (s)
        self.n_samples = 0
        self.yy = 0.0         # Σ w y² (RSS exacte via les équations normales)
        self.wsum = 0.0       # Σ w
        self.theta = list(self.prior)
        self.std = [float('nan')] * n

    def _idx(self, k):
        i = [k, self.n + k, 2 * self.n]
        if self.gain:
            i.append(2 * self.n + 1 + k)
        return i

    def add(self, dt, d, i_node, i_bat, v_bat, tf=1.0):
        """Ajoute un instantané. d[k] = V_k - V_b (None si absent), i_node[k],
        i_bat, v_bat ; tf = facteur thermique (1 + alpha (T-20)) appliqué aux
        colonnes de résistance -> les R estimées sont ramenées à 20 °C."""
        self.t += dt
        self.w *= math.exp(dt / self.tau)
        w = self.w
        for k in range(self.n):
            if d[k] is None:
                continue
            idx = self._idx(k)
            x = [1.0, i_node[k] * tf, i_bat * tf]
            if self.gain:
                x.append(v_bat - self.v_nom)
            y = d[k]
            for p, ip in enumerate(idx):
                wx = w * x[p]
                self.b[ip] += wx * y
                row = self.a[ip]
                for q, iq in enumerate(idx):
                    row[iq] += wx * x[q]
            self.yy += w * y * y
            self.wsum += w
        self.n_samples += 1
        if self.w > 1e12:
            self._rescale(1.0 / self.w)

    def _rescale(self, f):
        for row in self.a:
            for j in range(len(row)):
                row[j] *= f
        for j in range(len(self.b)):
            self.b[j] *= f
        self.yy *= f
        self.wsum *= f
        self.w *= f

    def solve(self, sigma_floor=0.003, inflate=1.0):
        """Met à jour theta et std. Le poids des données est ramené à 'nombre
        effectif d'échantillons' (division par w), le prior s'y ajoute."""
        n = self.np
        inv_w = 1.0 / self.w
        # ridge minime à l'échelle des données (A en unités "w"), 1e-6 du prior à sigma=1 mV
        ridge = [self.prior_w[i] * self.w * 1e-6 * 1e-6 for i in range(n)]
        sigma2 = max(_ls_sigma2(self.a, self.b, self.yy, self.wsum, ridge, self.w), sigma_floor ** 2)
        # données pondérées par 1/sigma²
        a = [[self.a[i][j] * inv_w / sigma2 for j in range(n)] for i in range(n)]
        b = [self.b[i] * inv_w / sigma2 for i in range(n)]
        for i in range(n):
            a[i][i] += self.prior_w[i]
            b[i] += self.prior_w[i] * self.prior[i]
        try:
            x, diag = _cholesky_solve(a, b)
        except ValueError:
            return False
        self.theta = x
        self.std = [math.sqrt(max(v, 0.0)) * inflate for v in diag]
        self.sigma = math.sqrt(sigma2)
        return True

    def predict(self, k, i_node, i_bat, v_bat, tf=1.0, r_override=None, rc_override=None):
        th = self.theta
        rk = th[self.n + k] if r_override is None else r_override
        rc = th[2 * self.n] if rc_override is None else rc_override
        y = th[k] + rk * i_node * tf + rc * i_bat * tf
        if self.gain:
            y += th[2 * self.n + 1 + k] * (v_bat - self.v_nom)
        return y

    # persistance
    def to_state(self):
        f = 1.0 / self.w
        return {
            "np": self.np, "t": self.t, "n_samples": self.n_samples,
            "a": [[v * f for v in row] for row in self.a],
            "b": [v * f for v in self.b],
            "yy": self.yy * f, "wsum": self.wsum * f, "theta": self.theta,
        }

    def from_state(self, st):
        if not st or st.get("np") != self.np:
            return False
        self.a = [list(map(float, row)) for row in st["a"]]
        self.b = list(map(float, st["b"]))
        self.yy = float(st.get("yy", 0.0))
        th = st.get("theta")
        if th and len(th) == self.np:
            self.theta = [float(v) for v in th]
        self.wsum = float(st["wsum"])
        self.t = float(st["t"])
        self.n_samples = int(st["n_samples"])
        self.w = 1.0
        self.solve()
        return True


class FastEstimator(object):
    """Estimation rapide des écarts ΔR (par rapport à la référence) sur les résidus
    r_k = d_k - modèle(réf) = ΔR_k * I_k + ΔR_c * I_b. Oubli court (tau ~ 20 min),
    prior 0 : un tronçon non excité reste à 0 (pas de fausse alerte)."""

    def __init__(self, n_nodes, tau_s, prior_sigma_r=3e-3):
        self.n = n_nodes
        self.np = n_nodes + 1
        self.tau = float(tau_s)
        self.prior_w = 1.0 / prior_sigma_r ** 2
        self.reset()

    def reset(self):
        n = self.np
        self.a = [[0.0] * n for _ in range(n)]
        self.b = [0.0] * n
        self.w = 1.0
        self.yy = 0.0
        self.wsum = 0.0
        self.theta = [0.0] * n
        self.std = [float('nan')] * n
        self.sigma = float('nan')

    def add(self, dt, resid, i_node, i_bat, tf=1.0):
        self.w *= math.exp(dt / self.tau)
        w = self.w
        for k in range(self.n):
            if resid[k] is None:
                continue
            idx = (k, self.n)
            x = (i_node[k] * tf, i_bat * tf)
            y = resid[k]
            for p in range(2):
                wx = w * x[p]
                self.b[idx[p]] += wx * y
                for q in range(2):
                    self.a[idx[p]][idx[q]] += wx * x[q]
            self.yy += w * y * y
            self.wsum += w
        if self.w > 1e12:
            f = 1.0 / self.w
            for row in self.a:
                for j in range(len(row)):
                    row[j] *= f
            self.b = [v * f for v in self.b]
            self.yy *= f
            self.wsum *= f
            self.w = 1.0

    def solve(self, sigma_floor, inflate):
        n = self.np
        inv_w = 1.0 / self.w
        ridge = [self.prior_w * self.w * 1e-12] * n
        sigma2 = max(_ls_sigma2(self.a, self.b, self.yy, self.wsum, ridge, self.w), sigma_floor ** 2)
        a = [[self.a[i][j] * inv_w / sigma2 for j in range(n)] for i in range(n)]
        b = [self.b[i] * inv_w / sigma2 for i in range(n)]
        for i in range(n):
            a[i][i] += self.prior_w
        try:
            x, diag = _cholesky_solve(a, b)
        except ValueError:
            return False
        self.theta = x
        self.std = [math.sqrt(max(v, 0.0)) * inflate for v in diag]
        self.sigma = math.sqrt(sigma2)
        return True


class Monitor(object):
    """Filtre de stabilité + estimateur + diagnostics, indépendant de D-Bus.

    nodes : liste de Segment (kind 'branch'), common : Segment (kind 'common').
    p : dict de paramètres (voir DEFAULTS).
    """

    DEFAULTS = {
        "tau_h": 24.0,            # constante d'oubli de l'estimateur
        "stab_n": 3,              # nb d'instantanés consécutifs stables requis
        "stab_abs": 2.0,          # A : variation max entre instantanés
        "stab_rel": 0.05,         # ou fraction du courant
        "i_min_excite": 5.0,      # A : |I| min pour compter l'excitation
        "prior_sigma_mohm": 2.0,  # écart-type du prior sur R (mΩ)
        "sigma_floor_mv": 3.0,    # plancher bruit de mesure (mV)
        "sigma_inflate": 5.0,     # corrélation temporelle des échantillons
        "k_sigma": 3.0,           # significativité de ΔR
        "std_max_mohm": 0.5,      # au-delà : estimation indéterminée
        "p_warn": 5.0,            # W : excès de dissipation (à I_nom) -> avertissement
        "p_alarm": 15.0,          # W : -> alarme (à I_nom ou au courant réel)
        "fast_tau_s": 1200.0,     # oubli de l'estimateur rapide (ΔR / référence)
        "fast_std_max_mohm": 1.0, # au-delà : ΔR rapide indéterminé
        "fast_prior_mohm": 3.0,   # prior (centré sur 0) de l'estimateur rapide
        "offset_std_max_mv": 5.0, # sans référence : estimateur rapide actif une fois offsets convergés
        "noref_p_factor": 3.0,    # sans référence (prior config) : seuils P multipliés
        "sigma_warn_ratio": 3.0,  # sigma > ratio x sigma_ref (référence) -> avertissement global
        "irms_tau_s": 3600.0,     # courant efficace glissant (P réelle)
        "gain_term": False,
        "v_nom": 52.0,
        "solve_every_s": 10.0,
    }

    def __init__(self, nodes, common, params=None):
        self.p = dict(self.DEFAULTS)
        if params:
            self.p.update(params)
        self.nodes = nodes
        self.common = common
        self.n = len(nodes)
        self.segments = list(nodes) + [common]
        self.est = Estimator(
            self.n, [s.r_prior for s in nodes], common.r_prior, self.p["tau_h"] * 3600.0,
            prior_sigma_r=self.p["prior_sigma_mohm"] * 1e-3,
            gain_term=self.p["gain_term"], v_nom=self.p["v_nom"])
        self.r_ref = [None] * (self.n + 1)
        self.hist = []
        self.last_t = None
        self.last_solve = None
        self.irms2 = [0.0] * (self.n + 1)
        self.excite = [0.0] * (self.n + 1)      # temps (s) passé avec |I| > i_min
        self.fast = FastEstimator(self.n, self.p["fast_tau_s"], self.p["fast_prior_mohm"] * 1e-3)
        self.irms2_fast = [0.0] * (self.n + 1)
        self.resid = [None] * self.n
        self.latch = [None] * (self.n + 1)     # pire état atteint, jusqu'à acquittement
        self.ref_theta = None                  # modèle complet figé à la référence
        self.sigma_ref = None
        self.fast_enabled = False
        self.model_latch = False               # avertissement global (sigma) mémorisé
        self.accepted = 0
        self.total = 0
        self.out = None
        self._init_out()

    def _init_out(self):
        self.out = {
            "status": ST_LEARN, "alarm": 0, "accepted": 0, "total": 0,
            "sigma_mv": float('nan'), "has_ref": False, "fast_active": False,
            "sigma_ref_mv": float('nan'), "model_warn": False,
            "seg": [dict(v=None, i=None, dv=None, r=float('nan'), r_std=float('nan'),
                         r_ref=s.r_prior, r_prior=s.r_prior, dr=float('nan'),
                         p_act=float('nan'), p_nom=float('nan'), resid=float('nan'),
                         dr_fast=float('nan'), dr_fast_std=float('nan'), p_fast=float('nan'),
                         excite_h=0.0, state=ST_LEARN, i_nom=s.i_nom, name=s.name,
                         kind=s.kind, state_now=ST_LEARN, latched=None) for s in self.segments],
            "vb": None, "ib": None,
        }

    # --- références
    def set_reference(self):
        """Fige le modèle courant (offsets, R, gains, sigma) comme référence.
        Les états mémorisés sont effacés (nouvelle base)."""
        th = self.est.theta
        self.r_ref = [th[self.n + k] for k in range(self.n)] + [th[2 * self.n]]
        self.ref_theta = list(th)
        self.sigma_ref = getattr(self.est, "sigma", None)
        self.fast.reset()
        self.fast_enabled = True
        self.ack()

    def clear_reference(self):
        self.r_ref = [None] * (self.n + 1)
        self.ref_theta = None
        self.sigma_ref = None
        self.fast.reset()
        self.fast_enabled = False
        self.ack()

    def ack(self):
        """Acquittement : efface les états mémorisés (ils réapparaissent si le défaut persiste)."""
        self.latch = [None] * (self.n + 1)
        self.model_latch = False

    def reset(self):
        self.est.reset()
        self.hist = []
        self.irms2 = [0.0] * (self.n + 1)
        self.excite = [0.0] * (self.n + 1)
        self.fast.reset()
        self.fast_enabled = self.ref_theta is not None
        self.irms2_fast = [0.0] * (self.n + 1)
        self.resid = [None] * self.n
        self.accepted = self.total = 0

    def ref_value(self, j):
        return self.r_ref[j] if self.r_ref[j] is not None else self.segments[j].r_prior

    # --- pas principal
    def step(self, t, vb, ib, node_vi, temp_c=None):
        """t (s, monotone), vb/ib batterie, node_vi = liste de (v, i) ou None."""
        dt = 1.0 if self.last_t is None else max(0.0, min(t - self.last_t, 10.0))
        self.last_t = t
        self.total += 1
        o = self.out
        o["vb"], o["ib"] = vb, ib
        for k in range(self.n):
            vi = node_vi[k]
            s = o["seg"][k]
            s["v"], s["i"] = (vi if vi is not None else (None, None))
            s["dv"] = (vi[0] - vb) if (vi is not None and vb is not None) else None
        o["seg"][self.n]["i"] = ib
        o["seg"][self.n]["v"] = vb

        if vb is None or ib is None:
            self.hist = []
            self._finish(t)
            return o

        # fenêtre CENTRÉE : l'instantané du milieu n'est retenu que si les courants sont
        # stables avant ET après lui (évite la course lecture tension / lecture courant).
        currents = [ib] + [vi[1] if vi is not None else None for vi in node_vi]
        self.hist.append((currents, dt, vb, ib, list(node_vi), temp_c))
        if len(self.hist) > self.p["stab_n"]:
            self.hist.pop(0)

        if self._stable():
            _, dt_m, vb_m, ib_m, nvi_m, temp_m = self.hist[len(self.hist) // 2]
            self._accept(dt_m, vb_m, ib_m, nvi_m, temp_m)
        if self.last_solve is None or t - self.last_solve >= self.p["solve_every_s"]:
            self.est.solve(self.p["sigma_floor_mv"] * 1e-3, self.p["sigma_inflate"])
            if self.out["fast_active"]:
                self.fast.solve(self.p["sigma_floor_mv"] * 1e-3, self.p["sigma_inflate"])
            self.last_solve = t
        self._finish(t)
        return o

    def _accept(self, dt, vb, ib, node_vi, temp_c):
        tf = 1.0 + ALPHA_CU * (temp_c - 20.0) if temp_c is not None else 1.0
        d = [(node_vi[k][0] - vb) if node_vi[k] is not None else None for k in range(self.n)]
        inode = [node_vi[k][1] if node_vi[k] is not None else 0.0 for k in range(self.n)]
        self.est.add(dt, d, inode, ib, vb, tf)
        self.accepted += 1
        a_i = math.exp(-dt / self.p["irms_tau_s"])
        a_f = math.exp(-dt / self.p["fast_tau_s"])
        segs_i = inode + [ib]
        for j in range(self.n + 1):
            self.irms2[j] = a_i * self.irms2[j] + (1 - a_i) * segs_i[j] ** 2
            self.irms2_fast[j] = a_f * self.irms2_fast[j] + (1 - a_f) * segs_i[j] ** 2
            if abs(segs_i[j]) >= self.p["i_min_excite"]:
                self.excite[j] += dt
        if not self.fast_enabled and self._offsets_converged():
            self.fast_enabled = True       # sans référence : une fois, jusqu'au reset
        if self.fast_enabled:
            for k in range(self.n):
                if d[k] is None:
                    self.resid[k] = None
                    continue
                self.resid[k] = d[k] - self._predict_ref(k, inode[k], ib, vb, tf)
            self.fast.add(dt, self.resid, inode, ib, tf)
            self.out["fast_active"] = True

    def _predict_ref(self, k, i_node, i_bat, v_bat, tf):
        """Modèle de référence : figé à la référence, sinon offsets courants + R prior."""
        th = self.ref_theta if self.ref_theta is not None else self.est.theta
        n = self.n
        y = th[k] + self.ref_value(k) * i_node * tf + self.ref_value(n) * i_bat * tf
        if self.est.gain:
            y += th[2 * n + 1 + k] * (v_bat - self.est.v_nom)
        return y

    def _offsets_converged(self):
        lim = self.p["offset_std_max_mv"] * 1e-3
        st = self.est.std[:self.n]
        return all((not math.isnan(v)) and v < lim for v in st)

    def _stable(self):
        if len(self.hist) < self.p["stab_n"]:
            return False
        first = self.hist[0][0]
        for snap in (h[0] for h in self.hist[1:]):
            for a, b in zip(first, snap):
                if (a is None) != (b is None):
                    return False
                if a is None:
                    continue
                if abs(a - b) > max(self.p["stab_abs"], self.p["stab_rel"] * abs(a)):
                    return False
        return True

    def _finish(self, t):
        o = self.out
        p = self.p
        est = self.est
        o["accepted"], o["total"] = self.accepted, self.total
        o["sigma_mv"] = getattr(est, "sigma", float('nan')) * 1e3
        o["has_ref"] = self.ref_theta is not None
        fac = 1.0 if o["has_ref"] else p["noref_p_factor"]
        p_warn, p_alarm = p["p_warn"] * fac, p["p_alarm"] * fac
        o["sigma_ref_mv"] = self.sigma_ref * 1e3 if self.sigma_ref else float('nan')
        if self.sigma_ref and est.n_samples and getattr(est, "sigma", 0) > p["sigma_warn_ratio"] * self.sigma_ref:
            self.model_latch = True
        o["model_warn"] = self.model_latch
        worst = ST_OK
        any_learn = False
        for j in range(self.n + 1):
            s = o["seg"][j]
            pi = self.n + j if j < self.n else 2 * self.n
            r = est.theta[pi]
            rs = est.std[pi]
            ref = self.ref_value(j)
            s["r"], s["r_std"], s["r_ref"] = r, rs, ref
            s["excite_h"] = self.excite[j] / 3600.0
            if math.isnan(rs) or rs > p["std_max_mohm"] * 1e-3:
                s["dr"] = s["p_act"] = s["p_nom"] = float('nan')
                state = ST_LEARN
            else:
                dr = r - ref
                s["dr"] = dr
                s["p_act"] = max(dr, 0.0) * self.irms2[j]
                s["p_nom"] = max(dr, 0.0) * s["i_nom"] ** 2
                signif = dr > p["k_sigma"] * rs
                if r < -p["k_sigma"] * rs:
                    state = ST_INCOH
                elif signif and (s["p_nom"] >= p_alarm or s["p_act"] >= p_alarm):
                    state = ST_ALARM
                elif signif and s["p_nom"] >= p_warn:
                    state = ST_WARN
                else:
                    state = ST_OK
            # estimateur rapide (ΔR par rapport à la référence)
            if j < self.n:
                s["resid"] = self.resid[j] if self.resid[j] is not None else float('nan')
            fs = self.fast.std[j]
            if self.out["fast_active"] and not math.isnan(fs) and fs <= p["fast_std_max_mohm"] * 1e-3:
                fdr = self.fast.theta[j]
                s["dr_fast"], s["dr_fast_std"] = fdr, fs
                s["p_fast"] = max(fdr, 0.0) * max(s["i_nom"] ** 2, self.irms2_fast[j])
                if fdr > p["k_sigma"] * fs and state != ST_INCOH:
                    if s["p_fast"] >= p_alarm:
                        state = ST_ALARM
                    elif s["p_fast"] >= p_warn and state in (ST_OK, ST_LEARN):
                        state = ST_WARN
            else:
                s["dr_fast"] = s["dr_fast_std"] = s["p_fast"] = float('nan')
            s["state_now"] = state
            if state in (ST_WARN, ST_ALARM, ST_INCOH):
                self.latch[j] = state if self.latch[j] is None else _worse(self.latch[j], state)
            s["latched"] = self.latch[j]
            if self.latch[j] is not None:
                state = _worse(state, self.latch[j]) if state not in (ST_OK, ST_LEARN) else self.latch[j]
            s["state"] = state
            if state == ST_LEARN:
                any_learn = True
            else:
                worst = _worse(worst, state)
        if worst == ST_OK and any_learn:
            worst = ST_LEARN
        if self.model_latch and worst in (ST_OK, ST_LEARN):
            worst = ST_WARN
        o["status"] = worst
        o["alarm"] = 2 if worst == ST_ALARM else (1 if worst in (ST_WARN, ST_INCOH) else 0)

    # --- persistance
    def to_state(self):
        return {"est": self.est.to_state(), "r_ref": self.r_ref, "latch": self.latch,
                "ref_theta": self.ref_theta, "sigma_ref": self.sigma_ref,
                "fast_enabled": self.fast_enabled, "model_latch": self.model_latch,
                "excite": self.excite, "irms2": self.irms2,
                "names": [s.name for s in self.segments]}

    def from_state(self, st):
        if not st or st.get("names") != [s.name for s in self.segments]:
            return False
        ok = self.est.from_state(st.get("est"))
        rr = st.get("r_ref")
        if rr and len(rr) == self.n + 1:
            self.r_ref = rr
        rt = st.get("ref_theta")
        if rt and len(rt) == self.est.np:
            self.ref_theta = [float(v) for v in rt]
            self.sigma_ref = st.get("sigma_ref")
        self.fast_enabled = bool(st.get("fast_enabled", self.ref_theta is not None))
        self.model_latch = bool(st.get("model_latch", False))
        la = st.get("latch")
        if la and len(la) == self.n + 1:
            self.latch = la
        ex = st.get("excite")
        if ex and len(ex) == self.n + 1:
            self.excite = [float(v) for v in ex]
        ir = st.get("irms2")
        if ir and len(ir) == self.n + 1:
            self.irms2 = [float(v) for v in ir]
        return ok


def _worse(a, b):
    order = {ST_OK: 0, ST_LEARN: 0, ST_WARN: 1, ST_INCOH: 1, ST_ALARM: 2}
    return a if order[a] >= order[b] else b
