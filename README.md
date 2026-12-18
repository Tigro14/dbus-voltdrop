# dbus-voltdrop: DC connection monitoring (hot-spot prevention) for Venus OS

Venus OS service + gui-v2 plugin **VDrop** (Settings > Integrations > UI Plugins > VDrop).

A loose lug, a corroded crimp or a busbar bolt that has lost its torque adds resistance to a
high-current DC connection. That resistance turns into heat at a single point, the connection
degrades further, and it can end in a fire, usually with no visible sign beforehand.

dbus-voltdrop detects this **early and per connection**, with **no added hardware**. It reuses
the voltage and current that the MPPTs, the inverter/charger and the BMS already measure and
publish on D-Bus. From these it estimates the **resistance of every DC link**, compares it with
the healthy installation, and reports the **excess heat in watts** of a link that is degrading.

<!-- Demo video: https://youtu.be/... -->

## How it works

For each device k (currents oriented positive towards the battery):

    U_k − U_bat = c_k + R_k·I_k + R_c·I_bat

- `c_k` absorbs calibration offsets between devices. Only the **slope** (voltage drop versus
  current) is used, never the absolute difference.
- All devices are solved together, so the shared segment `R_c` (busbar → battery) is separated
  from each device branch `R_k`. This works as soon as the currents are not collinear, which
  PV and loads naturally provide.
- **Slow estimator** (24 h memory): absolute R and long-term trend. A weak prior is computed
  from the cable data (ρL/S + joints + extra).
- **Fast estimator** (20 min memory): resistance change ΔR against a frozen **reference**.
  This is what detects a fault within minutes and attributes it to the right link.
- **Centred stability window**: a snapshot is used only if every current is stable before and
  after it. This avoids the race between reading a voltage and reading a current.
- **Alert** = significant ΔR (> 3σ) AND excess heat `P = ΔR·I²` (at the segment's nominal
  current or at the actual current) ≥ 5 W (warning) / 15 W (alarm). The thresholds are ×3
  while no reference is stored.
- **Model check**: if the residual noise exceeds 3× its reference value, the model no longer
  fits (fault or rewiring) → global warning.
- **Latched states** until acknowledged; they come back if the fault persists. A negative
  estimated R → "incohérent" state (wrong current sign or wrong topology).

Prerequisite: each device must publish on D-Bus the voltage **measured at its own terminals**.
With DVCC / Shared Voltage Sense, check that `/Dc/0/Voltage` is not the shared value: at high
current ΔU must not stay at 0.

## Installation

```bash
wget -O /tmp/dbus-voltdrop.tar.gz https://github.com/JuWorkshop/dbus-voltdrop/releases/latest/download/dbus-voltdrop.tar.gz \
  && tar xzf /tmp/dbus-voltdrop.tar.gz -C /data && bash /data/dbus-voltdrop/install.sh
python3 /data/dbus-voltdrop/dbus_voltdrop.py --scan     # devices + [node:...] sections to paste
vi /data/dbus-voltdrop/config.ini                         # topology, sections, lengths, i_nom
svc -t /service/dbus-voltdrop
```

- `install.sh` is re-run at every boot from `/data/rc.local` (non-blocking line). It creates
  `config.ini` from `config.sample.ini` **only if it does not exist**, links the runit service
  and installs the page if the Venus OS version is listed in `GUI_FOR_VENUS` (`plugin.sh`).
- Updates: `config.ini` and `settings.json` (state, reference) are not in the archive and are
  kept.
- Uninstall: `bash /data/dbus-voltdrop/uninstall.sh` (the folder is kept).
- Log: `tail -F /var/log/dbus-voltdrop/current | tai64nlocal`

The page is compiled for gui-v2 **v1.4.0 to v1.4.99** (the `Victron.GuiPlugins` plugin API,
introduced in gui-v2 v1.4.0 / Venus OS v3.90; gui-v2 1.3.x cannot load it). `plugin.sh` installs
it only on the Venus OS versions listed in `GUI_FOR_VENUS` (v3.90 → gui-v2 v1.4.0). On
another version, check the gui-v2 version (browser console, F12) and run
`bash /data/dbus-voltdrop/plugin.sh apply force`.

## Commissioning

1. Declare the devices (`--scan`) and, for each segment, `section_mm2`, `length_m`, `joints`,
   `r_extra_mohm` (fuse, shunt, BMS MOSFETs) and `i_nom`.
2. Let it learn for **a few days with sun and varied loads**. The R values must be stable and
   their ± small compared with the thresholds.
3. Check that no segment is "incohérent". If one is, set `sign = -1` on that device.
4. Once the installation is known to be healthy, press **Mémoriser réf.** (two taps). The
   reference freezes the whole model (offsets, R, σ). Store it again after any wiring work.

Changing the `[node:...]` / `[common]` sections (add, remove, rename) makes the saved state
incompatible: it is ignored and learning starts again.

## D-Bus `com.victronenergy.voltdrop.dc` (DeviceInstance 60)

| Path | |
|---|---|
| `/Status`, `/StatusText` | 0 learning, 1 OK, 2 warning, 3 alarm, 4 inconsistent |
| `/Alarms/VoltageDrop` | 0 / 1 (warning, inconsistent) / 2 (alarm) |
| `/ModelWarning` | σ > 3 × reference σ (latched until acknowledged) |
| `/SigmaMv`, `/SigmaRefMv`, `/Accepted` (%), `/HasRef`, `/FastActive` | diagnostics |
| `/Segment/<n>/Name`, `Kind` | `branch` / `common` (common is last) |
| `/Segment/<n>/Voltage`, `Current`, `Dv` | measurements (Dv = U_device − U_bat, V) |
| `/Segment/<n>/R`, `RStd`, `RRef`, `RPrior`, `DR` | slow estimator, **mΩ** |
| `/Segment/<n>/DRFast`, `DRFastStd`, `PFast` | fast estimator (mΩ, W) |
| `/Segment/<n>/PNom`, `PAct` | slow excess heat at i_nom / at 1 h RMS current (W) |
| `/Segment/<n>/State`, `StateNow`, `Latched` | displayed, instantaneous, latched (−1 = none) |
| `/Control/Cmd` | `<seq>:ref:1`, `<seq>:ack:1`, `<seq>:clearref:1`, `<seq>:reset:1` |

`/Alarms/VoltageDrop` can be used from Node-RED or to drive a relay. The service does not
appear in the native GX notifications, which venus-platform generates for known service types.

The page labels and the log messages are in French.

## Files

| File | Role |
|---|---|
| `dbus_voltdrop.py` | service (D-Bus read, publish, commands, persistence); `--scan` |
| `vdrop_core.py` | estimators (pure Python, no numpy) |
| `config.sample.ini` | configuration template (copied to `config.ini` on first install) |
| `settings.json` | saved state (every 10 min and on stop) |
| `plugin/VDrop/VDropPage.qml` | page **source** |
| `plugin/VDrop.json` | compiled plugin (gui-v2 v1.4.0 → v1.4.99) |
| `tools/build-plugin.sh` | rebuilds `VDrop.json` (needs `gui-v2-plugin-compiler.py` from gui-v2 v1.4.x) |
| `install.sh` / `uninstall.sh` / `plugin.sh` | install, removal, `apply [force]` / `remove` / `status` |
| `test/sim.py` | offline simulation (5 days, injected faults) |
| `test/fakegx.py` | fake GX on D-Bus to test the service (needs velib_python) |

## Validation

Simulation (`test/sim.py`): 3 MPPTs + Multi + an unmeasured current on the busbar,
asynchronous device sampling, 10 mV quantisation, offsets and gain errors.
- R values recovered within ±0.03 mΩ in half a day.
- No false alert over 4 days without fault.
- +3 mΩ on one MPPT branch: warning in ~8 min, attributed to the right branch.
- +2 mΩ on the common segment: alarm in ~4 min.
- Wrong current sign: "incohérent" in ~9 min.

Fake GX (`test/fakegx.py`, real D-Bus, real service): convergence, reference, a +4 mΩ fault
detected and attributed (fast ΔR 3.99 mΩ), acknowledgement, persistence across restart.

Running on a real GX (gui-v2 1.3.x) with a MultiPlus, MPPTs and a JK-BMS.

The gui-v2 v1.4 port (page rewritten with the `Victron.GuiPlugins` API, compiled with the
v1.4.6 plugin compiler) is not yet run on a real GX.

## Limits

- Does not detect an intermittent series arc: 1 s sampling is too slow.
- Only sees the segments bounded by two voltage measurement points.
- `R_c` includes whatever lies between the busbar and the BMS voltage measurement point
  (MOSFETs, shunt), whose resistance varies with temperature.
- Temperature compensation (`[temperature]`) uses the copper coefficient only.
