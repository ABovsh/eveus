# Eveus EV Charger for Home Assistant

[![HACS Default](https://img.shields.io/badge/HACS-Default-41BDF5.svg?style=for-the-badge)](https://github.com/hacs/default)
![Version](https://img.shields.io/badge/version-4.35.1-blue?style=for-the-badge)
![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2025.1%2B-41BDF5?style=for-the-badge&logo=home-assistant)
[![Chargers](https://img.shields.io/badge/chargers-gen%201%E2%80%933%20%C2%B7%20Eveus%20%2B%20REVE%20firmware-41BDF5?style=for-the-badge)](#supported-chargers)
[![Downloads](https://img.shields.io/github/downloads/ABovsh/eveus/total?style=for-the-badge&color=41BDF5&label=downloads)](https://github.com/ABovsh/eveus/releases)

**English** | [🇺🇦 Українська](README.uk.md)

A Home Assistant integration for Eveus EV chargers of all three hardware
generations, on Eveus or REVE firmware. It lets you control the charging state,
current, schedules, limits, the charger's time settings and many other
parameters. It also calculates your car's battery level (SOC) while charging and
can end the charge at the level you choose. A ready-made dashboard card shows all
of this together with energy, charging cost and safety readings: voltage,
temperature, grounding and leakage current.

<p align="center">
  <img alt="Eveus card — Advanced mode" src="docs/images/card-advanced-en-4.35.0.jpg" width="49%">
  <img alt="Eveus card editor — sections to tick and reorder" src="docs/images/card-editor-en-4.35.0.jpg" width="49%">
</p>

**Contents:** [Install](#installation) · [Setup](#setup) · [First charge](#first-charge) ·
[Card](#eveus-card) · [SOC](#battery-level-soc) · [Limits and schedules](#limits-schedules-and-cost) ·
[Automations](#blueprints) · [REVE](#reve-firmware) · [Help](#troubleshooting) ·
[Entities](#entity-ids) · [Changelog](CHANGELOG.md)

## Features

### 🎛️ Charging control

- Adjust current, allow or stop charging from dashboards and automations.
- Enable one-charge mode and set time, energy and cost limits.
- The integration checks that the charger accepts each command; Home Assistant shows an error when it does not.

### 🔋 SOC and charging to a target

- **Battery and finish-time estimates** account for battery capacity and charging losses; energy and cost to the target are shown too.
- **Initial SOC from your car's sensor** is filled in when charging starts. The estimate continues through pauses and Home Assistant restarts.
- **Stop at your target SOC** by turning on its limit. Home Assistant sends the stop, so it must be running and able to reach the charger.

All SOC features require **Advanced mode**. [Set up SOC →](#battery-level-soc)

### 💰 Energy and charging cost

- **Costs from the charger** follow its tariffs, including a change from night to day rate during a session.
- **Consumption tracking:** current session, lifetime total and two resettable counters, A and B; history in the Energy dashboard.
- **Last-session summary:** energy, cost and duration stay available after Home Assistant restarts and while the charger is off.

### 📱 A ready-made card

- **Readings and controls in one card,** built from sections you tick and reorder in the card editor.
- The card shows faults and asks before it stops a charge, raises the current or resets a counter.
- A [ready-made dashboard](#dashboard) offers separate cards and graphs instead. [Add the Eveus card →](#eveus-card)

### 🧩 Automations

- **Device triggers** for car connection, charging start and finish, and charger errors.
- **Session data for your own automations:** energy, cost and duration of a finished session, and an event when the target SOC is reached.
- **Four ready-made blueprints:** session notifications, stopping charging when your home inverter battery is low or the grid is gone, and resuming when the grid returns. [Import a blueprint →](#blueprints)

### ⚡ Charger readings

- **Voltage, current and power**, box and plug temperatures, ground status and leakage current; three-phase setups add each phase's current and voltage.
- **Not Charging Reason** says what is holding charging up: the car, a schedule, a limit or OCPP.

### 🕒 Schedules and adaptive charging

- **Two charging schedules** with their own current limit and, on Eveus firmware, energy limit. They are stored on the charger and run without Home Assistant.
- **Lower current when mains voltage drops:** the charger does this; the integration sets the mode and threshold and shows the current cap.
- **The charger's clock:** set its time zone by hand or with **Follow HA Time Zone**, and correct the time with **Sync Time**; schedules run on this clock.

### 🔄 All generations and firmwares

- **All three hardware generations:** firmware 1.x on the first, 2.x on the second, R3.x on the third. The integration recognizes the firmware by itself and sends each control the way that firmware expects.
- **REVE firmware is recognized automatically:** no setup change after the charger updates to REVE. The integration reads and writes through REVE's local interface, the one the charger's app uses: current, schedules with their days of the week, tariffs and limits.
- **Manual Mode** sensor and card notes show when REVE ignores its schedules and limits. [More about REVE →](#reve-firmware)
- **Built for the latest firmware of each line;** on older versions some features may be missing, and readings the charger does not report have no value. [Which charger supports what →](#supported-chargers)

### 🛡️ Faults and conflicting controls

- **Repairs notices** explain ground faults, overheating, leakage and other problems, with what to do next.
- **OCPP control and connection status** in Home Assistant. While OCPP is on, a notice warns that the server or app may change settings.

Also supported: **several chargers** and **English and Ukrainian**.

## Requirements

| Requirement | Details |
| --- | --- |
| Home Assistant | 2025.1 or newer |
| Charger | Eveus 16A, 32A, 40A or 48A, reachable from Home Assistant |
| Charger firmware | [Eveus firmware](#charger-firmware) 1.x, 2.x or R3.x (latest version of its line), or [REVE firmware](#reve-firmware) on the third hardware generation; see [Supported chargers](#supported-chargers) |
| Network | Local network access to the charger's web interface |
| Setup details | Charger IP address, hostname or URL and model; username and password if the charger has them |

## Installation

### HACS

The integration is in the **HACS default store**; no custom repository is needed.

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=ABovsh&repository=eveus&category=integration)

Or in HACS:

1. Open **HACS** and search for **Eveus EV Charger**. From Home Assistant 2026.11, HACS is built in as
   **Marketplace**: open **Settings → Marketplace**.
2. Install it.
3. Restart Home Assistant.

### Manual

1. Copy `custom_components/eveus` into your Home Assistant `custom_components/` directory.
2. Restart Home Assistant.

## Setup

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=eveus)

1. Go to **Settings → Devices & Services → Add Integration** and search for **Eveus EV Charger**.
2. Enter the charger address: IP, hostname or full URL (a custom port, `http://` and `https://` all work).
3. Enter the username and password of the charger's own web interface, **not** your Home Assistant login. Leave both empty if the charger has no password; REVE has none.
4. Pick the charger model: **16A**, **32A**, **40A** or **48A**. If the charger's current is above the model you pick, setup says so; pick the model of your charger.
5. Pick the integration mode:
   - **Basic:** charging control and monitoring.
   - **Advanced:** adds the SOC settings and SOC/finish-time sensors.
6. **Advanced only:** a second screen asks for your car's **battery capacity (kWh)** and **charging efficiency loss (%)**. Both can be changed later from their entities.

To change settings later, open the integration:

- **Configure:** mode and the optional car SOC sensor.
- **Reconfigure:** address, credentials, model and phase count.

## First charge

1. Open the **Eveus EV Charger** device under **Settings → Devices & Services**. Check that **State** and **Voltage** show current values.
2. Set **Charging Current** to suit your electrical installation.
3. In Advanced mode, set **Initial SOC** to the car's battery level, or let the integration [fill it from the car](#filling-initial-soc-from-your-car-optional).
4. Plug the connector into the car. **Stop Charging** must be off. If the charger waits, **Not Charging Reason** says why: a schedule, a limit, the car or OCPP.
5. Check **State**, **Power** and **Session Energy**. To stop charging, turn on **Stop Charging**. On REVE, a stop puts the charger in [manual mode](#manual-mode).

For everyday use, add the [Eveus card](#eveus-card), or the
[ready-made dashboard](#dashboard) for separate cards and graphs.

## Eveus card

The card comes with the integration. Each copy shows the sections you choose,
in your order, in your Home Assistant language (English or Ukrainian).

### How to add the card

1. Restart Home Assistant after installing or updating the integration, then refresh the browser. In the mobile app: **Settings → Companion app → Troubleshooting → Reset frontend cache**, then restart the app.
2. Open your dashboard → **Edit dashboard → Add card → Eveus EV Charger**.
3. Tick the sections you want, reorder them with the arrows and **Save**. A section's settings icon hides single items, e.g. Schedule 2, and sets the section's size. Set **Charger** if you have several.

If **Custom element doesn't exist** appears after an update, refresh the
browser or reset the app's frontend cache.

### Sections

| Section | Shows |
| --- | --- |
| **Status** | Charger state and why it is not charging; while charging, since when, with power and current (you can hide them), and for a finished charge, at what time; with no car, since when; after **Stop**, since when it was stopped |
| **Buttons** | **OCPP** (not shown on REVE), **One charge** and **Stop** |
| **Battery SOC** | Estimated SOC and where the session started; while charging, time left and finish time (with **Tomorrow** or the date when it is a later day); energy and cost to target, and before the charge the price per kWh; **Advanced mode only** |
| **SOC settings** | **Initial**, **Target**, **Capacity** and **Loss**; **Advanced mode only** |
| **Meter** | Voltage, power and current; with nothing flowing, a slim voltage row |
| **Current slider** | The charging current you set (the Meter shows the actual current) |
| **Adaptive charging** | Adaptive Mode, its voltage threshold and current cap |
| **Session** | Session energy, cost and time, and on REVE its voltage range and highest box temperature; with the car unplugged, the last session |
| **Limits** | Energy, time, cost and SOC limits, **Disable all** (not on REVE); folded, which limits are on |
| **Schedules** | Schedule 1 and Schedule 2, one row each: on/off, start → stop, current limit and, on Eveus firmware, energy limit. On REVE also their days of the week, which you can change, and the other schedules and the tariffs set in the charger's app, read-only |
| **Charger clock** | Time Zone (its list starts with **Auto: follow Home Assistant**, the **Follow HA Time Zone** switch), the charger's time (Time Drift instead when the clock is more than 10 minutes off) and **Sync Time** |
| **Counters** | Total Energy, Counter A and Counter B with resets; this month's and last month's energy in kWh |
| **Safety** | Box and plug temperature, ground, leakage current, connection quality; on firmware 1.x and 2.x also the household socket mode (16A or full current, tap to switch) |

In Basic mode the two SOC sections are hidden and Limits has no SOC limit.
A reading the charger's firmware does not report is not shown.

- **Red values:** voltage below 205 V or above 253 V; temperature from 80 °C, where the charger's own protection trips; Time Drift above 10 minutes. Leakage current is shown without colour: the charger's own leakage protection is the alarm. On a fault, the Safety row shows an alert shield and highlights the reading at fault.
- **Offline:** a card with Status shows only the status and the last session: `Offline · since 14:02 | 3h ago`. The time comes from Home Assistant's recorder, so a restart does not reset it. A card without Status keeps its sections and disables the controls.
- **Standby and Stopped:** a card with **Status** uses the same compact layout in both states: it hides **Battery SOC** and **Meter**, while **Charger clock**, **Safety**, the session and section order stay. A plugged-in car that has reached its Target SOC with the SOC limit on keeps **Battery SOC**. Set `adapt: false` or turn off **Fit to the charger's state** in the editor to keep every section in every state.
- **Compact readings:** energy and cost totals show whole kWh and whole currency amounts; session values share one font size that fits the row. On narrow cards, the readings move below the session label when needed, and **Charger clock** keeps the time zone whole by first hiding its icons, its label and the **Sync** text.
- **Folding:** a card with six or more sections shows SOC settings, Adaptive charging, Limits, Schedules and Counters as one-line rows; tap a row to open it. A section's size **Small** always folds it, **Normal** keeps it open, **Large** shows bigger readings in a section with two items or fewer.
- **Hints:** a fault shows the reading behind it and what to do. **Status** says why the charge runs below the set current. While **One charge** is on, Schedules and Limits say it ignores them, with a **Turn off** button. The SOC limit stays on: Home Assistant stops the charge at Target SOC even then. On REVE, while **Stop** is on they say Stop ignores them, also with **Turn off**, and manual mode started in the charger's app shows a manual-mode note with **Turn off**; before REVE_PLUS 1.0.3 see [Older REVE versions](#older-reve-versions).
- **Taps:** tap a reading to open its entity. Long-press the battery tile to set Initial SOC, the target tile for Target SOC. Stopping a charge, raising the current, resetting a counter, turning off ground protection or a limit ask you to confirm. A refused change shows a message for 30 seconds. Target SOC and **Limit: SOC enabled** can be changed while the charger is off: Home Assistant keeps them.

### Card in YAML

```yaml
type: custom:eveus-card
sections:            # any of these, in any order; omit for all of them
  - status           # power · current while charging
  - actions          # OCPP · One charge · Stop
  - advanced_info    # Battery SOC (Advanced only)
  - advanced_controls  # SOC settings (Advanced only)
  - basic_info       # voltage · power · current
  - current
  - adaptive
  - session
  - limits
  - schedules        # schedule 1 · 2
  - time             # time zone · clock or drift · sync
  - history          # this month · counters
  - safety
# hide:              # single items: section.item
#   - status.power
#   - schedules.schedule_2
#   - safety.connection
# device_id: ...     # only with several chargers; without it the card shows the first one and drops an open edit if that charger is removed
# mode: basic        # advanced | basic (default: follows the integration)
# language: uk       # auto (default, Home Assistant's language) | uk | en
# fold: false        # default: on from six sections
# adapt: false       # default: on; hides what the charger's state leaves empty
# size:              # per section: small (one line) | normal | large (two items or fewer)
#   session: large
#   schedules: small
```

Cards saved with the earlier `layout:` option keep working.

## Dashboard

For separate cards and graphs, use a ready **Sections** dashboard made of
standard Home Assistant cards. It needs Home Assistant 2025.10 or newer.

| Firmware | English | Ukrainian |
|---|---|---|
| Any | [`docs/dashboard.yaml`](docs/dashboard.yaml) | [`docs/dashboard-uk.yaml`](docs/dashboard-uk.yaml) |
| REVE | [`docs/dashboard-reve.yaml`](docs/dashboard-reve.yaml) | [`docs/dashboard-reve-uk.yaml`](docs/dashboard-reve-uk.yaml) |

The general file hides the cards and rows of entities your firmware lacks. The
REVE file leaves out what REVE does not report, shows **Manual Mode** and
**REVE API**, and says when REVE accepts limit changes.

<img alt="Eveus dashboard" src="docs/images/dashboard-en.jpg" width="100%">

> [!IMPORTANT]
> The file is **one dashboard view**. Add it as a view, not through
> **Add card → Manual** or the raw configuration editor.

1. Open the dashboard, or create one under **Settings → Dashboards → Add dashboard**.
2. Choose **Edit dashboard → Add view** (the **+** after the view tabs), then **⋮ → Edit in YAML**.
3. Replace everything in the editor with the file.
4. Replace `eveus_ev_charger` if your entity IDs use another prefix, then **Save**.

For three phases, set **Phases = 3** and add
`sensor.eveus_ev_charger_current_phase_2`/`_3` and `…_voltage_phase_2`/`_3`
to the view.

## Battery level (SOC)

SOC is the car battery's charge level in percent. In **Advanced** mode the
integration estimates it from the initial SOC, session energy, battery capacity
and charging losses, so it is as accurate as these inputs.
On Eveus 1.x and 2.x, resetting Counter A in Home Assistant saves the last
session reading so the estimate can recover if the charger and Home Assistant restart.

| Setting | What to enter |
| --- | --- |
| **Initial SOC** | Battery level when the connector was plugged in; set by hand or filled from a car sensor |
| **Target SOC** | Battery level to charge to, for the forecasts and the SOC limit |
| **Battery Capacity** | Your car's battery capacity in kWh |
| **SOC Correction** | Percentage of delivered energy lost while charging |

**Time to Target SOC** and **Charging Finish Time** are estimates that change
with charging power. **Energy to Target SOC** includes charging losses, and
**Cost to Target SOC** follows the charger's tariff windows. Before the
charge starts, with a schedule on, it prices the energy in the schedule windows,
where the charger will draw it: at 19:00 a charge that Schedule 1 runs from
23:00 is priced at the night rate. During a charge inside a schedule, all three
count only the schedule windows: if the window closes before the target, the
finish time falls in the next one.

With a car plugged in, **SOC Percent**, **SOC Energy** and the estimates need
the charger's session energy. If the charger does not report it, for example on
REVE while only `/main` answers, they read `unknown` instead of falling back to
**Initial SOC**.

If the charger restarts with the car still plugged in, it starts a new session
at 0 kWh. **Initial SOC** then grows by the energy counted before the restart,
so **SOC Percent** carries on instead of falling back. A value you set while
the charger was not answering is kept. With a car sensor, its reading replaces
the carried value once charging starts.

Setting a target alone does not stop charging: turn on **Limit: SOC enabled**.
Home Assistant sends that stop, so it must be running and able to reach the
charger. The charger itself enforces the time, energy and cost limits.

The SOC limit works from a Target SOC of 20 %. A Target SOC set below 20 %
turns it off and the logbook says why; turning it on below 20 % is refused. It
stays off when Target SOC is raised again.

A SOC stop is a Stop Charging sent by Home Assistant, so **Not Charging
Reason** shows `Stopped by User` and `eveus_charging_finished` carries
`reason: stopped`. The `eveus_soc_limit_reached` event marks it as a SOC stop.

The SOC limit stops once per plug-in: after you resume the charge it does not
stop again at the same target. On REVE, a new plug-in made while Home Assistant
or the charger was offline is told apart by the charger's session clock, so its
SOC stop is not skipped.

### Filling Initial SOC from your car (optional)

In Advanced mode, **Initial SOC** can be filled from your car's battery sensor
provided by another integration.

1. Pick the sensor during SOC setup, or later under **Settings → Devices & Services → Eveus EV Charger → Configure**.
2. It must be a `sensor` with device class `battery`, unit `%` and a value from 0 to 100; others are not listed.
3. Without a sensor, set **Initial SOC** by hand before charging.

- The sensor is read once per plug-in, when charging starts. If it is unavailable then, the integration retries and counts the energy already delivered. A reading the car sent before a charge whose start the integration missed (the charger was offline) counts as the level at that start. On REVE it also waits while only `/main` answers: the session energy shown then is the last one read, not a new measurement.
- A value you enter by hand while the car is plugged in wins until the next plug-in, including after a reload or when an unavailable car sensor recovers.
- A value entered before the car is plugged in is used only if the car sensor gives no reading at the plug-in. The car's last reading counts even if the car sent it before the plug-in.
- After you pull the connector out and plug it in again, a new initial value is needed.
- The car's reading is applied before the SOC limit decides whether to Stop, including when the REVE session clock tells the SOC limit that the car was unplugged and plugged in again while Home Assistant was offline.
- The source and any failed reading are in the `soc_anchor` attribute of **SOC Percent**.

<details>
<summary>Migrating from legacy SOC helpers</summary>

Replace the prefix `input_number.ev_` with `number.eveus_ev_charger_` in cards
and automations. For example, `input_number.ev_initial_soc` becomes
`number.eveus_ev_charger_initial_soc`.

</details>

## Limits, schedules and cost

### Charging limits

Set **Limit: Time**, **Limit: Energy** or **Limit: Cost**, then turn on its
enable switch. **Limit: disable all** suspends all limits and keeps their
values. It also turns **Limit: SOC enabled** off as soon as the charger accepts
the change. The SOC switch stays off until you turn it back on. On REVE, limits
can be changed only while charging or stopped at a limit. REVE has no
**Limit: disable all**. See [REVE limits](#limits-on-reve).

### Schedules and adaptive charging

The charger has two schedules. Set the start and stop times, turn the schedule
on, and optionally turn on its own current and energy limits. If a schedule
runs at the wrong time, check **Time Zone** and press **Sync Time**. The charger
keeps one fixed offset and does not follow daylight saving, so it runs an hour
off after every clock change. Turn on **Follow HA Time Zone** and the integration
sets the charger's **Time Zone** to Home Assistant's, including daylight saving;
while it is on, **Time Zone** cannot be changed by hand. Half-hour zones such as
India cannot be held by the charger and are left alone. While
**One Charge** is on, the charger charges at once and ignores every schedule
and limit.

**Adaptive Mode** offers Off / Voltage / Auto / Power. In Voltage mode the
charger lowers the current when the voltage drops below the
**Undervoltage threshold** (210–220 V). **Adaptive Current Limit** shows the
cap the charger chose. **Minimum voltage** (150–200 V) is a separate lower
voltage limit for charging.

### Energy and cost tracking

The charger calculates session and counter costs with its own tariffs; change
the tariffs on the charger. The integration shows the current and last session,
the lifetime total and counters A and B, which reset separately. For
consumption history, add the charger to the [Energy dashboard](#energy-dashboard).
If the charger's session clock starts over while Home Assistant is offline,
**Session Cost** statistics count the new session's cost in full.
If the network goes down right after you reset Counter A or B in Home Assistant,
the counter shows 0 once when the charger answers again, and its statistics keep
what it had counted before.

While charging, energy and cost sensors update at most once a minute, and only
after 0.1 kWh has been added since their last update (about every second minute
at 3.6 kW), to keep the database small; the end of a charge, a new session, a
counter reset or the charger going offline shows at once. The SOC limit checks
every poll.

### OCPP control

**Connect to OCPP** lets the charger connect to its OCPP server, used by apps
such as Grizzl-E Connect; **OCPP Connected** shows the connection. The server
or app may change the current, limits and schedules, so a **Repairs** notice
appears while OCPP is on. Turn off **Connect to OCPP** to control the charger
only locally.

## Energy Dashboard

1. Go to **Settings → Energy** (before Home Assistant 2026: **Settings → Dashboards → Energy**).
2. Under **Individual devices**, click **Add device**.
3. Pick `sensor.eveus_ev_charger_total_energy` and save.

## Blueprints

A blueprint is a ready-made automation: import it once, fill in its fields, and
Home Assistant runs the automation. There are four for this integration. Installing
or updating the integration does not add them, so import each one you want. They
work only while Home Assistant is running, and with several chargers you create
one automation per charger.

### How to install a blueprint

1. Press the **Import Blueprint** button in the blueprint's section below. The first time, My Home Assistant asks for your Home Assistant address.
2. Press **Preview**, then **Import blueprint**.
3. In the **Blueprints** list, press **Create automation** for this blueprint, fill in the fields and save.

Without the button: open **Settings → Automations & Scenes → Blueprints → Import blueprint**, paste the blueprint's URL and continue from step 2.

### Charging session notification

Sends a message when a charging session starts and when it finishes. The finish
message gives the reason, energy, cost and duration, for example
`Charging finished (complete): 12.35 kWh, 56.20 UAH, 2h 05m.` The text is always
in English. A session that starts or finishes while the charger is unavailable
in Home Assistant sends no message; a single lost reply does not matter.

**You need:** a notification route in Home Assistant, such as the mobile app, Telegram or your own script.

[![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2FABovsh%2Feveus%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Feveus%2Fnotify_session.yaml)

**URL:** `https://github.com/ABovsh/eveus/blob/main/blueprints/automation/eveus/notify_session.yaml`

| Field | What to enter |
| --- | --- |
| Eveus charger | Your charger |
| Notification action | The action that sends the message. Use `{{ message }}` as its text |
| Currency label | Shown after the session cost. Default: `UAH` |

An example **Notification action** in YAML:

```yaml
action: notify.mobile_app_my_phone
data:
  message: "{{ message }}"
```

### Stop charging on low house battery

When your inverter's battery stays below a threshold for two minutes, turns on
**Stop Charging**. This is the charger's own Stop command; its power stays on.

- **It does not resume charging.** Turn **Stop Charging** off yourself, with your own automation or with [Resume charging when the grid returns](#resume-charging-when-the-grid-returns). On REVE firmware a stop also starts [manual mode](#manual-mode).
- **It acts when the battery drops below the threshold.** If the charger does not take the stop, it tries again every 5 minutes for up to two hours. Recovery ends the retries, and a new dip must last two minutes. A battery that is already low when Home Assistant starts or the automation is saved gets the same two-minute check. Once Stop Charging is on, it is not turned on again if you turn it off, unless Home Assistant restarts while the battery is still low.
- **A sensor that the chosen Stop when needs but is not selected is reported** in a notification when Home Assistant starts or automations reload.
- **A sensor without a number never stops the charge,** for example one that reads `unavailable`.
- **The voltage is compared in volts** whatever unit the sensor shows: V, mV or kV. A sensor without a unit counts as volts.

**You need:** your inverter's battery reading in Home Assistant, either a % sensor with device class `battery` or a voltage sensor with device class `voltage`. The fields list only sensors of these classes.

[![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2FABovsh%2Feveus%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Feveus%2Fstop_on_low_house_battery.yaml)

**URL:** `https://github.com/ABovsh/eveus/blob/main/blueprints/automation/eveus/stop_on_low_house_battery.yaml`

| Field | What to enter |
| --- | --- |
| Stop when | **Battery % is low** (default), **Battery voltage is low** or **Either, whichever comes first**. Use voltage if the battery's % drifts |
| Battery % sensor | Required for **Battery % is low** and **Either** |
| Stop below (%) | 5–95. Default: 40 |
| Battery voltage sensor | Required for **Battery voltage is low** and **Either** |
| Stop below (V) | 10–120. Default: 48. Set it near empty: on LiFePO₄ the voltage is flat in the middle, and the car's load pulls it down, so leave some margin |
| The charger's "Stop Charging" switch | The **Stop Charging** switch of your charger |

### Stop charging when the grid is gone

Once the grid has been gone for five minutes, turns on **Stop Charging**, so the
car does not drain your inverter's battery. It is for a charger powered through
an inverter; a charger without backup power switches off with the grid.

- **No grid means** a reading below the threshold, `unavailable` or `unknown`. A sensor that stays offline therefore keeps charging stopped; one already `unavailable` when Home Assistant starts does not stop it.
- **The voltage is compared in volts** whatever unit the sensor shows: V, mV or kV. A sensor without a unit counts as volts; one with another unit counts as no reading.
- **It does not resume charging.** Add the next blueprint for that.
- **While One Charge is on, it stops nothing,** so you can charge from the battery on purpose.
- **It checks again every 5 minutes while the grid stays gone** and turns Stop Charging on again if it is off, unless One Charge is on.
- **After a Home Assistant restart during an outage** it acts at once on a reading below the threshold; a sensor that is still `unavailable` at start stops charging after it has read low for 5 minutes.
- **Saving an edit during an outage** starts a fresh five-minute check if the sensor already reads below the threshold.
- **If the Stop Charging and One Charge switches belong to different chargers,** a notification says so.
- **On REVE firmware a stop also starts** [manual mode](#manual-mode).

**You need:** a sensor with device class `voltage` that measures the grid before the inverter and reads low or `unavailable` during an outage. The inverter's output and this charger's **Voltage** do not fit: behind an inverter they stay normal during an outage. Check the sensor once during a real outage.

[![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2FABovsh%2Feveus%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Feveus%2Fstop_on_no_grid.yaml)

**URL:** `https://github.com/ABovsh/eveus/blob/main/blueprints/automation/eveus/stop_on_no_grid.yaml`

| Field | What to enter |
| --- | --- |
| Grid voltage sensor | The sensor described above |
| No grid below (V) | 1–180. Default: 100. Keep it well below normal voltage: the car's own load pulls the line down, and a low grid is still a grid |
| The charger's "Stop Charging" switch | The **Stop Charging** switch of your charger |
| The charger's "One Charge" switch | The **One Charge** switch of your charger |

### Resume charging when the grid returns

Once the voltage has stayed above the threshold for five minutes, turns off
**Stop Charging**. From there the charger's schedules and limits decide when the
car charges; with none set, charging starts at once. It does not stop charging:
use it with the previous blueprint, the low-battery blueprint or your own
automation.

- **It lifts only a Stop Charging that came on while the grid was gone,** that is below **No grid below** or with no reading, including one you turned on by hand during the outage. A stop turned on earlier, or while the grid read **No grid below** or more (by hand, by the low-battery blueprint or by the SOC limit, also while the car's load pulls a weak grid down), stays on.
- **While One Charge is on, it changes nothing.** Stop Charging then stays on until you turn it off.
- **If the charger is unreachable when the five minutes end,** for example while it restarts with the grid, Stop Charging is turned off once the charger answers again within an hour and the grid is still there. If the grid drops meanwhile, it must hold for five minutes again. A release the charger misses is sent again when it answers.
- **If Home Assistant restarts during an outage, a Stop Charging that was already on stays on.** Once the grid returns, turn **Stop Charging** off yourself to resume charging.
- **On REVE before REVE_PLUS 1.0.3,** [manual mode](#manual-mode) stays on after the stop is lifted, so schedules and limits apply only after the connector is pulled out of the car.
- **The car may not take current after a pause.** If it does not, pull the connector out of the car and plug it back in.

**You need:** the same kind of grid voltage sensor as for the previous blueprint.

[![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2FABovsh%2Feveus%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Feveus%2Fresume_on_grid_return.yaml)

**URL:** `https://github.com/ABovsh/eveus/blob/main/blueprints/automation/eveus/resume_on_grid_return.yaml`

| Field | What to enter |
| --- | --- |
| Grid voltage sensor | The sensor described above |
| Grid is back above (V) | 181–250. Default: 190. Keep it above **No grid below** of the stop blueprint |
| No grid below (V) | 1–180. Default: 100. The same value as **No grid below** of the stop blueprint |
| The charger's "Stop Charging" switch | The **Stop Charging** switch of your charger |
| The charger's "One Charge" switch | The **One Charge** switch of your charger |

## Events & Device Triggers

The integration fires these events; every payload includes `device_number`.
The first five are also **device triggers**: pick the Eveus device in the
automation editor to use them without YAML.

| Event | Fires when | Extra payload fields |
| --- | --- | --- |
| `eveus_charging_started` | A charging session begins | — |
| `eveus_charging_finished` | A charging session ends | `reason` (`complete`, `schedule`, `limit`, `unplugged`, `stopped` or `paused`), `session_energy_kwh`, `session_cost`, `session_duration_s` |
| `eveus_error` | The charger enters the error state | `error_code`, `error_text` |
| `eveus_car_connected` | The car is connected | — |
| `eveus_car_disconnected` | The car is disconnected | — |
| `eveus_soc_limit_reached` | Home Assistant stopped charging at Target SOC | `soc`, `target_soc` (exact, for example `82.5`) |

Session values come from the charger's polls; when the car is unplugged
during a charge, they may miss the last poll interval. Changes while Home
Assistant or the charger is offline fire no events afterwards (a reply lost for
less than a minute does not count), and neither does a replug quicker than one
poll (up to a minute while the charger is idle).

```yaml
automation:
  - alias: Eveus session summary
    triggers:
      - trigger: event
        event_type: eveus_charging_finished
    actions:
      - action: notify.notify
        data:
          message: >-
            Session finished ({{ trigger.event.data.reason }}):
            {{ trigger.event.data.session_energy_kwh }} kWh,
            {{ trigger.event.data.session_cost }} UAH
```

## 🛡️ Safety notices

Open **Settings → System → Repairs** for the cause and what to do. These
notices report problems; they do not replace the charger's own protection.
Temperature and ground readings must repeat before a notice appears;
known charger fault codes raise one at once.

### Safety conditions

| Notice | Action |
| --- | --- |
| Ground is missing | Stop charging and have an electrician check the grounding |
| Ground protection is disabled | Turn on **Ground Protection**; without it the charger charges without confirmed ground |
| Box or plug overheating | Stop using the charger and let it cool; contact the manufacturer if it repeats. Raised at a sustained **80 °C or higher** or a charger overheat fault |
| Current leakage (GFCI) | Stop using the charger and contact the manufacturer. Raised when the charger reports a leakage fault |
| Charger protection fault | Stop or avoid charging and contact the manufacturer |
| Charger error with unknown cause | Check the charger's display or app; include the error in a support request if it persists |
| Charger backup battery is low | Replace the internal CR2032 cell |

Ground notices clear after recovery. An ignored **Ground is missing** notice
stays ignored even when ground reads present again, until you choose
**Show ignored repairs** and **Unignore**. Serious fault notices also need
**Ignore**; a new incident after recovery notifies you again.

### Configuration notices

| Notice | Action |
| --- | --- |
| Charger setup needs attention | Open the notice and re-enter the connection details |
| OCPP is enabled | For local control only, turn off **Connect to OCPP** |
| Charger clock is off by more than 10 minutes | Turn on **Follow HA Time Zone**, or set **Time Zone** by hand; press **Sync Time** if a small drift remains |
| REVE firmware stopped reporting some readings | Update the integration when a new version is out; if the notice stays, open a GitHub issue with the diagnostics |
| Update SOC cards and automations | Replace `input_number.ev_*` with the integration's SOC entities; see [migration](#battery-level-soc) |

An ignored notice stays ignored when the integration reloads, for example after you change its options. When the problem goes away, the notice is removed, also after a Home Assistant restart, so the next problem shows again.

## Charger firmware

Eveus chargers run one of two firmwares: **Eveus firmware** (1.x, 2.x and R3.x)
or **REVE firmware**. The device page shows which one: a firmware version that
starts with `REVE_PLUS` is REVE; anything else is Eveus firmware. In the
CHANGELOG, `Eveus:` and `REVE:` mark a change for one firmware only; a change
without either applies to both.

### Supported chargers

| Hardware generation | Firmware | Support |
| --- | --- | --- |
| First (EnergyStar V-series) | Eveus 1.x | Fewer readings; [details](#older-charger-firmware) |
| Second (EnergyStar V-series) | Eveus 2.x | As on 1.x |
| Third | Eveus R3.05.x | Everything in this README |
| Third | Eveus R3.01.x | Fewer readings; [details](#older-charger-firmware) |
| Third | REVE (`REVE_PLUS`) | Everything in this README, with the [REVE differences](#reve-firmware) |

Each hardware generation has its own Eveus firmware line: 1.x, 2.x and R3.x. The
third generation can also run REVE. The integration is built for the latest
version of each line; on older versions it may work only partly.

### REVE firmware

REVE is a newer firmware for Eveus chargers; the device page shows it as `REVE_PLUS`. The
integration recognizes it by itself; no setup change is needed. Everything
above works the same, except as described here. This section describes
REVE_PLUS 1.0.3 and later (checked on 1.0.5 and 1.0.6rc); for earlier versions see
[Older REVE versions](#older-reve-versions).

#### Manual mode

In **manual mode** REVE does not follow its schedules or its time, energy and
cost limits. The charger enters it when you:

- stop charging: **Stop Charging** in Home Assistant or in the charger's app, the Target SOC stop, or the low-battery blueprint;
- turn on **One Charge**, or start a charge with "ignore schedule" in the charger's app.

A limit that stops charging by itself does not start manual mode.

To leave manual mode:

- **Turn Stop Charging and One Charge off in Home Assistant** (both must be off). The schedules and limits apply again, so outside a schedule window the charge waits for it. Stopping and resuming in the charger's app does not end manual mode.
- **Pull the connector out of the car.** Once you plug it back in, the schedules and limits apply again.

The **Manual Mode** sensor shows the mode the charger reports, and the card shows that the schedules and limits are being ignored.

#### Limits on REVE

- **Time**, **Energy** and **Cost** limits can be set, changed, turned on or off only **while the car is charging or a limit has stopped the charge, and not in manual mode**. REVE drops a limit set before charging starts, and every limit when the connector is pulled out, so at other times the card locks the limits, marks them with a lock and says why, and Home Assistant refuses the change with the reason.
- When a limit stops the charge, raise it or turn it off to charge on: the charger resumes by itself, and a raised limit stops it at the new value. **One Charge** charges on too, but puts the charger in manual mode, so no limit applies until manual mode ends.
- Turning a limit on sends the value of its number; turning it off removes the limit, and the number keeps its value. A value set while its limit is off is kept by Home Assistant, before the edit completes, including across an abrupt restart, because REVE has nowhere to store it.
- **Target SOC** can be changed at any time: Home Assistant does that stop.
- REVE has no **Limit: disable all**: the charger drops that setting within seconds, so the switch is not created and the card does not show it.

#### Other differences

- **Stop Charging outranks One Charge.** REVE keeps both in one setting. Home Assistant checks it before sending Stop and remembers One Charge if it is on then or if you turn it on in Home Assistant during the stop. Releasing Stop Charging restores the remembered choice. A restart or reload of the integration forgets it.
- **Adaptive Mode** has Off, Voltage and Auto; REVE has no Power option.
- **Schedule 1** and **Schedule 2** are the first two schedules in the charger's app. Their days of the week are changed on the card; the days set in the app are kept. The card also lists the other schedules and the tariffs set up in the app, for viewing only. Schedules and tariffs changed in the app appear in Home Assistant within about five minutes.
- Changing a schedule's weekdays requires Home Assistant control permission for its enable switch. The card lists the schedules and tariffs only to users who may read both schedule switches.
- REVE takes only the whole list of schedules and has no conditional write. A schedule, Stop or One Charge change made in the charger's app in the same second as one from Home Assistant can be lost; check the app after changing both at once.
- **Primary Rate Cost** is REVE's base price; **Rate 2** and **Rate 3** are its first two rates. **Active Rate Cost** is the price in effect now, as the charger reports it. Its `rate_name` attribute is the rate's name in the app. The third and fourth rates have no entities of their own, but **Active Rate Cost** shows their price while they are in effect.
- **Cost to Target SOC** follows the hours of the first two rates and of the schedules, not their days of the week. If a schedule runs on some days only, or a third or later schedule is enabled, it uses the price in effect now before the charge starts, and during a charge it, **Time to Target SOC** and **Charging Finish Time** assume the charge runs on without a break.
- **REVE API** (diagnostic) shows whether REVE's interface answers; it turns off after two failed reads in a row, or after the first one if it has not answered since Home Assistant started. The interface sometimes stops answering for a few minutes. Meanwhile readings come from the older `/main` page, schedules and tariffs keep their last values, and changing a setting fails with "REVE interface is not answering".
- **REVE Cloud** (diagnostic, disabled by default) shows whether the charger is connected to its cloud server. Its history helps diagnose connection problems. It is unavailable while readings come from `/main`.
- During such an outage the session readings are the last ones read, for up to five minutes, and then left out; after an unplug and replug they are left out at once. Readings held this way never fill **Initial SOC** from the car or trigger the SOC limit.
- REVE schedules have no energy limit, so **Schedule 1 Energy limit**, **Schedule 2 Energy limit** and their switches are not created.
- **Leakage Current** on REVE_PLUS 1.0.5 and 1.0.6rc with controller GRM070A-R3.05.7 shows the leakage in whole mA, as the charger's display shows it. It is for information only: no notice or colour comes from it, and the charger's own leakage protection stays the alarm. On other REVE versions it stays unavailable. **Leakage Current Peak** and **OCPP Connected** stay unavailable on REVE.
- **Session Min Voltage** and **Session Max Voltage** (REVE_PLUS 1.0.6 and later) show the lowest and highest mains voltage of the running session, as the station measures it. They are unknown until the station has a reading. The card shows them as one range in the session row. After the connector is pulled out of the car, **Last Session Min Voltage** and **Last Session Max Voltage** show that session. If the charger did not answer at that moment, they show it once the charger answers again.
- **Session Max Box Temperature** (REVE_PLUS 1.0.6 and later) and **Last Session Max Box Temperature** (diagnostic) show the highest box temperature of the running session and of the last finished one, as the station measures it. The card shows them after the voltage range.
- Four diagnostic sensors, disabled by default: **REVE Free Memory**, **REVE Min Free Memory**, **REVE Largest Free Block** and **REVE Started** (when the charger last started). Most users do not need them; enable them on the device page when you need data on why the charger hangs or restarts.

#### Older REVE versions

Update the charger to the latest REVE_PLUS where you can. Before 1.0.3:

- **Manual mode ends only when the connector is pulled out of the car.** Turning Stop Charging and One Charge off does not end it, so the card shows the manual-mode note without a button. The charger does not report the mode: the **Manual Mode** sensor turns on when you stop a charge or turn One Charge on, and off when the connector is pulled out; it keeps its state through a Home Assistant restart or a moment when the charger was unreachable, unless the charger's session clock shows that the connector was pulled out meanwhile.
- **Active Rate Cost** is worked out from the rate windows and the charger's clock.
- **Counter A Cost** and **Counter B Cost** do not grow: they stay 0 after a reset, otherwise at their previous value. The cost of a charge is in **Session Cost** and **Last Session Cost**.
- **Plug Temperature** and the four REVE diagnostic sensors stay unavailable.
- **Adaptive Current Limit**, on firmware that does not report it through REVE's interface, is read from `/main`: once a minute during an adaptive charge, otherwise every five minutes.

##### Wi-Fi drops about every 15 minutes

The charger did not lower its packet size on a link with an MTU below 1500. When it reached the internet through a VPN or tunnel with a smaller MTU, its connection to the maker's cloud hung and it restarted its Wi-Fi. REVE_PLUS 1.0.3 fixes this. On earlier versions, set the maximum segment size (MSS) of that tunnel on the router, e.g. 1284 for an MTU of 1324, or let the charger reach the internet outside the tunnel.

### Older charger firmware

R3.01.x and firmware 1.x and 2.x (EnergyStar V-series, the first two
hardware generations) are supported with fewer readings; the ones the charger
does not report read `unknown`. Below, 1.x also covers 2.x. On 1.x,
**State** follows the charger's own status names, and controls are sent the
way its web page sends them. An unknown state shows `Unknown`, with its code
in the **State** sensor's `raw_state` attribute.

On 1.x, Home Assistant shows the configured tariff prices and the active
rate. The estimated cost to reach the target SOC uses the tariff windows.
You can edit the times, current limits, and energy limits of both schedules.
Schedule, limit and **Stop Charging** switches show the charger's own state.
Early 1.x versions accept them only from the charger's page; update to the
latest 1.x firmware to change them from Home Assistant. **Minimum voltage**
shows the charger's setting where the firmware reports it (1.55); otherwise it
stays unknown until the first successful command and is remembered across
restarts. Set **Undervoltage threshold** from 150 to 220 V in 5 V steps,
independently of **Minimum voltage**. **Adaptive Mode** also offers **Auto 2**.
**Ground Protection** and the limits use the values of the charger's own page:
**Limit: Energy** in 0.5 kWh steps, **Limit: Time** up to 96 hours in 1-minute
steps, fractional energy and cost limits. During a Stop or a schedule hold,
**Car Connected** follows the charger's pilot signal. If the pilot is
indeterminate (unknown or F), **Car Connected** is unknown.

The integration learns that a charger runs 1.x from its `/init` page. Until
that page answers, a control is refused with "The charger's firmware is not
identified yet" instead of being sent in a form the charger may ignore. The
integration asks that page again every five minutes.
If the charger refuses that page, or three times in a row answers it with
something other than data, the integration treats it as newer firmware and
sends controls as usual.

For firmware updates, message **@energy_star** on Telegram; install the file
through the charger's web interface.

## Troubleshooting

More help: [integration website](https://abovsh.github.io/eveus/) · [community discussion](https://community.home-assistant.io/t/eveus-ev-charger-home-assistant-integration-local-only-hacs/1010628) · [report an issue](https://github.com/ABovsh/eveus/issues).

| Problem | What to check |
| --- | --- |
| Setup cannot connect | Read the error in the setup dialog. "Refused the connection": the address belongs to another device. "Cannot reach the network": Home Assistant has no route to the charger's network. Otherwise check power, credentials and model |
| The charger is not in Devices | See [below](#the-charger-does-not-appear-after-installing) |
| Controls do not respond | Check **Connection Quality**, that the charger is reachable, and the credentials under **Reconfigure** |
| SOC sensors are missing | Switch the mode to Advanced under **Configure** |
| SOC is wrong after replugging | Set **Initial SOC** to the real battery level before the next charge |
| On REVE, the charger ignores a schedule or limit | It is in [manual mode](#manual-mode): turn **Stop Charging** and **One Charge** off, or pull the connector out of the car |
| REVE before 1.0.3 reconnects to Wi-Fi about every 15 minutes | See [Wi-Fi drops](#wi-fi-drops-about-every-15-minutes) |
| The charger is off | Normal: the integration polls less often and does not fill the log with errors; readings return within a minute after power comes back |
| A Repairs notice appeared | See [Safety notices](#-safety-notices) |

If the charger rejects the credentials after a password change, the
integration asks you to enter them again.

### The charger does not appear after installing

1. **Add the integration after installing it through HACS.** Restart Home Assistant, then open **Settings → Devices & Services → Add Integration → Eveus EV Charger**. A single update entity means you are looking at the HACS entry, not the charger.
2. **Check disabled integrations.** At the bottom of the **Integrations** tab, click **Show disabled integrations** and enable Eveus if listed.
3. **Open the Eveus card on the Integrations tab.** If it shows **Failed setup, will retry**, open the error details; they are also in **Settings → System → Logs**.

When reporting a problem, include the firmware version, the setup error and the
Eveus warning from **Settings → System → Logs**. Remove IP addresses and serial
numbers first.

## Entity IDs

Default IDs below assume a charger named **Eveus EV Charger**. If you renamed
entities or added several chargers, check the device page. The number of
entities depends on the mode, the phase count and the firmware.

WiFi Signal, Connection Quality, Current Set, Adaptive Current Limit, Active
Rate Cost, Energy to Target SOC and SOC Energy keep ordinary history only, with
no long-term statistics.

### Charging State And Controls

<details>
<summary>Show entities</summary>

| Entity ID | What it gives you |
| --- | --- |
| `sensor.eveus_ev_charger_state` | Main charger state; selectable values in automation triggers. The `since` attribute is when the charger entered this state; it is absent when that moment is not known |
| `sensor.eveus_ev_charger_substate` | Detailed state or fault; selectable values in automation triggers. **Waiting for Activation**, shown as **External Limit** on the charger, means an external controller such as OCPP is keeping charging on hold. |
| `sensor.eveus_ev_charger_not_charging_reason` | Why charging is waiting; **Controlled by OCPP** while OCPP is on. Fault details: `error` attribute when available |
| `binary_sensor.eveus_ev_charger_car_connected` | Vehicle is electrically connected |
| `binary_sensor.eveus_ev_charger_session_active` | Charging session is active or paused |
| `binary_sensor.eveus_ev_charger_ocpp_connected` | Reported OCPP connection state (diagnostic) |
| `binary_sensor.eveus_ev_charger_reve_api` | Whether the charger's REVE interface answers (diagnostic; REVE firmware only) |
| `binary_sensor.eveus_ev_charger_reve_cloud` | Whether the charger reaches its cloud server (diagnostic, disabled by default; REVE firmware only) |
| `binary_sensor.eveus_ev_charger_manual_mode` | On while the charger is in [manual mode](#manual-mode) and ignores its schedules and limits (REVE firmware only) |
| `number.eveus_ev_charger_charging_current` | Current limit (A); bounds depend on the charger model |
| `number.eveus_ev_charger_limit_time` | **Limit: Time** session limit (min) |
| `number.eveus_ev_charger_limit_energy` | **Limit: Energy** session limit (kWh) |
| `number.eveus_ev_charger_limit_cost` | **Limit: Cost** session limit (UAH) |
| `select.eveus_ev_charger_minimum_voltage` | **Minimum voltage** — lowest charging voltage (150–200 V); separate from the adaptive threshold |
| `switch.eveus_ev_charger_stop_charging` | Stop/allow charging from the charger side |
| `switch.eveus_ev_charger_one_charge` | Enable one-charge mode |
| `switch.eveus_ev_charger_ground_protection` | Missing-ground shutdown protection |
| `switch.eveus_ev_charger_household_socket_16_a` | **Household Socket 16 A** caps the charging current and both schedule current limits at 16 A when enabled (shown when the charger reports it, as firmware 1.x and 2.x do) |
| `switch.eveus_ev_charger_connect_to_ocpp` | OCPP connection; the server/app may override local controls |
| `switch.eveus_ev_charger_limit_time_enabled` | **Limit: Time enabled** |
| `switch.eveus_ev_charger_limit_energy_enabled` | **Limit: Energy enabled** |
| `switch.eveus_ev_charger_limit_cost_enabled` | **Limit: Cost enabled** |
| `switch.eveus_ev_charger_limit_disable_all` | **Limit: disable all**; not created on REVE |
| `switch.eveus_ev_charger_limit_soc_enabled` | **Limit: SOC enabled** (Advanced mode only) |
| `switch.eveus_ev_charger_follow_ha_time_zone` | **Follow HA Time Zone**: sets the charger's **Time Zone** to Home Assistant's, including daylight saving; while on, **Time Zone** cannot be changed by hand |
| `button.eveus_ev_charger_force_refresh` | Poll the charger immediately |

</details>

### Charger readings

<details>
<summary>Show entities</summary>

| Entity ID | Unit | What it gives you |
| --- | --- | --- |
| `sensor.eveus_ev_charger_voltage` | V | Line voltage |
| `sensor.eveus_ev_charger_current` | A | Charging current |
| `sensor.eveus_ev_charger_power` | W | Charging power |
| `sensor.eveus_ev_charger_current_set` | A | Charger current setpoint |
| `sensor.eveus_ev_charger_current_phase_2` | A | Phase 2 current when `Phases = 3` |
| `sensor.eveus_ev_charger_current_phase_3` | A | Phase 3 current when `Phases = 3` |
| `sensor.eveus_ev_charger_voltage_phase_2` | V | Phase 2 voltage when `Phases = 3` |
| `sensor.eveus_ev_charger_voltage_phase_3` | V | Phase 3 voltage when `Phases = 3` |

</details>

### Energy, Cost, And Tariffs

<details>
<summary>Show entities</summary>

| Entity ID | Unit | What it gives you |
| --- | --- | --- |
| `sensor.eveus_ev_charger_session_time` | Sensor | Elapsed duration of the current charging session |
| `sensor.eveus_ev_charger_session_energy` | kWh | Energy delivered in the current session |
| `sensor.eveus_ev_charger_total_energy` | kWh | Lifetime energy counter |
| `sensor.eveus_ev_charger_counter_a_energy` | kWh | Resettable energy counter A |
| `sensor.eveus_ev_charger_counter_b_energy` | kWh | Resettable energy counter B |
| `sensor.eveus_ev_charger_session_cost` | UAH | Current session cost from the charger |
| `sensor.eveus_ev_charger_session_min_voltage` | V | REVE_PLUS 1.0.6 and later: the lowest mains voltage of the current session, as the station measures it |
| `sensor.eveus_ev_charger_session_max_voltage` | V | REVE_PLUS 1.0.6 and later: the highest mains voltage of the current session |
| `sensor.eveus_ev_charger_session_max_box_temperature` | °C | REVE_PLUS 1.0.6 and later: the highest box temperature of the current session |
| `sensor.eveus_ev_charger_counter_a_cost` | UAH | Cost accumulated on counter A |
| `sensor.eveus_ev_charger_counter_b_cost` | UAH | Cost accumulated on counter B |
| `sensor.eveus_ev_charger_primary_rate_cost` | ₴/kWh | Primary tariff |
| `sensor.eveus_ev_charger_active_rate_cost` | ₴/kWh | Currently active tariff |
| `sensor.eveus_ev_charger_rate_2_cost` | ₴/kWh | Rate 2 price |
| `sensor.eveus_ev_charger_rate_3_cost` | ₴/kWh | Rate 3 price |
| `sensor.eveus_ev_charger_rate_2_status` | Sensor | Whether Rate 2 schedule is enabled |
| `sensor.eveus_ev_charger_rate_3_status` | Sensor | Whether Rate 3 schedule is enabled |
| `sensor.eveus_ev_charger_last_session_energy` | kWh | Last finished session energy; retained across restarts and outages |
| `sensor.eveus_ev_charger_last_session_cost` | UAH | Cost of the most recently finished session |
| `sensor.eveus_ev_charger_last_session_duration` | s | Duration of the most recently finished session. Home Assistant's own cards show seconds as a number; set the entity's unit to hours (h) in its settings to see `1h 36m`. The Eveus card reads any unit |
| `sensor.eveus_ev_charger_last_session_min_voltage` | V | REVE only: the lowest mains voltage of the most recently finished session, as the station recorded it |
| `sensor.eveus_ev_charger_last_session_max_voltage` | V | REVE only: the highest mains voltage of that session |
| `sensor.eveus_ev_charger_last_session_max_box_temperature` | °C | REVE only: the highest box temperature of that session |

Each Last Session sensor is populated when a session finishes and carries `reason` and `finished_at` attributes. On REVE, a charge that ends while the station's REVE interface is not answering keeps the last energy, cost and duration it reported. The two voltage sensors are read from the REVE station itself when the integration starts and after each session ends, and carry `finished_at` only.

</details>

### SOC And ETA, Advanced Mode

Advanced mode provides four `number` entities for SOC settings.

<details>
<summary>Show entities</summary>

| Entity ID | Unit | Range | Default | What it gives you |
| --- | --- | --- | --- | --- |
| `number.eveus_ev_charger_initial_soc` | % | 0-100, step 1 | 20 | Battery SOC at the start of the current charging session |
| `number.eveus_ev_charger_target_soc` | % | 0-100, step 5 | 80 | Target battery level for forecasts and the SOC limit (from 20 %) |
| `number.eveus_ev_charger_battery_capacity` | kWh | 10-160, step 1 | 50 | EV battery capacity |
| `number.eveus_ev_charger_soc_correction` | % | 0-20, step 0.5 | 7.5 | Charging loss correction |
| `sensor.eveus_ev_charger_soc_energy` | kWh | - | - | Estimated energy currently in the EV battery |
| `sensor.eveus_ev_charger_soc_percent` | % | - | - | Estimated battery percentage |
| `sensor.eveus_ev_charger_time_to_target_soc` | Sensor | - | - | Human-readable ETA to target SOC |
| `sensor.eveus_ev_charger_charging_finish_time` | Timestamp | - | - | Absolute finish time for automations and timestamp cards |
| `sensor.eveus_ev_charger_energy_to_target_soc` | kWh | - | - | Grid energy still needed to reach Target SOC (charging losses included) |
| `sensor.eveus_ev_charger_cost_to_target_soc` | UAH | - | - | Forecast cost of reaching Target SOC, following the charger's tariff windows |

</details>

### Adaptive Charging And Schedules

<details>
<summary>Show entities</summary>

| Entity ID | Type | What it gives you |
| --- | --- | --- |
| `select.eveus_ev_charger_adaptive_mode` | Select | Adaptive mode: Off / Voltage / Auto / Power |
| `sensor.eveus_ev_charger_adaptive_charging` | Sensor | Active adaptive mode (Off / Voltage / Auto / Power; Auto 2 on firmware 1.x) |
| `sensor.eveus_ev_charger_adaptive_current_limit` | A | Current cap selected by adaptive mode |
| `number.eveus_ev_charger_undervoltage_threshold` | V | **Undervoltage threshold** — Voltage-mode trigger (210–220 V) |
| `switch.eveus_ev_charger_schedule_1_enabled` | Switch | Enable or disable schedule slot 1 |
| `time.eveus_ev_charger_schedule_1_start` | Time | Schedule 1 start time |
| `time.eveus_ev_charger_schedule_1_stop` | Time | Schedule 1 stop time |
| `number.eveus_ev_charger_schedule_1_current_limit` | A | **Schedule 1 Current limit** |
| `switch.eveus_ev_charger_schedule_1_current_limit_enabled` | Switch | **Schedule 1 Current limit enabled** |
| `number.eveus_ev_charger_schedule_1_energy_limit` | kWh | **Schedule 1 Energy limit**; not created on REVE |
| `switch.eveus_ev_charger_schedule_1_energy_limit_enabled` | Switch | **Schedule 1 Energy limit enabled**; not created on REVE |
| `sensor.eveus_ev_charger_schedule_1` | Sensor | Schedule 1 summary and attributes |
| `switch.eveus_ev_charger_schedule_2_enabled` | Switch | Enable or disable schedule slot 2 |
| `time.eveus_ev_charger_schedule_2_start` | Time | Schedule 2 start time |
| `time.eveus_ev_charger_schedule_2_stop` | Time | Schedule 2 stop time |
| `number.eveus_ev_charger_schedule_2_current_limit` | A | **Schedule 2 Current limit** |
| `switch.eveus_ev_charger_schedule_2_current_limit_enabled` | Switch | **Schedule 2 Current limit enabled** |
| `number.eveus_ev_charger_schedule_2_energy_limit` | kWh | **Schedule 2 Energy limit**; not created on REVE |
| `switch.eveus_ev_charger_schedule_2_energy_limit_enabled` | Switch | **Schedule 2 Energy limit enabled**; not created on REVE |
| `sensor.eveus_ev_charger_schedule_2` | Sensor | Schedule 2 summary and attributes |

Each schedule has its own current and energy caps with separate enable switches.

</details>

### Diagnostics And Maintenance

<details>
<summary>Show entities</summary>

| Entity ID | Unit | What it gives you |
| --- | --- | --- |
| `sensor.eveus_ev_charger_connection_quality` | % | Recent polling success, latency, and health attributes |
| `sensor.eveus_ev_charger_ground` | Sensor | Ground status |
| `sensor.eveus_ev_charger_time_drift` | s | Charger local clock vs Home Assistant local time (0 = in sync; a steady ±3600 means a wrong Time Zone or DST mismatch) |
| `sensor.eveus_ev_charger_box_temperature` | °C | Charger body temperature |
| `sensor.eveus_ev_charger_plug_temperature` | °C | Plug temperature |
| `sensor.eveus_ev_charger_battery_voltage` | V | Charger backup battery voltage |
| `sensor.eveus_ev_charger_leakage_current` | mA | Leakage current, two decimals; Eveus firmware reports hundredths of a milliampere, shown here as mA |
| `sensor.eveus_ev_charger_leakage_current_peak` | mA | Fast leakage reading: the charger's quick estimate, not a stored maximum |
| `sensor.eveus_ev_charger_wifi_signal` | dBm | Charger Wi-Fi signal |
| `select.eveus_ev_charger_time_zone` | Select | Charger time-zone offset, `-12` to `+14` |
| `button.eveus_ev_charger_sync_time` | Button | Push Home Assistant time to the charger |
| `button.eveus_ev_charger_reset_counter_a` | Button | Reset counter A |
| `button.eveus_ev_charger_reset_counter_b` | Button | Reset counter B |

</details>

## Privacy And Diagnostics

Home Assistant stores connection details, SOC settings and the last-session summary. Entity history follows your Recorder settings. Diagnostics downloads redact credentials and identifying fields before export. Charger communication stays on your LAN.

## License

MIT.
