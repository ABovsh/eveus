# Changelog

## Unreleased

### 🐛 Fixed

- **REVE: the SOC limit could let a car charge past Target SOC after a power cut.** It took a stop in the first minutes after the plug-in and a power cut right after it, also when the network was down or Home Assistant restarted then.
- **The SOC limit missed a car swapped while Home Assistant restarted.** When the limit had stopped the first car, the next one could charge past Target SOC.
- **The SOC limit could stop a charge again right after you resumed it.** It took turning Stop Charging off in Home Assistant within seconds of the stop at Target SOC.
- **Battery level was several percent low after some power cuts.** It took a crash of Home Assistant or a network outage together with the cut, or a car whose sensor had not reported since the charge began. With the SOC limit on, the charge could then run past Target SOC.
- **Eveus 1.33: battery level fell back after a Stop or a power cut.** This firmware starts a new session then. The energy delivered before is now kept, also when the car's sensor is asleep.
- **Battery level was too low when Home Assistant missed the start of a scheduled charge.** After a restart or an outage, the car's reading from before the charge was taken as the level now.
- **Initial SOC typed during a charger fault kept the car's own reading out.** With no car connected before the fault, the next charge started from the typed value.
- **Target SOC, Initial SOC and the SOC limit switch could go back to old values after a Home Assistant crash.** Changes from the last 15 minutes were lost: a limit you had just turned on could be off again.
- **The SOC limit switched itself off when the charger ignored a command.** The charger had accepted turning Disable all limits off but left it on. A reload right after that no longer matters either.
- **REVE: Stop Charging showed on for up to a minute while the car was charging.** It took a power cut and a network outage right after a stop at Target SOC.
- **REVE: Last Session showed 0 kWh for a charge whose energy was never read.** It now shows Unknown.
- **REVE: Last Session energy and cost could miss the last minutes of a charge.** The charge ended soon after a gap in the charger's detailed data.
- **REVE: Last Session voltages and box temperature stayed from the older charge after an unseen replug.** They are now read again when a new session is found.
- **REVE: Manual mode could stay on for the next car.** It took a replug during a Stop, during a gap in the charger's detailed data, or while Home Assistant restarted.
- **Session Cost statistics were wrong when a new charge began unseen.** Part of a cost was lost, or the whole cost was added twice after a Home Assistant crash.
- **Counter A and B cost since a reset could be added to the long-term statistics twice.** It took a Home Assistant crash within a quarter of an hour of the reset being seen.

## 4.35.0 - 2026-12-23

### 🔧 Changed

- **Card: a new look for every card.** The status line, battery figures and current slider are larger, and the sections form one list. Controls stay the same, and saved cards need no changes.
- **Card: the current slider is always labelled “Current”.** It no longer changes to “Set to” while the charger is online.

### 🐛 Fixed

- **Eveus 1.x and 2.x: Adaptive Charging showed Unknown in Auto 2.** Adaptive Mode already named the mode; the sensor now does too.
- **During a scheduled charge, the finish time and cost ignored the end of the schedule.** Whatever does not fit before it closes is now counted in the next window.
- **The SOC limit forgot its stop if Home Assistant reloaded in the next few seconds.** The “SOC limit reached” event still comes, and a charge you resume is not stopped again.
- **Counter A and B energy and cost could be added to the long-term statistics again.** It took a Home Assistant restart or crash during a charge while the charger was starting too. This no longer looks like a reset.
- **The SOC limit could turn itself off if you turned it on right after turning off “Limit: disable all”.** A late reading from the charger no longer switches it off.
- **Card, REVE: schedule times could stay at a small size.** Beside tariff rows, one fit in a narrow or unfinished layout kept them small until the section was redrawn.
- **Card: labels no longer lose their last letters on a phone.** “Tap to resume” is now “Resume”, a unit steps aside when its label needs the room, and the Ukrainian “Адаптивне заряджання” takes two lines on a narrow card.
- **REVE: Last Session voltage and box temperature stayed from an older charge if the car was unplugged during a charger fault.** They are read again once the fault clears.
- **Controls could go back to old values for a minute after a Home Assistant restart.** It took a setting changed while Home Assistant was off and a missed reply right after it started: Stop Charging, for example, showed off while it was on.
- **A charge that started or ended just as one reply was lost was not announced.** The events, and Last Session after a finish, now come when the next reply arrives within a minute.
- **A scheduled charge that began while the charger was offline could run past Target SOC.** If the car had not reported its battery since the plug-in, SOC came out too low by the energy already delivered.
- **Battery level fell for a moment after a power cut during a charge.** It showed Initial SOC until the energy counted before the cut was added back, which could start an automation.

## 4.34.1 - 2026-12-17

### 🔧 Changed

- **Card: the Battery tiles stay visible when a plugged-in car stops at its Target SOC.** With the SOC limit on, the Target tile shows “Target reached” and “Hold to edit target”.
- **Card: the light theme has clearer contrast.** Status text, battery figures and active buttons stand out more, while inactive buttons and tiles are more subdued.
- **Card: the current slider says “Set to” when the charger is online.** The actual-current tick lines up with the slider position for the reading shown in the Meter.
- **Card: finish times show the day when charging runs past midnight.** The Target tile and Status show “Tomorrow” or “tomorrow” for the next day, and a date for later days.
- **Card: folded Limits shows which limits are on.** It shows the Target SOC percentage when that is the only active limit, or the number of active limits otherwise.
- **Card, Eveus: the Ukrainian “Disable all” button is clearer.** In Limits it now says “Вимкнути всі” in place of “Без лімітів”.
- **Card, REVE: locked limits show a padlock.** If the Target SOC control is available while session limits are locked until charging, the note starts with “Target SOC is editable now.”
- **Card: faults and overheating stand out in Safety.** An alert shield flags the problem and any affected Safety reading is highlighted.

### 🐛 Fixed

- **The low house battery automation no longer mishandles brief dips or an already-low battery.** Recovery ends retries, and a new dip or low battery at Home Assistant restart or automation save gets a two-minute check.
- **The grid automations no longer leave charging running during an outage or stopped after it.**
  - Saving the grid outage automation during an outage starts a fresh five-minute check if the voltage sensor still reads below the threshold.
  - The grid return automation waits up to an hour for an unreachable charger, requires five uninterrupted minutes above the return threshold and sends the release again if the charger missed it.
- **Session Cost statistics no longer undercount a new charge that starts while Home Assistant is offline.** The full cost counts when the charger's session clock shows that a new session began.
- **Eveus: “Limit: SOC enabled” no longer stays on after a quick toggle of “Limit: disable all”.** It switches off as soon as the charger accepts Limit: disable all and stays off until you re-enable it.
- **Eveus: Stop Charging no longer shows on incorrectly during a charge at startup on firmware 1.33.** While identifying 1.x or 2.x firmware, Home Assistant shows unknown and blocks commands that could use the wrong format or units, asking you to retry in a few minutes.
- **REVE: a replug missed while Home Assistant was offline or the charger was unreachable no longer carries the previous charge over.**
  - The SOC limit reads the configured car sensor before deciding whether to stop, instead of the previous charge's Initial SOC.
  - Before REVE_PLUS 1.0.3, Manual Mode clears when the session clock shows a new charge, so the limits can be set.
- **REVE: releasing Stop Charging no longer restores One Charge after you cancel it in the charger app.** Home Assistant checks whether One Charge is still on before sending Stop Charging.
- **REVE: a saved limit value is no longer lost around a failed reading or an unplug.**
  - A limit that is off keeps showing its saved value, not 0, when the detailed charger reading fails.
  - An edit made just as the car is unplugged is refused instead of replacing the saved value.
- **REVE: Last Session sensors no longer show an older charge or become unknown after the charger was unreachable.**
  - Last Session Min Voltage, Max Voltage and Max Box Temperature read the newest record once the charger answers after an unplug it missed.
  - Last Session Energy, Cost and Duration keep the last reported values when a charge ends while the REVE interface has not answered for over five minutes.
- **Card: an open edit no longer applies to another charger.** If the card has no charger selected and switches after its current charger is removed from Home Assistant, it closes open editors and lists.

## 4.34.0 - 2026-12-12

### ✨ New

- **REVE: Session Min Voltage and Session Max Voltage.** The lowest and highest mains voltage of the running session, as the station measures it, on REVE_PLUS 1.0.6 and later. Unknown until the station has a reading; enabled by default.
- **REVE: Session Max Box Temperature and Last Session Max Box Temperature** (diagnostic, enabled by default). The highest box temperature of the running session, on REVE_PLUS 1.0.6 and later, and of the last finished session, as the station recorded it.
- **Card: the session shows its voltage range while the connector is in** (`223–230 V`), beside energy, cost and time, on REVE_PLUS 1.0.6 and later. With the connector pulled out, the last session's range shows as before; `session.voltage` under `hide:` hides both.
- **Card: the session shows its highest box temperature** after the voltage range, live and for the last session; hide it with `session.temp`.
- **REVE: Leakage Current also on REVE_PLUS 1.0.6rc** with controller GRM070A-R3.05.7.

### 🐛 Fixed

- **An ignored "Ground is missing" notice came back after the charger read ground as present for a while**, as some chargers without protective earth do while a car is plugged in. Once ignored, it now stays ignored until you unignore it in **Repairs**; a notice you have not ignored still clears when ground returns.
- **An ignored OCPP, clock, backup battery or REVE readings notice came back after the integration reloaded**, for example after you changed its options. It now stays ignored.
- **After a Home Assistant restart, an ignored clock or backup battery notice hid the next problem.** The notice was not removed when the problem went away, so a later clock drift or low battery was ignored too. Now it is removed, and the next problem shows again.
- **Card: Limit: SOC enabled could not be switched while the charger was off**, although Target SOC could be changed then. Both are kept by Home Assistant and now work while the charger is off.

## 4.33.0 - 2026-12-05

### ✨ New

- **REVE Cloud** (diagnostic, REVE only, disabled by default) shows whether the charger is connected to its cloud server, to help diagnose connection problems.

### 🔧 Changed

- **The SOC limit works from a Target SOC of 20 %.** Below 20 % it stopped a charge as soon as it began, and at 0 % it never stopped one. A Target SOC set below 20 % now turns **Limit: SOC enabled** off, with the reason in the logbook, also after a restart. Turning the limit on below 20 % is refused, and the card's toggle is unavailable until Target SOC is 20 % or more. Raising Target SOC again does not turn the limit back on. Target SOC still takes 0–100 %, and the forecasts read "Target reached" for a target already met.

### 🐛 Fixed

#### All chargers

- **Commands could run in a different order than you gave them.** A Stop could overtake an earlier Stop release or One Charge and be undone by it; commands now run in the order given.
- **A command whose reply was lost was not checked.** Home Assistant now reads the charger again after it, and a Counter A or B reset without a reply shows at once.
- **Energy totals could drop to zero after brief power cuts, and Counter A and B could keep their old totals after a reset.** A meter now needs three consecutive valid readings below its previous total before it counts as a reset, and a reset shows its first reading even after a brief connection loss.
- **Number controls sometimes jumped back after you changed a value.** They now show the setting sent while the charger catches up.

#### SOC

- **The SOC limit sometimes stopped a charge again after you resumed it, also after a Home Assistant restart or reload, or missed the next charge after an unplug.** It now stops once per plug-in at your target, remembers that stop until the connector is pulled out of the car, and applies any higher target you set.
- **A restart with Disable all limits on turned the SOC limit off**, even though you had turned it on again. It now turns off only when Disable all limits is switched on, also while Home Assistant was off, or when Target SOC is below 20 %.
- **A SOC stop could go without `eveus_soc_limit_reached`** when the charger's reply was lost or Target SOC was raised in the meantime. The event now arrives, with the exact `target_soc`.
- **A charger restart with the car plugged in sent SOC back to Initial SOC**, so the SOC limit could let the car charge past its target. The charger starts a new session at 0 kWh; Initial SOC now grows by the energy counted before the restart. A value you set while the charger was not answering is kept.
- **Initial SOC: a value typed before the car was plugged in kept the car sensor from being read.** The car sensor is now read at every plug-in; the typed value is used only if the car sensor gives no reading.

#### REVE

- **A schedule window that closed mid-charge read Charge Complete with Waiting for Activation**, and `eveus_charging_finished` and Last Session said `complete`. REVE reports that stop as Charge Complete rather than Connected; Not Charging Reason now reads Waiting for Schedule, and the event says `schedule`. An automation that waits for `reason: complete` at the end of a schedule window should match `schedule`.
- **A charge plugged in while Home Assistant or the charger was offline could run past Target SOC** when the earlier plug-in had already stopped at that target and neither session counter went down. The charger's session clock, which runs on through a Stop, now tells such a plug-in apart.

- **Stop Charging and One Charge could undo each other, because REVE keeps both in one setting.** Stop Charging now always outranks One Charge: One Charge turned on during a stop starts the charge when the stop is turned off. Turning either off keeps the other, does not undo a Pause made in the charger's app, and leaves manual mode only when the charger is in it.
- **Stop Charging and One Charge became unavailable when schedules and tariffs could not be read**, and the SOC limit then could not stop. They now follow every reading of the charger.
- **Home Assistant could report that the SOC target was reached while the car kept charging.** It now checks the charger's Stop status and retries if charging continues.
- **A limit value could switch a limit back on or off against your choice, also one just changed in the app.** The value now follows the limit's state on the charger.
- **Manual Mode could be wrong after a restart or a replug, and releasing Stop Charging looked failed while the charger stayed in it.** Manual Mode now follows the current plug-in, and Stop Charging shows off with a note that the exit could not be confirmed.

#### Eveus 1.x, 2.x and R3.01.8

- **1.x and 2.x: a charger fault could appear as Charging and trigger charging-started automations.** The firmware is now checked before ambiguous readings are interpreted.
- **1.x and 2.x: readings could stall after the charger reconnected.** New readings now appear while the firmware check runs.
- **R3.01.8: an energy limit set in Home Assistant was 100 times too large**, because that firmware expects tenths of a kWh. Other firmware was not affected.

#### Card

- **A confirmation or Turn off button could act on a changed state or on another charger.** It acts on what it shows.
- **Turning a REVE schedule day on or off could undo days changed in the charger's app.** The card now reads the days again and changes only the day you tap.
- **Target SOC could not be changed while the charger was offline, or in Limits when SOC settings were also on the card.** It can be changed in both places at any time.

#### Blueprints

- **"Resume charging when the grid returns" lifted any Stop Charging, also after a voltage sensor blip or a Home Assistant restart.** It now lifts only a stop that came on while the grid was gone, that is below the new **No grid below** (100 V, as in the stop blueprint) or with no reading, so a SOC or low-battery stop made while the car's load pulls a weak grid down stays on. A Stop that is already on when Home Assistant starts is not lifted; turn Stop Charging off yourself. **Grid is back above** is now 181–250 V; existing automations keep their value.
- **"Stop charging when the grid is gone" and "Stop charging on low house battery" tried once.** They now try again every 5 minutes, the grid one also after a Home Assistant restart during an outage, report a missing sensor or switches of two different chargers, and the low-battery one ignores a battery % outside 0–100.

### 🧹 Other minor fixes

- **All chargers:**
  - A charging current change of exactly 0.2 A is shown.
  - A charger that is off since Home Assistant started is polled every 60 s, not 30 s.
  - Session Cost statistics start a new period after a replug Home Assistant did not see.
  - An ignored fault notice stays ignored until the fault clears.
  - A SOC stop right after Disable all limits was accepted waits for the next reading.
  - Late charger replies no longer replace the saved readings at shutdown, or, on Eveus firmware, ask for the password again after a disable or reload.
  - The device page keeps the real firmware and model after a restart with the charger off, and on 1.x and 2.x until the charger reports its version.
  - Out-of-range schedule times from the charger no longer stall the cost estimate.
  - The car SOC sensor list no longer offers this integration's own sensors.
  - Setup says the model is wrong when it is below the charger's current; reconfigure, reauthentication and repair keep the entry name you gave; reauthentication works for entries added before version 1.0.
- **REVE:**
  - Each failure has its own message: a limit whose window closed while the command waited, a failed check after turning a limit off, an unreadable reply and a permanent HTTP error. A limit turned off whose checks all went unanswered is read back and reported as not answering, not as refused.
  - On REVE_PLUS 1.0.3 and later, the manual-mode message for limits also says to turn off Stop Charging and One Charge.
  - Adaptive Mode no longer offers Power, which REVE rejects.
  - The Time, Energy and Cost limits start at one step instead of 0, which could not be turned on. To clear a limit, turn its switch off.
  - A limit value set while the limit is off is refused when it cannot be saved.
  - Last Session Min and Max Voltage are created after a restart with the charger off.
  - Forecasts wait for a measured value while only the older status page answers.
  - The old Eveus login is no longer sent after an update to REVE.
  - Only a schedule change discards schedules just read, not a current or clock change; one unreadable schedule no longer discards the readings.
  - Force Refresh reads the charger at once, also within a minute of a failed read.
- **Eveus 1.x and 2.x:** the tariff shows the new price after a firmware update during an outage once its units can be read reliably.
- **Card:**
  - A refused Charging Current change shows a message.
  - After removing the last charger and adding one again, the card is registered again without a restart.
  - Removed or disabled entities, and REVE after a restart with the charger off, show at once without a page reload.
  - The month line names the right month just after midnight on the 1st, and last month stays while the new one has no data.
  - Durations, ages and dates are shown one way, and colours follow the shown number (79.6 °C was a green 80°).
  - Waiting for Schedule · from HH:MM finds the next start in every enabled REVE schedule.
  - The time zone hint keeps Sync Time, only a drift of more than 10 minutes counts, and Auto is not offered for a fractional-hour offset.
  - An unavailable limit switch no longer counts as confirmation that the limit is off, and the REVE lock note names only the Energy, Time and Cost limits.
  - Sync Time waits for the result before showing Sent and accepts one press at a time.
- **Blueprints:** the charging session notification writes "—" for values the charger did not report, and the cost has two decimals.

## 4.32.1 - 2026-11-29

### ⚠️ Breaking

- **Eveus: Leakage Current was shown 100 times too high and raised a false leakage notice.** It now shows mA (34 is 0.34 mA), and a leakage notice appears only when the charger reports a leakage fault. Closes [#25](https://github.com/ABovsh/eveus/issues/25) reported by @pirelly.
- **Eveus: Leakage history before 4.32.1 is 100 times higher.** An automation that compares Leakage Current or Leakage Current Peak with a fixed number needs that number divided by 100. The card no longer colours the leakage reading. REVE and firmware 1.x and 2.x are unchanged.

## 4.32.0 - 2026-11-25

### ✨ New

- **Eveus 1.x and 2.x: Household Socket 16 A switch.** When enabled, Home Assistant caps the charging current and both schedule current limits at 16 A. Tap the household socket item in the card's Safety row to switch between 16 A and full current. The card asks for confirmation before allowing full current.

### 🐛 Fixed

- **Card: the time zone is no longer cut off on a phone.** The time zone is sized to the text it shows; when the Charger clock row is still short of space, it hides icons, the section label and the Sync text instead.
- **Card: the last session's figures are separated and a little smaller,** so energy, cost, duration and voltage no longer run together.
- **REVE Leakage Current shows the leakage in whole mA, as the charger's display shows it,** on REVE_PLUS 1.0.5 with controller GRM070A-R3.05.7. It is for information only: no notice or colour comes from it, and the card's Safety row shows it without colour. Other REVE versions keep it unavailable; Leakage Current Peak stays unavailable because REVE reports no such reading.
- **Eveus 2.x is supported like 1.x.** Chargers of the second hardware generation were treated as newer firmware, so their controls and states were read the wrong way.
- **Eveus 1.x is recognized even when the charger does not answer at Home Assistant startup.** The firmware check is retried every 5 minutes; until then controls used the newer firmware form.
- **Eveus 1.x schedule, limit and Stop Charging switches show the charger's real state.** Home Assistant reads them from the charger's combined status, also on 1.x versions that do not report each switch separately; the card offers Stop while charging and Resume after a user stop. Early 1.x versions accept these switches only from the charger's own page; update to the latest 1.x firmware to change them from Home Assistant.
- **Eveus 1.x schedules can be viewed and edited in Home Assistant.** The integration reads and writes both schedules' times, current limits, and energy limits using the charger's settings.
- **Eveus 1.x limits match the charger's page.** Limit: Energy is set in kWh (a limit set from Home Assistant was 1000 times too large) and moves in 0.5 kWh steps, energy and cost limits keep fractions (10.5 kWh was sent as 10), and Limit: Time goes up to 96 hours in 1-minute steps.
- **Eveus 1.x Car Connected follows the charger.** During a Stop or a schedule or limit hold, it is unknown if the pilot signal is indeterminate. Stop and Resume no longer report the car disconnecting and reconnecting. A hold with no car plugged in shows Standby instead of Charge Complete.
- **Eveus 1.x Adaptive Mode matches the charger's page.** It offers Auto 2, and Undervoltage threshold can be set from 150 to 220 V in 5 V steps.
- **Eveus 1.x Minimum voltage shows the charger's setting.** Firmware 1.55 reports it; where the charger omits it, Home Assistant shows it as unknown until the first successful command and then remembers it.
- **Eveus 1.x Ground Protection shows and sets the real state.** It showed on while protection was off, and turning it on turned protection off.
- **Eveus 1.x tariff sensors show the configured prices and the active rate.** Tariff windows also apply to the estimated cost to reach the target SOC; schedule windows are left out of it while the charger's schedules are suspended.

## 4.31.1 - 2026-11-23

### 🐛 Fixed

- **Eveus: fixed Connect to OCPP that could not be turned off on some firmware.** Closes [#24](https://github.com/ABovsh/eveus/issues/24) reported by @duntor9055.
- **Better compatibility with Eveus firmware 1.x: controls and every status code.** Controls, One Charge included, are sent the way the charger's web page sends them. State and Substate name faults, limit stops, adaptive pauses and pilot states; a stop by the user with the car plugged in shows Connected with Substate Limited by User instead of Standby.
- **REVE keeps an edited energy, time or cost limit through an abrupt restart.** The limit is saved before the change is confirmed while it is off.
- **Card: switching chargers discards pending schedule edits** and asks again before stopping a charge or resetting a counter on the newly selected charger.
- **Card: monthly energy totals stay in kWh** even when Home Assistant displays the Total Energy sensor in Wh or MWh.

## 4.31.0 - 2026-11-12

### ✨ New

- **REVE: Last Session Min Voltage and Last Session Max Voltage.** The lowest and highest mains voltage of the last finished session, as the station recorded it. Read from the station when the integration starts and after each session ends, so a session that ended while Home Assistant was down is still shown. REVE only; enabled by default.
- **Card: the last session shows its voltage range** (`221–231 V`) beside energy, cost and duration. Hide it with `session.voltage` under `hide:`.
- **New blueprint: stop charging when the grid is gone.** For a charger powered through an inverter: once a grid voltage sensor has read below 100 V, `unavailable` or `unknown` for five minutes, it turns on **Stop Charging**, unless **One Charge** is on. The reading is compared in volts whether the sensor shows V, mV or kV. Requested in [#23](https://github.com/ABovsh/eveus/issues/23) by @capodecapi2025-source.
- **New blueprint: resume charging when the grid returns.** Once the voltage, in volts whatever unit the sensor shows, has stayed above 190 V for five minutes, it turns off **Stop Charging**, unless **One Charge** is on; the charger's schedules and limits then decide when the car charges. Requested in [#23](https://github.com/ABovsh/eveus/issues/23) by @capodecapi2025-source.
- **Card: fits the charger's state.** On a card with Status, an offline charger shows only the status and the last session. Standby and Stopped use the same compact layout: Battery SOC and Meter are hidden; Charger clock, Safety, the session and section order stay. Turn it off with **Fit to the charger's state** in the editor, or `adapt: false`.
- **Card: Offline and Stopped say since when,** like Charging and Standby: `Offline · since 14:02 | 3h ago`, `Stopped since 21:40`. The time comes from Home Assistant's recorder, so a restart does not reset it.

### 🔧 Changed

- **REVE: Adaptive Current Limit updates from the REVE interface when available.** Older firmware continues to use the charger's `/main` page.
- **Card: energy and cost totals take less space.** They show whole kWh and whole currency amounts; session readings share one font size that fits the row.
- **Card: a folded row's summary shrinks to fit** instead of being cut off, for example with larger text set on the phone.

### 🐛 Fixed

- **Initial SOC from the car is no longer offset on REVE when only `/main` answers.** The session energy shown then is the last one read through REVE's interface; the car's reading was rebased against it, which left every SOC figure and the SOC limit a few percent off for the rest of the charge. Filling now waits for a fresh reading, and the SOC limit does not stop a charge on such a held reading either.
- **SOC Percent no longer drops to Initial SOC when the charger stops reporting session energy with a car plugged in.** After a full charge, a REVE interface outage published 20 % instead of 100 %. SOC Percent, SOC Energy, Energy to Target SOC and Cost to Target SOC now read `unavailable` until the energy is reported again; with no car plugged in they still show Initial SOC.
- **REVE: a limit value set while the limit is off survives a reload or restart.** Turning the limit on afterwards applied the charger's older value instead, for example 50 kWh instead of the 20 kWh you set.
- **REVE: turning a limit on or One Charge off applies what you last set, even when a poll was under way.** A poll that started before your change could bring back the previous limit value, or make **One Charge** off release a **Stop Charging** you had just turned on. A schedule you had just changed could also show its previous setting for up to five minutes.
- **REVE: a schedule change still waiting for the charger is dropped when the integration is reloaded or removed,** and reported as failed. Before, it could change the charger's schedules after the integration had stopped.
- **Counter A and Counter B no longer return to their old value after a reset and a sudden Home Assistant stop.** The reset is saved before it is shown, so the energy dashboard and utility meters do not count the old total again.
- **Charger behind an HTTPS proxy: repairing the connection keeps HTTPS when you type the address without `https://`.** It used to check the new address over plain HTTP, credentials included. Typing `http://` still switches to HTTP.
- **Users who may not see the charger's entities can no longer read its schedules and tariffs through the card.** The card's entity lookup also lists only entities the user may see.
- **Card: readings are right when Home Assistant shows a sensor in another unit.** With Home Assistant on °F, or a sensor set to kW, A or kV in its settings, the card took the shown number as °C, W, mA or V: Safety called a healthy charger hot (or missed a 40 mA leak) and Meter showed 0.0 kW. The card now converts each reading back to the charger's unit.
- **Blueprint "Stop charging on low house battery": the battery voltage is compared in volts** whatever unit the sensor shows. A sensor in mV never stopped the charge.
- **Card: the SOC limit stays on while One charge is on.** Home Assistant stops the charge at Target SOC whatever One charge does, but the card showed this limit as ignored. With only the SOC limit on, Limits no longer says One charge ignores it.

## 4.30.0 - 2026-10-30

### ✨ New

- **New switch: Follow HA Time Zone keeps the charger on Home Assistant's time zone, daylight saving included.** The charger holds one fixed offset, so it ran an hour off after every clock change. With the switch on, the integration writes Home Assistant's offset once three polls in a row disagree, and **Time Zone** cannot be set by hand; **Sync Time** stays manual. Off by default. The clock-drift notice offers both ways: set **Time Zone** by hand, or turn the switch on. Closes [#21](https://github.com/ABovsh/eveus/issues/21) requested by @ababak.
- **Card: Auto, the first choice in the Time zone list, turns Follow HA Time Zone on.** Choosing a zone while Auto is on turns it off first.
- **Card: Status says since when no car is plugged in.** It reads `Standby since 09:32 · Cable Not Connected`, with yesterday, the weekday or the date for an earlier day, as for a charge. Follow-up to [#20](https://github.com/ABovsh/eveus/issues/20) requested by @ababak.
- **Card: power and current beside a running charge can be hidden.** They repeat the Meter section. Untick **Power · current** under the Status section's settings icon, or add `status.power` to `hide:` in YAML; why a charge runs slow and the finish time stay. Follow-up to [#20](https://github.com/ABovsh/eveus/issues/20) requested by @ababak.

### 🐛 Fixed

- **The SOC limit no longer stops a new charge on the previous charge's Initial SOC.** With a car SOC sensor, the car's reading is applied before the limit decides, also right after a Home Assistant restart.
- **The SOC limit also applies to a charge that began between two polls.** After a limit stop, pulling the connector out and plugging it in again, or power-cycling the charger, within one poll left the new charge without the limit.
- **Initial SOC is filled from the car again when the unplug happened while the charger was switched off.** The charger's session time starting over now marks the new plug-in; before, only an unplug Home Assistant saw did, so the previous charge's value stayed.
- **An Initial SOC set by hand is no longer overwritten when the car sensor comes back.** It stays until the next plug-in, also through a reload.
- **Last Session Duration shown in hours keeps its value through a restart.** Each restart read the saved hours as seconds, shrinking the duration 3,600-fold; Last Session Energy shown in Wh or MWh was rescaled the same way.
- **Last Session keeps its energy, cost and duration when the charger's final poll reports a corrupt value.** The last charging poll's reading is used instead.
- **A clock that is whole hours off on a charger already in Home Assistant's time zone is now sent to Sync Time.** The clock-drift notice blamed the Time Zone instead, and the card's Set UTC button offered a zone that only hid the error.
- **Removing a charger deletes its saved meter readings.** A save still pending at removal wrote them back to Home Assistant's storage.
- **REVE: a new charge is no longer stopped at Target SOC on the previous charge's energy.** When the car was unplugged and plugged in again while REVE's interface was not answering, the old session's readings stayed for up to five minutes; they now wait for fresh data.
- **REVE: schedules and tariffs changed in the app reach Home Assistant within five minutes again.** Every Stop or One Charge sent from Home Assistant postponed that refresh, and a slow schedule change could overwrite a newer Stop state or tariff.
- **REVE: Not Charging Reason reads Waiting for Schedule for any schedule on in the app.** Only Schedule 1 and 2 counted; with only a later schedule on, it read Waiting for Activation.
- **REVE: users without control permission can no longer change schedule days.** The card's day buttons now need the same permission as the schedule's switch.
- **REVE: reconfiguring or repairing the connection keeps REVE's set of entities.** With the charger off at that moment, the five entities REVE does not have came back until it answered.
- **Card, REVE: switching the card to another charger while a day change is pending no longer shows the first charger's days.**
- **Card, REVE: a schedule is marked as running, and named as the next start, only on its own days.** A schedule set for some weekdays was shown as running on the others too.
- **Card: Status shows the state and its note in full.** Next to `since yesterday 19:05` the state could lose its last letters, as in `Заряджан…`, and the note was cut off, or squeezed into a one-word column on a narrow card. A note that does not fit beside the state now takes a second line.
- **Card: Battery SOC no longer cuts off what is left to the target on a narrow card.** `21.3 kWh · 92 ₴ залишилось` ran past the tile's edge at 320-360 px; when the numbers leave no room, the word is left out.
- **Card, REVE: a tariff name from the charger's app is always shown as plain text.** A name containing HTML could run a script in the dashboard of anyone viewing the card.

## 4.29.0 - 2026-10-24

### ✨ New

- **A charger without a password can be added with the username and password left empty.** REVE has no web-interface password; with both fields empty the integration sends no credentials.
- **REVE: a repair notice names any reading a firmware update stops reporting.** REVE answers a field it no longer knows with nothing, so the reading would otherwise just stay empty; the notice clears when the field returns.
- **REVE: turning Stop Charging or One Charge off ends manual mode on REVE_PLUS 1.0.3,** once both are off: the schedules and limits apply again without unplugging the car. Earlier REVE versions stay in manual mode until the connector is pulled out.
- **Card, REVE: on REVE_PLUS 1.0.3 Schedules and Limits say what ignores them, with Turn off,** as on Eveus firmware: One charge or Stop turns that switch off; manual mode started in the charger's app turns Stop off. Manual Mode has a `can_turn_off` attribute there.
- **REVE: Manual Mode shows the mode REVE_PLUS 1.0.3 reports.** Earlier REVE versions do not report it; there the sensor follows the commands as before.
- **REVE: Active Rate Cost is the price REVE_PLUS 1.0.3 reports as in effect.** Earlier REVE versions keep the price worked out from the rate windows and the charger's clock.
- **REVE: Plug Temperature, Counter A Cost and Counter B Cost have values on REVE_PLUS 1.0.3.**
- **REVE: four diagnostic sensors for the charger's memory and last start, disabled by default** (REVE_PLUS 1.0.3): REVE Free Memory, REVE Min Free Memory, REVE Largest Free Block, REVE Started. Diagnostics also include them.
- **Card, REVE: the card shows and changes the days of the week of Schedule 1 and Schedule 2.** It also lists the charger's other schedules and its tariffs, read-only and only those set up in the app. While REVE's interface does not answer, the schedules say they are the last read.

- **Card: Status says when a charge started and when it finished.** While charging it reads `since 19:05`, and a finished charge `Charge Complete · at 03:15`. A charge from an earlier day says so: `since yesterday 19:05`, `since Sun 19:05`, `since 13 Oct 19:05`. A stop and a new start show the new start. The time is the `since` attribute of the **State** sensor, which Home Assistant keeps across a restart; when the charger changed state while Home Assistant could not see it, no time is shown. Closes [#20](https://github.com/ABovsh/eveus/issues/20) requested by @ababak.

- **Blueprint "Stop charging on low house battery": stop on the battery voltage.** Choose **Stop when**: battery %, battery voltage, or either, whichever comes first. The % of a large LiFePO₄ battery drifts when it is rarely fully charged or emptied; voltage tells empty reliably, but not 40 % from 60 %, so set it near empty. Existing automations keep stopping on the %. Closes [#19](https://github.com/ABovsh/eveus/issues/19) requested by @ababak.

### ⚠️ Breaking

- **REVE: five entities that never had a value on REVE are no longer created.** REVE schedules have no energy limit and REVE drops "disable all limits" within seconds. Remove `number.eveus_ev_charger_schedule_1_energy_limit`, `number.eveus_ev_charger_schedule_2_energy_limit`, `switch.eveus_ev_charger_schedule_1_energy_limit_enabled`, `switch.eveus_ev_charger_schedule_2_energy_limit_enabled` and `switch.eveus_ev_charger_limit_disable_all` from REVE dashboards and automations. Chargers on Eveus firmware keep them.

### 🔧 Changed

- **Card: the note beside the state in Status is larger and white,** and sits level with the state, instead of small grey text; the row keeps its height.
- **Card: Last Session Duration reads in any unit.** Set the sensor's unit to hours in its settings and Home Assistant's own cards show `1h 36m` instead of seconds, while the card keeps showing the same duration.
- **Dashboard 2.0: standard Home Assistant cards only, plus a REVE variant.** The power and current graphs are built-in trend graphs, so `mini-graph-card` is no longer needed; the dashboard needs Home Assistant 2025.10 or newer. `docs/dashboard.yaml` hides the cards of entities the firmware does not have; `docs/dashboard-reve.yaml` (Ukrainian: `docs/dashboard-reve-uk.yaml`) leaves them out and shows Manual Mode and REVE API. [Details](README.md#dashboard)
- **Cost to Target SOC before a scheduled charge uses the tariffs of the schedule windows.** It priced everything at the tariff in effect now, so at 19:00 a charge that Schedule 1 runs at night showed the day rate (235 ₴ instead of 118 ₴ in one case). On REVE, a schedule that runs on some days only, or an enabled third or later schedule, keeps the price in effect now.
- **The log warns about a password sent over HTTP only when a password is set,** and no longer suggests HTTPS, which the charger does not serve.
- **Energy and cost history updates only after 0.1 kWh.** Session, total and A/B energy and session and A/B cost were written once a minute while charging; they are now written at most once a minute and only after 0.1 kWh has been added since the last write (about every second minute at 3.6 kW, every minute from 6 kW). The end of a charge, a new session, a counter reset and an outage still write at once, so totals and the Energy dashboard stay exact; the hour a small amount falls into can shift by at most 0.1 kWh.
- **REVE: a third fewer requests to the charger.** Schedules and tariffs come in the same request as the readings: 72 instead of 108 requests an hour while idle.
- **REVE: the REVE API sensor turns off only when REVE's interface stops answering.** One missed reply turned it off for 30 seconds several times a day; it now takes two failed reads in a row.
- **REVE: a setting REVE's interface did not answer says so.** The error asks to try again in a few minutes instead of saying the charger did not accept the change.
- **REVE: the integration waits 10 seconds for REVE's interface, up from 6.** A REVE_PLUS 1.0.3 charger without internet answers in about 5 seconds and at times in 7, so the shorter wait could fail a read or a setting there.
- **Card: with nothing flowing, Meter is one slim voltage row** instead of zero power and current tiles.
- **Card: the cost to go before a charge shows its price per kWh,** and the battery tile drops "from" until the SOC has moved.
- **Card: Charger clock shows the charger's time while its clock is right,** instead of a drift of a few seconds. From 10 minutes off it shows the drift in red, next to Sync.
- **Card, REVE: no OCPP button.** Buttons shows One charge and Stop only on REVE; the Connect to OCPP switch itself is unchanged.
- **Card: the card redraws only the sections that changed,** so a tap during a charge is no longer lost to a redraw, and it does less work on each Home Assistant update.

### 🐛 Fixed

- **A charger restart no longer counts Total Energy and the counters a second time.** A starting charger can report them as 0 for one poll; Home Assistant took that as a meter reset, so its energy statistics and any utility meter on Total Energy added the whole lifetime again (5,440 kWh in one day in one case). A lower reading is now kept back until it repeats in three polls, also right after Home Assistant starts; a counter reset from Home Assistant still shows at once.
- **The log no longer warns about `DeviceEntry.config_entries`** when a device trigger of the charger is set up in an automation. Home Assistant 2026.10 and newer log it and stop supporting it in 2027.10.
- **Last Session Duration shows whole seconds in Home Assistant's own cards.** Home Assistant gave it two decimals (5,748.00 s); the Eveus card was not affected.
- **The dashboard install steps work.** The README sent the file, one view, to the raw configuration editor, which refused it with "At path: views - Expected an array value", and its indentation steps turned the sections into broken views. The file now goes into a new view through **Add view → Edit in YAML**, on a new or an existing dashboard, and has no fixed `path` that an existing view could already use.
- **The dashboard's Adaptive Mode icon shows.** `mdi:shield-flash-outline` is not in Home Assistant's icon set, so it was an empty spot and Spook raised a repair.
- **REVE: Active Rate Cost gives the price while REVE's third or fourth rate is in effect.** It was unavailable then, and so was Cost to Target SOC.
- **REVE: Adaptive Current Limit follows an adaptive charge.** It lagged up to five minutes behind the charger; it is now read once a minute while such a charge runs.

## 4.28.0 - 2026-10-18

### ✨ New

- **REVE firmware support.** REVE chargers are recognized automatically, and settings changed in Home Assistant stay in effect. [Details](README.md#reve-firmware)
  - Readings, the session and settings go through REVE's own interface: **Charging Current**, the schedules (their days of the week are kept), **One Charge**, **Adaptive Mode**, **Undervoltage threshold**, **Minimum Voltage**, **Time Zone**, **Sync Time**, **Ground Protection** and the charging limits.
  - **Stop Charging** and **One Charge** send REVE's own start/stop command. The tariff sensors and **Active Rate Cost** follow REVE's rates and their days of the week. **Not Charging Reason** shows **Waiting for Schedule** while a plugged-in car waits for a schedule.
  - Readings REVE does not report, and **Limit: disable all**, which REVE drops within seconds, are unavailable; the card leaves them out. A diagnostic **REVE API** sensor shows when REVE's interface does not answer.
- **Manual Mode (REVE).** After any Stop, **One Charge** or the app's "ignore schedule" start, REVE ignores its schedules and limits until the connector is pulled out of the car. A new binary sensor shows this mode, which the charger does not report: it follows the commands the integration sees or sends and keeps its state through a Home Assistant restart. While it is on, Schedules and Limits on the card say they are ignored.
- **REVE limits can be changed only outside manual mode, while charging or stopped at a limit.** REVE keeps Time, Energy and Cost limits only for the current charge. The card locks them at other times and says why, and Home Assistant refuses the change with the reason. When a limit stops the charge, raise it or turn it off to charge on. Target SOC is not affected.
- **The card tells you when One charge overrides your schedules and limits.** One charge makes the charger start at once and ignore every schedule and limit, so a schedule set while it is on seemed not to work. Schedules and Limits now say so in an amber note with a **Turn off** button (on REVE, the manual-mode note, since turning One charge off does not end that mode); the ignored schedule windows are struck through and the limits shown as suspended, also on a folded row.

### 🔧 Changed

- **Setup says why it cannot reach the charger.** When the address refuses the connection, the dialog says the device there is probably not the charger; when Home Assistant has no route to the address, it says the charger and Home Assistant must be on the same network. The error detail now names the system error, for example `ECONNREFUSED`.

### 🐛 Fixed

- **Confirm questions on the card can always be tapped.** Shown at the bottom of the screen, a question could sit under the next dashboard card, which took the tap; it now opens above every card.
- **Charging finished reports the whole session.** A charge that stopped between two polls lost the energy, cost and time since the last one (0.28 instead of 0.30 kWh), in the event and in the Last Session sensors.
- **A single missed reply no longer flashes every entity unavailable.** After one missed poll the charger is asked again in 15 seconds, inside the grace window, instead of a minute later, when the window was already closing.
- **No false Leakage detected notice on REVE.** REVE reports raw sensor counts in place of the leakage current, which raised the notice on an idle charger. A notice raised before this update stays until you press **Ignore**.
- **Card error messages no longer stay for good.** A refused or unconfirmed change is shown for 30 seconds or until tapped.
- **Scrolling the page keeps a pending current increase.** A touch scroll over the card no longer cancels the Confirm button of a raised **Current**.
- **While One charge is on, the card no longer predicts a schedule.** The battery section drops the schedule's energy estimate, the status no longer names the next start or blames a schedule's current limit for a slow charge, and no schedule glows as running.
- **The schedule time picker is readable in light themes.**
- **Escape closes every question on the card,** including a counter reset and a stop that asks first.
- **The session tariff shows the currency symbol for every currency,** not only for UAH.
- **Counters showing only this month draw no empty row.**
- **The Stop button's state fits on narrow cards.** "Tap to resume" was cut off in a three-button row about 360 px wide.

## 4.27.0 - 2026-10-11

### ✨ New

- **Protection and charging limits cannot be disabled by an accidental tap.** The card asks for confirmation and reports refused or unconfirmed changes; an empty numeric field cancels editing.
- **The card shows where Initial SOC came from.** A small icon on the Battery tile tells whether it was read from the car, set manually, or the car reading could not be used. Hover the icon, or open SOC Percent, for the reason.
- **Every card control reports a refused command.** Counter resets, clock sync and current changes that fail or are not confirmed by the charger now show a message instead of silently reverting.
- **The card respects the system's reduced-motion setting.** Charging pulses and transitions stop when the phone or browser asks for less motion.

### ⚠️ Breaking

- **Seven sensors stop collecting new long-term statistics:** WiFi Signal, Connection Quality, Current Set, Adaptive Current Limit, Active Rate Cost, Energy to Target SOC and SOC Energy. This removes up to about 2,200 database rows a day per charger for settings, estimates and diagnostics. Their current values and ordinary history stay; statistics graphs of these sensors stop updating.
  - **Migration:** Developer Tools → Statistics lists each of them as "no longer has a state class". Delete its old statistics there to clear the entry, or leave it.

### 🔧 Changed

- **Fewer energy and cost history updates.** Session, total and A/B energy and session and A/B cost publish ordinary growth once per minute, with immediate session, reset and availability transitions.
- **Stop moves ahead of waiting settings.** When a numerical setting is changed again before the charger received the previous value, only the newest value is sent, and every one of those calls finishes with the newest value's result.

### 🐛 Fixed

- **Cost forecasts stay responsive at very low power.** Long charging estimates no longer stall Home Assistant while calculating tariff windows; idle estimates use the current tariff even if a residual power reading remains.
- **Legacy charging state ignores impossible readings.** Corrupt power or current values no longer make firmware 1.x appear to be charging.
- **Clock notices wait for a consistent offset.** Different timezone offsets no longer count as consecutive confirmations of the same repair advice.
- **Reloading cancels pending firmware reads.** An old charger connection no longer finishes its firmware request after the integration unloads.
- **Charging no longer stops using an outdated SOC target.** Queued and retried SOC stops recheck the current target, SOC, connection and session before sending.
- **SOC notifications describe the limit that stopped charging.** They use the target and SOC checked before transmission; a manual stop cannot confirm an unsent SOC command.
- **Missing energy and cost readings show unavailable.** The last observed total is preserved before a missing reading; a connection loss keeps the sensor unavailable until a valid reading returns, including zero.
- **The card follows renamed entities.** Renaming an Eveus entity no longer leaves the card showing no connection until the page is reloaded.
- **Month energy and card mode belong to the selected charger.** Switching the card or its editor to another charger no longer shows the previous charger's monthly totals or picks the wrong Advanced/Basic mode.

## 4.26.0 - 2026-10-01

### ✨ New

- **Adjustable card section sizes.** Choose Small, Normal or Large in the card editor or YAML. Small folds controls into a single line; Normal keeps a section expanded; Large enlarges readings in Battery SOC, Meter, Session and Counters when they contain up to two items. Suggested in [#16](https://github.com/ABovsh/eveus/issues/16).

### 🔧 Changed

- **Charging-finished events distinguish schedule and limit stops from a full battery.** The new `reason` values are `schedule` and `limit`. Automations matching `reason: complete` now run only when the car ends the charge itself. Last Session sensors report the same reason.

### 🐛 Fixed

- **Accurate charging status after a schedule or limit stop.** Not Charging Reason and the card now show Waiting for Schedule or the reached limit instead of Charge Complete. The card also shows when the next schedule starts.
- **Better text fit on phones.** Ukrainian labels no longer clip in the SOC, Stop and Counters sections, and fault advice wraps on narrow cards. Text fitting also works after returning to the dashboard.
- **Reliable feedback for card controls.** A delayed failure from an earlier command or a card configuration change no longer clears the pending indicator for the latest action.

## 4.25.0 - 2026-09-26

### ✨ Added
- **A new modular, fully customizable Eveus card replaces the previous one.** Tick, hide and reorder its sections in the card editor, no YAML needed; it follows your Home Assistant language (English or Ukrainian). The card supports these sections:
  - **Status** — charger state, faults with what to do, and why charging is slower or has not started
  - **Buttons** — OCPP, One charge and Stop
  - **Battery SOC** and **SOC settings** — estimated SOC, time, energy and cost to target, finish time (Advanced mode)
  - **Meter** — voltage, power and current
  - **Current slider** — charging current
  - **Adaptive charging** — mode, voltage threshold and current cap
  - **Session** — energy, cost and time; the last session and the active tariff
  - **Limits** — energy, time, cost and SOC limits, **Disable all**
  - **Schedules** — Schedule 1 and 2 with times and current and energy limits; a running schedule glows
  - **Charger clock** — Time Zone, Time Drift and **Sync Time**
  - **Counters** — total energy, Counter A and B with reset, this and last month
  - **Safety** — box and plug temperature, ground, leakage current and connection quality

  Closes [#16](https://github.com/ABovsh/eveus/issues/16).

### ⚠️ Breaking
- **Add the Eveus card again after updating.** A card added in 4.24.0 or earlier keeps only the sections of its old layout, without Schedules or Charger clock. Open **Edit dashboard**, delete each Eveus card, then **Add card → Eveus EV Charger**.

### 🐛 Fixed
- **The charging session notification blueprint now saves in Home Assistant.** Its selected notification actions form a valid action sequence.
  Fixes [#17](https://github.com/ABovsh/eveus/issues/17).
- **Last Session Energy, Cost and Duration show the reason and finish time of the session they describe.** If the charger's final reading of a session is unusable, that value turns unknown instead of keeping the previous session's reason and finish time next to it.
- **Counter A Cost, Counter B Cost and Session Cost statistics no longer grow by themselves.** A Home Assistant restart while the charger was offline started a new cost period, and the long-term statistics added the whole counter once more. The period now survives such a restart.
- **Cost to Target SOC follows the charger's tariff windows.** During a charge, the energy still to come is spread over time at the current power and priced at the rate of each window it falls in, so a charge that runs into or out of a night rate is no longer priced entirely at the rate active now. With no charge running, or with rate 2 and rate 3 windows that overlap, it still uses the active rate.
- **Initial SOC keeps its session value when the charger reports a state the integration does not recognise.** Only unplugging the car starts a new session, so an unrecognised state no longer makes the integration read the car's SOC again in the middle of a charge.

<p>
  <img alt="Eveus card — Advanced mode" src="https://raw.githubusercontent.com/ABovsh/eveus/main/docs/images/card-advanced-en-4.25.0.jpg" width="49%">
  <img alt="Eveus card editor" src="https://raw.githubusercontent.com/ABovsh/eveus/main/docs/images/card-editor-en-4.25.0.jpg" width="49%">
</p>

## 4.24.0 - 2026-09-22

### ✨ Added
- **Card — more charging information.** Voltage in every layout, temperatures outside `compact`, and target SOC, remaining time, energy, cost and finish-time estimates in `status` and `control` (Advanced mode).
- **Card — more controls.** OCPP and Disable limits switches in `control` and `full`.
- **Card — clearer waiting and offline states.** The reason charging has not started, the age of the last reading, and disabled controls while offline.

### 🔧 Changed
- **Card — a more compact layout.** Fewer duplicate readings, unavailable values omitted, and costs in the entity's currency; `full` is available only in Advanced mode.
- **Card — raising the charging current asks before it is sent.** Move the slider up and tap the new value within four seconds to apply it; lowering the current applies at once.

### 🐛 Fixed
- **Integration — a charger switched back on returns within a minute, even if Home Assistant started while it was off.** Setup no longer waits for the charger: its entities start `unavailable` and it is polled every 60 seconds until it answers.
- **Integration — SOC readings no longer show a wrong value right after a restart.** Initial SOC, Target SOC, Battery Capacity and SOC Correction are saved as you change them, so SOC Percent, SOC Energy and the estimates are calculated from your current settings from the first reading. They previously fell back to the values entered when the integration was added — until all four entities had loaded, or for the whole session if one of them is hidden or disabled, which could also stop a charge early when the SOC limit is on.
- **Card — switches respond visually as soon as you tap.** If the command fails, the card restores the previous state.

<p>
  <img alt="Eveus card — Advanced mode" src="https://raw.githubusercontent.com/ABovsh/eveus/main/docs/images/card-advanced-en-4.24.0.jpg" width="49%">
  <img alt="Eveus card — Basic mode" src="https://raw.githubusercontent.com/ABovsh/eveus/main/docs/images/card-basic-en-4.24.0.jpg" width="49%">
</p>

## 4.23.0 - 2026-09-19

### ✨ Added
- **A built-in Eveus card for any dashboard.** Add **Eveus EV Charger** from the card picker — no HACS frontend plugin and no resource to add by hand. One card, four layouts: `compact` (a single line: state, SOC, power, time to target, session energy and cost, with the SOC bar along the bottom; the bar marks both the Initial and the Target SOC), `status` (SOC, time to target, current, session, power and state), `control` (adds One Charge, Stop Charging and a Charging Current slider) and `full` (adds Initial SOC, Target SOC, Battery Capacity, SOC Correction and the SOC limit). In Basic mode the SOC tiles are replaced by power and session time. A long press on SOC, Time to SOC or Current opens Initial SOC, Target SOC or Charging Current. The card editor names its fields and modes as the integration does (**Integration mode**: Advanced / Basic). Labels follow your language (English or Ukrainian).

  <p>
    <img alt="Eveus card — Advanced mode" src="https://raw.githubusercontent.com/ABovsh/eveus/main/docs/images/card-advanced.jpg" width="49%">
    <img alt="Eveus card — Basic mode" src="https://raw.githubusercontent.com/ABovsh/eveus/main/docs/images/card-basic.jpg" width="49%">
  </p>

### 🐛 Fixed
- **Hiding or disabling a SOC setting no longer breaks the SOC readings.** Initial SOC, Target SOC, Battery Capacity and SOC Correction are read from their entities, and Home Assistant never loads a disabled one, so disabling any of them left SOC Percent, SOC Energy and Time to Target `unknown`, Charging Finish Time `unavailable` and the SOC limit unable to stop a charge. The values are now taken from the integration's saved settings when it starts, and a change you make to an entity still applies at once.
- **Charging Finish Time no longer reads `unknown` when the charger drops off between charges.** With no charge running it stays `unavailable` through a missed poll instead of turning blank for the first minute of the outage.
- **Connection Quality now follows an outage as it happens.** It kept the value from the first missed poll until the charger came back; it now drops with each missed poll and settles at 0 %.
- **The SOC limit no longer stops a charge after you turn on Disable limits.** A Stop waiting behind another command, or between retries, was still sent when a poll in the meantime showed Disable limits switched on; it is now checked again right before each attempt and dropped.
- **A system clock change no longer moves a control's hold.** A value you just set, or the last value of a setting the charger briefly stops reporting, was timed on the wall clock, so an NTP correction or a manual clock change could drop it early or keep it too long; both are now timed on elapsed time.
- **Setup reports a deeply nested reply as an invalid response.** A reply nested too deeply to decode was shown as a failure to connect with an unexpected error; setup now rejects it the same way polling does.
- **A command to an unreachable charger no longer holds up the ones behind it.** A request waited up to 25 s for an answer and a command is tried three times, so a stalled charger kept a queued SOC-limit Stop waiting for more than a minute. Polls now wait 10 s and commands 12 s, so a dead charger releases a queued command after about 40 s instead of 77 s.
- **A slow reply can no longer overwrite a newer one.** Home Assistant serialises an integration's refreshes only from 2025.11, so on 2025.1 to 2025.10 the polls that follow a command could overlap a scheduled poll, and an older reply arriving last published stale readings and could report a charge starting or finishing in the wrong order. Only one request to the charger is now in flight at a time.

### 🔒 Privacy
- **Requests to the charger no longer follow redirects.** A reply redirecting elsewhere is rejected as an HTTP error, so your credentials and commands are never sent to another address; a command answered with a redirect is not retried.
- **Diagnostics report the value of known fields only.** A charger or config field the integration does not recognise appears under `unknown_main_fields` / `unknown_fields` as its name and type, never its value; a name that could itself identify something (an address, a serial-like number, a Wi-Fi name) is only counted.
- **Logs no longer carry what the charger sent back, its address or error text.** A failed setup logs the HTTP status, the media type and the body size instead of the first 200 bytes of the reply, the key names of an unrecognised payload or the charger's host; every other failure logs the error type instead of its message and traceback.

## 4.22.0 - 2026-09-12

### ⚠️ Breaking
- **About 1,440 fewer database rows a day, permanently.** `primary_rate_cost`, `rate_2_cost`, `rate_3_cost`, `leakage_current` and `leakage_current_peak` no longer record long-term statistics: they report prices you configured and a fault the charger announces itself, so their 5-minute and hourly aggregates recorded a value that never moved, and statistics are never purged. All five keep their current value, their attributes and their history — only a Statistics Graph card or long-term trend built on one of them stops gaining new data.

### 🐛 Fixed
- **A missed poll no longer blanks every reading.** One failed poll left the charger's sensors, binary sensors, switches, numbers, selects and schedule times visible but empty, and anything reading them — a utility meter, a statistic, a template — took that blank as a real but invalid value instead of skipping it, so a utility meter fed by Total Energy logged an error on every gap. Each reading now holds until the charger answers again, then turns unavailable rather than blank.
- **An automation set to fire before your charge finishes no longer re-triggers every half minute.** Charging Finish Time is re-worked from a fluctuating power reading on every poll, and one sitting between two five-minute marks alternated between them for a whole session. It now holds the time it states until the estimate really moves, states the nearest five-minute mark rather than the one after it, and never a time already past; Time to Target SOC is that same held time expressed as what is left of it, so the two can no longer disagree — they had drifted up to 17 minutes apart on a ten-hour charge.
- **Session Time stops writing a database row every minute while nothing is charging.** The charger counts a session from the moment the cable goes in until it comes out, so a car left plugged in after Charge Complete kept the figure ticking all night; it is now stated in five-minute steps whenever a charge is not running, and still to the minute while one is.
- **Connection Quality stops writing a database row on every poll.** Its `latency_avg` attribute sat on the edge of the half-second step it reports and re-rounded to the other side each poll, recording a change continuously while the sensor displayed a steady 100 % — the biggest single writer among the charger's entities while nothing was charging. It now holds until the latency moves a full step.
- **Templates and statistics no longer ingest a bogus Charging Finish Time between charges.** With no charge running there is no finish time to state, and the blank it published was recorded as `unknown`, which they take as a real but invalid reading rather than skipping. It now reads `unavailable`; an automation or template that tested it for `unknown` should test for `unavailable`.
- **Last Session Energy and Cost now report two decimals instead of a long chain of them.** They read the same charger fields as Session Energy and Session Cost but skipped their rounding, so a session those recorded as 28.0 kWh was captured as 27.9899997711182.
- **Malformed session events no longer raise an error.** Last Session sensors reject oversized energy, cost and duration values sent by external automations.

## 4.21.0 - 2026-08-27

### ✨ Added
- **Charging session notifications, ready to import.** A blueprint sends a notification when a session starts and when it finishes, carrying the energy, cost and duration the charger recorded for that session. You pick the charger and the action that delivers it — a mobile app notification, Telegram, a persistent notification or your own script — and the text is prepared for you in a `message` variable. Import it from **Settings → Automations & Scenes → Blueprints → Import Blueprint**; the README has the URL.
- **A blueprint that stops charging when your house battery runs low.** Give it an inverter battery sensor and a percentage, and once the battery has stayed below that level for two minutes the car is stopped with the charger's own Stop command rather than by cutting its power. The two-minute hold keeps an inrush sag — a well pump, a kettle — from ending the session. Nothing leaves your network.

### 🐛 Fixed
- **Controls no longer flicker back** to their previous position while the charger's contactor is still closing. Switches, selects, the Charging Current and limit numbers, and the schedule times all hold the value you set until the charger confirms it.

### 🔧 Changed
- **Not Charging Reason now names OCPP when OCPP is what is blocking the session.** With the **Connect to OCPP** switch on, the charger only starts on a command from the backend or the vendor mobile app, so the sensor reads **Controlled by OCPP** instead of a limit that is not the real obstacle. The states you can see for yourself — charging, no cable, an error, still starting up — are still reported as they were.
- **A charger waiting to be activated no longer reports itself as finished.** Charge Complete was answered without looking at the substate underneath it, so a charger holding for an external start command read as a completed session. It now reads **Waiting for Activation**; a session that genuinely finished still reads **Charge Complete**.
- **You can now see where Initial SOC came from.** SOC Percent carries a `soc_anchor` attribute saying whether it was read from your car, set by hand, or failed to seed and why.
- **Duration, energy, voltage and current controls now declare what they measure.** Limit Time, Limit Energy, the Undervoltage threshold and the schedule energy and current limits carry a device class, so Home Assistant labels and groups them like every other control of that kind.
- **Your recorder database grows about half as fast.** Measured over a week of normal use: ~50 % fewer rows — ~85 % while waiting for a charge, ~35 % during a session. Readings that had not meaningfully moved were writing a row on nearly every poll; now:
  - Live measurements hold their value until it moves by a step worth recording — Voltage 2 V (each phase), Current 0.2 A (each phase), Power 50 W, WiFi Signal 5 dBm, Box and Plug Temperature 2 °C, SOC Energy 0.1 kWh, Energy to Target SOC 0.25 kWh, Cost to Target SOC 1 UAH. Power and Current still drop to an exact 0 the moment charging stops.
  - Estimates are stated in steps that match their real precision: Time to Target SOC and Charging Finish Time both in 5 minutes, so the two never disagree by more than one step.
  - Attributes follow the same steps as the values they mirror, so Connection Quality and Session Time stop writing a row per poll while what they show stands still.
  - While Initial SOC cannot be read from the car and the attempt repeats every poll, SOC Percent now states the reason once instead of restating it — with the energy delivered so far in it — on every poll.

## 4.20.1 - 2026-08-23

### 🔧 Changed
- **A charger reply that fails validation now names the rule that rejected it**, on the integration card and in the log, instead of a generic "invalid response". A charger model picked with a lower amperage than the charger actually reports, or a field an older firmware omits, now says so directly rather than leaving the integration retrying setup with no visible reason.
- **The username and password fields now explain themselves.** Both now say they are the charger's own web-interface credentials rather than the Home Assistant login. Shown during setup, Reconfigure, and when the charger asks for credentials again.
- **Diagnostics downloads name the rule too.** The last recorded error kept saying only that a reply was rejected, so the file users are asked to attach to an issue was the one place the reason was missing.
- **Troubleshooting covers a charger that never appears in Devices.** The setup steps now spell out that installing from HACS does not add the integration, and a new section walks through the disabled-integrations list and the difference between the Devices and Integrations tabs.

## 4.20.0 - 2026-08-22

### ✨ Added
- **Initial SOC can be filled in from your car's own battery sensor.** Pick a `sensor` with device class `battery` during setup or under **Configure → Car SOC sensor** (Advanced mode only) and its reading is copied into `number.eveus_ev_charger_initial_soc` once per plug-in, at the start of charging. Everything downstream is unchanged — SOC Percent, SOC Energy and the target/ETA sensors are still calculated from Initial SOC plus the charger's own energy meter.
  - A plug-in, not a charge, is what re-reads the car: pauses, manual stops, Charge Complete and recovered faults leave the charger's energy counter running, so the value is anchored once per plug-in and stays correct for the whole cycle.
  - If the car is asleep at the start of charging — normal with a departure timer — the reading is retried on every poll until one arrives. Energy already delivered is subtracted, so a late reading gives the same result as an immediate one.
  - A value set by hand is never overwritten, including across a restart or an options save mid-charge.
  - A reading that cannot be used leaves Initial SOC alone and is logged once per plug-in with the reason.
  - Optional and empty by default; with it empty nothing runs and nothing is logged.
- **Diagnostics now include a `soc` block.** Initial SOC, Target SOC, battery capacity and SOC correction, plus the configured car sensor, what it reads at download time, and whether this plug-in cycle was filled in or the reason it was not.

### 🐛 Fixed
- **A charging session cut short by a charger fault is now recorded like any other.** When the charger tripped into Error while charging — a ground fault, leak, overcurrent or overheat — and then settled into Standby, Connected or Charge Complete, the session was never reported as finished: Last Session Energy, Cost and Duration kept showing the session before it, and the `charging_finished` device trigger never fired. The summary is now taken from the last reading before the fault and reported once the charger leaves the Error state. A fault the charger recovers from mid-charge still does not end the session.
- **SOC Energy and SOC Percent no longer dip to the Initial SOC value if the charger leaves session energy out of a single reply.** During a charging session an incomplete reply was read as "0 kWh delivered so far", which pulled both sensors down to where the session started and then snapped them back on the next reply — a false drop in the charge-percentage graph and in anything watching it. Such a reply now leaves both sensors unknown for that moment, the way Energy to Target SOC already behaved.

### 🔒 Security
- **The Last Session sensors no longer store an arbitrary "reason" sent by anything on the event bus.** The numbers on that event were already re-checked before being kept; the reason text now gets the same treatment and is discarded unless it is one the integration itself reports.

## 4.19.0 - 2026-08-05

### ✨ Added
- **Not Charging Reason sensor — the car is plugged in but nothing is happening, and now one sensor tells you why.** Until now that answer meant reading State and Substate together and knowing which substate texts apply in which state; `sensor.eveus_ev_charger_not_charging_reason` gives it directly: Cable Not Connected, Waiting for Car, Stopped by User, Energy/Time/Cost Limit Reached, Waiting for Schedule, Paused by Adaptive Mode, Charge Complete, Error, and more. Useful in a notification ("charging stopped: Cost Limit Reached") or as a condition that only alerts you when the reason is not one you expect. The automation editor offers the full list as a dropdown, so there is nothing to type by hand. In the Error state the exact fault name is in the `error` attribute (modern firmware). On firmware 1.x, where the detail codes mean something else, the reason comes from the charger state alone instead of being labelled with a code that does not apply.

### 🔧 Changed
- **Six more sensors offer a dropdown in the automation editor instead of a free-text field** — Ground, Rate 2/3 Status, Adaptive Charging and Schedule 1/2 now declare their full set of values, the same treatment State and Substate got in 4.18.0. You pick the value from a list instead of typing it, so an automation can no longer sit there never firing because of a misspelled state. Existing automations keep working; the values themselves are unchanged.
- **Rate 2 Status and Rate 3 Status moved out of the device page's Diagnostic section** to sit beside Rate 2 Cost and Rate 3 Cost. Whether a rate is on and what it costs now appear together instead of in two different places. Entity IDs are unchanged.

### 🐛 Fixed
- **No more phantom "charging started" while the car sits plugged in and idle.** If the charger left its firmware version out of a single reply, that one reply was read as if it came from a firmware-1.x unit, which could flip the State sensor to Charging and fire `eveus_charging_started` for a session that never began — enough to trigger an automation on it. The firmware generation is now worked out once and remembered, so a single incomplete reply changes nothing.

### 📊 Dashboard
- **The ready-made dashboard now shows Not Charging Reason**, right above Substate in the Status card (English and Ukrainian layouts).
- **Removed a "Final SOC" row from the Last Session card that pointed at an entity the integration never provided** — it rendered as an error card for everyone who pasted the dashboard.
- **Energy Dashboard guide** — the README now walks through adding the charger to Home Assistant's Energy Dashboard as an individual device (English and Ukrainian).

## 4.18.2 - 2026-07-30

### 🐛 Fixed
- **A new fault while the charger stays in the Error state now fires `eveus_error` again.** Previously only the first fault that put the charger into Error was reported; a different fault code appearing on a later poll was silently dropped, so automations never saw the escalated error. The same fault code repeating does not re-fire.
- **The Schedule 1/2 sensor's `current_limit_a` attribute now shows schedule current limits below 7 A** (set on the charger itself), matching the schedule current number entities fixed in 4.18.1.
- **A device trigger no longer crashes when the stored device number is corrupted.** A malformed config-entry value could raise an unhandled error while resolving triggers during setup retry; it's now treated as unreadable like any other bad value.
- **Last Session Cost is now recognized as a monetary sensor**, matching the other cost sensors, so the frontend applies currency formatting/semantics to it.
- **A charging session that ends while the charger is rejecting credentials is no longer reported with stale numbers.** If the charger refused the integration's login for a poll and then accepted it again, the session that finished in between could be recorded using readings taken before the refusal, leaving the Last Session sensors permanently wrong until the next session. Such a gap is now treated like any other connection gap and stays silent.
- **Re-entering charger credentials now explains itself when another setup for the same charger is already open**, instead of failing with a generic "Unexpected error".
- **Car Connected, Session Active, and OCPP Connected no longer keep showing their last value while the charger is unreachable.** Every other sensor blanks out on the first failed poll, so for up to a minute these three could still report a plugged-in car or a running session while the State sensor already read unknown. They now blank out together with the rest.

## 4.18.1 - 2026-07-14

### 🐛 Fixed
- **Firmware 1.x chargers (MCU_SW_version 151) are now supported.** These firmwares use device state codes the integration rejected, so setup failed and every poll was dropped. The known 1.x codes are now translated to their modern equivalents, making the State sensor, charging detection, session tracking, and charging events behave as on current firmware; a still-unrecognized code shows as `Unknown` with the numeric code kept in its `raw_state` attribute. Addresses [#11](https://github.com/ABovsh/eveus/issues/11).
- **Firmware 1.x chargers show a real firmware version instead of "Unknown".** These builds omit the version from the main status reply, so it is now read once from the charger's `/init` page at setup; out-of-range values are ignored and can no longer break setup.
- **A schedule current limit set below 7 A on the charger now displays** instead of reading unknown; Home Assistant writes still floor at 7 A.
- **The Last Session sensors no longer keep a corrupt reading.** A glitched value in the session's final poll now shows unknown for that session instead of being stored and surviving restarts.
- **Reconfiguring, re-authenticating, or changing the integration mode now tells you if the reload failed** instead of closing as if everything succeeded; the saved settings are kept either way.
- **Device triggers on multi-charger setups pick the right charger while it is still starting up.** A trigger attached while that charger's integration was still retrying used to listen to charger #1's events instead of its own.
- **Binary sensors no longer stay "unavailable" after a brief connection blip** — Car Connected, Session Active, and OCPP Connected now recover as soon as the connection does.
- A charger reply with an impossibly large current setting no longer fails setup with a generic "unexpected error" — it is treated like any other unreadable value and setup proceeds.

## 4.18.0 - 2026-07-05

### ✨ Added
- **Charging events for automations** — the integration now fires `eveus_charging_started`, `eveus_charging_finished`, `eveus_error`, `eveus_car_connected`, and `eveus_car_disconnected` on real charger transitions, so automations can react to the moment charging starts or ends instead of polling sensor states. `eveus_charging_finished` includes the session summary (`reason`, `session_energy_kwh`, `session_cost`, `session_duration_s`); every event carries `device_number` for multi-charger setups. Transitions that happen while the charger or Home Assistant is offline are not replayed afterwards.
- **Device triggers** — the events above appear in the automation UI as ready-made triggers ("Charging started", "Charging finished", "Error occurred", "Car connected", "Car disconnected"), so no manual event YAML is needed.
- **Last Session sensors** — the charger firmware clears its session counters when the next session starts, so the previous session's final numbers vanish as soon as you plug in again. Three new sensors capture them when a session finishes and keep them: `sensor.eveus_ev_charger_last_session_energy`, `..._cost`, `..._duration` (with `reason` and `finished_at` attributes). Values survive restarts and charger downtime.

### 🔧 Changed
- **State and Substate are now enum sensors** — automation state triggers for `sensor.eveus_ev_charger_state`/`..._substate` offer a dropdown of all possible values instead of a free-text field, eliminating typos like "Сharging" with a Cyrillic С. The values themselves are unchanged; existing automations keep working.

### 🐛 Fixed
- **Better compatibility with older firmware: chargers with an unset serial number can now be added.** Older firmware builds that never had a serial entered (seen on GRM070A-R3.01.8) return garbage bytes in `serialNum`, which broke setup ("Response is not valid JSON") and every poll. The reply is now decoded tolerantly and a garbage-only serial is simply omitted from the device page, so these units work without a firmware update.

## 4.17.0 - 2026-07-02

### 🐛 Fixed
- **A re-enabled SOC limit survives a restart.** If you turn **Limit: SOC enabled** back on while **Limit: disable all** is active, it no longer silently switches itself off after a restart.
- **Reconfiguring or re-authenticating reloads the integration once**, not twice — less downtime and no duplicate reload.
- **A malformed charger response is counted as a failed poll** instead of being silently ignored, so Connection Quality and offline detection stay accurate.
- **Commands can no longer reach the charger after the integration is removed or reloaded** — a control or background action already in flight is dropped during teardown.
- **An invalid saved phase count no longer removes your Phase 2/3 entities on the following reload.** It's used safely for the current session without being written back, so the protection against losing those entities holds every time, not just the first reload.
- **Reconfiguring no longer downgrades an HTTPS connection to plaintext HTTP** if you edit the address without retyping `https://`. (Most setups use a bare IP address over plain HTTP, which is unaffected — this only protects the ones that had opted into HTTPS.)
- **Setting Target SOC to 0% no longer stops charging the instant a session starts.** A restored 0% now also can't happen from a corrupted saved value.
- **A queued SOC-limit stop command now stands down if you turn on "Limit: disable all" while it's in flight**, instead of still sending it.
- **Setup/reconfigure/repair no longer offer an invalid charger model as the pre-selected default** if the saved value was corrupted.
- **A failed connection attempt during setup no longer clears the rest of the form** — host, model, and phase count you already entered are kept so you don't have to retype them.
- **Setup now gives the charger as much time to respond as normal polling does.** The connection check while adding the integration previously had a shorter timeout than regular polling, so a charger slow enough to poll fine afterward could still fail to be added in the first place.
- **The availability grace window no longer misbehaves around a clock change** (DST, NTP correction) — it's timed independently of the wall clock.
- Two sensors (Connection Quality's Wi-Fi signal attribute, and a numeric coercion path) are hardened against edge-case values that could previously slip past validation.
- **Time to Target SOC, SOC %, and SOC Energy now go unknown instead of freezing on a stale value** when the SOC calculation can't run (a calculation error, or the SOC helper inputs disappearing).

### 🔧 Changed
- **Reconfigure and Repair edit connection details only.** Switching between Basic and Advanced is done from **Configure**; this keeps Reconfigure/Repair from enabling Advanced without first collecting your battery capacity and SOC correction.
- **The setup dialog now says why a connection failed** — "Failed to connect to charger (HTTP 404)" or "(Connection error: TimeoutError)" instead of only the generic message, so an incompatible or unreachable charger can be diagnosed from the dialog alone.
- **A charger reply that setup can't understand is logged without debug logging** — the HTTP status, content type, and the first bytes of the response now land in the log as a warning during setup, so older-firmware compatibility reports no longer require enabling debug logs first.

## 4.16.0 - 2026-06-18

### ✨ New
- **40A charger model.** Setup now offers a **40A** option alongside 16A/32A/48A, for EVEUS Pro units whose hardware maximum is 40 A — so the current slider matches the charger instead of forcing a 48A profile.

### 🐛 Fixed
- **Target-SOC timing is now exact.** Time to Target SOC, Charging Finish Time, and the SOC stop limit use the precise charge level instead of the rounded percent, so they no longer report "reached" — or stop charging — up to ~0.5% early on large batteries.
- **Time Drift clears after a clock sync** instead of continuing to show the old drift.
- **Schedule energy limits show a clean value** (e.g. `76.371`, not `76.3710021972656`).
- **Battery Voltage ignores impossible readings**, and an error state with no fault code now reads unknown instead of a contradictory "No Error".
- **A current setpoint below 7 A set on the charger is now displayed** instead of reading unknown (Home Assistant writes still floor at 7 A).
- **Sync Time uses the moment it sends**, even when queued behind another command.
- **Setup tells you what actually went wrong.** When a charger is reachable but doesn't return a valid Eveus response (older firmware can do this), the dialog now shows a specific "invalid response" message — with details in the Home Assistant log — instead of a generic "Failed to connect".

### 🔧 Changed
- **Older charger firmware now adds without setup errors.** Setup accepts any responding Eveus charger instead of rejecting units whose older firmware reports fewer fields; the live values are still validated during normal operation.
- **A dismissed safety notice reappears if the fault recurs after a restart.** Acknowledged overheat/leakage/ground/relay/pilot/voltage notices no longer stay hidden across a reload when the condition returns.
- **The SOC stop limit is more conservative** around the master **Limit: disable all** switch, unknown charger states, and new charging sessions.
- **Hardened setup, reauthentication, and firmware-data handling** against failed first connections, duplicate-device addresses, oversized responses, and corrupt readings.

## 4.15.1 - 2026-06-16

### 🐛 Fixed
- **Setup and configuration dialogs load again on recent Home Assistant.** Adding the integration, reconfiguring it, or opening the advanced SOC step could fail with "Config flow could not be loaded: 500 Internal Server Error" on newer Home Assistant builds. The forms now render correctly.
  Fixes [#8](https://github.com/ABovsh/eveus/issues/8).

## 4.15.0 - 2026-06-15

### ⚠️ Breaking
- **Adaptive Mode is now a selector, not a switch.** `switch.eveus_ev_charger_adaptive_mode` → `select.eveus_ev_charger_adaptive_mode` with **Off / Voltage / Auto / Power**; the old switch could only force Voltage and couldn't show the active mode. Removed automatically — update automations/cards.
- **Adaptive voltage threshold is now adjustable.** Read-only `sensor.eveus_ev_charger_adaptive_voltage_threshold` → `number.eveus_ev_charger_undervoltage_threshold`, a 210–220 V slider. Old sensor removed automatically.

### ✨ New
- **Charge limits controllable from Home Assistant.** Set the charger's Time, Energy and Cost session limits, each with its own enable switch, plus a master **Limit: disable all**.
- **Stop at a target battery level.** In Advanced mode, **Limit: SOC enabled** stops charging at your **Target SOC** and fires an `eveus_soc_limit_reached` event for notifications. Needs Home Assistant running when the target is reached.
- **Per-schedule limits.** Each schedule gains its own current and energy cap with enable switches.
- **Minimum voltage control.** A **Minimum voltage** dropdown sets the charger's undervoltage threshold (150–200 V).

## 4.14.0 - 2026-06-13

### ⚠️ Breaking
- **System Time sensor replaced by `sensor.eveus_ev_charger_time_drift`.** The old clock sensor wrote a recorder row every poll (~3,000/day); **Time Drift** shows only how many seconds the charger clock is off from Home Assistant's (`0 s` = in sync) and records a change only when it really drifts — a handful of rows a month. It ignores differences under ~30 s so the value can't flicker, and compares wall clocks so a wrong **Time Zone**/DST shows as a steady one-hour drift. The old entity is removed automatically; swap any dashboard card for the new one (bundled YAMLs updated).

  Fixes [#6](https://github.com/ABovsh/eveus/issues/6).

### 🔧 Changed
- **The device page shows both firmware versions the charger reports again.** The **Firmware** field leads with the version the EVEUS / Grizzl-E app shows as installed (e.g. `1PGRW001A-R3.05.5`) and adds the charger's second firmware string in parentheses (e.g. `GRM070A-R3.05.4`); 4.13 had shown only one. Still updates itself after an over-the-air firmware update.
- **The drifted-clock warning points at the right fix.** A whole-hour drift raises *"Time Zone appears incorrect"* (use the **Time Zone** select); any other offset points at **Sync Time**, and the message updates if the cause changes. It now compares local clocks, so a wrong Time Zone/DST is detected at all.

### 📊 Dashboard
- **Charger Clock card replaced by Time Drift** in the English and Ukrainian dashboards.

### 🐛 Fixed
- **Deleting a charger removes its Repairs notices** instead of leaving them orphaned in Settings → Repairs.
- **Connection Quality stays readable during an outage** — success rate, latency, and status remain visible instead of going unknown when polls fail.
- **Charging estimates hold steady through brief outages.** Finish Time, Time to Target SOC, and energy/cost estimates keep their last value during the short post-failure grace window instead of walking later on every failed poll.
- **Session Active reads unknown in a charger error** instead of a false "off" that could trip session-ended automations.
- **Re-authenticating preserves a settings change made at the same moment** — only the credentials are updated.
- **Fixing an address via Repairs keeps the device** — its area, custom name, and dashboard references follow it, as Reconfigure already does.
- **Force Refresh shows an error** when the charger is unreachable instead of looking successful.
- **The SOC migration notice works for multi-charger setups** — it points at each charger's device page instead of the first charger's entity IDs.
- **A charging current below 7 A no longer makes the entities unavailable** — set directly on the charger, the current can drop under the 7 A minimum the web UI and app enforce; the integration used to reject that reading and fail every poll, and now accepts it (only a negative reading is rejected).
- **Hardened against corrupt charger data** — impossible current readings, corrupt phase counts, malformed firmware/serial/model, and bad saved SOC values can no longer break entities or overwrite real device details.

## 4.13.0 - 2026-06-10

### ✨ New
- **Energy to Target SOC and Cost to Target SOC sensors (Advanced mode).** `sensor.eveus_ev_charger_energy_to_target_soc` shows how many kWh still have to come from the grid to reach your Target SOC (charging losses included), and `sensor.eveus_ev_charger_cost_to_target_soc` prices that energy at the charger's currently active tariff rate. Both are created only when the integration runs in Advanced mode. If the charger momentarily stops reporting the session energy mid-charge, both estimates read *unknown* instead of jumping back to the full from-start estimate.
- **Drifted charger clock now raises a Repairs notice.** When the charger's clock differs from Home Assistant by more than 10 minutes for several polls, a warning explains that schedules and tariff windows may mistime and walks you through the fix: verify the **Time Zone** select, then press **Sync Time**. The notice clears automatically once the clocks genuinely agree (within a couple of minutes) — a clock still nine minutes wrong cannot quietly dismiss it; the integration never changes the charger clock on its own. Available in English and Ukrainian.

### 🔧 Changed
- **Switching to Advanced mode now asks for your battery values.** Choosing Advanced in **Configure** for the first time opens the same battery capacity and charging-efficiency step the initial setup uses, instead of silently starting the SOC entities from generic defaults. If the values were already stored from an earlier Advanced stint, they are kept and the step is skipped.
- **A wrong password no longer looks like an offline charger.** When the charger rejects the stored credentials, the integration hands off to re-authentication without counting the rejection toward offline detection — so connection diagnostics no longer mislabel an authentication problem as "device offline", and polling resumes immediately after you re-enter the password.
- **Externally started charging shows up fast.** When the charger changes state on its own (a schedule kicks in, the session is started from the charger UI or OCPP, a fault occurs), the integration now briefly polls faster — the same quick follow-up it already did after commands from Home Assistant — without raising idle traffic.
- **A powered-back-on charger reappears within a minute.** The offline poll cycle is now 60 seconds (was 120), so switching the charger back on after a session shows it available in Home Assistant in at most 60 seconds — typically about 30. Recovery is still confirmed over two successful polls before fast polling resumes, and the Force Refresh button still polls immediately.
- **Device page no longer shows a misleading hardware version.** The charger's Wi-Fi module firmware was previously displayed as the device "hardware version"; the field is now removed (the charger does not report a hardware revision). The Wi-Fi firmware remains visible in the diagnostics download.
- **The OCPP warning ignores stale data while the charger is unreachable**, the same way the battery and clock warnings already do.
- **Internal cleanup with no functional changes:** several unused leftovers from earlier versions were removed.

### 📊 Dashboard
- **Both dashboards now show the new target-SOC estimates.** The English (`docs/dashboard.yaml`) and Ukrainian (`docs/dashboard-uk.yaml`) Lovelace views add **Energy to Target** and **Cost to Target** to the SOC card, next to the existing time-to-target and finish-time estimates.

### 🐛 Fixed
- **A brief outage can no longer raise a false "replace battery" warning.** While the charger is unreachable, the low-battery check now skips the stale last reading instead of re-counting it toward the alarm threshold — and an implausible voltage spike from a glitchy reading no longer silently clears a genuine low-battery warning.
- **Re-entering your password now also starts from the Charging Current slider.** If the charger rejects the stored credentials while you change the charging current, Home Assistant now opens the re-authentication flow instead of showing only a generic error.
- **System clock corrections are handled everywhere.** After a backward clock jump (NTP correction, resuming a VM), offline detection no longer freezes, controls no longer keep presenting last-known values indefinitely, entities leave their availability grace window on time, and connection-latency statistics can no longer record impossible values.
- **Controls go unavailable on schedule.** When the charger drops offline between polls, an entity's grace window now expires exactly when configured instead of stretching until the next poll.
- **No more phantom charging estimates.** *Time to Target SOC* shows **Not charging** and *Charging Finish Time* stays empty whenever the charger isn't actually charging — residual standby power in a connected or finished state can no longer fabricate an estimate. *Session Time* also no longer exposes an absurd duration attribute while its state already reads *unknown*.
- **A reload that fails keeps its notices.** If the integration fails to unload cleanly, its repair notices stay visible instead of silently disappearing.
- **Duplicate entries for the same charger are prevented.** A stored address differing only in letter case or a trailing dot now upgrades to its canonical spelling on startup (existing duplicates are left untouched and reported in the log).
- **Changing a charger's address keeps its device.** After Reconfigure, the device's area assignment, custom name, and dashboard references follow the charger to its new address instead of leaving an orphaned device behind.
- **Clearer messages in setup and repairs.** A username or password with characters the charger login cannot transmit is rejected up front with a clear message instead of failing later as "cannot connect", and the repair form now says **"Device is already configured"** (in English and Ukrainian) when you enter an address that belongs to another charger.
- **The Devices page keeps up with the charger.** A firmware update is now reflected without restarting Home Assistant, and a malformed serial number from the charger can no longer be written into the device registry. Health diagnostics also re-evaluate connection freshness on every read instead of reporting a cached verdict.

### 🔒 Privacy
- **Debug logs no longer include the charger's address** when the sensor platform loads.
- **Diagnostics downloads redact any configuration field with a credential-like name**, not just the known ones.

## 4.12.1 - 2026-06-10

### 🐛 Fixed
- **Setup no longer rejects the Phases dropdown with "value must be one of [1, 3]".** Some Home Assistant frontends (the mobile app in particular) submit the selected phase count as text, which the form rejected for every choice, blocking setup and reconfiguration entirely.

## 4.12.0 - 2026-06-07

### ✨ Added
- **Safety problems now surface in Home Assistant Repairs.** Eveus warns about a missing ground, disabled ground protection, current leakage, box/plug overheating, and relay, pilot, diode, overcurrent, low/high voltage, GFCI-test, interface, and software faults. Faults the charger reports itself alert immediately; the raw grounding, temperature, and leakage checks require several consecutive readings and apply recovery hysteresis, so a single glitchy poll cannot raise a false alarm. The raw temperature check now warns at 80 °C, before the charger stops charging at 85 °C, so you get an early heads-up. Each notice carries a clear, plain-language repair message in English and Ukrainian explaining what happened and what to do — and now points you to the charger manufacturer's support for hardware faults.
- **Ground protection can now be controlled from Home Assistant.** The new **Ground Protection** switch (`switch.eveus_ev_charger_ground_protection`) mirrors the charger's `groundCtrl` setting. When it is on, the charger checks for a protective earth connection and blocks charging if ground is missing; when it is off, the charger only reports ground status and lets charging continue without a detected ground. Missing ground and disabled protection remain two independent Repairs notices.
- **Both dashboards now include the Ground Protection control.** The English (`docs/dashboard.yaml`) and Ukrainian (`docs/dashboard-uk.yaml`) Lovelace views add the new switch alongside the existing charging controls.
- **Safety notices match the seriousness of the condition.** Grounding and other recoverable notices clear automatically after confirmed recovery; serious incidents stay visible until you press **Ignore**, then reset after recovery so a future separate incident can alert again. The integration monitors and reports; the only safety setting it can change is the Ground Protection switch you operate yourself, and it does not replace the charger's built-in protection or a qualified electrician.

### 🐛 Fixed
- **A repeat safety condition always warns you again.** If a serious safety notice (such as box or plug overheat) had already cleared by the time you pressed **Ignore**, a later recurrence now raises a fresh notice instead of staying hidden under the earlier acknowledgement — including when the temperature briefly hovers in the recovery band in between.

## 4.11.0 - 2026-06-05

### ✨ Added
- **Low charger battery warning.** Home Assistant now raises a repair notice when the charger's internal CR2032 coin-cell battery runs low, so you can replace it in time. While the battery is low some charger functions may be limited; the notice clears itself once a fresh battery is fitted.

### 🐛 Fixed
- **Controls recover cleanly when the system clock jumps backward** (NTP correction, VM resume, manual change): a control no longer stays stuck on its last set value, and the charger no longer stays *unavailable* until the clock catches up.
- **A control now reflects the charger dropping offline mid-command** instead of briefly showing a stale *available* state.
- **Force Refresh reliably bypasses the offline back-off** even if a routine poll lands at the same moment.
- **Time Zone keeps your selection during a brief outage** and restores the last shown value after a restart, instead of snapping back to the old zone or going *unknown*.
- **More corrupt readings read as `unknown` instead of plausible-but-wrong values:** a fractional Charging Current setpoint, an Adaptive Current Limit or schedule current limit above your charger model's maximum, and an absurd Session Time.
- **The charging-time estimate can no longer freeze on a stale value** caused by a corrupt power reading.
- **A malformed firmware field can no longer appear as a bogus device firmware version** on the Devices page.

### 🔒 Privacy
- **Upgrading an old entry whose stored address contained embedded credentials** now strips those credentials from both the stored address and the integration title.

### 📊 Dashboard
- **The English dashboard (`docs/dashboard.yaml`) was reworked to use screen space more effectively**, and a matching **Ukrainian dashboard (`docs/dashboard-uk.yaml`) was created from it** with the identical layout and added alongside.

## 4.10.1 - 2026-06-05

### 🐛 Fixed
- **Controls feel snappier and always show your latest value.** Dragging the **Charging Current** slider or quickly re-tapping a switch no longer briefly flashes an older value before settling on the one you chose, and toggling controls in quick succession (for example **Stop Charging** then **One Charge**) no longer lets a slow reply from the previous action overwrite your newest one.
- **Controls stay responsive across clock changes and reloads.** A backward system-clock correction can no longer momentarily stall the controls, and reloading or removing the integration right after a command no longer leaves stray background refreshes running.
- **Time Zone no longer snaps back.** Changing the offset keeps your choice while the charger applies it, instead of briefly reverting to the old zone on the next poll.
- **Switching Integration mode from Advanced to Basic tidies up after itself.** The SOC entities it no longer provides (`SOC %`, `SOC Energy`, the charging-time estimates, and the four SOC inputs) are removed instead of left behind as permanently *unavailable*. The same applies to the Phase 2/3 voltage and current sensors when you switch from 3-phase to single-phase.
- **That cleanup now waits until the charger has fully reloaded.** If the charger is briefly offline during a Basic/single-phase switch, your old entities — and their area, name, and dashboard placement — are kept and removed on the next successful load, rather than deleted on a setup attempt that Home Assistant then retries.
- **The "update your SOC dashboard" reminder clears itself.** It disappears automatically once you remove the old `input_number.ev_*` helpers or return to Basic mode, instead of lingering indefinitely.
- **One bad reading can't poison your statistics.** The energy and cost sensors (`Total Energy`, `Counter A/B Energy`, `Counter A/B Cost`, `Session Energy`, `Session Cost`), the `Box Temperature`, `Plug Temperature`, `Battery Voltage`, `Leakage Current`/`Peak` and per-kWh tariff cost sensors, and the SOC sensors (`SOC %`, `SOC Energy`, `Time to Target SOC`, `Charging Finish Time`) now ignore corrupt, impossible readings — so a single glitch can't poison long-term history or fake a full battery, a "target reached", or a "< 1 min" estimate.
- **Running costs recover after a restart.** `Counter A/B Cost` and `Session Cost` recover cleanly from a corrupt stored value, so the next real meter reset is detected correctly and statistics keep accumulating without phantom resets.
- **`Session Time` reads `unknown` instead of a misleading `0m`** when the charger reports an impossible negative duration.
- **Clearer setup messages.** Adding a charger that's already set up — or pointing one at an address another charger already uses — now shows a clear **"already configured"** message instead of a confusing **"unknown error"**.
- **Charger addresses are validated up front.** An address pasted with hidden/invalid characters is rejected rather than silently altered into a different target; an unbalanced IPv6 bracket (for example `[2001:db8::1`) gives a clear invalid-address message; and a stored address using an uppercase scheme with a trailing path (for example `HTTP://…/main`) upgrades itself cleanly without a manual repair.
- **Reauthentication works even with an invalid stored mode.** Re-entering your password succeeds even if the stored integration-mode setting had somehow become invalid.
- **A corrupt charger no longer affects your others.** A charger with corrupted stored settings no longer blocks your other chargers from loading or leaves its **Reconfigure** form unable to open — corrupted credentials raise a fixable repair notice instead of retrying forever. And if a repaired charger fails to reload, the repair notice now stays put so you can try again, instead of silently vanishing.

### 🔒 Privacy
- **Failed-setup errors omit the charger address.** If setup fails unexpectedly, the error shown in Home Assistant no longer includes the charger's address.

## 4.10.0 - 2026-06-02

### ✨ Ukrainian localization
- The integration is now fully available in Ukrainian — setup, the mode options, the migration notice, the OCPP warning, and **every entity name** (sensors, controls, buttons, schedules). It appears automatically when Home Assistant runs in Ukrainian; entity IDs are unchanged.

### ✨ Automatic SOC inputs — no more manual helpers
- You no longer create `input_number.ev_*` helpers by hand for battery tracking. The integration now creates the four SOC inputs for you as native entities: `number.eveus_ev_charger_initial_soc`, `number.eveus_ev_charger_target_soc`, `number.eveus_ev_charger_battery_capacity`, `number.eveus_ev_charger_soc_correction`.
- A new **Integration mode** option chooses what the integration sets up:
  - **Basic** — full charger monitoring and control: voltage, current, power, energy, temperatures, costs, schedules, OCPP, and every switch and button.
  - **Advanced** — everything in Basic, **plus** EV battery tracking: SOC %, SOC Energy, Time to Target SOC, Charging Finish Time, and the four SOC inputs above.
- Switch between Basic and Advanced anytime from **Configure**.
- **Upgrading:** existing SOC users are moved to Advanced automatically, with Battery Capacity and SOC Correction carried over — nothing to re-enter.
- **If you used the old helpers:** update your dashboards, automations, scripts, and templates to the new entities by replacing the prefix `input_number.ev_` with `number.eveus_ev_charger_`. Once everything points at the new entities, you can delete the old `input_number.ev_*` helpers.
- The old **Input Entities Status** diagnostic sensor has been removed — it only existed to remind you to create those helpers, which the integration now handles.

### ✨ OCPP control
- New **Connect to OCPP** switch (`switch.eveus_ev_charger_connect_to_ocpp`) links the charger to the OCPP backend (used by the Eveus mobile app) straight from Home Assistant. Turn it off to return the charger to full local control. A companion `binary_sensor.eveus_ev_charger_ocpp_connected` reflects the charger's reported OCPP connection state.
- While OCPP is connected, a Home Assistant Repairs notice explains that Charging Current, charge limits, and the charging schedule may be overridden by the OCPP backend, and walks you through turning it off again. It clears automatically once OCPP is disabled — including when toggled from the mobile app.

### 🔧 Changed
- **Minimum Home Assistant version is now 2025.1.**
- SOC %/kWh sensors are available as soon as the charger is online.

### 🐛 Fixed
- SOC inputs (Initial SOC, Target SOC, Battery Capacity, SOC Correction) now reject an out-of-range or non-numeric value instead of silently snapping it to the nearest limit.
- During polling, a reading with a missing or non-finite current setpoint is rejected, so a misrouted host can no longer briefly come online showing a garbage `Charging Current`.
- An insecure (`http://`) connection warning now appears before the integration connects, on every setup, Reconfigure, and repair attempt. Bracketed IPv6 addresses are accepted as the charger host.

## 4.9.2 - 2026-05-29

Reliability, statistics-correctness, and privacy improvements, plus two new automation-friendly entities. No entity renames or removals versus 4.9.1; existing setups upgrade transparently.

### ✨ New

- **`binary_sensor.eveus_session_active`** (`device_class: running`) — turns on whenever a charging session is in progress, including brief mid-session pauses. Use it as a single automation trigger instead of templating on the `State` string.
- **`sensor.eveus_wifi_signal`** — WiFi signal strength (dBm) reported by the charger, so you can correlate polling problems with weak RF.

### 🔧 Changed

- **Cost sensors use Home Assistant's monetary handling.** `Counter A Cost`, `Counter B Cost`, and `Session Cost` now report with the `monetary` device class and the ISO unit `UAH`, so long-term cost statistics keep accumulating correctly across session and counter resets, and the Energy dashboard can pick them up as costs. Per-kWh tariffs continue to display `₴/kWh`. Upgrading may show a one-time "units changed" notice on the cost sensors.
- **`SOC Energy` and `Session Energy` use a valid sensor type.** `sensor.eveus_soc_energy` is now reported as stored battery energy and `sensor.eveus_session_energy` as a plain energy measurement, which clears an "impossible state class" warning at startup. Their history is unaffected.
- **Richer Device page.** The Devices view now shows the charger's real model, manufacturer, hardware version, and serial number from the firmware.
- **Fuller, safer diagnostics.** `Download diagnostics` now ships the full sanitized `/main` snapshot plus connection state. Identifying fields — serial number, station ID, LAN IP, firmware CRC, and anything whose name looks like an address, SSID, MAC, or token — are redacted automatically, so a future firmware field can't leak into a shared report.

### 🐛 Fixed

- **Corrupt or impossible readings show `unknown` instead of plausible-but-wrong values.** This now covers `Voltage`, `Current`, `Power`, the per-phase sensors, leakage current, battery voltage, WiFi signal, the tariff/rate sensors, switch and schedule states, and the charger clock. `Current Set` is additionally bounded by your charger model's maximum, so a setpoint that's impossible for your unit (for example 40 A on a 16 A charger) reads as `unknown`.
- **Misrouted or non-Eveus responses are refused.** A captive portal, proxy, or a partial payload missing the current setpoint is now rejected both when adding a charger and during polling, instead of briefly coming online with blank or garbage values.
- **SOC math is more faithful to your settings.** A `0%` `Charging Efficiency Loss` setting is now respected instead of being replaced with the default, and a corrupt (negative) session-energy reading makes the SOC sensors go `unknown` rather than faking your configured starting charge level.
- **Restored controls survive a restart while the charger is offline.** After a restart, `Charging Current`, the schedule time pickers, and the switches keep their restored value through the normal grace window instead of dropping straight to `unknown`/`off`.
- **`Input Entities Status` is more responsive and more available.** It updates immediately when you add or remove an optional SOC helper, and it stays available for troubleshooting even while the charger is unreachable.
- **Gentler, smarter connection handling.** Recovery after a long outage no longer snaps straight back to fast polling on a single fluke packet; transient `5xx`/`429`/network errors back off properly; and permanent command errors (`400`/`403`/`404`) fail fast instead of burning the retry budget, while a `401` starts reauthentication.
- **A paused-but-active session keeps refreshing on the fast cadence.** `binary_sensor.eveus_session_active`, the SOC sensors, and the charging-time estimates no longer slow to the idle cadence when a session pauses mid-charge.
- **`Time to Target SOC` asks for the one thing it needs.** It shows `Set Target SOC` when the core SOC helpers are set but `Target SOC` is not, and `Helpers Required` only when no helpers are configured — instead of leaving a stale ETA on screen.
- **`Connection Quality` no longer shows a false healthy state.** It reads `unknown` before the first successful poll and on internal error, rather than a misleading `100%`.
- **Corrupt stored configuration is caught at startup.** A malformed host, an unexpected transport scheme, or an invalid phase count now raises a clear repair notice or self-corrects, and adding two chargers at once can no longer assign them the same internal device number.

### 🔒 Privacy

- **Stored password is never echoed back.** Reauthentication and reconfigure no longer prefill or round-trip the saved password to the browser form.
- **Command-failure logs omit the charger address.** A failed control command now records only the error type, matching how polling failures are already logged.
- **Cleartext-credentials warning fires more often.** The plain-HTTP warning now also appears during reconfigure and reauthentication, not only on initial setup.

## 4.9.1 - 2026-05-22

### 🐛 Fixed
- **Time Zone**: picking a new offset no longer snaps back to the previous value before the next poll. `select.eveus_time_zone` now keeps the chosen value while the charger confirms it, and reverts immediately if the charger rejects the command.
- **Session Cost**: long-term statistics no longer treat the end-of-session reset as a meter rollback. The sensor is reported as a per-session measurement again.
- **Car Connected**: the binary sensor now reports `unknown` while the charger is in an error state instead of falsely reporting the vehicle as unplugged.
- **State of Charge**: SOC calculations now reject invalid inputs such as negative energy, invalid battery capacity, impossible SOC values, and impossible efficiency-loss values.
- **Measurements**: voltage, current, power, leakage current, per-phase readings, session energy, current setpoint, and connection quality now reject negative, non-finite, or boolean payload glitches instead of showing misleading values.
- **Setup and repair**: malformed URLs, invalid ports, embedded credentials, invalid phase values, and duplicate repaired hosts are rejected earlier and with clearer Home Assistant errors.
- **Commands**: if the charger rejects a control command with `401 Unauthorized`, Home Assistant now starts reauthentication instead of silently retrying with stale credentials.
- **Shutdown / restart**: cancelled refreshes now stop cleanly, so the integration reconnects normally on the next Home Assistant start.

### 🔒 Privacy
- Connection failures, migration messages, diagnostics titles, and setup errors no longer echo the configured charger host/IP.
- The integration avoids keeping the charger username and password as readable coordinator attributes.

### 🔧 Changed
- **Cost sensors** (`counter_a_cost`, `counter_b_cost`, `session_cost`) display the compact `₴` symbol again instead of the `UAH` code.
- **Connection Quality** attributes are exposed as chart-friendly numeric values instead of formatted strings.
- Integration brand icons were refreshed.

## 4.9.0 - 2026-05-17

Highlights:

### ✨ Schedules — writable from HA
- **`switch.eveus_schedule_1_enabled`** / **`switch.eveus_schedule_2_enabled`** — arm or disarm each on-device schedule slot.
- **`time.eveus_schedule_1_start` / `_stop`** and **`time.eveus_schedule_2_start` / `_stop`** — native HA time pickers for each slot's window.

### ✨ Adaptive mode — on/off control
- **`switch.eveus_adaptive_mode`** — toggle the charger's adaptive (voltage-sag throttle) feature.

### ✨ Clock & time zone
- **`select.eveus_time_zone`** — readable / writable time-zone offset, range `-12..+14`.
- **`button.eveus_sync_time`** — push HA's current time to the charger's clock.

### ✨ 3-phase support
- New `Phases` field (1 or 3) in setup and reconfigure. When `Phases = 3`, four extra sensors are exposed: Current Phase 2/3 and Voltage Phase 2/3. Existing 1-phase setups migrate transparently.

### ✨ Leakage current sensors
- **`sensor.eveus_leakage_current`** (mA) — live RCD reading.
- **`sensor.eveus_leakage_current_peak`** (mA) — peak-hold leakage value.

### ✨ Quick refresh
- **`button.eveus_force_refresh`** — trigger an immediate coordinator poll.

### 📊 Dashboard
- New `docs/dashboard.yaml` — drop-in Lovelace view exposing every Eveus capability, organized into logical sections (EV Battery, Now, Charging Controls, Session, Last 24 h, Adaptive, Schedule 1/2, Clock & Time Zone, Counters, Tariffs, Diagnostics). See README for install steps.

### 🐛 Fixes
- Starting / stopping a charging session now reflects within ~10–20 s instead of waiting up to a minute for the next idle poll.
- Connection Quality reports `unknown` on internal error instead of falsely showing `100%`.
- Diagnostics endpoint no longer raises when called before setup completes.
- Reconfigure / reauth / repair flows preserve `device_number` in multi-charger setups.

### 🔒 Security & UX
- Config-flow and reauth password fields are masked.
- Diagnostic dumps redact `host` and `unique_id` in addition to credentials.
- A warning is logged when the charger is configured over plain HTTP.

### ⚠️ Breaking
- `switch.eveus_reset_counter_a` removed in favor of `button.eveus_reset_counter_a` (proper one-shot reset). `button.eveus_reset_counter_b` mirrors it.

## 4.8.0 - 2026-05-16

### ⚠️ Breaking — entity platform change
- `switch.eveus_reset_counter_a` is removed and replaced by `button.eveus_reset_counter_a`, which models the one-shot reset action correctly. The unique-id is preserved, but the entity domain moves from `switch.` to `button.`. Update any dashboards or automations that referenced `switch.eveus_reset_counter_a`.

### ✨ New
- `button.eveus_reset_counter_b` — momentary reset for the second user-resettable energy counter. Mirrors Counter A.

### 🐛 Correctness fixes
- Reconfigure, reauth, and the "invalid_config" repair flow now preserve `device_number` when updating entry data. Previously a reconfigure on a multi-charger setup could reassign the number on reload, breaking entity unique-id stability.
- `Connection Quality` now reports `unknown` on internal error instead of falsely showing `100%` (Excellent).
- Diagnostics no longer raises when called before setup completes — it returns a partial payload instead.

### 🔒 Security
- Config-flow and reauth password fields are now rendered as masked password inputs instead of plain text.
- Diagnostic dumps now redact `host` and `unique_id` (in addition to credentials), so shared dumps no longer leak LAN topology.
- A warning is logged when the charger is configured over plain HTTP, calling out that Basic Auth credentials are sent in cleartext on every poll.

### 🏎 Performance
- Control entities (`Stop Charging`, `One Charge`, `Charging Current`) only update Home Assistant when their visible value or availability actually changes. Coordinator ticks no longer generate redundant state-change events for unchanged controls.

## 4.7.2 - 2026-05-16

Bugfix: `sensor.eveus_soc_energy` / `sensor.eveus_soc_percent` could still show `unknown` after 4.7.1 when `input_number.ev_target_soc` was missing or out-of-range — typical for the first few seconds after a HA reboot, before the input_number platform finishes loading.

- Fix: SOC %/kWh sensors no longer go `unknown` when the `input_number.ev_target_soc` helper is missing or out of range. Target SOC is only required by the ETA-class sensors (Time to Target SOC, Charging Finish Time); SOC %/kWh need only Initial SOC, Battery Capacity, and SOC Correction.

## 4.7.1 - 2026-05-16

Bugfix release covering two regressions surfaced after 4.6.0/4.7.0.

- Fix: `binary_sensor.eveus_car_connected` got stuck on the value from the very first fetch and never reflected later plug-in / plug-out transitions. Now correctly tracks every state change.
- Fix: `sensor.eveus_soc_energy` and `sensor.eveus_soc_percent` no longer go `unknown` when `sessionEnergy` is briefly missing from the payload (cold start before first poll, transient offline blip). A missing value is now treated as `0 kWh delivered`, so SOC reprojects from `input_number.ev_initial_soc` instead of going unknown.

## 4.7.0 - 2026-05-16

Minor release: five new diagnostic sensors expose the charger's adaptive (AI) mode and scheduled-charging slots.

- New diagnostic sensor `sensor.eveus_adaptive_charging` — `Active` / `Idle`. Indicates whether the charger is currently throttling current to maintain voltage under heavy load.
- New diagnostic sensor `sensor.eveus_adaptive_current_limit` — current cap (A) chosen by the adaptive throttle.
- New diagnostic sensor `sensor.eveus_adaptive_voltage_threshold` — voltage floor (V) that triggers throttling.
- New diagnostic sensors `sensor.eveus_schedule_1`, `sensor.eveus_schedule_2` — `Enabled` / `Disabled` with attributes `window` (HH:MM–HH:MM), `start`, `stop`, and optional `current_limit_a` / `energy_limit_kwh`.

## 4.6.0 - 2026-05-16

Minor release: source-of-truth fields from the charger now back SOC and Session Cost. The integration carried two synthetic accumulators (SOC baseline + session-cost integration) that the charger itself was already computing internally — they are gone.

- Change: `sensor.eveus_soc_energy` and `sensor.eveus_soc_percent` now use the charger-native `sessionEnergy` field instead of the per-sensor `IEM1` baseline. Removed `CachedSOCCalculator._energy_baseline` / `_baseline_initial_soc` / `restore_baseline()` and the `RestoreEntity` plumbing on `EVSocKwhSensor`. ~150 lines of state machinery deleted; the 4.5.1 baseline-survives-restart behavior is now structural — there is no baseline to lose
- Change: `sensor.eveus_session_cost` now reads `sessionMoney` directly. The charger integrates Δenergy × rate-at-the-time itself, so the stateful `SessionCostSensor` introduced in 4.5.2 is gone. Re-pricing on tariff change remains impossible by construction
- Behavior change for split charging: the charger starts a fresh session count on every plug-in, so SOC reprojects from `input_number.ev_initial_soc` after a plug-out/in cycle. If you split-charge across cycles, update Initial SOC (manually or via automation on `Car Connected`) before charging resumes. Continuous sessions and mid-session Initial SOC corrections work as before
- Removed state attributes `energy_baseline_kwh`, `baseline_initial_soc`, `accumulated_cost`, `last_session_energy` from the SOC and session-cost sensors. Any automation reading them must switch to the entity native value
- Entity IDs, units, and device classes are unchanged

## 4.5.2 - 2026-05-16

Patch release: Session Cost no longer retroactively re-prices the session when the tariff changes.

- Fix: `sensor.eveus_session_cost` was computed as `sessionEnergy × current_active_rate`, so when the active tariff switched mid-session (e.g. night→day at 07:00) the whole accumulated cost was instantly recalculated at the new rate. The sensor is now stateful: it integrates Δenergy × rate-at-the-time on each coordinator update and persists the running total via state attributes (`accumulated_cost`, `last_session_energy`) so it survives HA restarts. A new session is detected when `sessionEnergy` drops below its previous value
- Unchanged: the entity ID, unit (₴), and rounding remain the same; only the underlying math changed

## 4.5.1 - 2026-05-16

Patch release: SOC baseline survives HA restarts.

- Fix: The energy baseline used by `EVSocKwhSensor` / `EVSocPercentSensor` lived only in RAM, so restarting Home Assistant mid-session snapped SoC back to `initial_soc` (next IEM1 read became the new baseline → delivered energy = 0). The baseline now lives on the shared `CachedSOCCalculator` and is persisted as state attributes on `sensor.eveus_soc_energy` (`energy_baseline_kwh`, `baseline_initial_soc`); on restart it is restored via `RestoreEntity` before the first coordinator update, so SoC continues from where it was
- Refactor: Moved baseline state and the `_get_energy_charged` logic from `BaseEVHelperSensor` (per-sensor instance) to `CachedSOCCalculator` (shared per device) — every helper sensor on the device now agrees on the same baseline by construction
- Preserves existing helper-blip behavior: a transient `initial_soc=None` still does not reset the baseline; counter-A reset (IEM1 drops below baseline) still re-anchors as before
- Backwards compatible: pre-4.5.1 users without the saved attributes fall back to the old "first IEM1 read becomes baseline" behavior on the next session

## 4.5.0 - 2026-05-16

Three new automation-friendly sensors that replace the template boilerplate users typically write on top of Eveus, plus shared math and stronger tests.

- Add: `binary_sensor.eveus_car_connected` (`device_class: plug`) — true when a vehicle is electrically connected. Uses canonical device-state values ({Connected, Charging, Charge Complete, Paused}), not localized strings, so it stays stable across charger firmware label changes
- Add: `sensor.eveus_charging_finish_time` (`device_class: timestamp`) — absolute UTC ETA when the configured target SOC will be reached. Companion to the existing string-formatted `Time to Target SOC`; this one is what `device_class: timestamp` cards and "remind me 30 min before finish" automations consume directly. Minute-aligned so the state doesn't jitter on every poll. Returns unavailable when not charging, helpers missing, or target already reached
- Add: `sensor.eveus_session_cost` — running ₴-value of the current session = sessionEnergy × active rate. Returns unavailable (not 0) when the rate is unknown, so notifications never report a misleading "0 ₴"

## 4.4.1 - 2026-05-14

Patch release: SOC helper blip resilience and minor cleanups.

- Fix: SOC progress and session energy now survive transient unavailability of the SOC helpers. The energy baseline only updates on a real change in `input_number.ev_initial_soc`, not on a brief `None` read.

## 4.4.0 - 2026-05-14

Log hygiene, silent double-work elimination, and code correctness.

- Fix: Charging-ETA calculation failures and config-flow validation errors no longer generate ERROR entries in the HA log on every user typo — they are now logged at debug level only.
- Fix: Sensor platform setup no longer double-logs on exception.

## 4.3.0 - 2026-05-14

Bug fixes, statistics correctness, and resilience improvements.

- Fix: `Session Energy` and `SOC Energy` changed from `state_class=TOTAL` to `MEASUREMENT` — prevents broken long-term energy statistics in HA's energy dashboard
- Fix: `calculate_soc_percent` now always returns a numeric value on invalid input (was returning raw unvalidated argument)
- Fix: `format_duration` handles `None` and `NaN` inputs without raising `TypeError`
- Fix: Charging current setpoint now rounds instead of truncates (e.g. 15.99 A → 16 A, not 15 A)
- Fix: Offline polling cadence is preserved across first recovery (`_tune_update_interval` no longer resets to IDLE while `is_likely_offline` is True)
- Fix: `async_shutdown` now awaits cancelled post-command refresh tasks, eliminating "Task was destroyed but pending" log warnings on reload
- Fix: `configuration_url` in device info now uses the configured transport scheme (https chargers are now linked correctly in HA UI)
- Add: Sensor key uniqueness assertion in specification factory — duplicate sensor keys now fail fast at startup
- Add: `quality_scale` and `loggers` fields to `manifest.json`
- Improvement: Connection quality latency attribute rounded to 1 decimal to reduce spurious state-change writes

## 4.2.1 - 2026-05-13

Patch release for SOC helper baseline behavior.

### Fixed

- SOC helper baselines now remain anchored to the latest Initial SOC helper value across multiple charging sessions, so split charging while staying home continues to accumulate energy correctly.
- SOC helper baselines still reset when Initial SOC changes or when Counter A/IEM1 drops below the captured baseline, which handles explicit counter resets without treating old counter history as session energy.

## 4.2.0 - 2026-05-13

Security and correctness release for charger transport, command retries, force refresh, and SOC session math.

### Changed

- URL-style setup input now preserves `https://` and explicit ports. Runtime polling and commands use the stored scheme, so HTTPS chargers use TLS verification through Home Assistant's aiohttp session instead of being downgraded to HTTP.
- SOC helper sensors now calculate from the IEM1 delta captured at the start of the helper/session baseline instead of treating the charger's lifetime counter as session energy.

### Fixed

- Counter A reset (`rstEM1`) no longer auto-retries after ambiguous network failures, avoiding duplicate destructive reset requests.
- The Force Refresh button now bypasses offline polling backoff for the requested refresh instead of being blocked by the next scheduled retry time.
- SOC baselines reset when the initial SOC helper changes or when a new charging session starts.

## 4.1.1 - 2026-05-08

Maintenance release with a small hardening pass and dead-code removal. No behavior change for end users.

### Changed

- Command payloads are now built with `urllib.parse.urlencode` instead of f-string concatenation. The set of commands and values is unchanged; this just removes a footgun if a future command name or value ever contained a reserved character.
- Removed the redundant second helper-availability check inside `Time to Target SOC`. The first check (a few lines above) and the cached calculator already cover it.

### Removed

- Removed the unused `calculate_soc_kwh_cached` and `calculate_soc_percent_cached` wrappers from `utils.py`. Nothing in the integration or tests called them. Use `calculate_soc_kwh` / `calculate_soc_percent` directly.

## 4.1.0 - 2026-05-02

Version 4.1.0 is a reliability and responsiveness release. It focuses on faster control feedback, quieter offline handling, better recovery tools, and clearer diagnostics while keeping existing entities and dashboards compatible.

### Added

- Added a **Force Refresh** diagnostic button so you can manually ask the charger for fresh data without waiting for the next scheduled poll.
- Added reauthentication support, so rejected charger credentials can be updated from Home Assistant instead of removing and re-adding the integration.
- Added a Repair flow for rare invalid stored configuration data.
- Added command retries for brief Wi-Fi hiccups, reducing false "command rejected" errors when the charger or network drops a packet.

### Changed

- Charger data now refreshes faster after changing Charging Current or toggling Stop Charging / One Charge. The integration keeps the UI responsive immediately, then checks the charger again shortly after the command has had time to apply.
- Polling is now adaptive: faster while charging, slower while idle, and less noisy when a charger appears offline.
- Offline and reconnect behavior is smoother, with fewer unnecessary logs and more consistent availability reporting in Home Assistant.
- Device details such as firmware now fill in later if the charger was offline during Home Assistant startup.
- Optional SOC helper sensors now behave better when helpers are created later, when helper values are invalid, or when multiple chargers are configured.
- Sensor and control state handling is leaner, with less repeated work on every coordinator update.
- The integration metadata now identifies Eveus as a device integration.

### Fixed

- Fixed the System Time sensor showing the wrong local time in Kyiv and other time zones.
- Fixed control flicker caused by stale charger reads arriving while a command was still in progress.
- Fixed unload failures so Home Assistant can handle and report them correctly instead of leaving the entry stuck in a failed-unload state.
- Fixed coordinator health reporting during offline backoff so Home Assistant does not see a false healthy update.
- Fixed post-command refresh scheduling so delayed refreshes actually run on Home Assistant's event loop.
- Fixed optional SOC calculations so real zero values, such as `0 kWh` charged or `0 W` power, are not replaced by stale values.
- Fixed host normalization for URL-style and trailing-dot local host values.
- Fixed several edge cases around setup validation, migration, diagnostics, numeric validation, and cleanup during shutdown.

## 4.0.0 - 2026-04-28

Version 4.0.0 is a major modernization release focused on reliability, setup validation, diagnostics, and Home Assistant compatibility. Existing entity names and unique IDs remain intact, so dashboards and automations can continue working after the update.

### Added

- Added Home Assistant reconfigure support for updating charger IP address, credentials, and model after setup.
- Added downloadable diagnostics with sensitive fields redacted.

### Changed

- Replaced the custom polling loop with Home Assistant's `DataUpdateCoordinator`.
- Moved runtime objects to typed `ConfigEntry.runtime_data`, following current Home Assistant best practices.
- Improved setup validation so unreachable IP addresses, invalid credentials, malformed responses, and non-Eveus JSON responses fail before an integration entry is created.
- Normalized stored hosts from URL-style input such as `http://10.0.0.50/main` to `10.0.0.50`.
- Reworked entity setup to use coordinator-backed entities and entity descriptions while preserving unique IDs.
- Improved default device-page organization within Home Assistant's built-in buckets:
  - Controls remain under Configuration.
  - Device health/status entities remain under Diagnostic.
  - User-facing measurements, energy, cost, rate, and SOC values remain under Sensors.
- Updated the minimum supported Home Assistant version to 2024.4.

### Fixed

- Fixed Home Assistant translation validation for number entity state attributes.
- Fixed the previous behavior where an integration entry could be created for an unreachable or unrelated device.
- Fixed stale entity update plumbing by letting Home Assistant manage coordinator listeners.

## 3.0.3

Version 3.0.3 focused on bug fixes, clearer setup errors, and translation consistency.

### Fixed

- Fixed SOC Energy behavior when the calculated battery value is `0 kWh`.
- Fixed connectivity logging so offline charger detection is reported correctly.
- Updated English translations to clearly include 48A model support.
- Added missing setup error messages for invalid input and invalid device responses.

## 3.0.2

Version 3.0.2 improved timezone handling and removed an unnecessary dependency.

### Changed

- Migrated timezone handling from `pytz` to Python's built-in `zoneinfo`.
- Removed `pytz` from external dependencies.

### Fixed

- Fixed manifest version metadata.
- Added missing setup error messages for invalid input and invalid device responses.
- Removed an unused sensor helper.

## 3.0.1

### Changed

- Updated version metadata.

## 3.0.0

Version 3.0.0 added multi-charger support, 48A model support, safer restart behavior, and a large reliability refresh.

### Added

- Added support for multiple Eveus chargers in one Home Assistant instance.
- Added 48A charger model support.
- Added optimistic UI feedback for the current slider and charging switches.
- Added optional SOC helper support. The integration works without SOC helpers.

### Changed

- Improved restart safety so switches and current controls no longer send commands during Home Assistant startup.
- Improved offline handling so powered-off chargers back off quietly instead of flooding logs.
- Improved short Wi-Fi drop handling so entities avoid unnecessary unavailable flicker.
- Switched to Home Assistant's shared HTTP session.
- Simplified command handling with a lock-based direct send path.
- Reworked sensor creation with a factory pattern.
- Reduced code size while preserving existing functionality.

### Fixed

- Fixed authentication validation ordering for `401` responses.
- Fixed DST cache reuse for timezone calculations.
- Fixed sensor updates when only temperature, cost, or rate data changed.
- Fixed deterministic backoff timing.
- Fixed device number assignment race conditions during setup.

## 2.1.0

Version 2.1.0 focused on performance, connection resilience, and SOC responsiveness.

### Changed

- Improved SOC updates when helper values change.
- Optimized SOC calculations with caching.
- Reduced memory and CPU usage through simpler data structures and cached lookups.
- Improved connection persistence and retry behavior.
- Improved network recovery and connection monitoring.
- Consolidated duplicate code and streamlined sensor creation.

## 2.0.1

### Fixed

- Simplified Reset Counter A behavior for better reliability.

## 1.0

### Added

- Initial Eveus EV Charger integration release.
