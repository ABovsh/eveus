// Eveus card: one frame of sections the user picks, hides and reorders in the editor.
// Dashboards saved with the old four-layout card (`layout:`) open as the matching sections.
const currentNumber = (entity) => {
  const raw = entity?.state;
  if (typeof raw !== 'string' || !raw.trim()) return null;
  const value = Number(raw);
  return Number.isFinite(value) ? value : null;
};
const amps = (value) => value === null ? '—' : String(Number(value.toFixed(1)));
// Mirrors custom_components/eveus/const.py TEMPERATURE_HIGH_C — the
// charger's own firmware fault trip points. No live attribute exposes these, so this UI
// threshold is duplicated here and must be kept in sync if the firmware limits change.
const SAFETY_TEMP_HIGH_C = 80;
// Home Assistant's SOC limit stops only at a Target SOC of this much or more (const.SOC_LIMIT_MIN_TARGET).
const SOC_LIMIT_MIN_TARGET = 20;
// The integration's own Connection Quality (HA→charger poll success %), with its Poor/Critical
// boundary: a poor connection also means the rest of the row may be stale. Kept out of the
// card-wide safety tint below — a connectivity hiccup is not an electrical hazard.
const SAFETY_CONN_QUALITY_BAD_PCT = 60;
// Mirrors const.py CLOCK_DRIFT_THRESHOLD_SECONDS: more than this and schedules run at the wrong wall-clock
// time and the integration raises its Repairs notice (`drift > threshold`), so the card calls the drift bad by the same rule.
const CLOCK_DRIFT_THRESHOLD_S = 600;
// The first option of the Time zone list: the Follow HA Time Zone switch, not a zone.
const AUTO_ZONE = '__auto__';
// How long a failed entity lookup waits before the card asks again.
const RESOLVE_RETRY_MS = 10000;
// Actual current this far below the set current is "slower than set", and the status says why.
const SLOW_GAP_A = 1;
// A card this long folds its settings sections into one-line summaries (the `fold` option overrides).
const FOLD_MIN_SECTIONS = 6;
const FOLDABLE = ['advanced_controls', 'adaptive', 'limits', 'schedules', 'history'];
// `size: {section: small|normal|large}`: small folds one section, large enlarges a readout
// section's values once it shows this many items or fewer (a wider row needs no bigger text).
const LARGE = new Set(['advanced_info', 'basic_info', 'session', 'history']);
const LARGE_MAX_ITEMS = 2;
const LARGE_SCALE = 1.4, LARGE_SUB_SCALE = 1.15;
// The last session's figures sit between separators, a little smaller than the live row's 15.
const LAST_SESSION_FIT = 13;
// Modern shows the battery figures this much larger, where they fit.
const MODERN_LEAD_SCALE = 1.25;
// Month energy comes from Home Assistant's long-term statistics, asked again at most this often.
const MONTH_REFRESH_MS = 15 * 60000;
// How far back the recorder is asked when an outage or a Stop began.
const RUN_LOOKBACK_MS = 14 * 86400000;
// REVE schedules (all of them, with their days) are asked for again this often, and at once
// when a schedule entity or REVE API changes; a change made in the charger's app shows within it.
const REVE_SCHEDULES_REFRESH_MS = 60000;
// Days as REVE numbers them (0 = Sunday), in the order the card shows them: Monday first.
const WEEK = [1, 2, 3, 4, 5, 6, 0];
// A command not confirmed by the charger's own state within this long is reported as unconfirmed.
const COMMAND_TIMEOUT_MS = 60000;
// A command error stays this long unless tapped away: long enough to read, not for good.
const ERROR_SHOW_MS = 30000;
// Text from entity attributes goes into markup; quote it.
const esc = (value) => String(value).replace(/[&<>"']/g, (c) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'})[c]);
// Mirrors const.py CLOCK_DRIFT_TZ_MATCH_TOLERANCE_SECONDS: a drift this close to whole hours is a wrong time zone.
const TZ_MATCH_TOLERANCE_S = 300;
// The Home Assistant app vibrates on these ("light", "selection", "warning", "success"); a browser ignores them.
const haptic = (type) => {
  try {
    if (typeof window !== 'undefined' && typeof window.dispatchEvent === 'function') window.dispatchEvent(new CustomEvent('haptic', {detail: type}));
  } catch { /* no haptics here */ }
};
// "5h 31m" / "1d 02h 05m" from seconds: the integration's own duration text, so a live and a finished session read alike.
const minutesOf = (hm) => Number(hm.slice(0, 2)) * 60 + Number(hm.slice(3, 5));
const hms = (seconds) => {
  const d = Math.floor(seconds / 86400), h = Math.floor((seconds % 86400) / 3600), m = Math.floor((seconds % 3600) / 60);
  const two = (n) => String(n).padStart(2, '0');
  return d ? `${d}d ${two(h)}h ${two(m)}m` : h ? `${h}h ${two(m)}m` : `${m}m`;
};
// A duration sensor's value in whole seconds, in whatever unit the user set it to show.
const DURATION_SECONDS = {ms: 0.001, s: 1, min: 60, h: 3600, d: 86400};
const secondsOf = (value, stateObj) =>
  value === null ? null : Math.round(value * (DURATION_SECONDS[stateObj?.attributes?.unit_of_measurement] ?? 1));
// Home Assistant shows a sensor in the unit the user picked (°F under US units, kW, mA→A…), but the
// card compares readings with fixed limits and labels them in the integration's own units. So a
// reading is converted to that unit first; a unit that is not its measurement gives no reading.
const UNIT_FACTORS = [
  {mW: 0.001, W: 1, kW: 1000, MW: 1e6, GW: 1e9, TW: 1e12},
  {mWh: 1e-6, Wh: 0.001, kWh: 1, MWh: 1000, GWh: 1e6, TWh: 1e9, J: 1 / 3.6e6, kJ: 1 / 3600, MJ: 1 / 3.6, GJ: 1000 / 3.6},
  {'μV': 1e-6, 'µV': 1e-6, mV: 0.001, V: 1, kV: 1000, MV: 1e6},
  {'μA': 1e-6, 'µA': 1e-6, mA: 0.001, A: 1},
  DURATION_SECONDS,
];
const TO_CELSIUS = {'°C': (v) => v, '°F': (v) => (v - 32) * 5 / 9, K: (v) => v - 273.15};
const NATIVE_UNITS = {
  box_temperature: '°C', plug_temperature: '°C', leakage_current: 'mA',
  voltage: 'V', last_session_min_voltage: 'V', last_session_max_voltage: 'V', session_min_voltage: 'V', session_max_voltage: 'V',
  session_max_box_temperature: '°C', last_session_max_box_temperature: '°C',
  power: 'W', current: 'A', charging_current: 'A', adaptive_current_limit: 'A',
  schedule_1_current_limit: 'A', schedule_2_current_limit: 'A',
  session_energy: 'kWh', total_energy: 'kWh', counter_a_energy: 'kWh', counter_b_energy: 'kWh',
  soc_energy: 'kWh', energy_to_target_soc: 'kWh', last_session_energy: 'kWh', battery_capacity: 'kWh',
  schedule_1_energy_limit: 'kWh', schedule_2_energy_limit: 'kWh',
  time_drift: 's',
};
const inNativeUnit = (value, unit, native) => {
  if (value === null || !native || !unit || unit === native) return value;
  if (native === '°C') return TO_CELSIUS[unit] ? TO_CELSIUS[unit](value) : null;
  const factors = UNIT_FACTORS.find((table) => native in table);
  return unit in factors ? value * factors[unit] / factors[native] : null;
};
// The integration's Excellent/Good/Fair/Poor/Critical brackets (95/80/60/30) as MDI wifi icons.
const connectionIcon = (pct) => {
  if (pct === null) return 'mdi:wifi-strength-outline';
  if (pct > 95) return 'mdi:wifi-strength-4';
  if (pct > 80) return 'mdi:wifi-strength-3';
  if (pct > 60) return 'mdi:wifi-strength-2';
  if (pct > 30) return 'mdi:wifi-strength-1';
  return 'mdi:wifi-strength-alert-outline';
};
// A fault's reading (when one explains it) and what the user can do about it.
const FAULTS = {
  'Plug Overheat': {key: 'plug_temperature', unit: '°', limit: SAFETY_TEMP_HIGH_C, hint: 'cool'},
  'Box Overheat': {key: 'box_temperature', unit: '°', limit: SAFETY_TEMP_HIGH_C, hint: 'cool'},
  'Low Voltage': {key: 'voltage', unit: ' V', hint: 'voltage'},
  'High Voltage': {key: 'voltage', unit: ' V', hint: 'voltage'},
  'Current Leak High': {key: 'leakage_current', unit: ' mA', hint: 'leak'},
  'Current Leak Low': {key: 'leakage_current', unit: ' mA', hint: 'leak'},
  'GFCI Test Failure': {hint: 'leak'},
  'Grounding Error': {hint: 'ground'},
  'Overcurrent': {key: 'current', unit: ' A', hint: 'overcurrent'},
  'Pilot Error': {hint: 'pilot'},
  'Relay Error': {hint: 'service'}, 'Diode Error': {hint: 'service'},
  'Interface Timeout': {hint: 'service'}, 'Software Failure': {hint: 'service'},
};
// The IEC 60417-5017 protective-earth symbol (stem + three descending bars) has no MDI
// equivalent — checked live against this exact HA frontend: `mdi:ground`, `mdi:earth-ground`,
// `mdi:ground-fault` and `mdi:transformer` all resolve to nothing. Drawn inline instead of
// approximating with an unrelated icon, so it reads unambiguously as "grounding" at a glance.
const GROUND_SVG = `<svg class="safety-ground-icon" viewBox="0 0 24 24" aria-hidden="true">
  <rect x="10.8" y="2.5" width="2.4" height="8.5" rx="1.2"/>
  <rect x="3.5" y="11" width="17" height="2.6" rx="1.3"/>
  <rect x="6.5" y="15.3" width="11" height="2.6" rx="1.3"/>
  <rect x="9.3" y="19.6" width="5.4" height="2.6" rx="1.3"/>
</svg>`;
// The 4.24.0 card's road sign: red octagon, white rim, STOP lettering (legible at the Actions size).
const STOP_SVG = `<svg class="act-stop-icon" viewBox="0 0 24 24" aria-hidden="true"><polygon points="7,1 17,1 23,7 23,17 17,23 7,23 1,17 1,7" fill="#e74c3c"/>`
  + `<polygon points="7.6,2.4 16.4,2.4 21.6,7.6 21.6,16.4 16.4,21.6 7.6,21.6 2.4,16.4 2.4,7.6" fill="none" stroke="#fff" stroke-width="1"/>`
  + `<text x="12" y="14.6" text-anchor="middle" font-size="6.4" font-weight="800" font-family="Arial,sans-serif" textLength="15" lengthAdjust="spacingAndGlyphs" fill="#fff">STOP</text></svg>`;
// Actions: the same three switches the 4.24.0 card offers, with its icons.
// Unlimited (limit_disable_all) belongs to Limits, not here.
const STATUS_BUTTONS = [
  {key: 'connect_to_ocpp', item: 'ocpp', label: 'ocpp', icon: '<ha-icon icon="mdi:cloud-sync"></ha-icon>', title: 'ocppTitle'},
  {key: 'one_charge', item: 'one_charge', label: 'one', icon: '<ha-icon icon="mdi:lightning-bolt-circle"></ha-icon>', title: 'oneTitle'},
  {key: 'stop_charging', item: 'stop', label: 'stop', icon: STOP_SVG, title: 'stopTitle'},
];
// Card words. English is the source; Ukrainian follows the integration's own uk.json names
// (заряджання, Лічильник A, SOC) and the classic card's short labels.
const I18N = {
  en: {
    editGoal: 'Hold to edit target', setAmps: 'Set to', tomorrow: 'Tomorrow', limitsOn: (n) => `${n} on`,
    onlyGoal: 'Only Target SOC is editable', sessionLocks: 'Locked until charging', changeGoal: 'Target SOC is editable now.',
    sessionOnly: 'Change energy, time and cost during charging or after a limit stop. They apply to this session only.',
    loading: 'Loading…', details: 'tap for details',
    none: {status: 'No Eveus status found', actions: 'No Eveus switches found', current: 'No Eveus current control found',
      limits: 'No Eveus limit controls found', basic_info: 'No Eveus readings found', session: 'No Eveus session readings found',
      history: 'No Eveus counters found', adaptive: 'No Eveus adaptive mode found', safety: 'No Eveus safety telemetry found',
      schedules: 'No Eveus schedules found', time: 'No Eveus clock settings found'},
    aria: {status: 'Status', actions: 'Actions', battery: 'Battery charge', controls: 'Advanced controls', meter: 'Basic information',
      current: 'Charging current', adaptive: 'Adaptive charging', session: 'Session', limits: 'Charging limits', history: 'History', safety: 'Safety',
      schedules: 'Schedules', time: 'Charger clock'},
    offline: 'Offline', stopped: 'Stopped', error: 'Error', stateTitle: 'Charger state',
    ago: (m) => m < 60 ? `${m}m ago` : m < 1440 ? `${Math.floor(m / 60)}h ago` : `${Math.floor(m / 1440)}d ago`,
    ocpp: 'OCPP', ocppTitle: 'Connect to OCPP', one: 'One charge', oneTitle: 'One charge: ignore limits for this session',
    stop: 'Stop', stopTitle: 'Stop charging', sure: 'Sure?', tapAgain: 'Tap again', tapResume: 'Tap to resume', tapStop: 'Tap to stop', on: 'On', off: 'Off',
    battery: 'Battery', est: 'est.', inBattery: 'in battery', toTarget: 'To target', target: 'Target', finish: 'Finish',
    finishTitle: 'Estimated finish time', reached: 'Target reached', toGo: 'to go',
    batteryTitle: 'Estimated state of charge: session start → now. Hold or Alt+Enter: set Initial SOC',
    targetTitle: 'To target: time left, energy and cost to go, finish time. Hold or Alt+Enter: set Target SOC',
    initial: 'Initial', initialTitle: 'Battery level when the session started', targetSocTitle: 'Target state of charge',
    capacity: 'Capacity', capacityTitle: 'Usable battery capacity',
    loss: 'Loss', lossTitle: 'Charging losses: share of delivered energy that does not reach the battery',
    voltage: 'Voltage', power: 'Power', current: 'Current', from: 'from', group: '\u202f', to: 'To',
    actual: 'Actual current', requested: 'Requested current', requestedCharging: 'Requested charging current',
    confirmIncrease: 'Confirm increase to', setFailed: 'Could not set current',
    adaptive: 'Adaptive charging', adaptiveMode: 'Adaptive mode', slowBelow: 'Slow down below',
    slowTitle: 'Voltage mode: reduce current below this voltage', threshold: 'Undervoltage threshold',
    cap: 'cap', capped: 'Current capped at', capTitle: 'Current cap chosen by adaptive mode', modes: {},
    session: 'Session', sessionEnergy: 'Session energy', sessionCost: 'Session cost', sessionTime: 'Session duration',
    limits: 'Limits', disableAll: 'Disable all', soc: 'SOC', energy: 'Energy', time: 'Time', cost: 'Cost', limit: 'limit',
    set: 'Set', decrease: 'Decrease', increase: 'Increase',
    total: 'Total', allTime: 'all time', counterA: 'Counter A', counterB: 'Counter B', reset: 'Reset',
    resetQ: (label) => `Reset ${label}?`, toZero: 'will be set to 0', cancel: 'Cancel',
    confirm: 'Confirm',
    disableGroundQ: 'Disable ground protection?', socketFullQ: 'Allow the full charger current? Only on a circuit rated for it.', socketTitle: 'Household socket 16 A: tap to switch between 16 A and full current', disableAllQ: 'Disable all charging limits?', disableLimitQ: (label) => `Disable the ${label} limit?`, commandFailed: 'Command failed. Check the connection and try again.', commandTimeout: 'Change not confirmed. Check the setting before trying again.', dismiss: 'Tap to dismiss',
    socFromCar: (detail) => `Initial SOC from the car: ${detail}`, socManual: 'Initial SOC set manually', socNotUsed: (detail) => `Car SOC not used (${detail}); the manual value applies`,
    safety: 'Safety', box: 'Box temperature', plug: 'Plug temperature', groundProt: 'Ground protection',
    groundTitle: 'Ground: tap to arm/disarm protection', leak: 'Leakage current', conn: 'Connection quality', ok: 'OK', bad: 'Bad',
    // The integration's "5h 30m": English keeps it as text, compact.
    duration: (text) => text.replace(/\s+/g, ''), sessionDuration: (text) => text,
    schedule: (n) => `Schedule ${n}`, tariff: 'Tariff', everyDay: 'Every day', workdays: 'Weekdays', weekends: 'Weekends', days: ['Su', 'Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa'], daysLabel: 'days',
    reveStale: (hm) => `REVE interface not answering since ${hm}; showing the schedules last read`,
    edges: {start: 'start', stop: 'stop'}, tapToggle: 'tap to turn on or off',
    capCurrent: 'current limit', capEnergy: 'energy limit',
    zone: 'Time zone', clock: 'Charger clock', drift: 'Clock drift: charger clock minus Home Assistant', sync: 'Sync', synced: 'Sent',
    syncTitle: 'Sync time: set the charger clock from Home Assistant', units: {s: 's', min: 'min', h: 'h'},
    lastSession: 'Last session', lastSessionVoltage: 'Last session: lowest–highest voltage', sessionVoltage: 'Session: lowest–highest voltage', sessionMaxTemp: 'Session: highest box temperature', lastSessionMaxTemp: 'Last session: highest box temperature', rateNames: {'Primary Rate': 'Primary rate'},
    faultLabels: {plug_temperature: 'plug', box_temperature: 'box', voltage: 'mains', leakage_current: 'leakage', current: 'current'},
    faultLimit: 'limit',
    faultHints: {cool: 'wait for it to cool', voltage: 'wait for the mains voltage to return to normal',
      leak: 'unplug the car and plug it in again; if it repeats, call an electrician', ground: 'check the earthing',
      overcurrent: 'lower the charging current', pilot: 'check the cable and the plug', service: 'restart the charger; if it repeats, contact service'},
    noneOn: 'none on', socFloor: (n) => `The SOC limit works from a Target SOC of ${n} %`, lockedIdleNote: 'REVE keeps the Energy, Time and Cost limits only for the current charge: change them while the car is charging or a limit has stopped it. Target SOC works at any time', lockedManual: 'manual mode', of: (a, b) => `${a} of ${b} A`, slowAdaptive: 'adaptive mode', slowSchedule: (n) => `Schedule ${n} limit`,
    slowCar: 'the car takes less', until: 'until', since: 'since', at: 'at', yesterday: 'yesterday',
    planUpTo: (n) => `Schedule ${n}: up to`, planEnough: (n) => `Schedule ${n}: enough for`,
    planTitle: 'What the next schedule can add at the set current and today\'s voltage (adaptive mode may slow it down)',
    setZone: (z) => `Set ${z}`,
    autoZone: 'Auto: follow Home Assistant', autoZoneOn: (z) => `Auto · ${z}`,
    followTitle: 'Following Home Assistant\'s time zone, daylight saving included',
    zoneFixTitle: 'The charger clock is off by whole hours, so its time zone is wrong. Tap to set the zone that matches Home Assistant',
    socSettings: 'SOC settings', schedules: 'Schedules', counters: 'Counters',
    tapBlock: 'Tap to block', blockTitle: 'Block charging: the charger does not start until you tap again',
    monthTitle: 'Energy this month and last month (Home Assistant statistics)',
    oneOverrides: {schedules: 'One charge ignores the schedules', limits: 'One charge ignores the limits'}, turnOff: 'Turn off',
    stopOverrides: {schedules: 'Stop ignores the schedules', limits: 'Stop ignores the limits'},
    manualOverrides: {schedules: 'REVE manual mode ignores the schedules until the connector is replugged', limits: 'REVE manual mode ignores the limits until the connector is replugged; they can be changed after that'},
    manualOffOverrides: {schedules: 'REVE manual mode ignores the schedules', limits: 'REVE manual mode ignores the limits'},
    states: {},
  },
  uk: {
    editGoal: 'Утримуйте для зміни', setAmps: 'Задано', tomorrow: 'Завтра', limitsOn: (n) => `Увімкнено · ${n}`,
    onlyGoal: 'Можна змінити лише Цільовий SOC', sessionLocks: 'Заблоковано до заряджання', changeGoal: 'Цільовий SOC можна змінити зараз.',
    sessionOnly: 'Енергію, час і вартість змінюйте під час заряджання або після зупинки за лімітом. Вони діють одну сесію.',
    loading: 'Завантаження…', details: 'натисніть, щоб побачити деталі',
    none: {status: 'Не знайдено стану Eveus', actions: 'Не знайдено перемикачів Eveus', current: 'Не знайдено керування струмом Eveus',
      limits: 'Не знайдено лімітів Eveus', basic_info: 'Не знайдено показників Eveus', session: 'Не знайдено даних сесії Eveus',
      history: 'Не знайдено лічильників Eveus', adaptive: 'Не знайдено адаптивного режиму Eveus', safety: 'Не знайдено даних безпеки Eveus',
      schedules: 'Не знайдено розкладів Eveus', time: 'Не знайдено налаштувань годинника Eveus'},
    aria: {status: 'Стан', actions: 'Кнопки', battery: 'Заряд батареї', controls: 'Налаштування SOC', meter: 'Показники',
      current: 'Струм заряджання', adaptive: 'Адаптивне заряджання', session: 'Сесія', limits: 'Ліміти заряджання', history: 'Лічильники', safety: 'Безпека',
      schedules: 'Розклади', time: 'Годинник станції'},
    offline: "Немає зв'язку", stopped: 'Зупинено', error: 'Помилка', stateTitle: 'Стан станції',
    ago: (m) => m < 60 ? `${m} хв тому` : m < 1440 ? `${Math.floor(m / 60)} год тому` : `${Math.floor(m / 1440)} дн тому`,
    ocpp: 'OCPP', ocppTitle: 'Підключення до OCPP', one: 'Один заряд', oneTitle: 'Один заряд: без лімітів для цієї сесії',
    stop: 'Стоп', stopTitle: 'Зупинити заряджання', sure: 'Точно?', tapAgain: 'Ще раз', tapResume: 'Відновити', tapStop: 'Зупинити', on: 'Увімк', off: 'Вимк',
    battery: 'Батарея', est: 'оцін.', inBattery: 'у батареї', toTarget: 'До цілі', target: 'Ціль', finish: 'Завершення',
    finishTitle: 'Орієнтовний час завершення', reached: 'Ціль досягнуто', toGo: 'залишилось',
    batteryTitle: 'Орієнтовний рівень заряду: початок сесії → зараз. Утримуйте або натисніть Alt+Enter: початковий SOC',
    targetTitle: 'До цілі: час, енергія й вартість, що залишились, час завершення. Утримуйте або натисніть Alt+Enter: цільовий SOC',
    initial: 'Початковий', initialTitle: 'Рівень заряду батареї на початку сесії', targetSocTitle: 'Цільовий рівень заряду',
    capacity: 'Ємність', capacityTitle: 'Корисна ємність батареї',
    loss: 'Втрати', lossTitle: 'Втрати заряджання: частка енергії, що не потрапляє в батарею',
    voltage: 'Напруга', power: 'Потужність', current: 'Струм', from: 'з', group: '\u202f', to: 'До',
    actual: 'Фактичний струм', requested: 'Заданий струм', requestedCharging: 'Заданий струм заряджання',
    confirmIncrease: 'Підтвердити збільшення до', setFailed: 'Не вдалося встановити струм',
    adaptive: 'Адаптивне заряджання', adaptiveMode: 'Адаптивний режим', slowBelow: 'Напруга нижче',
    slowTitle: 'Режим «Напруга»: зменшувати струм, коли напруга нижча за це значення', threshold: 'Поріг зниження напруги',
    cap: 'ліміт', capped: 'Струм обмежено до', capTitle: 'Ліміт струму, який обрав адаптивний режим',
    modes: {Off: 'Вимк', Voltage: 'Напруга', Auto: 'Авто', Power: 'Потужність'},
    session: 'Сесія', sessionEnergy: 'Енергія сесії', sessionCost: 'Вартість сесії', sessionTime: 'Час сесії',
    limits: 'Ліміти', disableAll: 'Вимкнути всі', soc: 'SOC', energy: 'Енергія', time: 'Час', cost: 'Вартість', limit: 'ліміт',
    set: 'Встановити', decrease: 'Зменшити', increase: 'Збільшити',
    total: 'Загалом', allTime: 'за весь час', counterA: 'Лічильник A', counterB: 'Лічильник B', reset: 'Скинути',
    resetQ: (label) => `Скинути ${label[0].toLowerCase()}${label.slice(1)}?`, toZero: 'буде обнулено', cancel: 'Скасувати',
    confirm: 'Підтвердити',
    disableGroundQ: 'Вимкнути захист заземлення?', socketFullQ: 'Дозволити повний струм зарядки? Лише якщо лінія це витримує.', socketTitle: 'Побутова розетка 16 А: натисніть, щоб перемкнути між 16 А і повним струмом', disableAllQ: 'Вимкнути всі ліміти заряджання?', disableLimitQ: (label) => `Вимкнути ліміт «${label}»?`, commandFailed: 'Команда не виконана. Перевірте зв’язок і повторіть.', commandTimeout: 'Зміну не підтверджено. Перевірте налаштування перед повтором.', dismiss: 'Натисніть, щоб закрити',
    socFromCar: (detail) => `Початковий SOC з авто: ${detail}`, socManual: 'Початковий SOC задано вручну', socNotUsed: (detail) => `SOC авто не використано (${detail}); діє значення, задане вручну`,
    safety: 'Безпека', box: 'Температура корпусу', plug: 'Температура конектора', groundProt: 'Захист заземлення',
    groundTitle: 'Заземлення: натисніть, щоб увімкнути чи вимкнути захист', leak: 'Струм витоку', conn: "Якість зв'язку", ok: 'OK', bad: 'Немає',
    // "1d 02h 05m" / "5h 30m" / "45m" → numbers with small Ukrainian units.
    duration: (text) => text.trim().split(/\s+/).map((part) => {
      const m = /^(\d+)([dhm])$/.exec(part);
      return m ? `${m[1]}<small>${{d: 'д', h: 'год', m: 'хв'}[m[2]]}</small>` : part;
    }).join(' '),
    sessionDuration: (text) => I18N.uk.duration(text),
    schedule: (n) => `Розклад ${n}`, tariff: 'Тариф', everyDay: 'Щодня', workdays: 'Будні', weekends: 'Вихідні', days: ['Нд', 'Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб'], daysLabel: 'дні',
    reveStale: (hm) => `Інтерфейс REVE не відповідає з ${hm}; показано останні прочитані розклади`,
    edges: {start: 'початок', stop: 'завершення'}, tapToggle: 'натисніть, щоб увімкнути чи вимкнути',
    capCurrent: 'ліміт струму', capEnergy: 'ліміт енергії',
    zone: 'Часовий пояс', clock: 'Годинник станції', drift: 'Зміщення часу: годинник станції мінус Home Assistant', sync: 'Синхр.', synced: 'Надіслано',
    syncTitle: 'Синхронізувати час: виставити годинник станції за Home Assistant', units: {s: 'с', min: 'хв', h: 'год'},
    lastSession: 'Остання сесія', lastSessionVoltage: 'Остання сесія: мін.–макс. напруга', sessionVoltage: 'Сесія: мін.–макс. напруга', sessionMaxTemp: 'Сесія: макс. температура корпусу', lastSessionMaxTemp: 'Остання сесія: макс. температура корпусу', rateNames: {'Primary Rate': 'Основний тариф', 'Rate 2': 'Тариф 2', 'Rate 3': 'Тариф 3'},
    faultLabels: {plug_temperature: 'конектор', box_temperature: 'корпус', voltage: 'мережа', leakage_current: 'витік', current: 'струм'},
    faultLimit: 'поріг',
    faultHints: {cool: 'зачекайте, поки охолоне', voltage: 'зачекайте, поки напруга мережі повернеться в норму',
      leak: 'відключіть і знову підключіть авто; якщо повторюється — зверніться до електрика', ground: 'перевірте заземлення',
      overcurrent: 'зменште струм заряджання', pilot: 'перевірте кабель і конектор', service: 'перезапустіть станцію; якщо повторюється — зверніться до сервісу'},
    noneOn: 'усі вимкнено', socFloor: (n) => `Ліміт SOC працює від Цільового SOC ${n} %`, lockedIdleNote: 'REVE зберігає ліміти енергії, часу й вартості лише для поточного заряджання: змінюйте їх, поки авто заряджається або коли заряджання зупинив ліміт. Цільовий SOC діє завжди', lockedManual: 'ручний режим', of: (a, b) => `${a} з ${b} A`, slowAdaptive: 'адаптивний режим', slowSchedule: (n) => `ліміт розкладу ${n}`,
    slowCar: 'авто приймає менше', until: 'до', since: 'з', at: 'о', yesterday: 'вчора',
    planUpTo: (n) => `Розклад ${n}: до`, planEnough: (n) => `Розклад ${n}: достатньо для`,
    planTitle: 'Скільки може додати наступний розклад за заданого струму й поточної напруги (адаптивний режим може сповільнити)',
    setZone: (z) => `Обрати ${z}`,
    autoZone: 'Авто: як у Home Assistant', autoZoneOn: (z) => `Авто · ${z}`,
    followTitle: 'Часовий пояс станції дотримується часового поясу Home Assistant, зокрема й переходу на літній і зимовий час',
    zoneFixTitle: 'Годинник станції зміщено на цілі години, тож часовий пояс неправильний. Натисніть, щоб обрати пояс, що збігається з Home Assistant',
    socSettings: 'SOC', schedules: 'Розклади', counters: 'Лічильники',
    tapBlock: 'Блокувати', blockTitle: 'Заблокувати заряджання: станція не почне заряджати, доки ви не натиснете ще раз',
    monthTitle: 'Енергія за цей і минулий місяць (статистика Home Assistant)',
    oneOverrides: {schedules: '«Один заряд» ігнорує розклади', limits: '«Один заряд» ігнорує ліміти'}, turnOff: 'Вимкнути',
    stopOverrides: {schedules: '«Стоп» ігнорує розклади', limits: '«Стоп» ігнорує ліміти'},
    manualOverrides: {schedules: 'Ручний режим REVE ігнорує розклади до повторного підключення конектора', limits: 'Ручний режим REVE ігнорує ліміти до повторного підключення конектора; змінити їх можна після цього'},
    manualOffOverrides: {schedules: 'Ручний режим REVE ігнорує розклади', limits: 'Ручний режим REVE ігнорує ліміти'},
    // The integration's charger state, fault, substate and not-charging reason values.
    states: {
      'Startup': 'Запуск', 'System Test': 'Самотестування', 'Standby': 'Очікування', 'Connected': 'Підключено',
      'Charging': 'Заряджання', 'Charge Complete': 'Заряджання завершено', 'Paused': 'Пауза', 'Error': 'Помилка', 'Unknown': 'Невідомо',
      'No Error': 'Без помилок', 'Grounding Error': 'Помилка заземлення', 'Current Leak High': 'Витік струму: високий поріг',
      'Relay Error': 'Помилка реле', 'Current Leak Low': 'Витік струму: низький поріг', 'Box Overheat': 'Перегрів корпусу',
      'Plug Overheat': 'Перегрів конектора', 'Pilot Error': 'Помилка пілот-сигналу', 'Low Voltage': 'Низька напруга',
      'Diode Error': 'Помилка діода', 'Overcurrent': 'Перевищення струму', 'Interface Timeout': 'Тайм-аут інтерфейсу',
      'Software Failure': 'Програмний збій', 'GFCI Test Failure': 'Збій тесту ПЗВ', 'High Voltage': 'Висока напруга',
      'No Limits': 'Без лімітів', 'Limited by User': 'Обмежено користувачем', 'Energy Limit': 'Ліміт енергії',
      'Time Limit': 'Ліміт часу', 'Cost Limit': 'Ліміт вартості', 'Schedule 1 Limit': 'Розклад 1: ліміт',
      'Schedule 1 Energy Limit': 'Розклад 1: ліміт енергії', 'Schedule 2 Limit': 'Розклад 2: ліміт',
      'Schedule 2 Energy Limit': 'Розклад 2: ліміт енергії', 'Waiting for Activation': 'Очікує активації',
      'Paused by Adaptive Mode': 'Пауза адаптивного режиму', 'Starting Up': 'Запуск', 'Cable Not Connected': 'Кабель не підключено',
      'Waiting for Car': 'Очікує авто', 'Stopped by User': 'Зупинено користувачем', 'Energy Limit Reached': 'Досягнуто ліміту енергії',
      'Time Limit Reached': 'Досягнуто ліміту часу', 'Cost Limit Reached': 'Досягнуто ліміту вартості',
      'Waiting for Schedule': 'Очікує розкладу', 'Schedule Energy Limit Reached': 'Досягнуто ліміту енергії розкладу',
      'Controlled by OCPP': 'Керується через OCPP',
    },
  },
};
const langOf = (config, hass) => {
  const l = config?.language && config.language !== 'auto' ? config.language : hass?.locale?.language || 'en';
  return l.startsWith('uk') ? 'uk' : 'en';
};
// Default order reads top to bottom: what the charger is doing and its switches, the battery and
// its settings, live power with the current control and what adapts it, this session and its
// limits, when the charger charges on its own (schedules) and the clock they run on, counters, safety.
const SECTIONS = ['status', 'actions', 'advanced_info', 'advanced_controls', 'basic_info', 'current', 'adaptive', 'session', 'limits', 'schedules', 'time', 'history', 'safety'];
// The 4.24.0 card's `layout` values, as the sections that show the same things.
// Advanced-only sections render nothing in Basic mode, so one list serves both modes.
const LEGACY_LAYOUTS = {
  compact: ['status', 'advanced_info', 'basic_info', 'session'],
  status: ['status', 'advanced_info', 'basic_info', 'session', 'safety'],
  control: ['status', 'actions', 'advanced_info', 'basic_info', 'current', 'session'],
  full: SECTIONS,
};
// What each section is made of. `hide: [section.item]` drops an item; the ids are part of saved configs.
const ITEMS = {
  status: ['power'], actions: ['ocpp', 'one_charge', 'stop'], advanced_controls: ['initial', 'target', 'capacity', 'loss'],
  basic_info: ['voltage', 'power', 'current'], session: ['energy', 'cost', 'time', 'rate', 'voltage', 'temp'], limits: ['soc', 'energy', 'time', 'cost'],
  schedules: ['schedule_1', 'schedule_2', 'days', 'more', 'rates'], time: ['zone', 'drift', 'sync'], history: ['month', 'total', 'counter_a', 'counter_b'],
  safety: ['box', 'plug', 'ground', 'leak', 'connection', 'socket'],
};
// A section keeps at least one item, except Status: its state always shows, so its one item can go too.
const minItems = (section) => section === 'status' ? 0 : 1;
// The entity behind each safety item, in ITEMS.safety order; null = always shown.
// Socket: drawn only where the charger reports Household Socket 16 A (firmware 1.x and 2.x).
const SAFETY_SOURCES = ['box_temperature', 'plug_temperature', null, 'leakage_current', null, 'household_socket_16_a'];
const GRID = {1: 'one', 2: 'two', 3: 'three', 4: 'four'};
// A grid whose stylesheet assumes `n` columns, re-spread when hidden items leave fewer.
const columns = (count, n) => count === n ? '' : ` style="grid-template-columns:repeat(${count},minmax(0,1fr))"`;
// Minutes from midnight as 24-hour HH:MM.
const clock = (m) => `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;
// Whether the user has changed a form control inside a node away from what was drawn.
const moved = (node) => node.nodeType === 1 && [...node.querySelectorAll('input,select')].some((el) =>
  el.tagName === 'SELECT' ? [...el.options].some((o) => o.selected !== o.defaultSelected) : el.value !== el.defaultValue);
const sectionsOf = (config) => config.sections ?? LEGACY_LAYOUTS[config.layout] ?? SECTIONS;
const sizesOf = (section) => [...(FOLDABLE.includes(section) ? ['small'] : []), 'normal', ...(LARGE.has(section) ? ['large'] : [])];
function cardEntities(hass, deviceId) {
  const msg = {type: 'eveus/card_entities'};
  if (deviceId) msg.device_id = deviceId;
  return hass.callWS(msg);
}
// Items the live row draws only where the charger reports them (REVE 1.0.6 session voltages
// and temperature): Large is about the live row, so they count against it only when drawn there.
const LIVE_WHEN_REPORTED = new Set(['session.voltage', 'session.temp']);
function liveSessionReported(stateOf) {
  const reported = (key) => {
    const state = stateOf(key)?.state;
    return state !== undefined && state !== 'unavailable';
  };
  const items = new Set();
  if (reported('session_min_voltage') || reported('session_max_voltage')) items.add('voltage');
  if (reported('session_max_box_temperature')) items.add('temp');
  return items;
}
const largeFits = (config, section, reported = new Set()) => (ITEMS[section] || []).filter((i) => (reported.has(i) || !LIVE_WHEN_REPORTED.has(`${section}.${i}`)) && !config.hide?.includes(`${section}.${i}`)).length <= LARGE_MAX_ITEMS;
// Editor words: what each section shows, in words a first-time user recognises.
const EDITOR_I18N = {
  en: {
    names: {
      status: ['Status', 'charger state'], actions: ['Buttons', 'OCPP · One charge · Stop'],
      advanced_info: ['Battery SOC', 'advanced mode'], advanced_controls: ['SOC settings', 'advanced mode'],
      basic_info: ['Meter', 'voltage · power · current'], current: ['Current slider', ''],
      adaptive: ['Adaptive charging', ''], session: ['Session', 'energy · cost · time'],
      limits: ['Limits', 'energy · time · cost'], schedules: ['Schedules', '1 · 2: window · current · energy'],
      time: ['Charger clock', 'time zone · clock or drift · sync'], history: ['Counters', 'total · A · B'], safety: ['Safety', ''],
    },
    items: {
      status: {power: 'Power · current'}, actions: {ocpp: 'OCPP', one_charge: 'One charge', stop: 'Stop'},
      advanced_controls: {initial: 'Initial', target: 'Target', capacity: 'Capacity', loss: 'Loss'},
      basic_info: {voltage: 'Voltage', power: 'Power', current: 'Current'},
      session: {energy: 'Energy', cost: 'Cost', time: 'Time', rate: 'Rate', voltage: 'Voltage range (REVE)', temp: 'Max box temperature (REVE)'}, limits: {soc: 'SOC', energy: 'Energy', time: 'Time', cost: 'Cost'},
      schedules: {schedule_1: 'Schedule 1', schedule_2: 'Schedule 2', days: 'Days (REVE)', more: 'Schedules 3–8 (REVE)', rates: 'Tariffs (REVE)'}, time: {zone: 'Time zone', drift: 'Clock or drift', sync: 'Sync'},
      history: {month: 'This month', total: 'Total', counter_a: 'Counter A', counter_b: 'Counter B'},
      safety: {box: 'Box', plug: 'Plug', ground: 'Ground', leak: 'Leakage', connection: 'Connection', socket: 'Socket 16 A'},
    },
    itemsTitle: 'Show or hide items',
    head: 'Sections', reset: 'Default order', advOnly: 'advanced mode only', up: 'Move up', down: 'Move down',
    device: 'Charger', mode: 'Mode', modeHelp: 'Empty follows the integration', language: 'Language',
    advanced: 'Advanced', basic: 'Basic', languages: {auto: 'Home Assistant language', uk: 'Українська', en: 'English'},
    look: 'Look', lookHelp: 'Changes only the appearance; sections, order and controls stay the same', looks: {modern: 'Modern', classic: 'Classic'},
    fold: 'Fold settings', foldHelp: 'Long cards show settings as one-line summaries; tap one to open it',
    adapt: 'Fit to the charger\'s state', adaptHelp: 'With Status on the card: offline, only the status and the last session; in Standby or Stopped, Battery SOC and Meter are hidden; Charger clock stays visible',
    size: 'Size', sizes: {small: 'Small', normal: 'Normal', large: 'Large'}, largeHelp: 'Large: leave two items or fewer',
  },
  uk: {
    names: {
      status: ['Стан', 'стан станції'], actions: ['Кнопки', 'OCPP · Один заряд · Стоп'],
      advanced_info: ['Заряд батареї', 'розширений режим'], advanced_controls: ['Налаштування SOC', 'розширений режим'],
      basic_info: ['Показники', 'напруга · потужність · струм'], current: ['Повзунок струму', ''],
      adaptive: ['Адаптивне заряджання', ''], session: ['Сесія', 'енергія · вартість · час'],
      limits: ['Ліміти', 'енергія · час · вартість'], schedules: ['Розклади', '1 · 2: інтервал · струм · енергія'],
      time: ['Годинник станції', 'часовий пояс · час або зміщення · синхронізація'], history: ['Лічильники', 'загалом · A · B'], safety: ['Безпека', ''],
    },
    items: {
      status: {power: 'Потужність · струм'}, actions: {ocpp: 'OCPP', one_charge: 'Один заряд', stop: 'Стоп'},
      advanced_controls: {initial: 'Початковий', target: 'Ціль', capacity: 'Ємність', loss: 'Втрати'},
      basic_info: {voltage: 'Напруга', power: 'Потужність', current: 'Струм'},
      session: {energy: 'Енергія', cost: 'Вартість', time: 'Час', rate: 'Тариф', voltage: 'Діапазон напруги (REVE)', temp: 'Макс. температура корпусу (REVE)'}, limits: {soc: 'SOC', energy: 'Енергія', time: 'Час', cost: 'Вартість'},
      schedules: {schedule_1: 'Розклад 1', schedule_2: 'Розклад 2', days: 'Дні (REVE)', more: 'Розклади 3–8 (REVE)', rates: 'Тарифи (REVE)'}, time: {zone: 'Часовий пояс', drift: 'Час або зміщення', sync: 'Синхронізація'},
      history: {month: 'Цей місяць', total: 'Загалом', counter_a: 'Лічильник A', counter_b: 'Лічильник B'},
      safety: {box: 'Корпус', plug: 'Конектор', ground: 'Заземлення', leak: 'Витік', connection: "Зв'язок", socket: 'Розетка 16 А'},
    },
    itemsTitle: 'Показати чи сховати елементи',
    head: 'Розділи', reset: 'Типовий порядок', advOnly: 'лише розширений режим', up: 'Вище', down: 'Нижче',
    device: 'Станція', mode: 'Режим', modeHelp: 'Порожнє поле — як в інтеграції', language: 'Мова картки',
    advanced: 'Розширений', basic: 'Базовий', languages: {auto: 'Мова Home Assistant', uk: 'Українська', en: 'English'},
    look: 'Вигляд', lookHelp: 'Змінює лише оформлення; розділи, порядок і керування лишаються', looks: {modern: 'Сучасний', classic: 'Класичний'},
    fold: 'Згортати налаштування', foldHelp: 'Довга картка показує налаштування одним рядком; натисніть рядок, щоб розгорнути',
    adapt: 'Підлаштовувати під стан станції', adaptHelp: 'Якщо на картці є Стан: без зв\'язку лишаються стан і остання сесія; в очікуванні або після Стоп приховані Заряд батареї й Показники; Годинник станції залишається',
    size: 'Розмір', sizes: {small: 'Малий', normal: 'Звичайний', large: 'Великий'}, largeHelp: 'Великий: залиште не більше двох елементів',
  },
};
const CURRENCY = {UAH: '₴', EUR: '€', USD: '$', GBP: '£', PLN: 'zł', CZK: 'Kč'};
const money = (value, rawUnit = 'UAH') => {
  const u = CURRENCY[rawUnit] || rawUnit;
  // After the number, like kWh and the way ₴ is written in Ukraine.
  return `${value}<small>${u}</small>`;
};
// "5h 30m" → "5h30m"; the integration's non-duration texts ("Not charging") carry no digit.
const duration = (text) => typeof text === 'string' && /\d/.test(text) ? text.replace(/\s+/g, '') : null;
// The existing card's working band for mains voltage: outside it the charger itself struggles.
const VOLTAGE_LOW_V = 205, VOLTAGE_HIGH_V = 253;
// Not Charging Reason states for a stop at a session limit.
const LIMIT_STOPS = new Set(['Energy Limit Reached', 'Time Limit Reached', 'Cost Limit Reached']);

// Classic is the look a saved card keeps; the card picker starts new cards in Modern.
const LOOKS = ['classic', 'modern'];

const validateSectionSizes = (sizes) => {
  for (const [section, size] of Object.entries(sizes || {})) {
    if (!sizesOf(section).includes(size)) throw new Error(`size: ${section} takes ${SECTIONS.includes(section) ? sizesOf(section).join(', ') : 'nothing'}`);
  }
};

class EveusCard extends HTMLElement {
  static getStubConfig() { return {sections: [...SECTIONS], look: 'modern'}; }
  static getConfigElement() { return document.createElement('eveus-card-editor'); }
  setConfig(config) {
    const sections = sectionsOf(config);
    if (!Array.isArray(sections) || sections.some((section) => !SECTIONS.includes(section))) {
      throw new Error(`Available sections: ${SECTIONS.join(', ')}`);
    }
    validateSectionSizes(config.size);
    if (config.look && !LOOKS.includes(config.look)) throw new Error(`look: ${LOOKS.join(', ')}`);
    this._clearInteractions();
    this._config = {...config, sections: [...new Set(sections)]};
    this._ids = null;
    this._reveFirmware = undefined;
    this._resolved = false;
    this._lastSignature = this._lastRefs = null;
    this._generation = (this._generation || 0) + 1;
    this._resolving = false;
    this._resolveAgain = false;
    this._month = null;
    this._monthAt = 0;
    this._monthBusy = false;
    this._runKeyAsked = null;
    this._runAt = null;
    // REVE schedules belong to the charger this config names: forget them, and any read still
    // out for the old config (its answer is dropped, so it can no longer clear the busy flag).
    this._reveSchedules = this._reveRates = this._reveKey = null;
    this._reveAt = 0;
    this._reveBusy = false;
    this._dayPending = {};
    this._dayTokens = {};
    this._editingDays = null;
    this._open = this._loadOpen();
    if (!this.shadowRoot) {
      this.attachShadow({mode: 'open'});
      // Event handlers intentionally start async actions without waiting; each action
      // handles service failures and owns its pending feedback.
      this.shadowRoot.addEventListener('input', (e) => this._onSlide(e, false));
      this.shadowRoot.addEventListener('change', (e) => {
        if (e.target.dataset?.limitEdit) { void this._commitLimitEdit(e.target.dataset.limitEdit, e.target.value); return; }
        if (e.target.dataset?.timeEdit) { this._timeDraft(e.target.dataset.timeEdit, e.target.value); return; }
        if (e.target.dataset?.select) { void this._selectOption(e.target.dataset.select, e.target.value); return; }
        this._onSlide(e, true);
      });
      this.shadowRoot.addEventListener('keydown', (e) => this._onKeyDown(e));
      this.shadowRoot.addEventListener('focusin', (e) => { if (e.target.dataset?.select) this._selectFocus(e.target.dataset.select); });
      this.shadowRoot.addEventListener('focusout', (e) => {
        if (e.target.dataset?.select) { this._selectBlur(); return; }
        if (e.target.dataset?.timeEdit) { void this._timeBlur(e.target.dataset.timeEdit); return; }
        if (e.target.dataset?.limitEdit && this._editingLimit === e.target.dataset.limitEdit) {
          this._editingLimit = null;
          this._render();
        }
      });
      this.shadowRoot.addEventListener('click', (e) => this._onClick(e));
      // The 4.24.0 long press: hold a SOC tile to open the setting behind it.
      this.shadowRoot.addEventListener('pointerdown', (e) => this._holdStart(e));
      for (const ev of ['pointerup', 'pointerleave']) this.shadowRoot.addEventListener(ev, () => this._holdEnd());
      this.shadowRoot.addEventListener('pointermove', (e) => {
        if (this._holdAt && Math.hypot(e.clientX - this._holdAt[0], e.clientY - this._holdAt[1]) > 10) this._holdEnd();
      });
      this.shadowRoot.addEventListener('contextmenu', (e) => { if (e.target.closest?.('[data-hold]')) e.preventDefault(); });
      this.shadowRoot.addEventListener('pointercancel', () => this._onPointerCancel());
      // A dashboard/grid resize (e.g. rotation, editor column change) does not
      // touch hass, so refitting must react to width changes on its own.
      if (typeof ResizeObserver !== 'undefined') {
        this._resizeObserver = new ResizeObserver(() => this._fitLimitValues());
        this._resizeObserver.observe(this);
      }
      // The real HA frontend swaps a webfont in after our first paint (fit runs
      // against a fallback font, then Roboto lands wider with no resize/DOM
      // event); refit once fonts finish loading so that swap can't leave stale,
      // overflowing text on screen.
      if (typeof document !== 'undefined' && document.fonts) {
        void document.fonts.ready.then(() => this._fitLimitValues());
      }
    }
    if (this._hass) this.hass = this._hass;
  }
  _onKeyDown(e) {
    if (e.key === 'Escape' && (this._guardAsk || this._resetAsk || this._statusAsk || this._editingDays)) {
      e.preventDefault();
      this._editingDays = null;
      this._guardAsk = null;
      this._resetAsk = null;
      this._statusAsk = null;
      clearTimeout(this._resetTimer);
      clearTimeout(this._statusTimer);
      this._render();
      return;
    }
    if (e.key === 'Enter' && e.altKey) {
      const tile = e.target.closest?.('[data-hold]');
      if (tile) { e.preventDefault(); this._moreInfo(tile.dataset.hold); return; }
    }
    if (e.target.dataset?.timeEdit) {
      if (e.key === 'Enter') { e.preventDefault(); e.target.blur(); }
      else if (e.key === 'Escape') { e.preventDefault(); this._timeCancel(); }
      return;
    }
    if (!e.target.dataset?.limitEdit) return;
    if (e.key === 'Enter') { e.preventDefault(); e.target.blur(); }
    else if (e.key === 'Escape') { e.preventDefault(); this._editingLimit = null; this._render(); }
  }
  _onClick(e) {
    // The click that ends a long press belongs to the press, not to a tap.
    if (this._held) { this._held = false; return; }
    const step = e.target.closest('[data-limit-step]');
    const toggle = e.target.closest('[data-limit-toggle]');
    const editTrigger = e.target.closest('[data-limit-edit-trigger]');
    const timeTrigger = e.target.closest('[data-time-edit-trigger]');
    const moreInfo = e.target.closest('[data-more-info]');
    const statusToggle = e.target.closest('[data-status-toggle]');
    const reset = e.target.closest('[data-reset],[data-reset-confirm],[data-reset-cancel]');
    const fold = e.target.closest('[data-fold]');
    const zoneFix = e.target.closest('[data-zone-fix]');
    if (e.target.closest('[data-dismiss-error]')) { this._showError(false); this._render(); }
    else if (e.target.closest('[data-guard-confirm]')) void this._confirmGuard();
    else if (e.target.closest('[data-guard-cancel]')) { this._guardAsk = null; this._render(); }
    else if (fold) this._toggleFold(fold.dataset.fold);
    else if (zoneFix) void this._selectOption('time_zone', zoneFix.dataset.zoneFix);
    else if (e.target.closest('[data-weekday]')) void this._toggleWeekday(e.target.closest('[data-weekday]').dataset.weekday);
    else if (e.target.closest('[data-days-edit]')) {
      const n = Number(e.target.closest('[data-days-edit]').dataset.daysEdit);
      this._editingDays = this._editingDays === n ? null : n;
      this._render();
    }
    else if (reset) {
      if (reset.dataset.reset) void this._resetCounter(reset.dataset.reset);
      else if (reset.dataset.resetConfirm) void this._resetCounter(reset.dataset.resetConfirm, true);
      else this._cancelReset();
    } else if (statusToggle) void this._statusToggle(statusToggle.dataset.statusToggle, statusToggle.dataset.statusWant);
    else if (e.target.closest('[data-manual-off]')) void this._leaveManualMode();
    else if (step) void this._stepLimit(step.dataset.limitStep, Number(step.dataset.dir));
    else if (toggle) void this._toggleLimit(toggle.dataset.limitToggle);
    else if (editTrigger) this._startLimitEdit(editTrigger.dataset.limitEditTrigger, editTrigger.dataset.limitScope);
    else if (timeTrigger) this._startTimeEdit(timeTrigger.dataset.timeEditTrigger);
    else if (e.target.closest('[data-sync]')) void this._syncTime();
    else if (moreInfo) this._moreInfo(moreInfo.dataset.moreInfo);
    else if (e.target.closest('[data-confirm]')) void this._confirm();
  }
  _holdStart(e) {
    this._held = false;
    clearTimeout(this._holdTimer);
    const el = e.target.closest?.('[data-hold]');
    if (!el) return;
    this._holdAt = [e.clientX, e.clientY];
    this._holdTimer = setTimeout(() => { this._held = true; this._holdAt = null; this._moreInfo(el.dataset.hold); }, 500);
  }
  // The browser cancels a pointer when it takes the touch over to scroll the page. That ends a
  // slider drag (no change event follows), but must not drop a Confirm waiting for its tap.
  _onPointerCancel() {
    this._holdEnd();
    if (!this._sliding) return;
    this._reset();
    this._render();
  }
  _holdEnd() {
    clearTimeout(this._holdTimer);
    this._holdAt = null;
  }
  set hass(hass) {
    this._hass = hass;
    // A failed lookup (Home Assistant still starting, the socket dropped mid-call) is
    // asked again on a later update, throttled, rather than showing "no charger"
    // until the page is reloaded.
    const retry = this._resolved && this._ids === null && Date.now() >= (this._retryAt || 0);
    this._watchRegistry();
    if ((!this._resolved || retry) && !this._resolving) void this._resolve();
    // Also at once when the calendar month has turned since these numbers were taken.
    if (this._resolved && this._wantsMonth && !this._monthBusy
      && (Date.now() - (this._monthAt || 0) > MONTH_REFRESH_MS || (this._month?.key && this._month.key !== this._monthKey()))) void this._fetchMonth();
    if (this._resolved && typeof this._hass?.callWS === 'function' && this._runKey !== (this._runKeyAsked ?? null)) {
      if (this._runKey === null) { this._runKeyAsked = null; this._runAt = null; } else void this._fetchRunSince();
    }
    if (this._resolved && this._wantsReveSchedules && !this._reveBusy
      && (Date.now() - (this._reveAt || 0) > REVE_SCHEDULES_REFRESH_MS || this._reveKey !== this._reveScheduleKey())) void this._fetchReveSchedules();
    for (const [key, pending] of Object.entries(this._limitPending || {})) {
      const entity = this._state(key);
      const expected = typeof pending === 'boolean' ? (pending ? 'on' : 'off') : pending;
      const actual = typeof pending === 'number' ? currentNumber(entity) : entity?.state;
      if (actual === expected) {
        clearTimeout(this._limitTimers[key]);
        delete this._limitPending[key];
      }
    }
    // Bounds may change without a new state value. They participate in validation
    // and render scheduling, including a change received during a drag.
    if (this._draft !== null && (!this._canControl || !this._valid(this._draft))) this._reset();
    if (this._sent && this._num('charging_current') === this._draft) this._settle();
    if (this._editingLimit || this._editingTime || this._editingSelect) return;
    if (this._sliding) { this._updateActual(); return; }
    // Home Assistant hands over a new hass on every state change anywhere — several a second.
    // Re-render only when this charger's entities, the minute, language or theme changed:
    // each render replaces the DOM, and a tap landing on a replaced button is lost.
    // Home Assistant replaces a state object whenever that entity changes, so the same objects
    // as last time mean nothing of ours changed: skip serialising ~90 entities for nothing.
    const refs = this._stateRefs();
    if (this._lastRefs && refs.length === this._lastRefs.length && refs.every((ref, i) => ref === this._lastRefs[i])) return;
    this._lastRefs = refs;
    const signature = this._signature();
    if (signature === this._lastSignature) return;
    this._lastSignature = signature;
    this._render();
  }
  // This charger's state objects, plus what else a render reads, compared by identity.
  _stateRefs() {
    const states = this._hass.states;
    return [...Object.values(this._ids || {}).map((id) => states[id]), this._resolved, this._reveFirmware, this._nowHM(), this._scheduleHM(),
      this._hass.locale?.language, this._hass.themes?.darkMode];
  }
  _signature() {
    const states = this._hass.states;
    return JSON.stringify([Object.values(this._ids || {}).map((id) => { const e = states[id]; return e ? [e.state, e.attributes, e.last_changed] : null; }),
      this._resolved, this._reveFirmware, this._nowHM(), this._scheduleHM(), this._hass.locale?.language, this._hass.themes?.darkMode]);
  }
  connectedCallback() {
    this._resizeObserver?.observe(this);
    this._lastSignature = this._lastRefs = null;
    if (this._hass) this.hass = this._hass;
  }
  _clearInteractions() {
    this._reset();
    clearTimeout(this._statusTimer);
    this._statusAsk = null;
    clearTimeout(this._resetTimer);
    this._resetAsk = null;
    this._guardAsk = null;
    this._holdEnd();
    this._held = false;
    Object.values(this._limitTimers || {}).forEach(clearTimeout);
    this._limitPending = {};
    this._limitTimers = {};
    this._editingLimit = null;
    clearTimeout(this._timeTimer);
    this._editingTime = null;
    this._timeValue = null;
    clearTimeout(this._syncTimer);
    this._syncPending = null;
    this._syncDone = false;
    this._showError(false);
    clearTimeout(this._selectTimer);
    this._editingSelect = null;
  }
  disconnectedCallback() {
    this._clearInteractions();
    this._resizeObserver?.disconnect();
    const unsubscribe = this._registryUnsub;
    this._registryUnsub = null;
    unsubscribe?.then((unsub) => unsub?.()).catch(() => {});
  }
  getCardSize() {
    const height = this.shadowRoot?.querySelector?.('ha-card')?.getBoundingClientRect?.().height;
    if (Number.isFinite(height) && height > 0) return Math.max(1, Math.ceil(height / 50));
    return Math.max(1, Math.ceil((this._config?.sections?.length || 1) * 60 / 50));
  }
  getGridOptions() { return {columns: 12, min_columns: 6}; }
  async _resolve() {
    const generation = this._generation;
    this._resolving = true;
    try {
      const result = await cardEntities(this._hass, this._config.device_id);
      if (generation !== this._generation) return;
      // A default card can move to another charger when its own leaves the registry:
      // an edit begun for the old charger must not land on the new one.
      if (this._deviceId != null && result.device_id !== this._deviceId) {
        this._clearInteractions();
        this._editingDays = null;
        this._dayPending = {};
        this._dayTokens = {};
        // Redraw every section: a control left from the old charger (an open select) would act on the new one.
        this._parts = this._lastSignature = this._lastRefs = null;
      }
      this._ids = result.entities;
      this._deviceId = result.device_id;
      this._reveFirmware = result.reve;
    } catch {
      if (generation !== this._generation) return;
      this._ids = null;
      this._reveFirmware = undefined;
      this._retryAt = Date.now() + RESOLVE_RETRY_MS;
    }
    if (generation !== this._generation) return;
    this._resolved = true;
    this._resolving = false;
    if (this._resolveAgain) { this._resolveAgain = false; void this._resolve(); return; }
    this.hass = this._hass;
  }
  // Look up deferred entities on creation, re-find known entities after a rename, and drop removed or disabled ones.
  _watchRegistry() {
    if (this._registryUnsub || this.isConnected === false || typeof this._hass?.connection?.subscribeEvents !== 'function') return;
    const subscription = this._registryUnsub = this._hass.connection.subscribeEvents((event) => {
      const data = event?.data;
      const old = data?.old_entity_id;
      const ours = Object.values(this._ids || {});
      // A new entity, a rename of one of ours, one of ours removed, or an entity enabled or disabled.
      const relevant = data?.action === 'create'
        || (old && ours.includes(old))
        || (data?.action === 'remove' && ours.includes(data.entity_id))
        || (data?.action === 'update' && data.changes && 'disabled_by' in data.changes);
      if (!relevant) return;
      if (this._resolving) this._resolveAgain = true;
      else void this._resolve();
    }, 'entity_registry_updated');
    subscription.catch(() => { if (this._registryUnsub === subscription) this._registryUnsub = null; });
  }
  _state(key) { return this._hass?.states[this._ids?.[key]]; }
  get _isReveFirmware() { return this._reveFirmware ?? Boolean(this._ids?.reve_api); }
  // A reading in the integration's own unit (see NATIVE_UNITS), or null.
  _num(key) {
    const entity = this._state(key);
    return inNativeUnit(currentNumber(entity), entity?.attributes?.unit_of_measurement, NATIVE_UNITS[key]);
  }
  get _online() {
    const state = this._state('state')?.state;
    return !!state && !['unknown', 'unavailable'].includes(state);
  }
  get _bounds() {
    const a = this._state('charging_current')?.attributes;
    if (!a || ![a.min, a.max, a.step].every(Number.isFinite) || a.min < 0 || a.max <= a.min || a.step <= 0) return null;
    return {min: a.min, max: a.max, step: a.step};
  }
  get _canControl() {
    return this._online && this._bounds !== null && this._num('charging_current') !== null;
  }
  _valid(value) {
    const b = this._bounds;
    if (!b || !Number.isFinite(value) || value < b.min || value > b.max) return false;
    const steps = (value - b.min) / b.step;
    return Math.abs(steps - Math.round(steps)) < 1e-6;
  }
  _reset() {
    clearTimeout(this._timer);
    this._draft = null;
    this._asking = false;
    this._sliding = false;
    this._sent = false;
    this._request = (this._request || 0) + 1;
  }
  // The entity already shows the requested value: free the slider, but keep the request number so
  // the service call that is still in flight can report a refusal.
  _settle() {
    clearTimeout(this._timer);
    this._draft = null;
    this._asking = false;
    this._sliding = false;
    this._sent = false;
  }
  _expire() {
    clearTimeout(this._timer);
    this._timer = setTimeout(() => { this._reset(); this._render(); }, 4000);
  }
  _onSlide(e, commit) {
    if (e.target.dataset?.slide !== 'current') return;
    const value = Number(e.target.value);
    if (!this._canControl || this._sent || !this._valid(value)) {
      if (!this._sent) this._reset();
      this._render();
      return;
    }
    clearTimeout(this._timer);
    this._draft = value;
    this._sliding = !commit;
    const out = this.shadowRoot.querySelector('.cv');
    if (out) out.textContent = `${amps(value)} A`;
    const b = this._bounds;
    const rail = e.target.parentElement?.style ?? e.target.style;
    if (b && rail?.setProperty) rail.setProperty('--fill', `${100 * (value - b.min) / (b.max - b.min)}%`);
    if (!commit) return;
    if (this._commandError === 'current') this._showError(false);
    const current = this._num('charging_current');
    if (value > current) {
      this._asking = true;
      this._expire();
      this._render();
    } else if (value < current) {
      this._asking = false;
      void this._send();
    } else { this._reset(); this._render(); }
  }
  async _confirm() {
    if (!this._asking || this._sliding || this._sent) return;
    this._asking = false;
    await this._send();
  }
  async _send() {
    if (!this._canControl || !this._valid(this._draft)) { this._reset(); this._render(); return; }
    const value = this._draft, request = ++this._request;
    clearTimeout(this._timer);
    haptic('light');
    this._sent = true;
    this._render();
    // Finite feedback even when HA never answers. Each response belongs to its
    // own request, so a late failure cannot undo a newer interaction.
    this._showError(false);
    this._timer = setTimeout(() => { this._reset(); this._showError('timeout'); this._render(); }, COMMAND_TIMEOUT_MS);
    try {
      await this._hass.callService('number', 'set_value', {entity_id: this._ids.charging_current, value});
    } catch {
      if (request !== this._request) return;
      if (this._sent) this._reset();
      this._showError('current');
      this._render();
    }
  }
  _actual() { return this._online ? this._num('current') : null; }
  _actualMarker() {
    const bounds = this._bounds, actual = this._actual();
    // Only a live charge draws the tick; a 0 A reading at the scale's left edge just looked like noise.
    if (!bounds || actual === null || actual <= 0 || !this._charging) return '';
    const position = Math.max(0, Math.min(100, 100 * (actual - bounds.min) / (bounds.max - bounds.min)));
    const left = actual === 0 ? '0px' : `calc(${position}% + ${11 - 22 * position / 100}px)`;
    return `<span class="mk" style="left:${left}" title="${this._t.actual} ${amps(actual)} A"></span>`;
  }
  _updateActual() {
    const markers = this.shadowRoot.querySelector('.markers');
    if (markers) markers.innerHTML = this._actualMarker();
  }
  _limitOn(key) {
    const pending = this._limitPending?.[key];
    return typeof pending === 'boolean' ? pending : this._state(key)?.state === 'on';
  }
  _limitValue(key) {
    const pending = this._limitPending?.[key];
    return typeof pending === 'number' ? pending : this._num(key);
  }
  _setLimitPending(key, value) {
    clearTimeout(this._limitTimers[key]);
    this._showError(false);
    this._limitPending[key] = value;
    this._limitTimers[key] = setTimeout(() => {
      delete this._limitPending[key];
      delete this._limitTimers[key];
      this._showError('timeout');
      this._render();
    }, COMMAND_TIMEOUT_MS);
    this._limitTimers[key]?.unref?.();
    return this._limitTimers[key];
  }
  // Shown until tapped away, a newer command starts, or ERROR_SHOW_MS pass. Callers render.
  _showError(kind) {
    clearTimeout(this._errorTimer);
    this._commandError = kind;
    if (kind) this._errorTimer = setTimeout(() => { this._commandError = false; this._render(); }, ERROR_SHOW_MS);
  }
  _rejectLimitPending(key, timer) {
    if (this._limitTimers[key] !== timer) return;
    clearTimeout(timer);
    delete this._limitTimers[key];
    delete this._limitPending[key];
    this._showError(true);
    this._render();
  }
  // Standard HA custom-card pattern: a bubbling, shadow-boundary-crossing event that the
  // frontend's global more-info-dialog listener picks up. No entity_id resolved (key not in
  // `_ids`) is a no-op rather than opening a dialog for `undefined`.
  _moreInfo(key) {
    const entityId = this._ids?.[key];
    if (!entityId) return;
    this.dispatchEvent(new CustomEvent('hass-more-info', {detail: {entityId}, bubbles: true, composed: true}));
  }
  async _confirmGuard() {
    const ask = this._guardAsk;
    this._guardAsk = null;
    if (!ask || ask.generation !== this._generation || this._ids?.[ask.key] !== ask.id
      || this._limitOn(ask.key) === ask.value) { this._render(); return; }
    await this._toggleLimit(ask.key, true);
  }
  _controlFeedback() {
    const t = this._t;
    const ask = this._guardAsk;
    const labels = {limit_soc_enabled: t.soc, limit_energy_enabled: t.energy, limit_time_enabled: t.time, limit_cost_enabled: t.cost};
    const question = !ask ? '' : ask.key === 'ground_protection' ? t.disableGroundQ : ask.key === 'household_socket_16_a' ? t.socketFullQ : ask.key === 'limit_disable_all' ? t.disableAllQ : t.disableLimitQ(labels[ask.key]);
    const error = this._commandError === 'timeout' ? t.commandTimeout
      : this._commandError === 'current' ? t.setFailed : t.commandFailed;
    return (ask ? `<div class="message guard-ask" popover="manual" role="alertdialog" aria-label="${question}"><span>${question}</span><button data-guard-confirm>${t.confirm}</button><button data-guard-cancel>${t.cancel}</button></div>` : '')
      + (this._commandError ? `<button class="message cmd-error" role="alert" data-dismiss-error title="${t.dismiss}">${error}</button>` : '');
  }
  _assumedUnknown(key) {
    const entity = this._state(key);
    return entity?.attributes?.assumed_state === true && entity.state === 'unknown';
  }
  // `want` (true/false) is the action the user saw and tapped; with it the call is an explicit turn_on/turn_off
  // for `id` and does nothing if the switch is already there or the card now points at another entity.
  async _toggleLimit(key, confirmed = false, want, id = this._ids?.[key]) {
    const entity = this._state(key);
    if (!this._editable(key) || !entity || (!['on', 'off'].includes(entity.state) && !this._assumedUnknown(key))) return;
    if (id !== this._ids?.[key]) return;
    const value = typeof want === 'boolean' ? want : !this._limitOn(key);
    if (value === this._limitOn(key)) return;
    const weakening = (key === 'ground_protection' && !value)
      || (key === 'household_socket_16_a' && !value)
      || (key === 'limit_disable_all' && value)
      || (['limit_soc_enabled', 'limit_energy_enabled', 'limit_time_enabled', 'limit_cost_enabled'].includes(key) && !value);
    if (weakening && !confirmed) {
      this._guardAsk = {key, value, id: this._ids[key], generation: this._generation};
      haptic('warning'); this._render(); return;
    }
    haptic('light');
    const timer = this._setLimitPending(key, value);
    this._render();
    try {
      await this._hass.callService('switch', value ? 'turn_on' : 'turn_off', {entity_id: id});
    } catch {
      this._rejectLimitPending(key, timer);
    }
  }
  // Target SOC and its switch are the integration's own, available whether or not the charger answers.
  _editable(key) { return this._online || key === 'target_soc' || key === 'limit_soc_enabled'; }
  async _stepLimit(key, direction) {
    const entity = this._state(key), attrs = entity?.attributes;
    const value = this._limitValue(key);
    if (!this._editable(key) || value === null || !attrs || ![attrs.min, attrs.max, attrs.step].every(Number.isFinite)) return;
    const next = Math.max(attrs.min, Math.min(attrs.max, value + direction * attrs.step));
    if (next === value) return;
    const rounded = Number(next.toFixed(6));
    haptic('selection');
    const timer = this._setLimitPending(key, rounded);
    this._render();
    try {
      await this._hass.callService('number', 'set_value', {entity_id: this._ids[key], value: rounded});
    } catch {
      this._rejectLimitPending(key, timer);
    }
  }
  async _commitLimitEdit(key, raw) {
    this._editingLimit = null;
    const entity = this._state(key), attrs = entity?.attributes;
    if (!this._editable(key) || !attrs || ![attrs.min, attrs.max, attrs.step].every(Number.isFinite)) { this._render(); return; }
    if (raw == null || (typeof raw === 'string' && !raw.trim())) { this._render(); return; }
    const parsed = Number(raw);
    if (!Number.isFinite(parsed)) { this._render(); return; }
    const clamped = Math.max(attrs.min, Math.min(attrs.max, parsed));
    const steps = Math.round((clamped - attrs.min) / attrs.step);
    const rounded = Number((attrs.min + steps * attrs.step).toFixed(6));
    if (rounded === this._limitValue(key)) { this._render(); return; }
    haptic('selection');
    const timer = this._setLimitPending(key, rounded);
    this._render();
    try {
      await this._hass.callService('number', 'set_value', {entity_id: this._ids[key], value: rounded});
    } catch {
      this._rejectLimitPending(key, timer);
    }
  }
  // Target SOC can show in Limits and Advanced controls at once: `scope` opens only the tapped one.
  _startLimitEdit(key, scope = null) {
    if (!this._editable(key)) return;
    this._editingLimit = key;
    this._editingScope = scope || null;
    this._render();
  }
  // The stepper + tap-to-edit value shared by Limits, Advanced controls and Adaptive.
  // `readonly` keeps the reading but drops every control (its editor lives elsewhere).
  // `unit: false` leaves the unit to the tile header (see _unit) so a narrow tile keeps a big number.
  _unit(key, fallbackUnit) {
    const rawUnit = this._state(key)?.attributes?.unit_of_measurement || fallbackUnit;
    // Time units have words in the card's language; kWh, V, A and currencies stay symbols.
    return CURRENCY[rawUnit] || this._t.units[rawUnit] || rawUnit;
  }
  _numberValue({key, label, fallbackUnit, readonly = false, unit: showUnit = true, scope = null}, locked = false) {
    const entity = this._state(key), attrs = entity?.attributes || {};
    const value = this._limitValue(key);
    const unit = showUnit ? `<small>${this._unit(key, fallbackUnit)}</small>` : '';
    const disabled = !this._editable(key) || locked || value === null || ![attrs.min, attrs.max, attrs.step].every(Number.isFinite);
    const shown = value === null ? '—' : Number(value.toFixed(attrs.step < 1 ? 1 : 0));
    if (readonly) return `<div class="limit-value readonly"><b data-fit>${shown}${unit}</b></div>`;
    const editing = this._editingLimit === key && (!this._editingScope || this._editingScope === scope);
    const scopeAttr = scope ? ` data-limit-scope="${scope}"` : '';
    const display = editing
      ? this._numberInput(key, label, value, attrs, disabled, scope)
      : `<button class="limit-value-btn" data-limit-edit-trigger="${key}"${scopeAttr} aria-label="${this._t.set}: ${label}" ${disabled ? 'disabled' : ''}>
        <b data-fit>${shown}${unit}</b>
      </button>`;
    return `<div class="limit-value">
        <button data-limit-step="${key}" data-dir="-1" aria-label="${this._t.decrease}: ${label}" ${disabled ? 'disabled' : ''}>−</button>
        ${display}
        <button data-limit-step="${key}" data-dir="1" aria-label="${this._t.increase}: ${label}" ${disabled ? 'disabled' : ''}>+</button>
      </div>`;
  }
  _numberInput(key, label, value, attrs, disabled, scope = null) {
    return `<input type="number" class="limit-edit-input" data-limit-edit="${key}"${scope ? ` data-limit-scope="${scope}"` : ''} value="${value ?? ''}" min="${attrs.min ?? ''}" max="${attrs.max ?? ''}" step="${attrs.step ?? 1}" inputmode="decimal" aria-label="${this._t.set}: ${label}" ${disabled ? 'disabled' : ''}>`;
  }
  _limitTile({key, toggle, label, fallbackUnit, readonly = false}, suspended, locked = false) {
    const enabled = this._limitOn(toggle);
    const cls = ['limit-tile', enabled ? '' : 'inactive', enabled && !suspended ? 'active' : '', enabled && suspended ? 'saved' : ''].filter(Boolean).join(' ');
    // Home Assistant refuses the SOC limit below the minimum Target SOC: the toggle says from what target it works.
    const target = toggle === 'limit_soc_enabled' && !enabled ? this._num(key) : null;
    const belowMin = target !== null && target < SOC_LIMIT_MIN_TARGET;
    const unit = belowMin ? `≥${SOC_LIMIT_MIN_TARGET} %` : this._unit(key, fallbackUnit);
    return `<div class="${cls}">
      <button class="limit-toggle" data-limit-toggle="${toggle}" role="switch" aria-checked="${enabled}" aria-label="${label}: ${this._t.limit}" ${belowMin ? `title="${this._t.socFloor(SOC_LIMIT_MIN_TARGET)}" ` : ''}${!this._editable(toggle) || locked || belowMin ? 'disabled' : ''}>
        <span data-fit="10.5">${label}<small class="tile-unit">${unit}</small></span>${locked ? '<ha-icon class="session-lock" icon="mdi:lock-outline"></ha-icon>' : '<i></i>'}
      </button>
      ${this._numberValue({key, label, fallbackUnit, readonly, unit: false, scope: 'limits'}, locked)}
    </div>`;
  }
  _limitsSection(fold = null) {
    const t = this._t;
    // REVE has no Limit: disable all, so any one limit switch is enough.
    if (!['limit_disable_all', 'limit_energy_enabled', 'limit_time_enabled', 'limit_cost_enabled', 'limit_soc_enabled'].some((key) => this._ids?.[key])) return `<div class="message">${t.none.limits}</div>`;
    const suspended = this._limitOn('limit_disable_all');
    const items = [];
    // SOC is an Advanced-mode feature: Basic keeps Energy, Time and Cost only. Target SOC is the
    // integration's own limit, so it stays editable here even when Advanced controls shows it too.
    if (this._advanced && this._ids.limit_soc_enabled && this._ids.target_soc && this._shows('limits', 'soc')) items.push(
      {key:'target_soc',toggle:'limit_soc_enabled',label:t.soc,fallbackUnit:'%'});
    items.push(
      ...[
        {key:'limit_energy',toggle:'limit_energy_enabled',label:t.energy,fallbackUnit:'kWh',item:'energy'},
        {key:'limit_time',toggle:'limit_time_enabled',label:t.time,fallbackUnit:'min',item:'time'},
        {key:'limit_cost',toggle:'limit_cost_enabled',label:t.cost,fallbackUnit:'UAH',item:'cost'},
      ].filter((x) => this._shows('limits', x.item)),
    );
    // With nothing on, "Disable all" has nothing to disable; suspended, it is how the limits come back.
    const anyOn = items.some((item) => this._limitOn(item.toggle));
    const unknown = ['limit_disable_all', ...items.map((item) => item.toggle)].some((key) => this._assumedUnknown(key));
    // One charge and manual mode ignore the charger's own limits that are on: they read as suspended,
    // like Disable all. Target SOC is stopped by Home Assistant, which neither overrides, so it stays lit.
    const ignored = !suspended && this._ignoring && items.some((item) => item.key !== 'target_soc' && this._limitOn(item.toggle));
    const closed = fold && !fold.open;
    // REVE takes a limit only while charging outside manual mode, so its limits are locked otherwise and a
    // note under the title says why and until when; a folded row keeps a short form with the full text as a tooltip.
    const manualLock = !suspended && this._manualMode;
    // Target SOC is never locked, so the idle lock (and its note) concerns only the charger's own limits.
    const idleLock = !suspended && !this._ignoring && this._limitsLocked && items.some((item) => item.key !== 'target_soc');
    const shortNote = (text, title) => `<small class="limits-note" title="${title}">${text}</small>`;
    // A folded row says which limits are on: the goal when only Target SOC is, otherwise how many.
    const active = items.filter((item) => this._limitOn(item.toggle));
    const goal = active.length === 1 && active[0].key === 'target_soc' ? this._limitValue('target_soc') : null;
    const showsGoal = items.some((item) => item.key === 'target_soc');
    const note = suspended ? ''
      : closed && manualLock ? shortNote(t.lockedManual, t.manualOverrides.limits) + this._overrideFlag('limits')
      : closed && idleLock ? shortNote(showsGoal ? t.onlyGoal : t.sessionLocks, t.lockedIdleNote)
      : closed && ignored ? this._overrideFlag('limits')
      : !anyOn ? `<small class="limits-note">${unknown ? '—' : t.noneOn}</small>`
      : closed && !unknown ? `<small class="limits-note enabled-count" data-fit="12">${goal !== null ? `${t.soc} ${goal}%` : t.limitsOn(active.length)}</small>` : '';
    const lockNote = manualLock || ignored ? this._override('limits')
      : idleLock ? `<div class="override quiet" role="note"><ha-icon icon="mdi:lock-clock"></ha-icon><span>${showsGoal ? `<strong>${t.changeGoal}</strong> ` : ''}${t.sessionOnly}</span></div>` : '';
    const title = `<ha-icon icon="mdi:speedometer"></ha-icon><b>${t.limits}</b>${note}`;
    const head = fold ? this._foldTitle('limits', title, fold.open) : `<span>${title}</span>`;
    // REVE has no Disable all: its switch is unavailable there, so there is no button.
    const disable = (anyOn || suspended || unknown) && this._ids.limit_disable_all && !this._unsupported('limit_disable_all') ? `<button class="disable-all ${suspended ? 'active' : ''}" data-limit-toggle="limit_disable_all" role="switch" aria-checked="${suspended}" ${!this._online ? 'disabled' : ''}>
          <ha-icon icon="mdi:cancel"></ha-icon><span>${t.disableAll}</span><i></i>
        </button>` : '';
    const held = suspended || ignored;
    const grid = !closed ? `${lockNote}<div class="limits-grid ${GRID[items.length] || 'four'} ${held ? 'suspended' : ''}">${items.map((item) => this._limitTile(item, held && (suspended || item.key !== 'target_soc'), this._limitsLocked && item.key !== 'target_soc')).join('')}</div>` : '';
    return `<section class="${['limits', this._online ? '' : 'off', fold && !fold.open ? 'folded' : ''].filter(Boolean).join(' ')}" aria-label="${t.aria.limits}">
      <div class="limits-head">${head}${disable}${fold ? this._foldChev('limits', fold.open) : ''}</div>${grid}
    </section>`;
  }
  // Shared by the section markup and the card-wide alert tint so the two can never disagree
  // about what "bad" means. WiFi is deliberately excluded from `anyBad`/`anyKnown`: it has no
  // firmware safety policy and a weak signal is a monitoring nuisance, not an electrical hazard.
  _safetyReadings() {
    if (!this._ids?.ground_protection) return null;
    const box = this._num('box_temperature');
    const plug = this._num('plug_temperature');
    const leak = this._num('leakage_current');
    const conn = this._num('connection_quality');
    const groundState = this._state('ground')?.state;
    const groundKnown = groundState === 'Connected' || groundState === 'Not Connected';
    const groundOk = groundState === 'Connected';
    const protectionKnown = ['on', 'off'].includes(this._state('ground_protection')?.state);
    const protectionOn = this._limitOn('ground_protection');
    // Judged as shown: the tiles print whole numbers, and 79.6 reads "80".
    const tempCls = (value) => value === null ? '' : Math.round(value) >= SAFETY_TEMP_HIGH_C ? 'bad' : 'good';
    // Leakage is shown for information on every firmware: no colour, no part in
    // the tint. The charger's own trip (a fault state) is the alarm (issue #25).
    const leakCls = '';
    const connCls = conn === null ? '' : Math.round(conn) <= SAFETY_CONN_QUALITY_BAD_PCT ? 'bad' : 'good';
    const groundCls = groundKnown ? (groundOk ? 'good' : 'bad') : '';
    const protectionCls = protectionKnown ? (protectionOn ? 'good' : 'bad') : '';
    const anyKnown = box !== null || plug !== null || groundKnown || protectionKnown;
    const anyBad = tempCls(box) === 'bad' || tempCls(plug) === 'bad' || leakCls === 'bad'
      || groundCls === 'bad' || protectionCls === 'bad';
    return {box, plug, leak, conn, groundKnown, groundOk, protectionKnown, protectionOn,
      tempCls, leakCls, connCls, groundCls, protectionCls, anyKnown, anyBad};
  }
  // null (no telemetry / offline) = no tint; 'bad' beats 'good' the moment any one reading trips.
  _safetyStatus() {
    if (!this._online) return null;
    const r = this._safetyReadings();
    // A firmware fault is a safety alert even when every reading here looks normal.
    if (this._state('state')?.state === 'Error') return 'bad';
    if (!r || !r.anyKnown) return null;
    return r.anyBad ? 'bad' : 'good';
  }
  _safetySection() {
    const r = this._safetyReadings();
    const t = this._t, d = t.details;
    if (!r) return `<div class="message">${t.none.safety}</div>`;
    const disabled = !this._online || !r.protectionKnown;
    const status = this._safetyStatus();
    const rowClass = ['sl', 'safety', status ? `safety-${status}` : '', this._online ? '' : 'off'].filter(Boolean).join(' ');
    return `<section class="${rowClass}" aria-label="${t.aria.safety}">
      <ha-icon icon="${status === 'bad' ? 'mdi:shield-alert' : status === 'good' ? 'mdi:shield-check' : 'mdi:shield-outline'}"></ha-icon><span class="label safety-label">${t.safety}</span>
      <div class="safety-row">${[
        `<button class="safety-item" data-more-info="box_temperature" title="${t.box} — ${d}"><ha-icon icon="mdi:ev-station"></ha-icon><span class="safety-value ${r.tempCls(r.box)}">${r.box === null ? '—' : Math.round(r.box)}°</span></button>`,
        `<button class="safety-item" data-more-info="plug_temperature" title="${t.plug} — ${d}"><ha-icon icon="mdi:ev-plug-type2"></ha-icon><span class="safety-value ${r.tempCls(r.plug)}">${r.plug === null ? '—' : Math.round(r.plug)}°</span></button>`,
        `<button class="safety-item safety-ground" data-limit-toggle="ground_protection" role="switch" aria-checked="${r.protectionOn}" aria-label="${t.groundProt}" title="${t.groundTitle}" ${disabled ? 'disabled' : ''}>
          ${GROUND_SVG}<span class="safety-value ${r.groundCls}">${r.groundKnown ? (r.groundOk ? t.ok : t.bad) : '—'}</span><i class="${r.protectionCls}"></i>
        </button>`,
        `<button class="safety-item" data-more-info="leakage_current" title="${t.leak} — ${d}"><ha-icon icon="mdi:current-dc"></ha-icon><span class="safety-value ${r.leakCls}">${r.leak === null ? '—' : Number.isInteger(r.leak) ? r.leak : r.leak.toFixed(1)}<small>mA</small></span></button>`,
        `<button class="safety-item" data-more-info="connection_quality" title="${t.conn} — ${d}"><ha-icon icon="${connectionIcon(r.conn)}"></ha-icon><span class="safety-value ${r.connCls}">${r.conn === null ? '—' : Math.round(r.conn)}<small>%</small></span></button>`,
        this._socketItem(),
      ].filter((html, i) => html && this._shows('safety', ITEMS.safety[i]) && !this._unsupported(SAFETY_SOURCES[i])).join('')}</div>
    </section>`;
  }
  // Household Socket 16 A as one compact item: the amps it allows now, tap to switch.
  _socketItem() {
    const key = 'household_socket_16_a';
    if (!this._ids?.[key]) return '';
    const t = this._t;
    const state = this._state(key)?.state;
    const known = ['on', 'off'].includes(state);
    const on = this._limitOn(key);
    // The charger reports the full bound only once socket mode is off.
    const max = this._state('charging_current')?.attributes?.max;
    const amps = !known ? '—' : on ? 16 : state === 'off' && Number.isFinite(max) ? max : '—';
    return `<button class="safety-item safety-socket" data-limit-toggle="${key}" role="switch" aria-checked="${on}" aria-label="${t.socketTitle}" title="${t.socketTitle}" ${!this._online || !known ? 'disabled' : ''}><ha-icon icon="mdi:power-socket-eu"></ha-icon><span class="safety-value">${amps}<small>A</small></span></button>`;
  }
  // A reading or setting the charger's firmware does not provide at all: the
  // integration publishes it `unavailable` while the charger itself answers (REVE
  // has no leakage current in mA, no schedule energy cap, and reports the plug
  // temperature as -60). An outage makes every entity unavailable at
  // once; the card then shows the charger offline instead.
  _unsupported(key) { return Boolean(key) && this._online && this._state(key)?.state === 'unavailable'; }
  get _charging() { return this._state('state')?.state === 'Charging'; }
  get _t() { return I18N[langOf(this._config, this._hass)]; }
  _shows(section, item) { return !this._config.hide?.includes(`${section}.${item}`); }
  // Whole numbers from 1000 up get digit groups: 5,290 / 5 290.
  _int(value) {
    const n = Math.round(value);
    return Math.abs(n) < 1000 ? String(n) : String(n).replace(/\B(?=(\d{3})+(?!\d))/g, this._t.group);
  }
  // Advanced mode comes from the integration (the SOC helpers exist); a card may opt down to basic.
  get _advanced() { return this._config.mode !== 'basic' && !!this._ids?.soc_percent; }
  // `fit`: this item absorbs a narrow row by shrinking its own text; its siblings keep their size.
  _infoItem(key, icon, value, cls = '', title = '', fit = false) {
    return `<button class="info-item${fit ? ' grow' : ''}" data-more-info="${key}" title="${title} — ${this._t.details}"><ha-icon icon="${icon}"></ha-icon><span class="${['info-value', cls].filter(Boolean).join(' ')}"${fit ? ` data-fit="${fit === true ? 15 : fit}"` : ''}>${value}</span></button>`;
  }
  // The charger's own screen: three big live readings, voltage · power · current.
  _basic_infoSection() {
    const t = this._t;
    if (!this._ids?.power) return `<div class="message">${t.none.basic_info}</div>`;
    const on = this._online;
    const v = on ? this._num('voltage') : null;
    const w = on ? this._num('power') : null;
    const a = on ? this._num('current') : null;
    const vCls = v === null ? '' : v < VOLTAGE_LOW_V || v > VOLTAGE_HIGH_V ? 'bad' : '';
    // Nothing flowing: power and current would be two zero tiles, so the voltage stands alone in a slim row.
    if (on && w === 0 && a === 0 && v !== null && this._ids.voltage && this._shows('basic_info', 'voltage')) {
      return `<section class="sl meter idle" aria-label="${t.aria.meter}"><ha-icon icon="mdi:sine-wave"></ha-icon><span class="label">${t.voltage}</span>
        <div class="info-row"><button class="info-item" data-more-info="voltage" title="${t.voltage} — ${t.details}"><span class="${['info-value', vCls].filter(Boolean).join(' ')}">${Math.round(v)}<small>V</small></span></button></div></section>`;
    }
    const item = (key, icon, label, value, cls = '') => this._ids[key] && this._shows('basic_info', key) ? `<button class="meter-item" data-more-info="${key}" title="${label} — ${t.details}">
        <span class="meter-head"><ha-icon icon="${icon}"></ha-icon>${label}</span><span class="${['meter-value', cls].filter(Boolean).join(' ')}" data-fit="24">${value}</span></button>` : '';
    const items = [
      item('voltage', 'mdi:sine-wave', t.voltage, v === null ? '—' : `${Math.round(v)}<small>V</small>`, vCls),
      item('power', 'mdi:flash', t.power, w === null ? '—' : `${(w / 1000).toFixed(1)}<small>kW</small>`),
      item('current', 'mdi:current-ac', t.current, a === null ? '—' : `${amps(a)}<small>A</small>`),
    ].filter(Boolean);
    return `<section class="${['panel meter', on ? '' : 'off'].filter(Boolean).join(' ')}"${columns(items.length, 3)} aria-label="${t.aria.meter}">
      ${items.join('')}
    </section>`;
  }
  // Energy, cost and duration spread over the row, each its own More Info.
  _sessionSection() {
    const t = this._t;
    if (!this._ids?.session_energy) return `<div class="message">${t.none.session}</div>`;
    const on = this._online;
    // Unplugged, the charger still shows the last charge as "the session"; say which one it was.
    const last = !on || this._unplugged ? this._lastSession() : null;
    if (last) return last;
    const rateEntity = this._ids.active_rate_cost && this._shows('session', 'rate') ? this._state('active_rate_cost') : null;
    const rate = on ? currentNumber(rateEntity) : null;
    // The owner names a rate in the REVE app: show it as text, translated only when it is ours.
    const rawRate = rateEntity?.attributes?.rate_name;
    const rateName = esc(Object.hasOwn(t.rateNames, rawRate ?? '') ? t.rateNames[rawRate] : rawRate ?? '');
    const rateUnit = String(rateEntity?.attributes?.unit_of_measurement || '').replace(/^[A-Z]{3}(?=\/|$)/, (code) => CURRENCY[code] || code);
    const label = rate === null ? t.session
      : `${t.session}<small class="session-rate" title="${rateName}">${rate.toFixed(2)} ${rateUnit}</small>`;
    const e = on ? this._num('session_energy') : null;
    const c = on ? this._num('session_cost') : null;
    const raw = on ? this._state('session_time')?.state : null;
    const time = typeof raw === 'string' && /\d/.test(raw) ? t.sessionDuration(raw.replace(/\s+/g, ' ').trim()) : null;
    const shows = (item) => this._shows('session', item);
    const volts = on ? this._voltRange('session_min_voltage', 'session_max_voltage') : null;
    const items = [
      !shows('energy') ? '' : this._infoItem('session_energy', 'mdi:lightning-bolt', e === null ? '—' : `${this._int(e)}<small>kWh</small>`, '', t.sessionEnergy, true),
      this._ids.session_cost && shows('cost') ? this._infoItem('session_cost', 'mdi:cash', c === null ? '—' : money(this._int(c), this._state('session_cost')?.attributes?.unit_of_measurement), '', t.sessionCost, true) : '',
      this._ids.session_time && shows('time') ? this._infoItem('session_time', 'mdi:timer-outline', time ?? '—', '', t.sessionTime, true) : '',
      volts && shows('voltage') ? this._infoItem(volts.key, 'mdi:sine-wave', `${volts.range}<small>V</small>`, '', t.sessionVoltage, true) : '',
      on ? this._tempItem('session_max_box_temperature', t.sessionMaxTemp, true) : '',
    ].join('');
    return `<section class="${['sl', 'session', on ? '' : 'off'].filter(Boolean).join(' ')}" aria-label="${t.aria.session}">
      <ha-icon icon="mdi:counter"></ha-icon><span class="label session-label">${label}</span><div class="info-row session-row">${items}</div>
    </section>`;
  }
  // The 4.24.0 card's battery pair: where the charge is (start → now) and how far to go
  // (target → time left), over one full-width bar with the session's start, progress and target.
  get _socColor() {
    const soc = this._num('soc_percent'), target = this._num('target_soc');
    if (!this._online) return 'off';
    if (soc !== null && target !== null && soc >= target) return 'reached';
    if (!this._charging || soc === null) return 'idle';
    return soc < 40 ? 'low' : soc < 75 ? 'mid' : 'high';
  }
  // Where Initial SOC, the anchor of every SOC figure, came from: SOC Percent's own attributes.
  _socSource() {
    const attrs = this._online ? this._state('soc_percent')?.attributes : null;
    const detail = attrs?.soc_anchor;
    if (typeof detail !== 'string' || !detail) return '';
    const t = this._t;
    const [cls, icon, title] = attrs.soc_anchor_seeded === true ? ['car', 'mdi:car', t.socFromCar(detail)]
      : detail === 'set manually' ? ['manual', 'mdi:hand-back-right-outline', t.socManual]
      : ['stale', 'mdi:car-off', t.socNotUsed(detail)];
    return `<span class="soc-src ${cls}" title="${esc(title)}" aria-label="${esc(title)}"><ha-icon icon="${icon}"></ha-icon></span>`;
  }
  // The finish time, with Tomorrow or the date when it falls on a later day in Home Assistant's zone.
  // Inside a phrase ("until tomorrow 02:10") the word is lower case.
  _finishLabel(date, inline = false) {
    const time = this._hm(date), zone = this._hass?.config?.time_zone;
    try {
      const day = new Intl.DateTimeFormat('en-CA', {...(zone ? {timeZone: zone} : {}), year: 'numeric', month: '2-digit', day: '2-digit'});
      const days = Math.round((Date.parse(day.format(date)) - Date.parse(day.format(new Date(Date.now())))) / 86400000);
      if (days === 1) return `${inline ? this._t.tomorrow.toLowerCase() : this._t.tomorrow} ${time}`;
      if (days > 1) return `${new Intl.DateTimeFormat('en-GB', {...(zone ? {timeZone: zone} : {}), day: '2-digit', month: '2-digit'}).format(date).replace('/', '.')} ${time}`;
    } catch { /* an invalid zone keeps the plain time */ }
    return time;
  }
  _advanced_infoSection() {
    if (!this._advanced) return '';
    const t = this._t, on = this._online;
    const soc = this._num('soc_percent');
    const initial = this._num('initial_soc');
    const target = this._num('target_soc');
    const color = this._socColor, reached = color === 'reached';
    const et = this._num('energy_to_target_soc'), ct = this._num('cost_to_target_soc');
    // Time left and finish exist only while a charge runs; without one the energy to go leads.
    const eta = on && this._charging && duration(this._state('time_to_target_soc')?.state) ? t.duration(this._state('time_to_target_soc').state) : null;
    const finishRaw = eta ? this._state('charging_finish_time')?.state : null;
    const finish = finishRaw && !Number.isNaN(Date.parse(finishRaw)) ? this._finishLabel(new Date(finishRaw)) : null;
    const step = soc === null ? null : Math.min(100, Math.max(0, Math.round(soc / 20) * 20));
    const icon = step === null ? 'mdi:battery-unknown' : `mdi:battery${this._charging ? '-charging' : ''}${step >= 100 ? (this._charging ? '-100' : '') : step < 20 ? '-outline' : `-${step}`}`;
    const pc = (v) => v === null ? '—' : `${Math.round(v)}<small>%</small>`;
    const clamp = (v) => Math.max(0, Math.min(100, Math.round(v)));
    const stored = on ? this._num('soc_energy') : null;
    // "from" only once the SOC has moved off the session's start: before that it repeats the big number.
    const moved = initial !== null && (soc === null || Math.round(soc) !== Math.round(initial));
    const batterySub = [moved ? `${t.from} ${pc(initial)}` : '', stored === null ? '' : `≈${this._int(stored)}<small>kWh</small>`].filter(Boolean).join('<i class="info-sep">·</i>');
    const energy = et === null ? '' : `${this._int(et)}<small>kWh</small>`;
    const cost = ct === null ? '' : money(this._int(ct), this._state('cost_to_target_soc')?.attributes?.unit_of_measurement);
    const big = eta ?? (energy || '—');
    const toGo = (eta ? [energy, cost] : [cost]).filter(Boolean).join('<i class="info-sep">·</i>');
    // Before the charge the cost also says its price per kWh: the tariffs the schedules will charge at.
    const perKwh = !eta && ct !== null && et > 0 ? `<span class="per-kwh"><i class="info-sep">·</i>${money((ct / et).toFixed(2), this._state('cost_to_target_soc')?.attributes?.unit_of_measurement).replace('</small>', '/kWh</small>')}</span>` : '';
    const goalSub = reached && this._ids.target_soc ? t.editGoal : reached || !toGo ? '&nbsp;' : `<span class="nw">${toGo} <span class="tile-note">${t.toGo}</span></span>${perKwh}`;
    const base = on && soc !== null && initial !== null ? clamp(initial) : 0;
    const fill = on && soc !== null ? Math.max(0, clamp(soc) - base) : 0;
    return `<section class="${['panel soc', `soc-${color}`, on ? '' : 'off'].filter(Boolean).join(' ')}" aria-label="${t.aria.battery}">
      <div class="tiles two">
        <button class="tile soc-tile" data-more-info="soc_percent" data-hold="initial_soc" aria-keyshortcuts="Alt+Enter" title="${t.batteryTitle}">
          <span class="tile-head"><ha-icon icon="${icon}"></ha-icon>${t.battery}<span class="tile-aside">${this._socSource()}${t.est}</span></span>
          <span class="tile-big"><b data-fit="26">${soc === null ? '—' : `≈${pc(soc)}`}</b></span>
          <span class="tile-sub" data-fit="12">${batterySub || '&nbsp;'}</span>
        </button>
        <button class="tile soc-tile" data-more-info="time_to_target_soc" data-hold="target_soc" aria-keyshortcuts="Alt+Enter" title="${t.targetTitle}">
          <span class="tile-head"><ha-icon icon="mdi:flag-checkered"></ha-icon><span class="soc-goal">${reached ? t.target : t.to} ${pc(target)}</span>${finish && !reached ? `<span class="soc-finish" title="${t.finishTitle}">${finish}</span>` : ''}</span>
          <span class="tile-big">${reached ? `<b data-fit="22">${t.reached}</b>` : `<b data-fit="24">${big}</b>`}</span>
          <span class="tile-sub" data-fit="12">${goalSub}</span>
        </button>
      </div>
      <div class="soc-bar" aria-hidden="true"><span class="soc-base" style="width:${base}%"></span><span class="soc-fill" style="left:${base}%;width:${fill}%"></span>${target === null ? '' : `<span class="soc-target" style="left:${clamp(target)}%"></span>`}</div>
      ${this._planLine()}
    </section>`;
  }
  // The charger's T/A/B counters. Resetting A or B is irreversible, so it always asks first.
  _historySection() {
    const t = this._t;
    const items = [
      {key: 'total_energy', item: 'total', label: t.total, sub: t.allTime},
      {key: 'counter_a_energy', item: 'counter_a', label: t.counterA, cost: 'counter_a_cost', reset: 'reset_counter_a'},
      {key: 'counter_b_energy', item: 'counter_b', label: t.counterB, cost: 'counter_b_cost', reset: 'reset_counter_b'},
    ].filter((item) => this._ids?.[item.key] && this._shows('history', item.item));
    if (!items.length && !this._monthLine()) return `<div class="message">${t.none.history}</div>`;
    const value = (key, cost) => {
      const e = this._online ? this._num(key) : null;
      const c = cost && this._online ? this._num(cost) : null;
      return {e, c, money: c === null ? '—' : money(this._int(c), this._state(cost)?.attributes?.unit_of_measurement)};
    };
    const asking = items.find((item) => item.reset && item.reset === this._resetAsk);
    if (asking) {
      const {e, money: m} = value(asking.key, asking.cost);
      return `<section class="panel history asking-reset" aria-label="${t.aria.history}">
        <div class="reset-ask" role="alertdialog" aria-label="${t.resetQ(asking.label)}">
          <ha-icon icon="mdi:restore-alert"></ha-icon>
          <span class="reset-text"><b>${t.resetQ(asking.label)}</b><small>${e === null ? '—' : this._int(e)} kWh · ${m} ${t.toZero}</small></span>
          <button class="reset-no" data-reset-cancel>${t.cancel}</button>
          <button class="reset-yes" data-reset-confirm="${asking.reset}">${t.reset}</button>
        </div>
      </section>`;
    }
    const month = this._monthLine();
    const tiles = items.map(({key, label, cost, reset, sub}) => {
      const {e, money: m} = value(key, cost);
      const resetBtn = reset && this._ids[reset]
        ? `<button class="reset-btn" data-reset="${reset}" title="${t.reset}: ${label}" aria-label="${t.reset}: ${label}" ${!this._online || this._state(reset)?.state === 'unavailable' ? 'disabled' : ''}><ha-icon icon="mdi:restore"></ha-icon></button>` : '';
      return `<div class="tile hist-tile${key === 'total_energy' ? ' hist-total' : ''}">
        <span class="tile-head"><span class="hist-label" data-fit="10.5">${label}</span>${resetBtn}</span>
        <button class="tile-body" data-more-info="${key}" title="${label} — ${t.details}">
          <span class="tile-big"><b data-fit="18">${e === null ? '—' : this._int(e)}<small>kWh</small></b></span>
          <span class="tile-sub">${cost ? m : sub}</span>
        </button>
      </div>`;
    }).join('');
    return `<section class="${['panel history', this._online ? '' : 'off'].filter(Boolean).join(' ')}" aria-label="${t.aria.history}">
      ${month}${items.length ? `<div class="tiles ${GRID[items.length]}">${tiles}</div>` : ''}
    </section>`;
  }
  // First call asks (8 s to answer); `confirmed` presses the integration's own reset button.
  async _resetCounter(key, confirmed = false) {
    const entity = this._state(key);
    if (!this._online || !entity || entity.state === 'unavailable') return;
    if (!confirmed) {
      this._resetAsk = key;
      clearTimeout(this._resetTimer);
      this._resetTimer = setTimeout(() => { this._resetAsk = null; this._render(); }, 8000);
      this._render();
      return;
    }
    if (this._resetAsk !== key) return;
    haptic('warning');
    clearTimeout(this._resetTimer);
    this._resetAsk = null;
    this._render();
    try {
      await this._hass.callService('button', 'press', {entity_id: this._ids[key]});
    } catch {
      this._showError(true);
      this._render();
    }
  }
  _cancelReset() {
    clearTimeout(this._resetTimer);
    this._resetAsk = null;
    this._render();
  }
  _advanced_controlsSection() {
    if (!this._advanced) return '';
    const t = this._t;
    const items = [
      {key: 'initial_soc', item: 'initial', label: t.initial, fallbackUnit: '%', title: t.initialTitle},
      {key: 'target_soc', item: 'target', label: t.target, fallbackUnit: '%', title: t.targetSocTitle},
      {key: 'battery_capacity', item: 'capacity', label: t.capacity, fallbackUnit: 'kWh', title: t.capacityTitle},
      {key: 'soc_correction', item: 'loss', label: t.loss, fallbackUnit: '%', title: t.lossTitle},
    ].filter((item) => this._ids[item.key] && this._shows('advanced_controls', item.item));
    const tiles = items.map((item) => `<div class="limit-tile" title="${item.title}"><div class="limit-toggle"><span data-fit="10.5">${item.label}<small class="tile-unit">${this._unit(item.key, item.fallbackUnit)}</small></span></div>${this._numberValue({...item, unit: false, scope: 'controls'})}</div>`).join('');
    // Battery settings wear the battery section's colour, so the pair reads as one group.
    return `<section class="${['limits controls', `soc-${this._socColor}`, this._online ? '' : 'off'].filter(Boolean).join(' ')}" aria-label="${t.aria.controls}">
      <div class="limits-grid ${GRID[items.length] || 'four'}">${tiles}</div>
    </section>`;
  }
  // An open <select> list lives in the DOM the next update would replace, so updates wait
  // until it closes: a choice, a blur, or 20 s for a list left focused.
  _selectFocus(key) {
    this._editingSelect = key;
    clearTimeout(this._selectTimer);
    this._selectTimer = setTimeout(() => this._selectBlur(), 20000);
  }
  _selectBlur() {
    clearTimeout(this._selectTimer);
    if (!this._editingSelect) return;
    this._editingSelect = null;
    this._render();
  }
  // Follow HA Time Zone as seen by the card: a command still in flight counts.
  _following() {
    return this._limitPending.follow_ha_time_zone ?? this._state('follow_ha_time_zone')?.state === 'on';
  }
  async _setFollow(value) {
    haptic('selection');
    const timer = this._setLimitPending('follow_ha_time_zone', value);
    this._render();
    try {
      await this._hass.callService('switch', value ? 'turn_on' : 'turn_off', {entity_id: this._ids.follow_ha_time_zone});
      return true;
    } catch {
      this._rejectLimitPending('follow_ha_time_zone', timer);
      return false;
    }
  }
  // Auto turns the switch on. A zone chosen while Auto is on first turns it off: the select refuses
  // manual changes while the integration follows Home Assistant.
  async _chooseZone(option) {
    const generation = this._generation, choice = this._zoneChoice;
    clearTimeout(this._selectTimer);
    this._editingSelect = null;
    if (!this._online) { this._render(); return; }
    if (option === AUTO_ZONE) {
      if (this._following()) { this._render(); return; }
      await this._setFollow(true);
      return;
    }
    if (await this._setFollow(false) && generation === this._generation && choice === this._zoneChoice) {
      await this._selectOption('time_zone', option);
    }
  }
  async _selectOption(key, option) {
    // A two-step zone change may finish after a newer choice or a charger change.
    if (key === 'time_zone') this._zoneChoice = {};
    if (key === 'time_zone' && this._ids?.follow_ha_time_zone && (option === AUTO_ZONE || this._following())) { await this._chooseZone(option); return; }
    clearTimeout(this._selectTimer);
    this._editingSelect = null;
    const entity = this._state(key);
    const options = entity?.attributes?.options;
    if (!this._online || !Array.isArray(options) || !options.includes(option) || option === (this._limitPending[key] ?? entity.state)) { this._render(); return; }
    haptic('selection');
    const timer = this._setLimitPending(key, option);
    this._render();
    try {
      await this._hass.callService('select', 'select_option', {entity_id: this._ids[key], option});
    } catch {
      this._rejectLimitPending(key, timer);
    }
  }
  _adaptiveSection(fold = null) {
    const entity = this._state('adaptive_mode');
    const t = this._t;
    if (!entity) return `<div class="message">${t.none.adaptive}</div>`;
    const mode = this._limitPending.adaptive_mode ?? entity.state;
    const options = Array.isArray(entity.attributes?.options) ? entity.attributes.options : [];
    const known = options.includes(mode);
    const limit = this._online ? this._num('adaptive_current_limit') : null;
    const select = `<select class="adaptive-mode" data-select="adaptive_mode" aria-label="${t.adaptiveMode}" ${!this._online || !known ? 'disabled' : ''}>
      ${known ? '' : '<option selected>—</option>'}${options.map((o) => `<option value="${o}"${o === mode ? ' selected' : ''}>${t.modes[o] ?? o}</option>`).join('')}</select>`;
    // Only Voltage mode uses the threshold; Off has no cap to show.
    const threshold = mode === 'Voltage' && this._ids.undervoltage_threshold
      ? `<span class="adaptive-hint">${t.slowBelow}</span><div class="adaptive-threshold" title="${t.slowTitle}">${this._numberValue({key: 'undervoltage_threshold', label: t.threshold, fallbackUnit: 'V'})}</div>` : '';
    const cap = known && mode !== 'Off' && this._ids.adaptive_current_limit
      ? `<button class="adaptive-cap" data-more-info="adaptive_current_limit" title="${t.capTitle} — ${t.details}"><span>${threshold ? t.cap : t.capped}</span><b>${limit === null ? '—' : `${amps(limit)}<small>A</small>`}</b></button>` : '';
    return `<section class="${['panel adaptive', this._online ? '' : 'off'].filter(Boolean).join(' ')}" aria-label="${t.aria.adaptive}">
      <div class="panel-head">${fold ? this._foldTitle('adaptive', `<ha-icon icon="mdi:auto-mode"></ha-icon><b data-fit="14">${t.adaptive}</b>`, fold.open, 'panel-title')
        : `<span class="panel-title"><ha-icon icon="mdi:auto-mode"></ha-icon><b data-fit="14">${t.adaptive}</b></span>`}${select}${fold ? this._foldChev('adaptive', fold.open) : ''}</div>
      ${(threshold || cap) && (!fold || fold.open) ? `<div class="adaptive-row">${threshold}${cap}</div>` : ''}
    </section>`;
  }
  // ---- Schedules: one row each — on/off, start → stop, current cap, energy cap. ----
  _timeShown(key) {
    const raw = this._limitPending[key] ?? this._state(key)?.state;
    return typeof raw === 'string' && /^\d{2}:\d{2}/.test(raw) ? raw.slice(0, 5) : null;
  }
  _startTimeEdit(key) {
    if (!this._online || this._timeShown(key) === null) return;
    clearTimeout(this._timeTimer);
    this._timeValue = null;
    this._editingTime = key;
    this._render();
  }
  // Pickers report every wheel turn or typed segment; the last one wins after a short pause.
  _timeDraft(key, value) {
    if (this._editingTime !== key) return;
    this._timeValue = value;
    clearTimeout(this._timeTimer);
    this._timeTimer = setTimeout(() => this._commitTime(), 1200);
  }
  _timeBlur(key) { return this._editingTime === key ? this._commitTime() : undefined; }
  _timeCancel() {
    clearTimeout(this._timeTimer);
    this._timeValue = null;
    this._editingTime = null;
    this._render();
  }
  async _commitTime() {
    clearTimeout(this._timeTimer);
    const key = this._editingTime, raw = this._timeValue;
    this._editingTime = null;
    this._timeValue = null;
    const value = typeof raw === 'string' && /^\d{2}:\d{2}/.test(raw) ? raw.slice(0, 5) : null;
    if (!key || !this._online || value === null || value === this._timeShown(key)) { this._render(); return; }
    const time = `${value}:00`;
    haptic('selection');
    const timer = this._setLimitPending(key, time);
    this._render();
    try {
      await this._hass.callService('time', 'set_value', {entity_id: this._ids[key], time});
    } catch {
      this._rejectLimitPending(key, timer);
    }
  }
  _scheduleRow(n) {
    const t = this._t, p = `schedule_${n}`, name = t.schedule(n), on = this._limitOn(`${p}_enabled`);
    // REVE: the days of the week, as last read or as just tapped.
    const days = this._reveSchedules?.[n - 1] && this._shows('schedules', 'days') ? this._dayPending?.[n] ?? this._reveSchedules[n - 1].weekdays : null;
    const off = this._online ? '' : ' disabled';
    const time = (edge) => {
      const key = `${p}_${edge}`, value = this._timeShown(key);
      if (this._editingTime === key) return `<input type="time" class="sched-time-input" data-time-edit="${key}" value="${value}" aria-label="${name}: ${t.edges[edge]}">`;
      return `<button class="sched-time" data-time-edit-trigger="${key}" aria-label="${t.set}: ${name}, ${t.edges[edge]}"${!this._online || value === null ? ' disabled' : ''}>${value ?? '—'}</button>`;
    };
    const cap = (kind, icon, label, fallbackUnit) => {
      const key = `${p}_${kind}_limit`, toggle = `${key}_enabled`;
      if (!this._ids[key] || !this._ids[toggle] || this._unsupported(key)) return '';
      const capOn = this._limitOn(toggle), value = this._limitValue(key), attrs = this._state(key)?.attributes || {};
      const disabled = !this._online || value === null || ![attrs.min, attrs.max, attrs.step].every(Number.isFinite);
      const shown = value === null ? '—' : `${Number(value.toFixed(attrs.step < 1 ? 1 : 0))}<small>${this._unit(key, fallbackUnit)}</small>`;
      const valueEl = this._editingLimit === key ? this._numberInput(key, `${name}: ${label}`, value, attrs, disabled)
        : `<button class="sched-lim-value" data-limit-edit-trigger="${key}" aria-label="${t.set}: ${name}, ${label}"${disabled ? ' disabled' : ''}><b data-fit="15">${shown}</b></button>`;
      return `<div class="${['sched-lim', capOn ? (on ? 'active' : 'saved') : ''].filter(Boolean).join(' ')}"><button class="sched-lim-toggle" data-limit-toggle="${toggle}" role="switch" aria-checked="${capOn}" title="${name}: ${label} — ${t.tapToggle}"${off}><ha-icon icon="${icon}"></ha-icon><i></i></button>${valueEl}</div>`;
    };
    return `<div class="sched-row${on ? ' on' : ''}${this._scheduleNow(n) ? ' now' : ''}">
      <button class="sched-toggle" data-limit-toggle="${p}_enabled" role="switch" aria-checked="${on}" title="${name} — ${t.tapToggle}"${off}><ha-icon icon="mdi:calendar-clock"></ha-icon><b>${n}</b></button>
      <span class="sched-window${this._editingTime?.startsWith(`${p}_`) ? ' editing' : ''}" data-fit="17">${time('start')}<i class="sched-arrow">→</i>${time('stop')}</span>
      ${days ? `<button class="sched-days-sum" data-days-edit="${n}" aria-expanded="${this._editingDays === n}" title="${name}: ${t.daysLabel}">${this._daysText(days)}</button>` : ''}
      <span class="sched-caps">${cap('current', 'mdi:current-ac', t.capCurrent, 'A')}${cap('energy', 'mdi:lightning-bolt', t.capEnergy, 'kWh')}</span>
      ${days && this._editingDays === n ? this._daysRow(n, days) : ''}
    </div>`;
  }
  // A schedule's days in a word: every day, the working week, the weekend, or the days themselves.
  _daysText(days) {
    const t = this._t, key = [...days].sort((a, b) => a - b).join();
    if (key === '0,1,2,3,4,5,6') return t.everyDay;
    if (key === '1,2,3,4,5') return t.workdays;
    if (key === '0,6') return t.weekends;
    return WEEK.filter((d) => days.includes(d)).map((d) => t.days[d]).join(' ');
  }
  // ---- REVE: every schedule and its days, read over the integration's WebSocket. ----
  get _wantsReveSchedules() { return !!this._ids?.reve_api && (this._config.sections.includes('schedules') || this._config.sections.includes('status')) && typeof this._hass?.callWS === 'function'; }
  _reveScheduleKey() {
    return JSON.stringify([1, 2].flatMap((n) => ['enabled', 'start', 'stop'].map((f) => this._state(`schedule_${n}_${f}`)?.state ?? null))
      .concat(this._state('reve_api')?.state ?? null));
  }
  _daysRow(n, days) {
    const t = this._t, off = this._online ? '' : ' disabled';
    return `<span class="sched-days" role="group" aria-label="${t.schedule(n)}: ${t.daysLabel}">${WEEK.map((d) => {
      const on = days.includes(d);
      return `<button class="sched-day${on ? ' on' : ''}" data-weekday="${n}:${d}"${off} aria-pressed="${on}">${t.days[d]}</button>`;
    }).join('')}</span>`;
  }
  // Schedules 3-8 have no entities: shown as they are, changed in the charger's app.
  _extraScheduleRow(item, n) {
    const cap = Number.isFinite(item.current_limit) ? `<span class="sched-cap">${item.current_limit}<small>A</small></span>` : '';
    return `<div class="sched-row extra${item.enabled ? ' on' : ''}" title="${esc(item.name || this._t.schedule(n))}">
      <span class="sched-num"><ha-icon icon="mdi:calendar-clock"></ha-icon><b>${n}</b></span>
      <span class="sched-window">${clock(item.start)}<i class="sched-arrow">→</i>${clock(item.end)}</span>
      ${this._daysSum(item.weekdays)}
      <span class="sched-caps">${cap}</span>
    </div>`;
  }
  // REVE's tariffs, shown as they are and changed in the charger's app; the price per kWh in
  // the currency Active Rate Cost reports.
  _rateRow(rate) {
    const unit = String(this._state('active_rate_cost')?.attributes?.unit_of_measurement || '').replace(/^[A-Z]{3}(?=\/|$)/, (code) => CURRENCY[code] || code);
    const price = Number.isFinite(rate.price) ? `<span class="sched-cap">${rate.price.toFixed(2)}${unit ? ` ${unit}` : ''}</span>` : '';
    return `<div class="sched-row rate${rate.enabled ? ' on' : ''}" title="${esc(rate.name || this._t.tariff)}">
      <span class="sched-num"><ha-icon icon="mdi:cash-clock"></ha-icon></span>
      <span class="sched-window">${clock(rate.start)}<i class="sched-arrow">→</i>${clock(rate.end)}</span>
      ${this._daysSum(rate.weekdays)}
      <span class="sched-caps">${price}</span>
    </div>`;
  }
  // Read-only days: the word, no buttons.
  _daysSum(days) {
    return Array.isArray(days) && days.length && this._shows('schedules', 'days') ? `<span class="sched-days-sum">${this._daysText(days)}</span>` : '';
  }
  async _fetchReveSchedules() {
    const generation = this._generation;
    this._reveBusy = true;
    this._reveAt = Date.now();
    this._reveKey = this._reveScheduleKey();
    const device = this._config.device_id || this._deviceId;
    let result = null;
    try {
      result = await this._hass.callWS({type: 'eveus/reve_schedules', ...(device ? {device_id: device} : {})});
    } catch { /* kept as unknown: the rows show without days */ }
    if (generation !== this._generation) return;
    this._reveBusy = false;
    this._reveSchedules = result?.reve && Array.isArray(result.schedules) ? result.schedules : null;
    this._reveRates = result?.reve && Array.isArray(result.rates) ? result.rates : null;
    this._lastSignature = this._lastRefs = null;
    if (this._hass) this.hass = this._hass;
  }
  async _toggleWeekday(spec) {
    const generation = this._generation;
    const [n, day] = spec.split(':').map(Number);
    const item = this._reveSchedules?.[n - 1];
    if (!item || !this._online) return;
    const days = this._dayPending?.[n] ?? item.weekdays;
    const next = days.includes(day) ? days.filter((d) => d !== day) : [...days, day].sort((a, b) => a - b);
    // REVE needs at least one day; the last one stays.
    if (!next.length) { haptic('warning'); return; }
    // One pin per schedule: a tap on the other schedule must not leave this one's pinned.
    this._dayTokens = {...this._dayTokens, [n]: (this._dayTokens?.[n] || 0) + 1};
    const token = this._dayTokens[n];
    this._dayPending = {...this._dayPending, [n]: next};
    haptic('selection');
    this._render();
    const device = this._config.device_id || this._deviceId;
    try {
      const result = await this._hass.callWS({type: 'eveus/reve_schedule_weekdays', ...(device ? {device_id: device} : {}), schedule: n, weekday: day, on: !days.includes(day)});
      if (generation !== this._generation) return;
      const written = Array.isArray(result?.weekdays) ? result.weekdays : next;
      // A read that failed meanwhile left no schedules to update; the write still went through.
      this._reveSchedules = this._reveSchedules?.map((s, i) => i === n - 1 ? {...s, weekdays: written} : s) ?? null;
    } catch {
      if (generation !== this._generation) return;
      this._showError(true);
    }
    // A later tap on the same schedule owns the pin now.
    if (token === this._dayTokens[n]) {
      const {[n]: _done, ...rest} = this._dayPending;
      this._dayPending = rest;
    }
    this._render();
  }
  // Home Assistant's own clock and zone: the card must not trust the phone's.
  _nowHM(offsetSeconds = 0) { return this._hm(new Date(Date.now() + offsetSeconds * 1000)); }
  _scheduleHM() {
    const drift = this._online ? this._num('time_drift') : null;
    return drift !== null && Math.abs(drift) <= CLOCK_DRIFT_THRESHOLD_S ? this._nowHM(drift) : null;
  }
  // 24-hour HH:MM in Home Assistant's zone.
  _hm(date) {
    const tz = this._hass?.config?.time_zone;
    try {
      return new Intl.DateTimeFormat('en-GB', {hour: '2-digit', minute: '2-digit', hourCycle: 'h23', ...(tz ? {timeZone: tz} : {})}).format(date);
    } catch {
      return `${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`;
    }
  }
  // The charger's weekday (0 = Sunday, as REVE counts) on the same clock as _scheduleHM.
  _scheduleDay() {
    const drift = this._online ? this._num('time_drift') : null;
    if (drift === null || Math.abs(drift) > CLOCK_DRIFT_THRESHOLD_S) return null;
    const date = new Date(Date.now() + drift * 1000), tz = this._hass?.config?.time_zone;
    try {
      return ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'].indexOf(new Intl.DateTimeFormat('en-US', {weekday: 'short', ...(tz ? {timeZone: tz} : {})}).format(date));
    } catch {
      return date.getDay();
    }
  }
  // REVE runs a schedule only on its days; Eveus firmware schedules run every day.
  _runsOn(n, day) {
    const days = this._reveSchedules?.[n - 1]?.weekdays;
    return day === null || day < 0 || !Array.isArray(days) || days.includes(day);
  }
  _scheduleNow(n) {
    if (this._ignoring) return false;
    const start = this._timeShown(`schedule_${n}_start`), stop = this._timeShown(`schedule_${n}_stop`);
    if (!this._online || !this._limitOn(`schedule_${n}_enabled`) || start === null || stop === null || start === stop) return false;
    const now = this._scheduleHM();
    if (now === null) return false;
    if (!(start < stop ? now >= start && now < stop : now >= start || now < stop)) return false;
    // A window past midnight belongs to the day it began.
    const day = this._scheduleDay();
    return this._runsOn(n, day !== null && start > stop && now < stop ? (day + 6) % 7 : day);
  }
  // The start of the enabled schedule that comes next, for "Waiting for Schedule · from 23:00".
  _nextScheduleStart() {
    if (this._ignoring) return null;
    const n = this._nextSchedule();
    return n ? this._scheduleSpan(n).start : null;
  }
  // The start and stop (HH:MM) of an enabled schedule: 1 and 2 from their entities, REVE's others from its schedule list.
  _scheduleSpan(n) {
    if (n <= 2) {
      if (!this._ids?.[`schedule_${n}_enabled`] || !this._limitOn(`schedule_${n}_enabled`)) return null;
      const start = this._timeShown(`schedule_${n}_start`);
      return start ? {start, stop: this._timeShown(`schedule_${n}_stop`)} : null;
    }
    const item = this._reveSchedules?.[n - 1];
    const hm = (minutes) => `${String(Math.floor(minutes / 60)).padStart(2, '0')}:${String(minutes % 60).padStart(2, '0')}`;
    return item && item.enabled && item.start !== item.end && Number.isFinite(item.start) && Number.isFinite(item.end) ? {start: hm(item.start), stop: hm(item.end)} : null;
  }
  // The enabled schedule whose start comes next on the charger's clock, looking up to a week ahead:
  // a REVE schedule that runs on some days only starts on the next of them. The minute of a start still counts.
  _nextSchedule() {
    const clock = this._scheduleHM();
    if (clock === null) return null;
    const now = minutesOf(clock), day = this._scheduleDay();
    let best = null, bestWait = Infinity;
    for (let n = 1; n <= Math.max(2, this._reveSchedules?.length ?? 0); n++) {
      const span = this._scheduleSpan(n);
      if (!span) continue;
      const start = minutesOf(span.start);
      for (let ahead = 0; ahead <= 7; ahead++) {
        const wait = ahead * 1440 + start - now;
        if (wait < 0 || !this._runsOn(n, day === null ? null : (day + ahead) % 7)) continue;
        if (wait < bestWait) { best = n; bestWait = wait; }
        break;
      }
    }
    return best;
  }
  _schedulesShown() { return [1, 2].filter((n) => this._ids?.[`schedule_${n}_enabled`] && this._shows('schedules', `schedule_${n}`)); }
  // One charge charges at once whatever the schedules say; only worth saying while one is on.
  get _schedulesIgnored() { return this._ignoring && this._schedulesShown().some((n) => this._limitOn(`schedule_${n}_enabled`)); }
  _schedulesSection() {
    const t = this._t;
    // Only what the owner has set up: REVE keeps empty slots (off, 00:00-00:00, price 0).
    const extra = this._shows('schedules', 'more') ? (this._reveSchedules || []).map((item, i) => i >= 2 && item.set !== false ? this._extraScheduleRow(item, i + 1) : '').join('') : '';
    const rates = this._shows('schedules', 'rates') ? (this._reveRates || []).filter((rate) => rate.set).map((rate) => this._rateRow(rate)).join('') : '';
    const rows = this._schedulesShown().map((n) => this._scheduleRow(n)).join('') + extra + rates;
    if (!rows) return `<div class="message">${t.none.schedules}</div>`;
    const ignored = this._schedulesIgnored;
    const api = this._ids?.reve_api ? this._state('reve_api') : null;
    const stale = this._online && api?.state === 'off' && api.last_changed
      ? `<div class="override quiet" role="note"><ha-icon icon="mdi:lan-disconnect"></ha-icon><span>${t.reveStale(this._hm(new Date(api.last_changed)))}</span></div>` : '';
    return `<section class="${['panel sched', ignored ? 'overridden' : '', this._online ? '' : 'off'].filter(Boolean).join(' ')}" aria-label="${t.aria.schedules}">${ignored ? this._override('schedules') : ''}${stale}${rows}</section>`;
  }
  // ---- One charge: the charger's "charge now" ignores every schedule and limit. ----
  get _oneCharge() { return this._online && !!this._ids?.one_charge && this._limitOn('one_charge'); }
  // REVE: the charger is in manual mode (Stop, or the app's "ignore schedule") until the connector is replugged.
  get _manualMode() { return this._online && !!this._ids?.manual_mode && this._limitOn('manual_mode'); }
  get _ignoring() { return this._oneCharge || this._manualMode; }
  // REVE_PLUS 1.0.3 leaves manual mode when Stop or One charge is turned off and both are off
  // (the Manual Mode sensor says so in can_turn_off); earlier REVE keeps it until the connector is replugged.
  get _manualLeavable() { return this._manualMode && this._state('manual_mode')?.attributes?.can_turn_off === true; }
  // One charge has its own notice and Turn off on Eveus firmware and on REVE that can leave manual mode.
  get _oneChargeNote() { return this._oneCharge && (!this._manualMode || this._manualLeavable); }
  // REVE that can leave manual mode: Stop says it is what ignores them, and Turn off releases it.
  get _stopNote() { return this._manualLeavable && !this._oneCharge && this._limitOn('stop_charging'); }
  // REVE only (it has Manual Mode): a limit can be set, changed or switched while charging, outside manual mode.
  // REVE keeps a limit only for the current charge; a limit stop is no manual mode, so raising the limit resumes it.
  get _limitsLocked() { return this._online && !!this._ids?.manual_mode && (this._manualMode || !(this._charging || this._limitStopped)); }
  // A limit stop, or REVE's hold after that limit is raised until the car takes current again.
  get _limitStopped() {
    const reason = this._state('not_charging_reason')?.state;
    return LIMIT_STOPS.has(reason) || (reason === 'Waiting for Activation' && this._state('state')?.state === 'Charge Complete');
  }
  // One charge or Stop, while on, has the button; manual mode alone has one only where the charger can leave it.
  _overrideText(kind) {
    const t = this._t;
    return (this._oneChargeNote ? t.oneOverrides : this._stopNote ? t.stopOverrides
      : this._manualLeavable ? t.manualOffOverrides : t.manualOverrides)[kind];
  }
  _overrideIcon() { return this._oneChargeNote ? 'mdi:lightning-bolt-circle' : this._stopNote ? 'mdi:stop-circle-outline' : 'mdi:hand-back-right'; }
  _override(kind) {
    const t = this._t;
    const off = this._oneChargeNote ? `<button class="override-off" data-status-toggle="one_charge" data-status-want="off" title="${t.oneTitle}">${t.turnOff}</button>`
      : this._stopNote ? `<button class="override-off" data-status-toggle="stop_charging" data-status-want="off" title="${t.stopTitle}">${t.turnOff}</button>`
      : this._manualLeavable ? `<button class="override-off" data-manual-off>${t.turnOff}</button>` : '';
    return `<div class="override" role="note"><ha-icon icon="${this._overrideIcon()}"></ha-icon><span>${this._overrideText(kind)}</span>${off}</div>`;
  }
  _overrideFlag(kind) {
    const text = this._overrideText(kind);
    return `<ha-icon class="override-flag" icon="${this._overrideIcon()}" title="${text}" aria-label="${text}"></ha-icon>`;
  }
  // ---- Charger clock: the zone it runs on, how far it is off, and a one-tap sync. ----
  _driftText(seconds) {
    if (seconds === null) return '—';
    const u = this._t.units, a = Math.abs(seconds), sign = seconds > 0 ? '+' : seconds < 0 ? '−' : '';
    if (a < 60) return `${sign}${Math.round(a)}<small>${u.s}</small>`;
    if (a < 3600) return `${sign}${Math.round(a / 60)}<small>${u.min}</small>`;
    return `${sign}${Number((a / 3600).toFixed(a % 3600 ? 1 : 0))}<small>${u.h}</small>`;
  }
  async _syncTime() {
    const entity = this._state('sync_time');
    if (this._syncPending || !this._online || !entity || entity.state === 'unavailable') return;
    const request = {};
    this._syncPending = request;
    this._syncDone = false;
    this._showError(false);
    clearTimeout(this._syncTimer);
    this._render();
    let sent;
    try {
      await this._hass.callService('button', 'press', {entity_id: this._ids.sync_time});
      sent = true;
    } catch {
      sent = false;
    }
    if (this._syncPending !== request) return;
    this._syncPending = null;
    if (sent) {
      this._syncDone = true;
      haptic('success');
      this._syncTimer = setTimeout(() => { this._syncDone = false; this._render(); }, 3000);
    } else {
      this._showError(true);
    }
    this._render();
  }
  _timeSection() {
    const t = this._t, on = this._online;
    if (!this._ids?.time_zone && !this._ids?.time_drift && !this._ids?.sync_time) return `<div class="message">${t.none.time}</div>`;
    const zoneEntity = this._state('time_zone');
    const options = Array.isArray(zoneEntity?.attributes?.options) ? zoneEntity.attributes.options : [];
    const zone = this._limitPending.time_zone ?? zoneEntity?.state, known = options.includes(zone);
    // Auto (the Follow HA Time Zone switch) leads the list when the integration has that switch.
    const followState = this._state('follow_ha_time_zone')?.state;
    const canFollow = !!this._ids.follow_ha_time_zone && (followState === 'on' || followState === 'off');
    const following = canFollow && this._following();
    const zoneLabel = (o) => o === '0' ? 'UTC' : `UTC${o}`;
    let autoEl = '';
    // The integration never sends a fractional offset, so Auto is not offered for such a zone (unless it is already on).
    if (canFollow && (following || !this._haZoneFractional())) {
      const followZone = known ? zoneLabel(zoneEntity.state) : '—';
      const autoText = following ? t.autoZoneOn(followZone) : t.autoZone;
      autoEl = `<option value="${AUTO_ZONE}"${following ? ' selected' : ''}>${autoText}</option>`;
    }
    let zoneEl = '';
    if (this._ids.time_zone && this._shows('time', 'zone')) {
      const zoneTitle = following ? `${t.zone} — ${t.followTitle}` : t.zone;
      const disabled = !on || (!known && !following);
      const placeholder = known || following ? '' : '<option selected>—</option>';
      const zoneOption = (o) => {
        const selected = o === zone && !following ? ' selected' : '';
        return `<option value="${o}"${selected}>${zoneLabel(o)}</option>`;
      };
      zoneEl = `<label class="time-zone-wrap" title="${zoneTitle}"><ha-icon icon="mdi:map-clock-outline"></ha-icon><span class="time-zone-sizer" aria-hidden="true"></span><select class="time-zone" data-select="time_zone" aria-label="${t.zone}"${disabled ? ' disabled' : ''}>
      ${placeholder}${autoEl}${options.map(zoneOption).join('')}</select></label>`;
    }
    const drift = on ? this._num('time_drift') : null;
    const driftCls = drift === null ? '' : Math.abs(drift) > CLOCK_DRIFT_THRESHOLD_S ? 'bad' : 'good';
    // A right clock shows the charger's own time; a wrong one how far it is off, next to Sync.
    const clock = this._scheduleHM();
    const driftEl = this._ids.time_drift && this._shows('time', 'drift') ? `<button class="time-item" data-more-info="time_drift" title="${clock ? t.clock : t.drift} — ${t.details}"><ha-icon icon="${clock ? 'mdi:alarm' : 'mdi:clock-alert-outline'}"></ha-icon><span class="${['time-drift', driftCls].filter(Boolean).join(' ')}">${clock ?? this._driftText(drift)}</span></button>` : '';
    const syncOk = on && !this._syncPending && this._state('sync_time') && this._state('sync_time').state !== 'unavailable';
    const fix = known && !following ? this._zoneFix(zone, drift, options) : null;
    // The zone hint sits beside Sync, never in its place: a clock can be off in both.
    const fixEl = fix && this._shows('time', 'zone')
      ? `<button class="time-sync time-fix" data-zone-fix="${fix}" title="${t.zoneFixTitle}"><ha-icon icon="mdi:map-clock-outline"></ha-icon><span>${t.setZone(fix === '0' ? 'UTC' : `UTC${fix}`)}</span></button>` : '';
    const syncEl = fixEl + (this._ids.sync_time && this._shows('time', 'sync') ? `<button class="${['time-sync', this._syncDone ? 'done' : ''].filter(Boolean).join(' ')}" data-sync title="${t.syncTitle}"${syncOk ? '' : ' disabled'}><ha-icon icon="${this._syncDone ? 'mdi:check' : 'mdi:clock-check-outline'}"></ha-icon><span>${this._syncDone ? t.synced : t.sync}</span></button>` : '');
    return `<section class="${['sl time', driftCls === 'bad' ? 'time-bad' : '', on ? '' : 'off'].filter(Boolean).join(' ')}" aria-label="${t.aria.time}">
      <ha-icon icon="mdi:clock-outline"></ha-icon><span class="label time-label">${t.time}</span>
      <div class="time-row">${zoneEl}${driftEl}${syncEl}</div>
    </section>`;
  }
  _stateLabel(entity) {
    if (!entity) return '—';
    const own = this._t.states[entity.state];
    if (own) return own;
    return typeof this._hass?.formatEntityState === 'function' ? this._hass.formatEntityState(entity) : entity.state;
  }
  // How long the last charger reading has been stale; '' under a minute or unknown.
  _since() {
    const offlineAt = this._runSince('offline'), t = offlineAt ? offlineAt.getTime() : Date.parse(this._state('state')?.last_changed);
    if (!Number.isFinite(t)) return '';
    const m = Math.floor((Date.now() - t) / 60000);
    return m < 1 ? '' : this._t.ago(m);
  }
  // When the charger entered the state it is in (the State sensor's `since`); null while that is unknown.
  _stateSince() {
    const raw = this._state('state')?.attributes?.since;
    const t = typeof raw === 'string' ? Date.parse(raw) : NaN;
    return Number.isFinite(t) && t <= Date.now() + 60000 ? new Date(t) : null;
  }
  // The moment with the day it needs, in Home Assistant's zone and by calendar day, not by 24 hours:
  // "19:05" today, "yesterday 19:05", "Sun 19:05" within the week, "13 Oct 19:05" before it.
  _stamp(date) {
    const tz = this._hass?.config?.time_zone, uk = langOf(this._config, this._hass) === 'uk';
    try {
      const zone = tz ? {timeZone: tz} : {};
      const key = (d) => Date.parse(new Intl.DateTimeFormat('en-CA', zone).format(d));
      const days = Math.round((key(new Date(Date.now())) - key(date)) / 86400000);
      const hm = this._hm(date), fmt = (o) => new Intl.DateTimeFormat(uk ? 'uk' : 'en-GB', {...o, ...zone}).format(date);
      if (days <= 0) return {text: hm, today: true};
      if (days === 1) return {text: `${this._t.yesterday} ${hm}`, today: false};
      const older = days >= 7, otherYear = older && fmt({year: 'numeric'}) !== new Intl.DateTimeFormat(uk ? 'uk' : 'en-GB', {year: 'numeric', ...zone}).format(new Date(Date.now()));
      return {text: `${older ? fmt({day: 'numeric', month: 'short', ...(otherYear ? {year: 'numeric'} : {})}) : fmt({weekday: 'short'})} ${hm}`, today: false};
    } catch {
      return {text: this._hm(date), today: true};
    }
  }
  // Card-level alert: the charger is unreachable or reports a firmware fault. Only these
  // two, because every other section already colours its own abnormal readings.
  _alert() {
    if (!this._resolved || !this._ids?.state) return null;
    if (!this._online) return {kind: 'offline', icon: 'mdi:clock-alert-outline', text: [this._t.offline, this._since()].filter(Boolean).join(' · ')};
    if (this._state('state')?.state !== 'Error') return null;
    const sub = this._state('substate');
    const known = sub && !['unknown', 'unavailable'].includes(sub.state);
    return {kind: 'fault', icon: 'mdi:alert', text: [this._t.error, known ? this._stateLabel(sub) : '', known ? this._faultDetail(sub.state) : ''].filter(Boolean).join(' · ')};
  }
  _alertStrip() {
    if (this._config.sections.includes('status')) return '';
    const a = this._alert();
    return a ? `<div class="alert-strip ${a.kind}" role="alert"><ha-icon icon="${a.icon}"></ha-icon><span>${a.text}</span></div>` : '';
  }
  _statusView() {
    if (!this._online) {
      const at = this._runSince('offline'), when = at ? `${this._t.since} ${this._stamp(at).text}` : '';
      return {cls: 'offline', icon: 'mdi:clock-alert-outline', text: this._t.offline, when, note: this._since()};
    }
    const entity = this._state('state'), raw = entity.state;
    if (raw === 'Error') {
      const sub = this._state('substate');
      // The fault itself is the news; "Error" alone would push it off a narrow row.
      const known = sub && !['unknown', 'unavailable'].includes(sub.state);
      return {cls: 'fault', icon: 'mdi:alert', text: known ? this._stateLabel(sub) : this._stateLabel(entity), note: known ? this._faultDetail(sub.state) : ''};
    }
    const charging = raw === 'Charging', stopped = !charging && this._limitOn('stop_charging');
    const reason = this._state('not_charging_reason');
    const next = reason?.state === 'Waiting for Schedule' ? this._nextScheduleStart() : null;
    const nextText = next ? `${this._t.from} ${next}` : '';
    const reasonLabel = !charging && reason && !['unknown', 'unavailable', 'Charging'].includes(reason.state) ? this._stateLabel(reason) : '';
    // The charger also parks a charge the schedule window or a limit ended in "Charge Complete";
    // the reason tells them apart, so it leads and "Charge Complete" is not claimed for a car that is not full.
    const held = !stopped && raw === 'Charge Complete' && reasonLabel && reason.state !== 'Charge Complete';
    let text = this._stateLabel(entity);
    if (stopped) text = this._t.stopped;
    else if (held) text = reasonLabel;
    const reasonText = held ? nextText : [reasonLabel, nextText].filter(Boolean).join(' · ');
    // "Stopped · Stopped by User" and "Charge Complete · Charge Complete" say nothing twice.
    // A car the charger reports full says when it got there; a charge a schedule or limit parked, or one
    // the user stopped, is not "finished" and keeps to its reason.
    const doneAt = raw === 'Charge Complete' && !held && !stopped ? this._stateSince() : null;
    const done = doneAt ? this._stamp(doneAt) : null;
    const reasonNote = reasonText && reasonText !== text && !(stopped && reason.state === 'Stopped by User') ? reasonText : '';
    const note = charging ? this._chargingNote() : reasonNote;
    // The time sits right after the state; the power, the finish or the reason follow it behind a divider.
    // With no car the time is the unplug; a Stop the row names is dated by the Stop itself, not by the state.
    const since = charging || (raw === 'Standby' && !stopped) ? this._stateSince() : stopped ? this._runSince('stop') : null;
    const when = since ? `${this._t.since} ${this._stamp(since).text}`
      : done ? (done.today ? `${this._t.at} ${done.text}` : done.text) : '';
    return {cls: charging ? 'charging' : stopped ? 'paused' : 'idle', icon: charging ? 'mdi:flash' : 'mdi:ev-station', text, when, note};
  }
  // Manual mode from the app, with Stop and One charge both off: turning Stop off again takes the station out of it.
  async _leaveManualMode() {
    if (!this._online || !this._ids?.stop_charging) return;
    haptic('light');
    try {
      await this._hass.callService('switch', 'turn_off', {entity_id: this._ids.stop_charging});
    } catch {
      this._showError(true);
      this._render();
    }
  }
  // Stopping a running charge asks once, in the button itself; everything else is one tap.
  // `shown` is what the tapped button said ('on' or 'off'); a button that outlived the state it described
  // therefore never flips the switch the other way.
  async _statusToggle(key, shown) {
    const entity = this._state(key);
    if (!this._online || !entity || !['on', 'off'].includes(entity.state)) return;
    const asked = this._statusAsk === key && !this._limitOn(key) ? this._statusAskFor : null;
    if (this._statusAsk === key && !asked) this._statusAsk = null;
    const want = asked ? true : shown === 'on' ? true : shown === 'off' ? false : undefined;
    if (key === 'stop_charging' && !asked && !this._limitOn(key) && want !== false && this._charging) {
      haptic('warning');
      this._statusAsk = key;
      this._statusAskFor = {id: this._ids[key], generation: this._generation};
      clearTimeout(this._statusTimer);
      this._statusTimer = setTimeout(() => { this._statusAsk = null; this._render(); }, 4000);
      this._render();
      return;
    }
    clearTimeout(this._statusTimer);
    this._statusAsk = null;
    if (asked && asked.generation !== this._generation) return;
    await this._toggleLimit(key, false, want, asked?.id);
  }
  // Full width for the state and its reason: nothing else competes for this row.
  _statusSection() {
    const t = this._t;
    if (!this._ids?.state) return `<div class="message">${t.none.status}</div>`;
    const v = this._statusView();
    const alert = v.cls === 'fault' || v.cls === 'offline' ? `status-alert-${v.cls}` : '';
    const rowClass = ['sl', 'status', alert, this._online ? '' : 'off'].filter(Boolean).join(' ');
    return `<section class="${rowClass}" aria-label="${t.aria.status}">
      <button class="status-main" data-more-info="state" title="${t.stateTitle} — ${t.details}"><ha-icon icon="${v.icon}"></ha-icon><span class="status-state ${v.cls}">${v.text}</span>${v.when ? `<span class="status-since">${v.when}</span>` : ''}${v.note ? `<span class="status-note">${v.note}</span>` : ''}</button>
    </section>`;
  }
  // Three big buttons: icon, name, and what the switch is doing now (or what a tap will do).
  _actionsSection() {
    // REVE is the charger with a REVE API sensor; OCPP is not offered there.
    const reve = Boolean(this._ids?.reve_api);
    const buttons = STATUS_BUTTONS.filter((b) => this._ids?.[b.key] && this._shows('actions', b.item) && !(reve && b.key === 'connect_to_ocpp'));
    const t = this._t;
    if (!buttons.length) return `<div class="message">${t.none.actions}</div>`;
    return `<section class="${['panel actions', this._online ? '' : 'off'].filter(Boolean).join(' ')}"${columns(buttons.length, 3)} aria-label="${t.aria.actions}">${buttons.map((b) => {
      const on = this._limitOn(b.key), ask = this._statusAsk === b.key && !on;
      const known = ['on', 'off'].includes(this._state(b.key)?.state);
      const stop = b.key === 'stop_charging';
      const idle = stop && !on && !ask && !this._charging;
      const label = ask ? t.sure : stop && on ? t.stopped : t[b.label];
      const state = ask ? t.tapAgain : stop ? (on ? t.tapResume : idle ? t.tapBlock : t.tapStop) : on ? t.on : t.off;
      const icon = stop && on && !ask ? '<ha-icon icon="mdi:play-circle"></ha-icon>' : b.icon;
      const cls = ['act-btn', `status-${b.key}`, on ? 'on' : '', ask ? 'asking' : '', idle ? 'idle' : ''].filter(Boolean).join(' ');
      return `<button class="${cls}" data-status-toggle="${b.key}" data-status-want="${on ? 'off' : 'on'}" role="switch" aria-checked="${on}" title="${idle ? t.blockTitle : t[b.title]}" ${!this._online || !known ? 'disabled' : ''}><span class="act-icon">${icon}</span><span class="act-text"><span class="act-label" data-fit="14">${label}</span><span class="act-state" data-fit="11.5">${state}</span></span></button>`;
    }).join('')}</section>`;
  }
  _currentSection() {
    const t = this._t;
    if (!this._ids?.charging_current) return `<div class="message">${t.none.current}</div>`;
    const bounds = this._bounds;
    const value = this._draft ?? (this._online ? this._num('charging_current') : null);
    const disabled = !this._canControl || this._sent;
    // The slider is the requested current; the meter keeps the actual one as Current.
    const label = this._online ? t.setAmps : t.current;
    // The Modern look draws the range as a scale: a mark per step, fewer when they would blur.
    let marks = bounds ? Math.max(1, Math.round((bounds.max - bounds.min) / bounds.step)) : 1;
    while (marks > 30) marks = Math.round(marks / 2);
    const range = bounds ? `min="${bounds.min}" max="${bounds.max}" step="${bounds.step}"` : 'min="0" max="0" step="1"';
    const output = this._asking
      ? `<button class="sv ok" data-confirm aria-label="${t.confirmIncrease} ${amps(value)} A"><span class="cv">${amps(value)} A</span><ha-icon icon="mdi:check"></ha-icon></button>`
      : `<b class="sv" title="${t.requested}"><span class="cv">${amps(value)} A</span></b>`;
    return `<section class="${['sl current', this._asking ? 'ask' : '', this._online ? '' : 'off'].filter(Boolean).join(' ')}" aria-label="${t.aria.current}">
      <ha-icon icon="mdi:current-ac"></ha-icon><span class="label">${label}</span>
      <div class="rw" style="--fill:${bounds && value !== null ? Math.max(0, Math.min(100, 100 * (value - bounds.min) / (bounds.max - bounds.min))) : 0}%;--marks:${marks}"><span class="amp-scale" aria-hidden="true"></span><div class="markers">${this._actualMarker()}</div><input aria-label="${t.requestedCharging}" type="range" data-slide="current" ${range} value="${value ?? bounds?.min ?? 0}" ${disabled ? 'disabled' : ''}></div>
      <div class="readout">${output}</div>
      </section>`;
  }
  // ---- Folding: a long card shows its settings as one-line summaries that open on tap. ----
  get _folding() {
    const f = this._config.fold;
    return f === undefined ? this._config.sections.length >= FOLD_MIN_SECTIONS : !!f;
  }
  // Which sections this viewer opened, kept in this browser only.
  get _openKey() { return `eveus-card-open:${this._config?.device_id || ''}`; }
  _loadOpen() {
    try { return new Set(JSON.parse(localStorage.getItem(this._openKey) || '[]')); } catch { return new Set(); }
  }
  _toggleFold(section) {
    if (!FOLDABLE.includes(section)) return;
    if (!this._open.delete(section)) this._open.add(section);
    try { localStorage.setItem(this._openKey, JSON.stringify([...this._open])); } catch { /* this browser keeps no state */ }
    haptic('selection');
    this._render();
  }
  // Sections that say nothing in the charger's state leave; the rest keep their order.
  // Only on a card with Status, which says why, and unless `adapt: false`.
  _hidden(section) {
    if (section === 'status' || this._config.adapt === false || !this._ids?.state || !this._config.sections.includes('status')) return false;
    if (!this._online) return section !== 'session' || this._num('last_session_energy') === null;
    if (!this._unplugged && this._statusView().cls !== 'paused') return false;
    // A plugged-in car at its Target SOC keeps the battery and the editable goal, without claiming who stopped it.
    if (section === 'advanced_info' && !this._unplugged && this._advanced && this._socColor === 'reached'
        && this._num('target_soc') >= SOC_LIMIT_MIN_TARGET && this._state('limit_soc_enabled')?.state === 'on'
        && !this._limitOn('limit_disable_all')) return false;
    return section === 'advanced_info' || section === 'basic_info';
  }
  // Since when the status row's run has lasted, where the charger itself does not say: offline (the
  // first unavailable reading after the last real one) or Stop on (its first On after the last Off).
  // From the recorder, so a Home Assistant restart (a fresh state with a new last_changed) does not
  // move it. Asked once per run; null when the recorder does not know.
  get _run() {
    const status = this._state('state');
    if (!this._ids?.state || !status) return null;
    if (!this._online) return {kind: 'offline', id: this._ids.state, entity: status, inRun: (v) => v === 'unknown' || v === 'unavailable' ? true : typeof v === 'string' ? false : null};
    const stop = this._state('stop_charging');
    if (stop?.state === 'on') return {kind: 'stop', id: this._ids.stop_charging, entity: stop, inRun: (v) => v === 'on' ? true : v === 'off' ? false : null};
    return null;
  }
  get _runKey() {
    const run = this._run;
    return run ? `${run.kind}|${run.id}|${run.entity.last_changed ?? ''}` : null;
  }
  _runSince(kind) { return this._runAt?.kind === kind ? this._runAt.at : null; }
  async _fetchRunSince() {
    const run = this._run, key = this._runKey, generation = this._generation;
    this._runKeyAsked = key;
    this._runAt = null;
    let at = null;
    try {
      const result = await this._hass.callWS({type: 'history/history_during_period', entity_ids: [run.id],
        start_time: new Date(Date.now() - RUN_LOOKBACK_MS).toISOString(), minimal_response: true, no_attributes: true, significant_changes_only: false});
      const rows = Array.isArray(result?.[run.id]) ? result[run.id] : [];
      let out = false, last = null;
      for (const row of rows) {
        const inRun = run.inRun(row?.s ?? row?.state);
        const when = Number.isFinite(row?.lc) ? row.lc * 1000 : Number.isFinite(row?.lu) ? row.lu * 1000 : Date.parse(row?.last_changed);
        if (inRun === true) { if (out && at === null && Number.isFinite(when)) at = when; }
        else if (inRun === false) { out = true; at = null; }
        if (inRun !== null) last = inRun;
      }
      // The recorder has not stored the change yet: the run began when the entity changed.
      if (last === false) at = Date.parse(run.entity.last_changed);
    } catch { at = null; }
    if (generation !== this._generation || this._runKeyAsked !== key) return;
    this._runAt = Number.isFinite(at) && at <= Date.now() + 60000 ? {kind: run.kind, at: new Date(at)} : null;
    this._lastSignature = this._lastRefs = null;
    if (this._hass) this.hass = this._hass;
  }
  _section(section) {
    const size = this._config.size?.[section];
    if (!FOLDABLE.includes(section) || (size ? size !== 'small' : !this._folding)) {
      const html = this[`_${section}Section`]();
      const reported = size === 'large' && section === 'session' ? liveSessionReported((key) => this._state(key)) : undefined;
      return size === 'large' && largeFits(this._config, section, reported) ? this._large(html) : html;
    }
    const open = this._open.has(section) || (section === 'history' && !!this._resetAsk);
    // Limits and Adaptive already have a head row: it is the fold's head too.
    if (section === 'limits' || section === 'adaptive') return this[`_${section}Section`]({open});
    const html = this[`_${section}Section`]();
    if (!html.trimStart().startsWith('<section')) return html;
    const {label, icon, cls, sum, sumCls, sumTitle, flag = ''} = this._foldInfo(section);
    if (open) {
      return html.replace(/<section[^>]*>/, (tag) => `${tag}<button class="fold-head" data-fold="${section}" aria-expanded="true"><ha-icon icon="${icon}"></ha-icon><span class="label">${label}</span><ha-icon class="fold-chev" icon="mdi:chevron-up"></ha-icon></button>`);
    }
    return `<section class="${['sl fold', `fold-${section}`, cls, this._online ? '' : 'off'].filter(Boolean).join(' ')}" aria-label="${label}">
      <button class="fold-btn" data-fold="${section}" aria-expanded="false"><ha-icon icon="${icon}"></ha-icon><span class="label">${label}</span>${flag}<span class="${['fold-sum', sumCls].filter(Boolean).join(' ')}"${sumTitle ? ` title="${sumTitle}"` : ''} data-fit="13">${sum}</span><ha-icon class="fold-chev" icon="mdi:chevron-down"></ha-icon></button>
    </section>`;
  }
  // Large: the same section, its fitted values started bigger (the fit still shrinks what clips).
  // A tile's sub-line only grows a little: it already wraps on a narrow card.
  _large(html) {
    if (!html.trimStart().startsWith('<section')) return html;
    return html.replace(/<section class="([^"]*)"/, '<section class="$1 big"')
      .replace(/(class="([^"]*)" )?data-fit="([\d.]+)"/g, (_, head, cls, px) => {
        const scale = (cls ?? '').split(' ').includes('tile-sub') ? LARGE_SUB_SCALE : LARGE_SCALE;
        return `${head ?? ''}data-fit="${Math.round(Number(px) * scale)}"`;
      });
  }
  _foldTitle(section, inner, open, cls = '') {
    return `<button class="${['fold-title', cls].filter(Boolean).join(' ')}" data-fold="${section}" aria-expanded="${open}">${inner}</button>`;
  }
  // The chevron ends the head row, after the head's own controls (Disable all, the mode list).
  _foldChev(section, open) {
    return `<button class="fold-chev-btn" data-fold="${section}" aria-expanded="${open}"><ha-icon class="fold-chev" icon="mdi:chevron-${open ? 'up' : 'down'}"></ha-icon></button>`;
  }
  // What a folded section says in its one line.
  _foldInfo(section) {
    const t = this._t, sep = '<i class="info-sep">·</i>';
    const pc = (key) => { const v = this._num(key); return v === null ? '—' : `${Number(v.toFixed(1))}<small>%</small>`; };
    if (section === 'advanced_controls') {
      const cap = this._num('battery_capacity');
      return {label: t.socSettings, icon: 'mdi:tune-variant', cls: `soc-${this._socColor}`,
        sum: `${pc('initial_soc')} → ${pc('target_soc')}${sep}${cap === null ? '—' : this._int(cap)}<small>kWh</small>${sep}${t.loss} ${pc('soc_correction')}`};
    }
    if (section === 'schedules') {
      const ignored = this._schedulesIgnored;
      const rows = this._schedulesShown().map((n) => {
        const key = `schedule_${n}_enabled`, enabled = this._limitOn(key);
        if (!enabled && this._assumedUnknown(key)) return `${n} —`;
        const start = this._timeShown(`schedule_${n}_start`), stop = this._timeShown(`schedule_${n}_stop`);
        if (!enabled || !start || !stop) return `${n} ${t.off}`;
        return ignored ? `<s>${n} ${start}→${stop}</s>` : `${n} ${start}→${stop}`;
      });
      if (ignored) return {label: t.schedules, icon: 'mdi:calendar-clock', cls: '', sumCls: 'overridden', sumTitle: this._overrideText('schedules'), flag: this._overrideFlag('schedules'), sum: rows.join(sep)};
      return {label: t.schedules, icon: 'mdi:calendar-clock', cls: '', sum: rows.join(sep)};
    }
    const total = this._online ? this._num('total_energy') : null;
    const names = this._monthNames('short'), shown = this._month?.cur != null ? [names[0], this._month.cur] : [names[1], this._month?.prev];
    const month = this._shows('history', 'month') && shown[1] != null ? `${shown[0]} ${this._kwh(shown[1])}` : '';
    return {label: t.counters, icon: 'mdi:counter', cls: '', sum: [month, total === null ? '' : `${t.total} ${this._kwh(total)}`].filter(Boolean).join(sep)};
  }
  _kwh(v) { return `${this._int(v)}<small>kWh</small>`; }
  // ---- Session: unplugged, the charger still reports the last charge as "the session". ----
  // The car_connected sensor when it exists, otherwise Standby (the state with no car).
  get _unplugged() {
    const car = this._state('car_connected')?.state;
    if (car === 'on' || car === 'off') return car === 'off';
    return this._state('state')?.state === 'Standby';
  }
  // REVE records the lowest and highest mains voltage of a session: one tile, "221–231 V",
  // that opens the minimum (the maximum when only that is known); null without either.
  _voltRange(lowKey, highKey) {
    const [low, high] = [lowKey, highKey].map((key) => (this._ids?.[key] ? this._num(key) : null));
    const volts = [low, high].filter((v) => v !== null).map((v) => Math.round(v));
    if (!volts.length) return null;
    return {key: low !== null ? lowKey : highKey, range: volts.length === 2 && volts[0] !== volts[1] ? `${volts[0]}–${volts[1]}` : String(volts[0])};
  }
  // A whole-degree temperature tile, or '' when unknown or hidden.
  _tempItem(key, title, fit) {
    const v = this._ids?.[key] && this._shows('session', 'temp') ? this._num(key) : null;
    return v === null ? '' : this._infoItem(key, 'mdi:thermometer-high', `${Math.round(v)}<small>°C</small>`, '', title, fit);
  }
  _lastSession() {
    const t = this._t;
    const e = this._ids.last_session_energy ? this._num('last_session_energy') : null;
    if (e === null) return null;
    const c = this._num('last_session_cost'), s = secondsOf(this._num('last_session_duration'), this._state('last_session_duration'));
    const at = this._state('last_session_energy')?.attributes?.finished_at;
    const when = at && !Number.isNaN(Date.parse(at)) ? this._stamp(new Date(at)).text : '';
    const shows = (item) => this._shows('session', item);
    const volts = this._voltRange('last_session_min_voltage', 'last_session_max_voltage');
    const items = [
      shows('energy') ? this._infoItem('last_session_energy', 'mdi:lightning-bolt', `${this._int(e)}<small>kWh</small>`, '', t.lastSession, LAST_SESSION_FIT) : '',
      this._ids.last_session_cost && shows('cost') ? this._infoItem('last_session_cost', 'mdi:cash', c === null ? '—' : money(this._int(c), this._state('last_session_cost')?.attributes?.unit_of_measurement), '', t.lastSession, LAST_SESSION_FIT) : '',
      this._ids.last_session_duration && shows('time') ? this._infoItem('last_session_duration', 'mdi:timer-outline', s === null ? '—' : t.sessionDuration(hms(s)), '', t.lastSession, LAST_SESSION_FIT) : '',
      volts && shows('voltage') ? this._infoItem(volts.key, 'mdi:sine-wave', `${volts.range}<small>V</small>`, '', t.lastSessionVoltage, LAST_SESSION_FIT) : '',
      this._tempItem('last_session_max_box_temperature', t.lastSessionMaxTemp, LAST_SESSION_FIT),
    ].join('');
    return `<section class="sl session last" aria-label="${t.lastSession}">
      <ha-icon icon="mdi:history"></ha-icon><span class="label session-label">${t.lastSession}${when ? `<small>${when}</small>` : ''}</span><div class="info-row session-row">${items}</div>
    </section>`;
  }
  // ---- Status while charging: why it is slower than set, or the power and current (and finish when nothing else shows it). ----
  _chargingNote() {
    const t = this._t;
    const actual = this._num('current'), set = this._num('charging_current');
    if (actual !== null && set !== null && set - actual >= SLOW_GAP_A) return `${t.of(amps(actual), amps(set))} · ${this._slowReason(actual, set)}`;
    const w = this._num('power');
    const finish = this._advanced && this._config.sections.includes('advanced_info') ? null : this._finishHM();
    // Power and current repeat the Meter section; status.power hides them here.
    const meter = this._shows('status', 'power');
    return [meter && w !== null ? `${(w / 1000).toFixed(1)} kW` : '', meter && actual !== null ? `${amps(actual)} A` : '', finish ? `${t.until} ${finish}` : ''].filter(Boolean).join(' · ');
  }
  _slowReason(actual, set) {
    const t = this._t, mode = this._state('adaptive_mode')?.state;
    const holds = (limit) => limit !== null && limit <= set - SLOW_GAP_A && actual <= limit + 0.5;
    if (mode && !['Off', 'unknown', 'unavailable'].includes(mode) && holds(this._num('adaptive_current_limit'))) return t.slowAdaptive;
    for (const n of [1, 2]) {
      if (this._scheduleNow(n) && this._limitOn(`schedule_${n}_current_limit_enabled`) && holds(this._num(`schedule_${n}_current_limit`))) return t.slowSchedule(n);
    }
    return t.slowCar;
  }
  _finishHM() {
    if (!this._charging || !duration(this._state('time_to_target_soc')?.state)) return null;
    const raw = this._state('charging_finish_time')?.state;
    return raw && !Number.isNaN(Date.parse(raw)) ? this._finishLabel(new Date(raw), true) : null;
  }
  // A fault's own reading and what to do, e.g. "plug 86° · limit 80° · wait for it to cool".
  _faultDetail(code) {
    const f = FAULTS[code];
    if (!f) return '';
    // REVE's leakage reading is the slow estimate, not what tripped: it names none.
    const named = f.key && this._ids?.[f.key] && !(f.key === 'leakage_current' && this._isReveFirmware);
    const t = this._t, v = named ? this._num(f.key) : null;
    const reading = v === null ? '' : `${t.faultLabels[f.key]} ${f.key === 'current' ? amps(v) : Math.round(v)}${f.unit}${f.limit ? ` · ${t.faultLimit} ${f.limit}${f.unit}` : ''}`;
    return [reading, t.faultHints[f.hint]].filter(Boolean).join(' · ');
  }
  // ---- Battery: plugged in and waiting, how far the next schedule gets it — energy and percent, never a time. ----
  _plan() {
    // Only while the car waits for its charge: a fault, a pause or a finished charge has nothing to plan.
    if (!this._advanced || !this._online || this._unplugged || this._state('state')?.state !== 'Connected' || this._ignoring) return null;
    const need = this._num('energy_to_target_soc'), soc = this._num('soc_percent');
    const target = this._num('target_soc'), capacity = this._num('battery_capacity');
    const loss = this._num('soc_correction') ?? 0;
    if ([need, soc, target, capacity].includes(null) || need <= 0 || soc >= target || capacity <= 0) return null;
    const n = this._nextSchedule();
    const span = n && this._scheduleSpan(n), start = span?.start, stop = span?.stop;
    let current = this._num('charging_current');
    if (!start || !stop || current === null) return null;
    const mins = (minutesOf(stop) - minutesOf(start) + 1440) % 1440;
    if (!mins) return null;
    const capA = n <= 2 ? this._num(`schedule_${n}_current_limit`) : this._reveSchedules[n - 1].current_limit;
    if (Number.isFinite(capA) && (n > 2 || this._limitOn(`schedule_${n}_current_limit_enabled`))) current = Math.min(current, capA);
    const volts = this._num('voltage') ?? 230, phases = this._ids.current_phase_3 ? 3 : 1;
    let kwh = current * volts * phases / 1000 * mins / 60;
    const capE = n <= 2 ? this._num(`schedule_${n}_energy_limit`) : null;
    if (capE !== null && capE > 0 && this._limitOn(`schedule_${n}_energy_limit_enabled`)) kwh = Math.min(kwh, capE);
    return kwh >= need ? {n, target} : {n, kwh, soc: Math.min(100, soc + kwh * (1 - loss / 100) / capacity * 100)};
  }
  _planLine() {
    const p = this._plan();
    if (!p) return '';
    const t = this._t, pc = (v) => `${Math.round(v)}<small>%</small>`;
    const text = p.kwh === undefined ? `${t.planEnough(p.n)} ${pc(p.target)}`
      : `${t.planUpTo(p.n)} ≈${this._int(p.kwh)}<small>kWh</small> → ≈${pc(p.soc)}`;
    return `<div class="soc-plan" title="${t.planTitle}"><ha-icon icon="mdi:calendar-clock"></ha-icon><span>${text}</span></div>`;
  }
  // ---- Clock: whole hours of drift mean a wrong time zone (the Repairs notice says the same); Sync only sets UTC. ----
  _zoneFix(zone, drift, options) {
    if (drift === null) return null;
    const hours = Math.round(drift / 3600);
    if (!hours || Math.abs(drift - hours * 3600) > TZ_MATCH_TOLERANCE_S) return null;
    const n = Number(zone) - hours;
    // The charger's clock is UTC plus its zone: a zone other than Home Assistant's would only
    // hide hours its UTC clock is off, which Sync Time fixes.
    const ha = this._haOffsetHours();
    if (ha !== null && n !== ha) return null;
    // A fractional zone of Home Assistant (+05:30) has no whole-hour option to offer.
    if (this._haZoneFractional()) return null;
    const option = n === 0 ? '0' : n > 0 ? `+${n}` : String(n);
    return Number.isFinite(n) && options.includes(option) ? option : null;
  }
  // Home Assistant's UTC offset now in whole hours; null when unknown or not whole.
  _haOffsetHours() {
    const minutes = this._haOffsetMinutes();
    return minutes !== null && minutes % 60 === 0 ? minutes / 60 : null;
  }
  // Whether Home Assistant's zone is a fractional one (+05:30): the integration cannot follow or be set to it.
  _haZoneFractional() {
    const minutes = this._haOffsetMinutes();
    return minutes !== null && minutes % 60 !== 0;
  }
  _haOffsetMinutes() {
    const tz = this._hass?.config?.time_zone;
    if (!tz) return null;
    try {
      const now = new Date(Math.floor(Date.now() / 60000) * 60000);
      const p = {};
      for (const {type, value} of new Intl.DateTimeFormat('en-US', {timeZone: tz, hourCycle: 'h23', year: 'numeric', month: 'numeric', day: 'numeric', hour: 'numeric', minute: 'numeric'}).formatToParts(now)) p[type] = Number(value);
      const minutes = (Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute) - now.getTime()) / 60000;
      return Number.isInteger(minutes) ? minutes : null;
    } catch { return null; }
  }
  // ---- Counters: this month's and last month's energy from Home Assistant's long-term statistics. ----
  get _wantsMonth() { return !!this._ids?.total_energy && this._config.sections.includes('history') && this._shows('history', 'month'); }
  async _fetchMonth() {
    const id = this._ids?.total_energy, generation = this._generation;
    if (!id || typeof this._hass?.callWS !== 'function') return;
    this._monthAt = Date.now();
    this._monthBusy = true;
    const key = this._monthKey();
    // An answer for a charger or entity the card no longer shows is dropped. A renamed total
    // (same card configuration) is asked for again on the next update.
    const current = () => {
      if (generation === this._generation && this._ids?.total_energy === id) return true;
      if (generation === this._generation) { this._monthBusy = false; this._monthAt = 0; }
      return false;
    };
    const ask = (offset) => this._hass.callWS({type: 'recorder/statistic_during_period', statistic_id: id,
      calendar: offset ? {period: 'month', offset} : {period: 'month'}, types: ['change'], units: {energy: 'kWh'}});
    const change = (r) => Number.isFinite(r?.change) ? r.change : null;
    try {
      const [cur, prev] = await Promise.all([ask(0), ask(-1)]);
      if (!current()) return;
      this._month = {cur: change(cur), prev: change(prev), key};
    } catch {
      if (!current()) return;
      this._month = null;
    }
    this._monthBusy = false;
    this._lastSignature = this._lastRefs = null;
    if (this._hass) this.hass = this._hass;
  }
  // This month's and last month's names, in Home Assistant's zone and the card's language;
  // 'short' for a folded one-line summary, where the full name clips on a phone.
  // The calendar month now, in Home Assistant's zone, as "YYYY-M".
  _monthKey() {
    const tz = this._hass?.config?.time_zone;
    try {
      const parts = new Intl.DateTimeFormat('en-CA', {year: 'numeric', month: 'numeric', ...(tz ? {timeZone: tz} : {})}).formatToParts(new Date());
      return `${parts.find((p) => p.type === 'year').value}-${Number(parts.find((p) => p.type === 'month').value)}`;
    } catch {
      return '';
    }
  }
  // Named for the month the numbers were taken for, not the clock of the moment they are drawn.
  _monthNames(style = 'long') {
    try {
      const [y, m] = (this._month?.key || this._monthKey()).split('-').map(Number);
      const locale = langOf(this._config, this._hass) === 'uk' ? 'uk' : 'en-GB';
      const name = (yy, mm) => new Intl.DateTimeFormat(locale, {month: style, timeZone: 'UTC'}).format(new Date(Date.UTC(yy, mm - 1, 15)));
      const cap = (x) => x.charAt(0).toUpperCase() + x.slice(1);
      return [cap(name(y, m)), cap(name(m === 1 ? y - 1 : y, m === 1 ? 12 : m - 1))];
    } catch {
      return ['', ''];
    }
  }
  _monthLine() {
    const m = this._month;
    // A new month has no statistics for its first hours: last month is still worth showing then.
    if (!this._ids?.total_energy || !this._shows('history', 'month') || (m?.cur == null && m?.prev == null)) return '';
    const t = this._t, [cur, prev] = this._monthNames();
    return `<button class="hist-month" data-more-info="total_energy" title="${t.monthTitle}"><ha-icon icon="mdi:calendar-month"></ha-icon>${m.cur == null ? '' : `<span class="hist-month-cur">${cur} <b>${this._kwh(m.cur)}</b></span>`}${m.prev == null ? '' : `<span class="hist-month-prev">${prev} ${this._kwh(m.prev)}</span>`}</button>`;
  }
  _render() {
    if (!this.shadowRoot || !this._hass) return;
    const focus = this.shadowRoot.activeElement;
    const selector = this._guardAsk ? '[data-guard-confirm]' : this._editingLimit ? `[data-limit-edit="${this._editingLimit}"]${this._editingScope ? `[data-limit-scope="${this._editingScope}"]` : ''}`
      : this._editingTime ? `[data-time-edit="${this._editingTime}"]`
      : focus?.dataset?.slide ? 'input'
      : focus?.hasAttribute('data-confirm') ? '[data-confirm]'
      : null;
    const body = !this._resolved ? `<div class="message">${this._t.loading}</div>`
      : this._controlFeedback() + this._alertStrip() + this._config.sections.filter((section) => !this._hidden(section)).map((section) => this._section(section)).join('');
    // The charger's state colours the card itself (glow, status badge); charging adds the
    // old card's slow pulse. A data attribute, not a class: alert tints stay section-scoped.
    const mood = this._resolved && this._ids?.state ? this._statusView().cls : 'idle';
    const light = this._hass.themes?.darkMode === false;
    const modern = this._config.look === 'modern';
    // Keep the ha-card and swap only what is inside it: a freshly created ha-card renders its
    // slot a frame later, the card is 0 px tall for that frame, and the page scrolls to the top.
    const haCard = this.shadowRoot.querySelector?.('ha-card');
    if (haCard) {
      haCard.setAttribute('data-state', mood);
      if (light) haCard.setAttribute('data-theme', 'light'); else haCard.removeAttribute('data-theme');
      if (modern) haCard.setAttribute('data-look', 'modern'); else haCard.removeAttribute('data-look');
      this._patch(haCard, body);
    } else {
      this.shadowRoot.innerHTML = `<style>${MODULAR_STYLE}${MODERN_RULES}</style><ha-card data-state="${mood}"${light ? ' data-theme="light"' : ''}${modern ? ' data-look="modern"' : ''}>${body}</ha-card>`;
      this._parts = null;
    }
    // The browser's top layer puts the question above every dashboard card: a fixed bar
    // still sits inside this card's stacking context, under the card below, which took the taps.
    const ask = this._guardAsk ? this.shadowRoot.querySelector('.guard-ask') : null;
    if (ask?.showPopover && !ask.matches(':popover-open')) try { ask.showPopover(); } catch { /* not in the document yet: the fixed bar stays */ }
    this._fitLimitValues();
    // A synchronous read right after a full innerHTML replacement can land before
    // the nested CSS Grid has finished sizing (observed live: a widened reading
    // measured as fitting when it hadn't), so re-check once the browser has
    // actually painted a layout for the new DOM.
    if (typeof requestAnimationFrame === 'function') requestAnimationFrame(() => this._fitLimitValues());
    const el = selector ? this.shadowRoot.querySelector(selector) : null;
    if (el) { el.focus({preventScroll: true}); if (typeof el.select === 'function') el.select(); }
    // A tap on a schedule time opens the native picker straight away (still inside the tap).
    if (el && this._editingTime) try { el.showPicker?.(); } catch { /* not allowed here: the focused input is enough */ }
  }
  // Replace only the sections whose markup changed: a tap on a section that did not change
  // lands on the button it was aimed at, and focus and scroll stay. Each part is compared with
  // the markup it was last drawn from, not with the live node, which fitting has restyled.
  // A part whose form control the user has moved is redrawn anyway, so a refused change never
  // leaves its value showing.
  _patch(haCard, body) {
    if (typeof document === 'undefined') { haCard.innerHTML = body; this._parts = null; return; }
    const template = document.createElement('template');
    template.innerHTML = body;
    const next = [...template.content.childNodes].filter((node) => node.nodeType === 1 || node.textContent.trim());
    const html = next.map((node) => node.outerHTML ?? node.textContent);
    const prev = [...haCard.childNodes];
    if (!this._parts || this._parts.length !== next.length || prev.length !== next.length) {
      haCard.replaceChildren(...next);
    } else {
      next.forEach((node, i) => { if (html[i] !== this._parts[i] || moved(prev[i])) prev[i].replaceWith(node); });
    }
    this._parts = html;
  }
  // Values share one column width across four tiles: shrink each reading only as
  // far as its own text needs, so a normal 85% stays big while a 1440-minute
  // ceiling still fits without clipping.
  _fitLimitValues() {
    if (typeof this.shadowRoot?.querySelectorAll !== 'function') return;
    // scrollWidth/clientWidth are integers: a fraction of a pixel can still
    // trigger an ellipsis while both read the same. Measure the text's real
    // bounds too, so Large's longer translated captions fit completely.
    const range = typeof document !== 'undefined' && document.createRange?.();
    const overflows = (el) => {
      if (el.scrollWidth > el.clientWidth) return true;
      if (!range) return false;
      range.selectNodeContents(el);
      return range.getBoundingClientRect().width > el.getBoundingClientRect().width + 0.01;
    };
    const modern = this._config?.look === 'modern';
    const fit = (el) => {
      const lead = modern && el.matches?.('.soc-tile .tile-big b') ? MODERN_LEAD_SCALE : 1;
      let size = Math.max(11, Math.round((Number(el.dataset.fit) || 18) * lead));
      el.style.fontSize = `${size}px`;
      while (size > 11 && overflows(el)) {
        size = Math.max(11, size - 1);
        el.style.fontSize = `${size}px`;
      }
    };
    const sessionRows = [...this.shadowRoot.querySelectorAll('.session-row')];
    for (const row of sessionRows) row.parentElement?.classList.remove('session-wrap');
    for (const el of this.shadowRoot.querySelectorAll('[data-fit]')) {
      // A word beside the numbers ("to go") leaves when even the smallest size has no room for it.
      const note = el.querySelector('.tile-note');
      if (note) note.hidden = false;
      fit(el);
      if (note && overflows(el)) {
        note.hidden = true;
        fit(el);
      }
    }
    // Session figures share one size, including the last session's voltage range.
    for (const row of sessionRows) {
      const values = [...row.querySelectorAll('.info-value[data-fit]')];
      if (row.parentElement?.classList?.contains?.('last')) {
        // Between separators the figures do not shrink one by one: the row is fitted as a whole.
        const start = Math.max(11, Math.min(...values.map((el) => Number(el.dataset.fit) || LAST_SESSION_FIT)));
        const fitRow = () => {
          let size = start;
          const setSize = () => { for (const el of values) el.style.fontSize = `${size}px`; };
          setSize();
          while (size > 11 && row.scrollWidth > row.clientWidth) { size -= 1; setSize(); }
        };
        fitRow();
        if (row.scrollWidth > row.clientWidth) {
          // Too narrow even at the smallest size: the figures take their own line, fitted afresh.
          row.parentElement.classList.add('session-wrap');
          fitRow();
        }
        continue;
      }
      const shareSize = () => {
        const size = Math.min(...values.map((el) => parseFloat(el.style.fontSize) || Infinity));
        if (Number.isFinite(size)) for (const el of values) el.style.fontSize = `${size}px`;
      };
      shareSize();
      if (values.some(overflows)) {
        row.parentElement?.classList.add('session-wrap');
        for (const el of values) fit(el);
        shareSize();
      }
    }
    // A full safety row first drops its section label, then the socket item's icon
    // (its "16A" stays), then a pixel of value size; re-measured from the full row each time.
    for (const row of this.shadowRoot.querySelectorAll('.safety-row')) {
      const section = row.parentElement;
      if (!section?.classList) continue;
      section.classList.remove('safety-tight', 'safety-tighter', 'safety-tightest');
      for (const step of ['safety-tight', 'safety-tighter', 'safety-tightest']) {
        if (row.scrollWidth <= row.clientWidth) break;
        section.classList.add(step);
      }
    }
    // A native select is as wide as its longest option ("Auto: follow Home Assistant") whatever it
    // shows: size it to the text it shows (the list still opens full width), and never squeeze it.
    // The room beyond the text (padding, border, this platform's arrow) is what the select adds to
    // its longest option, measured in a hidden sizer with the select's font.
    for (const select of this.shadowRoot.querySelectorAll('.time-zone')) {
      const options = [...(select.options ?? [])].map((option) => option.textContent);
      const text = options[select.selectedIndex];
      const sizer = select.parentElement?.querySelector?.('.time-zone-sizer');
      if (!text || !sizer) continue;
      // Layout widths, not rendered ones: a dashboard may scale the card with a transform.
      // Both are whole pixels, so 2 px covers the rounding.
      const textWidth = (value) => { sizer.textContent = value; return sizer.offsetWidth; };
      select.style.width = '';
      const chrome = select.offsetWidth - Math.max(...options.map(textWidth));
      select.style.width = `${textWidth(text) + chrome + 2}px`;
    }
    // A full time row then drops the zone's icon, the section label, the Sync text (its icon
    // stays; a time zone fix keeps its text) and last the clock and fix icons; re-measured from
    // the full row each time.
    for (const row of this.shadowRoot.querySelectorAll('.time-row')) {
      const section = row.parentElement;
      if (!section?.classList) continue;
      section.classList.remove('time-tight', 'time-tighter', 'time-tightest', 'time-narrowest');
      for (const step of ['time-tight', 'time-tighter', 'time-tightest', 'time-narrowest']) {
        if (row.scrollWidth <= row.clientWidth) break;
        section.classList.add(step);
      }
    }
    // Both schedule rows read as one table: they share the smaller of their two sizes.
    const windows = [...this.shadowRoot.querySelectorAll('.sched-window')];
    const min = Math.min(...windows.map((el) => parseFloat(el.style.fontSize) || Infinity));
    if (Number.isFinite(min)) for (const el of windows) el.style.fontSize = `${min}px`;
    // A status note cut short beside the state takes its own line, as a fault's does;
    // measured on one line each time, so a wider card brings it back.
    const status = this.shadowRoot.querySelector('.sl.status');
    if (status) {
      status.classList.remove('status-wrap');
      const note = status.querySelector('.status-note');
      if (note && overflows(note)) status.classList.add('status-wrap');
    }
  }
}

const MODULAR_STYLE = `
:host{display:block}
ha-card{box-sizing:border-box;display:flex;flex-direction:column;gap:1px;padding:2px 4px 1px;border-radius:14px;overflow:hidden;line-height:1.2}
.guard-ask{position:fixed;inset:auto 12px calc(12px + env(safe-area-inset-bottom));z-index:10;box-sizing:border-box;width:auto;height:auto;max-width:480px;margin:0 auto;overflow:visible;color:var(--primary-text-color);display:flex;flex-wrap:wrap;gap:6px;align-items:center;padding:12px;border:1px solid #f39c12;border-radius:10px;background:var(--ha-card-background,var(--card-background-color,#1c1c1c));box-shadow:0 4px 12px #0006}.guard-ask span{flex:1 1 180px}.guard-ask button{min-height:32px;cursor:pointer}
.sl{box-sizing:border-box;display:flex;align-items:center;gap:6px;min-width:0;padding:1px 8px;border:1px solid rgba(127,127,127,.16);border-radius:10px;background:rgba(127,127,127,.05)}
ha-icon{--mdc-icon-size:16px;color:var(--secondary-text-color);flex:none}
.label{font-size:13px;font-weight:600;white-space:nowrap;color:var(--primary-text-color)}
.rw{position:relative;flex:1;display:flex;align-items:center;min-width:0}
input[type=range]{appearance:none;-webkit-appearance:none;width:100%;min-width:0;height:26px;margin:0;background:transparent;cursor:pointer}
input::-webkit-slider-runnable-track{height:4px;border-radius:4px;background:#3498db}
input::-moz-range-track{height:4px;border-radius:4px;background:#3498db}
input::-webkit-slider-thumb{appearance:none;-webkit-appearance:none;width:14px;height:14px;margin-top:-5px;border-radius:50%;background:#3498db;border:1px solid #3498db}
input::-moz-range-thumb{width:12px;height:12px;border-radius:50%;background:#3498db;border:1px solid #3498db}
input:disabled{cursor:not-allowed;opacity:.45}
.readout{display:flex;flex-direction:column;align-items:flex-end;justify-content:center;flex:none;min-width:34px;gap:0;font-variant-numeric:tabular-nums}
.sv{font-size:15px;font-weight:600;line-height:17px;white-space:nowrap;color:var(--primary-text-color)}
.ok{box-sizing:border-box;display:flex;align-items:center;gap:2px;border:1px solid #f39c12;border-radius:6px;padding:0 3px;background:#f39c1233;font-family:inherit;cursor:pointer;touch-action:manipulation;position:relative}
.ok::after{content:'';position:absolute;inset:-7px -3px}
.ok ha-icon{--mdc-icon-size:14px;color:#f39c12}
.ask{border-color:#f39c1299;background:#f39c1219}.ask .label{color:#f39c12}.off{opacity:.55}
.markers{position:absolute;inset:0;z-index:1;pointer-events:none}
.mk{position:absolute;top:4px;width:3px;height:18px;border-radius:2px;background:#f39c12;box-shadow:0 0 0 1px #332000,0 0 4px #f39c1280;transform:translateX(-50%)}
input:focus-visible,button:focus-visible{outline:2px solid var(--primary-color,#3498db);outline-offset:2px}
.message,.error{font-size:12px;padding:2px 8px;color:var(--secondary-text-color)}.error{color:var(--error-color,#e74c3c)}
.cmd-error{display:block;width:100%;margin:0;border:0;background:transparent;font-family:inherit;text-align:left;color:var(--error-color,#e74c3c);cursor:pointer}
.limits{box-sizing:border-box;display:flex;flex-direction:column;gap:1px;min-width:0;padding:2px 2px 0;border:1px solid rgba(127,127,127,.16);border-radius:10px;background:rgba(127,127,127,.04)}
.limits-head{display:flex;align-items:center;justify-content:space-between;min-height:16px;padding:0 3px;gap:6px}
.limits-head>span{display:flex;align-items:center;gap:5px;font-size:13px}.limits-head>span ha-icon{color:var(--primary-color,#3498db)}
.disable-all,.limit-toggle,.limit-value button{box-sizing:border-box;border:0;font-family:inherit;color:inherit;cursor:pointer;touch-action:manipulation}
.disable-all{display:flex;align-items:center;gap:4px;min-height:20px;padding:1px 6px;border:1px solid rgba(127,127,127,.25);border-radius:8px;background:rgba(127,127,127,.08);font-size:11px;font-weight:600}
.disable-all i,.limit-toggle i{width:7px;height:7px;border-radius:50%;background:var(--secondary-text-color);opacity:.45}
.disable-all.active{border-color:#f39c1299;background:#f39c1224;color:#f39c12}.disable-all.active i{background:#f39c12;opacity:1}
.limits-grid{display:grid;gap:1px;min-width:0}.limits-grid.four{grid-template-columns:repeat(4,minmax(0,1fr))}.limits-grid.three{grid-template-columns:repeat(3,minmax(0,1fr))}.limits-grid.two{grid-template-columns:repeat(2,minmax(0,1fr))}.limits-grid.one{grid-template-columns:minmax(0,1fr)}
.limit-tile{box-sizing:border-box;min-width:0;padding:1px 1px 0;border:1px solid rgba(127,127,127,.18);border-radius:8px;background:rgba(127,127,127,.06)}
.limit-tile.active{border-color:#2ecc7188;background:#2ecc7118}.limit-tile.active .limit-toggle{color:#2ecc71}.limit-tile.active .limit-toggle i{background:#2ecc71;opacity:1}
.limits-grid.suspended .limit-tile:not(.active){border-color:rgba(127,127,127,.18);background:rgba(127,127,127,.035)}.limits-grid.suspended .limit-tile.saved .limit-toggle i{background:#f39c12;opacity:.7}
.limit-toggle{display:flex;align-items:center;width:100%;min-width:0;height:14px;padding:0 2px;background:transparent;font-size:10px;font-weight:600;gap:2px}
.limit-toggle span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.limit-toggle i{margin-left:auto;flex:none;width:6px;height:6px}
.limit-value{display:grid;grid-template-columns:15px minmax(0,1fr) 15px;align-items:center;min-width:0;height:21px}
.limit-value>button[data-limit-step]{display:flex;align-items:center;justify-content:center;width:15px;height:100%;padding:0;background:transparent;border-radius:5px;font-size:16px;color:var(--secondary-text-color)}
.limit-value-btn{box-sizing:border-box;display:flex;align-items:center;justify-content:center;gap:1px;width:100%;height:100%;min-width:0;padding:0;margin:0;border:0;border-radius:6px;background:transparent;font-family:inherit;color:inherit;cursor:pointer;touch-action:manipulation}
.limit-value-btn:hover,.limit-value-btn:focus-visible{background:rgba(127,127,127,.14)}
.limit-value b{min-width:0;overflow:hidden;text-align:center;white-space:nowrap;font-size:18px;font-weight:700;line-height:1.1;font-variant-numeric:tabular-nums}.limit-value small{display:inline;margin:0 0 0 1px;font-size:.62em;line-height:1;font-weight:500;color:var(--secondary-text-color);white-space:nowrap}
.limit-edit-input{box-sizing:border-box;width:100%;height:100%;min-width:0;padding:0 2px;margin:0;border:1px solid var(--primary-color,#3498db);border-radius:5px;background:transparent;color:inherit;font-family:inherit;font-size:14px;font-weight:700;text-align:center;font-variant-numeric:tabular-nums;-moz-appearance:textfield}
.limit-edit-input::-webkit-outer-spin-button,.limit-edit-input::-webkit-inner-spin-button{-webkit-appearance:none;margin:0}
button:disabled{cursor:not-allowed;opacity:.4}.limits.off{opacity:.55}
.safety-row{display:flex;align-items:center;justify-content:space-between;gap:1px;flex:1;min-width:0;overflow:hidden}
.safety-item{display:flex;align-items:center;gap:1px;flex:none;white-space:nowrap;box-sizing:border-box;border:0;padding:0;margin:0;background:transparent;font-family:inherit;color:inherit;cursor:pointer;touch-action:manipulation;-webkit-tap-highlight-color:transparent}
.safety-item:hover,.safety-item:focus-visible{opacity:.8}
.safety-item ha-icon{--mdc-icon-size:14px;color:var(--secondary-text-color);margin-right:1px}
.safety-ground-icon{width:15.5px;height:15.5px;margin-right:1px;flex:none;fill:var(--secondary-text-color)}
.safety-ground{display:flex;cursor:pointer;touch-action:manipulation}
.safety-ground i{width:6px;height:6px;margin-left:1px;border-radius:50%;background:var(--secondary-text-color);opacity:.45}
.safety-ground i.good{background:#2ecc71;opacity:1}.safety-ground i.bad{background:#e74c3c;opacity:1}
.safety-value{white-space:nowrap;font-size:13px;font-weight:700;line-height:1.1;font-variant-numeric:tabular-nums;color:var(--primary-text-color)}
.safety-value small{margin-left:1px;font-size:.75em;font-weight:500;color:inherit}
.safety-value.good{color:#2ecc71}.safety-value.bad{color:#e74c3c}
.sl.safety.safety-good{background:rgba(46,204,113,.08);border-color:rgba(46,204,113,.35)}
.sl.safety.safety-bad{background:rgba(231,76,60,.16);border-color:rgba(231,76,60,.5)}
.sl.status{gap:4px;padding:1px 2px 1px 6px}.sl.status.off{opacity:1}
.status-main{display:flex;align-items:center;gap:5px;flex:1;min-width:0;overflow:hidden;height:24px;padding:0;margin:0;border:0;background:transparent;font-family:inherit;color:inherit;cursor:pointer;text-align:left;-webkit-tap-highlight-color:transparent}
.status-state{flex:0 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;font-size:13px;font-weight:600;white-space:nowrap;color:var(--primary-text-color)}
.status-state.charging{color:#2ecc71}.status-state.paused{color:#f39c12}.status-state.fault{color:#e74c3c}.status-state.offline{color:var(--secondary-text-color)}
.status-note{flex:0 1000 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:11px;color:var(--secondary-text-color)}
.sl.status.status-alert-fault{background:rgba(231,76,60,.16);border-color:rgba(231,76,60,.5)}
.sl.status.status-alert-offline{background:rgba(127,127,127,.12);border-color:rgba(127,127,127,.4)}
ha-card{container-type:inline-size}
.info-row{display:flex;align-items:center;justify-content:space-between;gap:6px;flex:1;min-width:0}
.info-item{display:flex;flex:none;align-items:center;gap:3px;min-width:0;height:24px;padding:0;margin:0;border:0;background:transparent;font-family:inherit;color:inherit;cursor:pointer;white-space:nowrap;touch-action:manipulation;-webkit-tap-highlight-color:transparent}
.info-item.grow{flex:0 1 auto}.info-item:hover,.info-item:focus-visible{opacity:.8}
.info-item ha-icon{--mdc-icon-size:15px}
.info-value{min-width:0;overflow:hidden;text-overflow:ellipsis;font-size:15px;font-weight:600;font-variant-numeric:tabular-nums;color:var(--primary-text-color)}
.info-value small{font-size:.7em;font-weight:500;color:var(--secondary-text-color)}
.info-sep{font-style:normal;margin:0 2px;color:var(--secondary-text-color)}
.limits.controls{padding-top:1px}.limits.controls .limit-toggle{cursor:default;color:var(--secondary-text-color)}
.limit-value.readonly{grid-template-columns:minmax(0,1fr)}.limit-value.readonly b{color:var(--secondary-text-color)}

.adaptive-mode{box-sizing:border-box;height:22px;min-width:0;padding:0 4px;border:1px solid rgba(127,127,127,.3);border-radius:8px;background:rgba(127,127,127,.08);color:var(--primary-text-color);font-family:inherit;font-size:13px;font-weight:600;cursor:pointer}
.adaptive-mode option{color:#000}
.adaptive-threshold{flex:1;min-width:84px;max-width:130px}.adaptive-threshold .limit-value{height:22px}
.sl.adaptive .info-item{margin-left:auto}
.alert-strip{display:flex;align-items:center;gap:5px;min-height:20px;padding:2px 8px;border-radius:10px;font-size:12px;font-weight:600;line-height:1.3}
.alert-strip ha-icon{--mdc-icon-size:14px;color:inherit}
.alert-strip.fault{color:#e74c3c;background:rgba(231,76,60,.16);border:1px solid rgba(231,76,60,.5)}
.alert-strip.offline{color:var(--secondary-text-color);background:rgba(127,127,127,.12);border:1px solid rgba(127,127,127,.4)}
/* ---- One skin for every section: flat panels, no resting borders,
   one accent for section icons, one chip style, one type scale. Borders appear only as state
   (active / suspended / alert), so a border always means something. ---- */
ha-card{--accent:var(--primary-color,#3498db);--panel:rgba(127,127,127,.075);--tile:rgba(127,127,127,.09);--chip:rgba(127,127,127,.12);gap:3px;padding:4px}
.sl,.limits,.panel{border:1px solid transparent;border-radius:12px;background:var(--panel)}
.sl{min-height:30px;padding:1px 8px}
.sl>ha-icon,.limits-head>span ha-icon{--mdc-icon-size:17px;color:var(--accent)}
.label,.limits-head>span{font-size:14px;font-weight:600}
.limits{gap:2px;padding:2px 3px 3px}.limits-head{min-height:22px;padding:0 1px 0 5px}
.limits-grid,.tiles{gap:3px}
.limit-tile,.tile{border:1px solid transparent;border-radius:9px;background:var(--tile)}
.limit-tile{padding:2px 2px 1px}
.limit-toggle,.tile-head{font-size:10.5px;font-weight:600;letter-spacing:.02em;color:var(--secondary-text-color)}
.limit-tile.active .limit-toggle{color:#2ecc71}
.limit-value{height:22px}.limit-value>button[data-limit-step]{font-size:17px}
.disable-all,.adaptive-mode{height:24px;min-height:22px;border:1px solid transparent;border-radius:12px;background:var(--chip);font-size:12px;font-weight:600}
.status-state{font-size:14px}.status-main>ha-icon{--mdc-icon-size:17px;color:var(--accent)}
.info-value,.sv{font-size:15px;font-weight:650}
.safety-value{font-size:14px}
.sl.safety>ha-icon{color:var(--accent)}.sl.safety.safety-good>ha-icon{color:#2ecc71}.sl.safety.safety-bad>ha-icon{color:#e74c3c}
.sl.safety.safety-good{background:rgba(46,204,113,.09);border-color:transparent}
.sl.adaptive{gap:8px}.adaptive-mode{padding:0 8px}
.adaptive-threshold{flex:none;width:112px;min-width:0;max-width:none}.adaptive-threshold .limit-value{height:24px}
.panel{box-sizing:border-box;display:flex;flex-direction:column;gap:4px;min-width:0;padding:3px}
.tiles{display:grid;min-width:0}.tiles.two{grid-template-columns:repeat(2,minmax(0,1fr))}.tiles.three{grid-template-columns:repeat(3,minmax(0,1fr))}.tiles.one{grid-template-columns:minmax(0,1fr)}
.tile{box-sizing:border-box;display:flex;flex-direction:column;align-items:flex-start;gap:0;min-width:0;padding:2px 7px 3px;margin:0;font-family:inherit;color:inherit;text-align:left;cursor:pointer;touch-action:manipulation;-webkit-tap-highlight-color:transparent}
.tile:hover,.tile:focus-visible{background:rgba(127,127,127,.15)}
.tile-head{display:flex;align-items:center;gap:4px;width:100%;white-space:nowrap}.tile-aside{margin-left:auto;font-weight:600;color:var(--primary-text-color);opacity:.85}.tile-aside small{font-size:.9em}.soc-src{display:inline-flex;vertical-align:-2px;margin-right:3px}.soc-tile .tile-head .soc-src ha-icon{--mdc-icon-size:13px;color:var(--secondary-text-color)}.soc-tile .tile-head .soc-src.stale ha-icon{color:#f39c12}
@media (prefers-reduced-motion: reduce){*,*::before,*::after{animation:none !important;transition:none !important}}.tile-head ha-icon{--mdc-icon-size:14px;color:var(--accent)}
.tile-big{display:flex;align-items:baseline;max-width:100%;min-width:0;white-space:nowrap;font-size:19px;font-weight:700;line-height:1.15;font-variant-numeric:tabular-nums;color:var(--primary-text-color)}
.tile-big b{min-width:0;overflow:hidden;font-weight:700}.tile-big small{font-size:.6em;font-weight:500;color:var(--secondary-text-color);margin-left:1px}
.tile-sub{max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:11.5px;font-weight:600;color:var(--secondary-text-color);font-variant-numeric:tabular-nums}
.tile-sub small{font-size:.85em;font-weight:500}.tile-note{font-weight:500;opacity:.8}
/* ---- Glass and glow from the 4.24.0 card, one hue per section.
   --c = charger state colour (card glow, status badge). --h = the section's own hue: its icon
   badge, a faint glass gradient and a hairline border. Structure and sizes stay as above. ---- */
ha-card{--c:#7f8c8d;position:relative;isolation:isolate;
  background:radial-gradient(140% 90px at 0 0,color-mix(in srgb,var(--c) 22%,transparent),transparent 70%),var(--ha-card-background,var(--card-background-color,#1c1c1c));transition:box-shadow .4s}
ha-card[data-state=charging]{--c:#2ecc71;animation:card-pulse 2.6s ease-in-out infinite}
ha-card[data-state=paused]{--c:#f39c12}ha-card[data-state=fault]{--c:#e74c3c}ha-card[data-state=offline]{--c:#636e72}ha-card[data-state=idle]{--c:#3498db}
@keyframes card-pulse{0%,100%{box-shadow:0 1px 10px color-mix(in srgb,var(--c) 18%,transparent)}50%{box-shadow:0 2px 24px color-mix(in srgb,var(--c) 42%,transparent)}}
.sl,.limits,.panel{--h:#95a5a6;border-color:color-mix(in srgb,var(--h) 16%,transparent);
  background:linear-gradient(135deg,color-mix(in srgb,var(--h) 13%,transparent),color-mix(in srgb,var(--h) 3%,transparent) 65%)}
.sl.status{--h:var(--c)}.sl.current{--h:#3498db}.sl.info.basic{--h:#f5c542}.limits{--h:#f39c12}
.panel.adaptive{--h:#22c1c3}.panel.meter,.sl.meter{--h:#f5c542}.panel.actions{--h:#95a5a6}.sl.safety{--h:#2ecc71}.sl.safety.safety-bad{--h:#e74c3c}
.panel.soc,.limits.controls{--h:#3498db}:is(.panel.soc,.limits.controls):is(.soc-low){--h:#e74c3c}:is(.panel.soc,.limits.controls):is(.soc-mid){--h:#f39c12}:is(.panel.soc,.limits.controls):is(.soc-high){--h:#2ecc71}:is(.panel.soc,.limits.controls):is(.soc-reached){--h:#a78bfa}:is(.panel.soc,.limits.controls):is(.soc-off){--h:#636e72}
/* Icon badges: every section's lead icon sits in a tinted rounded square of its hue. */
.sl>ha-icon,.limits-head>span ha-icon,.status-main>ha-icon,.panel-title>ha-icon{--mdc-icon-size:16px;box-sizing:content-box;padding:4px;border-radius:8px;color:var(--h,var(--c));
  background:color-mix(in srgb,var(--h,var(--c)) 20%,transparent);box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--h,var(--c)) 28%,transparent)}
.status-main>ha-icon{color:var(--c);background:color-mix(in srgb,var(--c) 22%,transparent)}
.sl{padding:2px 8px 2px 3px}.limits-head{padding-left:1px}
.panel.history .tile-head,.limits.controls .limit-toggle{color:color-mix(in srgb,var(--h) 75%,var(--secondary-text-color))}
/* Counters and a healthy clock are reference data; reserve the stronger section glass
   for the status, live charging readings and controls. Fault/reset colours still win. */
.panel.history:not(.asking-reset),.sl.time:not(.time-bad){border-color:color-mix(in srgb,var(--h) 10%,transparent);
  background:linear-gradient(135deg,color-mix(in srgb,var(--h) 7%,transparent),color-mix(in srgb,var(--h) 2%,transparent) 65%)}
.limit-tile,.tile{background:linear-gradient(160deg,rgba(255,255,255,.06),rgba(127,127,127,.05))}
.limit-tile.active{background:linear-gradient(145deg,color-mix(in srgb,#2ecc71 24%,transparent),color-mix(in srgb,#2ecc71 7%,transparent));border-color:color-mix(in srgb,#2ecc71 55%,transparent)}
/* Charging glow on live values, like 4.24.0. */
ha-card[data-state=charging] .sl.status>.status-main>ha-icon{animation:icon-glow 2.6s ease-in-out infinite}
@keyframes icon-glow{0%,100%{filter:drop-shadow(0 0 2px color-mix(in srgb,var(--c) 40%,transparent))}50%{filter:drop-shadow(0 0 8px color-mix(in srgb,var(--c) 85%,transparent))}}
.panel.soc{flex-direction:row;align-items:center;gap:8px;padding:4px 6px 4px 4px;overflow:hidden;position:relative}
/* Slider: filled gradient up to the thumb, dim rest, glowing thumb. */
.sl.current input::-webkit-slider-runnable-track{background:linear-gradient(90deg,#1f6fb2,#3498db var(--fill,100%),rgba(127,127,127,.28) var(--fill,100%))}
.sl.current input::-moz-range-track{background:rgba(127,127,127,.28)}.sl.current input::-moz-range-progress{height:4px;border-radius:4px;background:linear-gradient(90deg,#1f6fb2,#3498db)}
.sl.current input::-webkit-slider-thumb{box-shadow:0 0 0 3px color-mix(in srgb,#3498db 28%,transparent),0 0 8px #3498db99}
.amp-scale{display:none}
.sv{font-weight:750}
/* ---- Bigger values and touch targets, one job per section. ---- */
.sl{min-height:32px}
.sl.status{min-height:34px;padding:2px 8px 2px 3px}.status-main{height:28px;gap:7px}.status-state{font-size:15px;font-weight:700;line-height:1;flex-shrink:0;max-width:calc(100% - 31px)}.status-since{flex:0 0 auto;font-size:14px;font-weight:600;line-height:1;white-space:nowrap;color:var(--primary-text-color)}
.status-note{font-size:14px;font-weight:500;line-height:1;color:color-mix(in srgb,var(--primary-text-color) 72%,transparent)}
.status-note::before{content:'';display:inline-block;width:1px;height:14px;margin-right:7px;vertical-align:-2px;background:currentColor;opacity:.45}
.sl.status.status-alert-fault .status-note::before,.sl.status.status-wrap .status-note::before{display:none}
/* Actions: three big buttons, icon over name over state (4.24.0 icons). */
.panel.actions{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:4px;padding:4px}
.act-btn{--b:#95a5a6;box-sizing:border-box;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:0;min-width:0;min-height:56px;padding:4px 2px 3px;margin:0;
  border:1px solid rgba(127,127,127,.18);border-radius:11px;background:linear-gradient(160deg,rgba(255,255,255,.07),rgba(127,127,127,.05));font-family:inherit;color:var(--primary-text-color);cursor:pointer;touch-action:manipulation;-webkit-tap-highlight-color:transparent;transition:background .2s,box-shadow .2s}
.act-btn:active{transform:scale(.97)}
.act-icon{display:flex;height:25px;align-items:center}.act-icon ha-icon{--mdc-icon-size:25px;color:var(--b)}.act-stop-icon{width:26px;height:26px}
.act-label{max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:13px;font-weight:700;line-height:1.15}
.act-state{max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:11px;font-weight:600;color:var(--secondary-text-color)}
.status-connect_to_ocpp{--b:#3498db}.status-one_charge{--b:#2ecc71}.status-stop_charging{--b:#e74c3c}
.act-btn:not(.on):not(.asking) .act-icon ha-icon{color:color-mix(in srgb,var(--b) 70%,var(--secondary-text-color))}
.act-btn.on,.act-btn.asking{border-color:color-mix(in srgb,var(--b) 60%,transparent);background:linear-gradient(145deg,color-mix(in srgb,var(--b) 26%,transparent),color-mix(in srgb,var(--b) 8%,transparent));box-shadow:0 0 12px color-mix(in srgb,var(--b) 30%,transparent)}
.act-btn.on .act-state,.act-btn.asking .act-state{color:var(--b)}
.act-btn.status-stop_charging.asking{--b:#e74c3c;animation:ask-blink 1s ease-in-out infinite}
@keyframes ask-blink{50%{box-shadow:0 0 18px color-mix(in srgb,#e74c3c 55%,transparent)}}
/* Meter: the charger screen's three big numbers. */
.panel.meter{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:4px;padding:4px}
.meter-item{box-sizing:border-box;display:flex;flex-direction:column;align-items:flex-start;min-width:0;padding:3px 8px 4px;margin:0;border:0;border-radius:9px;background:linear-gradient(160deg,rgba(255,255,255,.06),rgba(127,127,127,.04));font-family:inherit;color:inherit;text-align:left;cursor:pointer;-webkit-tap-highlight-color:transparent}
.meter-head{display:flex;align-items:center;gap:3px;font-size:11px;font-weight:600;color:color-mix(in srgb,var(--h) 70%,var(--secondary-text-color))}.meter-head ha-icon{--mdc-icon-size:14px;color:var(--h)}
.meter-value{display:block;max-width:100%;overflow:hidden;white-space:nowrap;font-size:24px;font-weight:800;line-height:1.15;letter-spacing:-.01em;font-variant-numeric:tabular-nums;color:var(--primary-text-color)}
.meter-value small{font-size:.58em;font-weight:600;margin-left:1px;color:var(--secondary-text-color)}
.meter-value.bad{color:#e74c3c}
.meter.idle .info-row{justify-content:flex-end}.meter.idle .info-value{font-size:17px;font-weight:800}.meter.idle .info-value.bad{color:#e74c3c}
ha-card[data-state=charging] .meter-value:not(.bad){color:#2ecc71;text-shadow:0 0 12px color-mix(in srgb,#2ecc71 40%,transparent)}
/* Session: one thin row under the meter. */
.sl.session{gap:6px}.sl.session .info-item{flex:1;justify-content:flex-end}
/* Current: a slider anyone can grab. */
.sl.current{min-height:42px}
.sl.current input[type=range]{height:36px}
.sl.current input::-webkit-slider-runnable-track{height:6px;border-radius:6px}
.sl.current input::-webkit-slider-thumb{width:22px;height:22px;margin-top:-8px;border:0}
.sl.current input::-moz-range-thumb{width:22px;height:22px;border:0}
.sl.current input::-moz-range-track,.sl.current input::-moz-range-progress{height:6px}
.sl.current .mk{top:7px;height:22px}
.sv{font-size:17px}
/* Steppers: wider +/−, taller value. */
.limit-value{grid-template-columns:18px minmax(0,1fr) 18px;height:26px}
.limit-value>button[data-limit-step]{position:relative;width:18px;font-size:20px;font-weight:500;border-radius:7px}
.limit-value>button[data-limit-step]::after{content:'';position:absolute;inset:-4px -2px}
.limit-value>button[data-limit-step]:active{background:rgba(127,127,127,.2)}
.limit-toggle{height:16px;font-size:10.5px;letter-spacing:0;padding:0 1px 0 3px}.limit-toggle i{width:8px;height:8px}
.disable-all{height:24px;font-size:12.5px}
/* Battery: 4.24.0 pair + bar, coloured by SOC, glowing while charging. */
.panel.soc{flex-direction:column;align-items:stretch;gap:6px;padding:4px 4px 7px}
.soc-tile{gap:1px;padding:4px 9px 5px}
.soc-tile .tile-head{font-size:11.5px}.soc-tile .tile-head ha-icon{--mdc-icon-size:16px;color:var(--h)}
.soc-tile .tile-big{font-size:22px;font-weight:800;align-items:baseline}.soc-tile .tile-big b{color:var(--h)}
.panel.soc.soc-idle .soc-tile .tile-big b,.panel.soc.soc-off .soc-tile .tile-big b{color:var(--primary-text-color)}
.soc-tile .tile-sub{font-size:12px}
ha-card[data-state=charging] .panel.soc:not(.soc-reached) .soc-tile{border-color:color-mix(in srgb,var(--h) 50%,transparent);background:linear-gradient(145deg,color-mix(in srgb,var(--h) 20%,transparent),color-mix(in srgb,var(--h) 5%,transparent));box-shadow:0 0 10px color-mix(in srgb,var(--h) 22%,transparent)}
.panel.soc.soc-reached .soc-tile{border-color:color-mix(in srgb,#a78bfa 45%,transparent)}
.soc-bar{position:relative;height:8px;margin:0 6px;border-radius:4px;background:rgba(127,127,127,.2)}
.soc-base{position:absolute;left:0;top:0;bottom:0;border-radius:4px 0 0 4px;background:rgba(127,127,127,.42)}
.soc-fill{position:absolute;top:0;bottom:0;border-radius:0 4px 4px 0;background:linear-gradient(90deg,color-mix(in srgb,var(--h) 55%,transparent),var(--h));box-shadow:0 0 8px color-mix(in srgb,var(--h) 60%,transparent)}
ha-card[data-state=charging] .soc-fill{animation:icon-glow 2.6s ease-in-out infinite}
.soc-target{position:absolute;top:-4px;width:3px;height:16px;border-radius:2px;background:var(--primary-text-color);transform:translateX(-50%);box-shadow:0 0 0 1px rgba(0,0,0,.35)}
.limits.controls .limit-toggle{color:color-mix(in srgb,var(--h) 80%,var(--secondary-text-color))}
/* Adaptive: named, mode on the right, what it does underneath. */
.panel.adaptive{gap:2px;padding:3px 4px 3px 3px}
.panel-head{display:flex;align-items:center;justify-content:space-between;gap:6px;min-height:28px}
.panel-title{display:flex;align-items:center;gap:6px;min-width:0;font-size:14px;white-space:nowrap}.panel-title b{font-weight:600;overflow:hidden;text-overflow:ellipsis}
.adaptive-mode{height:30px;padding:0 10px;font-size:13.5px;border:1px solid color-mix(in srgb,var(--h) 45%,transparent);background:color-mix(in srgb,var(--h) 14%,transparent)}
.adaptive-row{display:flex;align-items:center;gap:5px;min-height:30px;padding:0 4px 0 6px}
.adaptive-hint{flex:0 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;font-size:12px;color:var(--secondary-text-color);white-space:nowrap}
.adaptive-threshold{flex:none;width:104px}.adaptive-threshold .limit-value{height:28px}
.adaptive-cap{display:flex;align-items:baseline;gap:4px;margin:0 0 0 auto;padding:0;border:0;background:transparent;font-family:inherit;color:inherit;cursor:pointer;white-space:nowrap}
.adaptive-cap span{font-size:12.5px;color:var(--secondary-text-color)}.adaptive-cap b{font-size:17px;font-weight:750;color:var(--h)}.adaptive-cap small{font-size:.7em;font-weight:500;color:var(--secondary-text-color)}
/* History: labelled counters, reset asks in a full-width confirm. */
.hist-tile{padding:3px 3px 4px 7px;cursor:default}.hist-tile .tile-head{gap:2px;letter-spacing:0}
.hist-tile .tile-head{min-height:22px}
.tile-body{all:unset;box-sizing:border-box;display:flex;flex-direction:column;width:100%;min-width:0;cursor:pointer;-webkit-tap-highlight-color:transparent}
.hist-tile .tile-big{font-size:18px}.hist-tile .tile-sub{font-size:12px}
.reset-btn{position:relative;flex:none;display:flex;align-items:center;justify-content:center;width:22px;height:22px;margin:0 0 0 auto;padding:0;border:0;border-radius:7px;background:rgba(127,127,127,.12);color:var(--secondary-text-color);cursor:pointer}
.reset-btn::after{content:'';position:absolute;inset:-6px 0}
.reset-btn ha-icon{--mdc-icon-size:15px;color:inherit}
.reset-ask{display:flex;align-items:center;gap:6px;min-height:52px;padding:0 4px 0 6px}
.reset-ask>ha-icon{--mdc-icon-size:22px;color:#e74c3c}
.reset-text{display:flex;flex-direction:column;flex:1;min-width:0;line-height:1.25}.reset-text b{font-size:14px}.reset-text small{font-size:11.5px;color:var(--secondary-text-color)}
.reset-no,.reset-yes{flex:none;height:34px;padding:0 12px;border:1px solid rgba(127,127,127,.3);border-radius:10px;background:rgba(127,127,127,.12);font-family:inherit;font-size:13px;font-weight:700;color:inherit;cursor:pointer}
.reset-yes{border-color:#e74c3c;background:#e74c3c;color:#fff}
.panel.history.asking-reset{--h:#e74c3c}

/* Narrow cards use the spare vertical space so labels and controls remain legible. */
@container (max-width:340px){
  .status-main{height:auto;min-height:28px}
  .soc-tile .tile-sub{white-space:normal;overflow:visible;text-overflow:clip;line-height:1.1}
  .soc-tile .nw{white-space:nowrap}.soc-tile .per-kwh{display:block}.soc-tile .per-kwh .info-sep{display:none}
  .panel.actions:not([style]){grid-template-columns:repeat(2,minmax(0,1fr))}
  .panel.actions:not([style]) .act-btn:nth-child(3):last-child{grid-column:1/-1}
  .limits-grid.four,.limits-grid.three{grid-template-columns:repeat(2,minmax(0,1fr))}
  .limits-grid.three .limit-tile:last-child{grid-column:1/-1}
  .limits-grid .limit-toggle{height:24px;font-size:11.5px}
  .limits-grid .limit-value{height:30px}
  .panel.history .tiles.three{grid-template-columns:repeat(2,minmax(0,1fr))}
  .panel.history .tiles.three .hist-total{grid-column:1/-1;flex-direction:row;align-items:center;justify-content:space-between;min-height:42px}
  .panel.history .tiles.three .hist-total .tile-head{width:auto;min-height:0}
  .panel.history .tiles.three .hist-total .tile-body{width:auto;flex-direction:row;align-items:baseline;gap:6px}
  .panel.history .hist-tile .tile-head{min-height:34px}
  .panel.history .reset-btn{width:34px;height:34px}
}

.tile-unit{margin-left:2px;font-size:.85em;font-weight:500;opacity:.75;text-transform:none}
.limit-toggle{position:relative}.limit-toggle i{position:absolute;top:4px;right:2px;margin:0}
/* The on/off dot sits over the header's right edge; keep the unit clear of it. */
button.limit-toggle>span{box-sizing:border-box;padding-right:9px}
@container (max-width:340px){.limit-toggle{font-size:10px}.tile-unit{margin-left:1px}}
.soc-finish{margin-left:auto;min-width:0;overflow:hidden;white-space:nowrap;font-weight:700;color:var(--primary-text-color);font-variant-numeric:tabular-nums}
/* ---- Longer Ukrainian words shrink to fit instead of clipping at 320 px. ---- */
.hist-label{flex:0 1 auto;min-width:0;overflow:hidden;white-space:nowrap}
/* Three equal thirds: one long reading (a Ukrainian "5 год 30 хв") no longer squeezes the other two. */
.session-row .info-item,.session-row .info-item.grow{flex:1 1 0;min-width:0;justify-content:center}
/* A narrow card asks on one line and answers on the next, instead of a four-line sliver. */
@container (max-width:340px){.reset-ask{flex-wrap:wrap;row-gap:6px;padding:6px}.reset-ask>ha-icon{display:none}.reset-text{flex-basis:100%}.reset-no,.reset-yes{flex:1}}
/* ---- Icon-left buttons, centred meter, spread session, labelled safety. ---- */
.act-btn{flex-direction:row;justify-content:flex-start;align-items:center;gap:7px;min-height:44px;padding:4px 8px 4px 7px;text-align:left}
.act-icon{flex:none;height:auto}.act-icon ha-icon{--mdc-icon-size:26px}.act-stop-icon{width:26px;height:26px}
.act-text{display:flex;flex-direction:column;align-items:flex-start;flex:1;min-width:0;line-height:1.2}
.act-label,.act-state{display:block;max-width:100%;overflow:hidden;white-space:nowrap;text-overflow:clip}
.act-label{font-size:14px}
/* A third of a narrow card: a smaller icon and tighter padding leave the state line ("Tap to resume") room. */
@container (max-width:380px){.act-btn{gap:5px;padding:4px 5px}.act-icon ha-icon{--mdc-icon-size:22px}.act-stop-icon{width:22px;height:22px}}
.meter-item{align-items:center;text-align:center;padding:3px 4px 4px}
.meter-head{justify-content:center}
.sl.session{gap:6px}.session-row{flex:1;justify-content:space-around;gap:4px}
.session-row .info-item{flex:0 1 auto}.session-row .info-item ha-icon{--mdc-icon-size:15px;color:color-mix(in srgb,var(--h) 80%,var(--secondary-text-color))}
.sl.safety{gap:6px}.safety-label{flex:none}
@container (max-width:350px){.safety-label{display:none}}
.sl.safety.safety-tight .safety-label{display:none}.sl.safety.safety-tighter .safety-socket ha-icon{display:none}.sl.safety.safety-tightest .safety-value{font-size:12px}
@container (max-width:370px){.session-row .info-item ha-icon{display:none}}
.session-row .info-item.grow{flex:0 1 auto;min-width:0}
.sl.session.session-wrap{flex-wrap:wrap}.session-wrap .session-row{flex-basis:100%}
.session.last .session-row{justify-content:flex-start;gap:0;min-width:0;overflow:hidden}
.session.last .session-row .info-item,.session.last .session-row .info-item.grow{flex:none}
.session.last .session-row .info-item:first-child{margin-left:auto}.session.last .session-row .info-item ha-icon{display:none}
.session.last .session-row .info-item+.info-item{border-left:1px solid rgba(127,127,127,.35);margin-left:5px;padding-left:5px}
.session.last .session-row .info-value small{font-weight:400;font-size:.62em;color:var(--secondary-text-color);margin-left:1px}
[data-hold]{position:relative;-webkit-user-select:none;user-select:none;-webkit-touch-callout:none}
.soc-tile[data-hold]::before{content:"";position:absolute;right:5px;bottom:5px;width:4px;height:4px;border-radius:50%;background:var(--h);opacity:.6}
/* Schedules: one row per schedule, one hue. Badge = on/off, the window is tap-to-pick, caps are chips
   (icon = its switch, number = tap-to-edit). Lit = on, hollow dot = cap kept in a schedule that is off,
   glowing badge = running now. */
.panel.sched{--h:#7c83fd;gap:3px;padding:3px}
.sched-row{box-sizing:border-box;display:flex;align-items:center;gap:6px;min-width:0;min-height:40px;padding:0 3px 0 0;border:1px solid transparent;border-radius:10px;background:linear-gradient(160deg,rgba(255,255,255,.05),rgba(127,127,127,.04))}
.sched-row.on{border-color:color-mix(in srgb,var(--h) 50%,transparent);background:linear-gradient(145deg,color-mix(in srgb,var(--h) 22%,transparent),color-mix(in srgb,var(--h) 6%,transparent))}
.sched-toggle{flex:none;display:flex;align-items:center;gap:4px;height:38px;padding:0 4px 0 3px;margin:0;border:0;border-radius:9px;background:transparent;font-family:inherit;color:var(--secondary-text-color);cursor:pointer;touch-action:manipulation;-webkit-tap-highlight-color:transparent}
.sched-toggle ha-icon{--mdc-icon-size:16px;box-sizing:content-box;padding:4px;border-radius:8px;color:var(--h);background:color-mix(in srgb,var(--h) 20%,transparent);box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--h) 28%,transparent)}
.sched-toggle b{font-size:16px;font-weight:800;font-variant-numeric:tabular-nums}
.sched-row.on .sched-toggle ha-icon{color:#fff;background:var(--h);box-shadow:0 0 8px color-mix(in srgb,var(--h) 45%,transparent)}
.sched-row.on .sched-toggle b{color:var(--h)}
.sched-row{flex-wrap:wrap}
.sched-days{flex:1 0 100%;display:flex;gap:3px;padding:0 0 4px 4px}
.sched-days-sum{flex:0 1 auto;min-width:0;min-height:0;height:28px;padding:0 6px;margin:0;border:0;border-radius:7px;background:transparent;font-family:inherit;font-size:12px;font-weight:600;line-height:28px;color:var(--secondary-text-color);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
button.sched-days-sum{background:var(--chip);cursor:pointer;touch-action:manipulation;-webkit-tap-highlight-color:transparent}
button.sched-days-sum[aria-expanded=true]{color:var(--primary-text-color);box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--h) 55%,transparent)}
.sched-row.rate .sched-window{padding:0 2px;font-weight:750;font-variant-numeric:tabular-nums;color:var(--secondary-text-color)}
.sched-row.rate.on .sched-window{color:var(--primary-text-color)}
.sched-row.rate .sched-arrow,.sched-row.extra .sched-arrow{margin:0 4px}
.sched-day{flex:1 1 0;min-width:0;min-height:0;height:26px;padding:0;margin:0;border:1px solid transparent;border-radius:7px;background:var(--chip);font-family:inherit;font-size:11.5px;font-weight:650;color:var(--secondary-text-color);cursor:pointer;touch-action:manipulation;-webkit-tap-highlight-color:transparent}
.sched-day.on{color:var(--primary-text-color);border-color:color-mix(in srgb,var(--h) 50%,transparent);background:color-mix(in srgb,var(--h) 24%,transparent)}
.sched-day:disabled{cursor:default}
.sched-num{flex:none;display:flex;align-items:center;gap:4px;height:38px;padding:0 4px 0 3px;color:var(--secondary-text-color)}
.sched-num ha-icon{--mdc-icon-size:16px;box-sizing:content-box;padding:4px;border-radius:8px;color:var(--h);background:color-mix(in srgb,var(--h) 12%,transparent)}
.sched-num b{font-size:16px;font-weight:800;font-variant-numeric:tabular-nums}
.sched-row.extra .sched-window{padding:0 2px;font-weight:750;font-variant-numeric:tabular-nums;color:var(--secondary-text-color)}
.sched-row.extra.on .sched-window{color:var(--primary-text-color)}
.sched-row.extra.on .sched-num b{color:var(--h)}
.sched-cap{padding:0 6px;font-weight:700;font-variant-numeric:tabular-nums}
.sched-row.now .sched-toggle ha-icon{animation:sched-now 2.6s ease-in-out infinite}
@keyframes sched-now{0%,100%{box-shadow:0 0 4px color-mix(in srgb,var(--h) 40%,transparent)}50%{box-shadow:0 0 14px color-mix(in srgb,var(--h) 90%,transparent)}}
.sched-window{display:flex;align-items:center;flex:1 1 auto;min-width:0;overflow:hidden}
.sched-time{flex:none;height:38px;padding:0 3px;margin:0;border:0;border-radius:7px;background:transparent;font-family:inherit;font-size:inherit;font-weight:750;font-variant-numeric:tabular-nums;letter-spacing:-.01em;color:var(--secondary-text-color);cursor:pointer;touch-action:manipulation;-webkit-tap-highlight-color:transparent}
.sched-row.on .sched-time{color:var(--primary-text-color)}
.sched-time:hover,.sched-time:focus-visible{background:rgba(127,127,127,.14)}
.sched-window.editing>:not(.sched-time-input){display:none}
.sched-time-input{box-sizing:border-box;flex:1 1 auto;min-width:0;width:100%;height:36px;padding:0 2px;border:1px solid var(--h);border-radius:7px;background:transparent;color:inherit;color-scheme:dark;font-family:inherit;font-size:15px;font-weight:700;font-variant-numeric:tabular-nums}
ha-card[data-theme=light] .sched-time-input{color-scheme:light}
.sched-arrow{flex:none;font-style:normal;font-size:.76em;color:var(--secondary-text-color);margin:0 1px}
.sched-caps{display:flex;align-items:center;gap:3px;flex:none;margin-left:auto}
.sched-lim{display:flex;align-items:center;height:38px;border:1px solid transparent;border-radius:9px;background:var(--chip)}
.sched-lim.active{border-color:color-mix(in srgb,var(--h) 60%,transparent);background:color-mix(in srgb,var(--h) 22%,transparent)}
.sched-lim-toggle{position:relative;flex:none;display:flex;align-items:center;height:100%;padding:0 3px 0 6px;margin:0;border:0;background:transparent;font-family:inherit;color:var(--secondary-text-color);cursor:pointer;touch-action:manipulation}
.sched-lim-toggle ha-icon{--mdc-icon-size:15px;color:inherit}
.sched-lim-toggle i{position:absolute;top:3px;right:0;width:6px;height:6px;border-radius:50%;background:var(--secondary-text-color);opacity:.45}
.sched-lim.active .sched-lim-toggle{color:var(--h)}.sched-lim.active .sched-lim-toggle i{background:var(--h);opacity:1}
.sched-lim.saved .sched-lim-toggle i{background:transparent;box-shadow:inset 0 0 0 1.5px var(--h);opacity:1}
.sched-lim-value{display:flex;align-items:center;height:100%;min-width:0;padding:0 7px 0 2px;margin:0;border:0;border-radius:0 8px 8px 0;background:transparent;font-family:inherit;color:inherit;cursor:pointer;touch-action:manipulation}
.sched-lim-value:hover,.sched-lim-value:focus-visible{background:rgba(127,127,127,.14)}
.sched-lim-value b{display:block;min-width:0;overflow:hidden;white-space:nowrap;font-size:15px;font-weight:700;font-variant-numeric:tabular-nums}
.sched-lim-value small{margin-left:1px;font-size:.7em;font-weight:500;color:var(--secondary-text-color)}
.sched-lim:not(.active) .sched-lim-value b{color:var(--secondary-text-color)}
.sched-lim .limit-edit-input{width:50px;height:24px;margin:0 3px}
@container (max-width:350px){.sched-lim-toggle{padding-left:5px}.sched-lim-toggle ha-icon{--mdc-icon-size:13px}.sched-time{padding:0 2px}.sched-row{gap:4px}.sched-caps{gap:2px}.sched-lim-value{padding:0 5px 0 1px}}
/* Charger clock: the schedules' hue; drift turns red only past the Repairs threshold. */
.sl.time{--h:#7c83fd;gap:6px;min-height:40px}.sl.time.time-bad{--h:#e74c3c;background:rgba(231,76,60,.14);border-color:rgba(231,76,60,.45)}
.time-label{flex:none}
.time-row{display:flex;align-items:center;justify-content:space-between;gap:6px;flex:1;min-width:0}
.time-zone-wrap{position:relative;display:flex;align-items:center;gap:3px;flex:none}
.time-zone-sizer{position:absolute;left:0;top:0;visibility:hidden;pointer-events:none;white-space:pre;font-size:14px;font-weight:700;font-variant-numeric:tabular-nums}
.time-zone-wrap ha-icon{--mdc-icon-size:15px;color:color-mix(in srgb,var(--h) 80%,var(--secondary-text-color))}
.time-zone{box-sizing:border-box;height:36px;padding:0 6px;border:1px solid color-mix(in srgb,var(--h) 45%,transparent);border-radius:12px;background:color-mix(in srgb,var(--h) 14%,transparent);color:var(--primary-text-color);font-family:inherit;font-size:14px;font-weight:700;font-variant-numeric:tabular-nums;cursor:pointer}
.time-zone option{color:#000}
.time-item{display:flex;align-items:center;gap:3px;height:36px;padding:0;margin:0;border:0;background:transparent;font-family:inherit;color:inherit;cursor:pointer;white-space:nowrap;-webkit-tap-highlight-color:transparent}
.time-item ha-icon{--mdc-icon-size:15px}
.time-drift{font-size:15px;font-weight:700;font-variant-numeric:tabular-nums;color:var(--primary-text-color)}
.time-drift small{margin-left:1px;font-size:.7em;font-weight:500;color:var(--secondary-text-color)}
.time-drift.bad{color:#e74c3c}
.time-sync{display:flex;align-items:center;gap:4px;height:36px;padding:0 10px 0 8px;margin:0;border:1px solid color-mix(in srgb,var(--h) 40%,transparent);border-radius:12px;background:color-mix(in srgb,var(--h) 12%,transparent);font-family:inherit;font-size:13px;font-weight:700;color:var(--primary-text-color);white-space:nowrap;cursor:pointer;touch-action:manipulation}
.time-sync ha-icon{--mdc-icon-size:15px;color:var(--h)}
.time-sync:active{transform:scale(.96)}
.time-sync.done{background:var(--h);color:#fff}.time-sync.done ha-icon{color:#fff}
@container (max-width:350px){.time-label{display:none}}
.sl.time.time-tight .time-zone-wrap ha-icon{display:none}.sl.time.time-tighter .time-label{display:none}.sl.time.time-tightest .time-sync:not(.time-fix) span{display:none}.sl.time.time-tightest .time-sync:not(.time-fix){padding:0 8px}.sl.time.time-narrowest .time-item ha-icon,.sl.time.time-narrowest .time-fix ha-icon{display:none}
/* Light theme: yellow and cyan text lose contrast on white; darker hues there, dark mode untouched. */
ha-card[data-theme=light] .panel.meter{--h:#b7860b}ha-card[data-theme=light] .panel.adaptive{--h:#0f9496}
/* ---- Folding: a long card shows its settings as one-line summaries; tap to open. ---- */
.fold-btn,.fold-head,.fold-title{box-sizing:border-box;display:flex;align-items:center;gap:6px;min-width:0;margin:0;padding:0;border:0;background:transparent;font-family:inherit;color:inherit;cursor:pointer;text-align:left;touch-action:manipulation;-webkit-tap-highlight-color:transparent}
.fold-btn{flex:1;min-height:30px}
.fold-head{width:100%;min-height:26px;padding:0 2px 0 1px}
.fold-btn>ha-icon:first-child,.fold-head>ha-icon:first-child{--mdc-icon-size:16px;box-sizing:content-box;padding:4px;border-radius:8px;color:var(--h);background:color-mix(in srgb,var(--h) 20%,transparent);box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--h) 28%,transparent)}
.fold-sum{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;text-align:right;font-size:13px;font-weight:650;color:var(--primary-text-color);font-variant-numeric:tabular-nums}
.fold-sum small{font-size:.75em;font-weight:500;color:var(--secondary-text-color)}
ha-icon.fold-chev{--mdc-icon-size:18px;flex:none;padding:0;margin-left:auto;background:none;box-shadow:none;color:var(--secondary-text-color)}
.fold-head .fold-chev{margin-left:auto}
.limits-head>.fold-title,.panel-title.fold-title{flex:1;gap:5px;font-size:14px;font-weight:600;white-space:nowrap}
.fold-chev-btn{flex:none;display:flex;align-items:center;justify-content:center;width:28px;height:28px;margin:0;padding:0;border:0;border-radius:8px;background:transparent;cursor:pointer;touch-action:manipulation;-webkit-tap-highlight-color:transparent}
/* Narrow cards: a folded row keeps its icon and summary (like Time and Safety drop their labels). */
@container (max-width:350px){.sl.fold .fold-btn>.label{display:none}.fold-chev-btn{width:18px}ha-icon.fold-chev{--mdc-icon-size:16px}.panel-head .adaptive-mode{padding:0 4px;font-size:12.5px}.panel-title.fold-title{gap:4px}}
.limits-head>.fold-title>ha-icon:first-child{--mdc-icon-size:16px;box-sizing:content-box;padding:4px;border-radius:8px;color:var(--h);background:color-mix(in srgb,var(--h) 20%,transparent);box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--h) 28%,transparent)}
.limits-head>.fold-title b,.panel-title.fold-title b{font-weight:600}
.limits.folded{padding-bottom:2px}
.sl.fold{padding:1px 6px 1px 3px}
.sl.fold-schedules{--h:#7c83fd}
.sl.fold-advanced_controls{--h:#3498db}.sl.fold-advanced_controls.soc-low{--h:#e74c3c}.sl.fold-advanced_controls.soc-mid{--h:#f39c12}.sl.fold-advanced_controls.soc-high{--h:#2ecc71}.sl.fold-advanced_controls.soc-reached{--h:#a78bfa}.sl.fold-advanced_controls.soc-off{--h:#636e72}
/* Energy readings share one hue: meter, session and counters. Pink read as a warning next to real faults. */
.sl.session,.panel.history,.sl.fold-history{--h:#f5c542}
ha-card[data-theme=light] :is(.sl.session,.panel.history,.sl.fold-history){--h:#b7860b}
/* Session: the tariff price, or when the last session ended, under the label. */
.session-label{display:flex;flex-direction:column;justify-content:center;line-height:1.05}
.session-label small{margin-top:1px;font-size:10.5px;font-weight:600;color:var(--secondary-text-color);white-space:nowrap}
/* Limits that are off read as off; the dot is a ring until the limit is on. */
.limits-note{margin-left:4px;font-size:11.5px;font-weight:600;color:var(--secondary-text-color)}
.limit-tile.inactive .limit-value b{color:var(--secondary-text-color);opacity:.75}
.limit-tile.inactive .limit-toggle i{background:transparent;box-shadow:inset 0 0 0 1.5px var(--secondary-text-color);opacity:.6}
.sched-lim:not(.active):not(.saved) .sched-lim-toggle i{background:transparent;box-shadow:inset 0 0 0 1.5px var(--secondary-text-color);opacity:.5}
.sched-lim:not(.active) .sched-lim-value b{opacity:.7}
/* Battery: how far the next schedule gets it. */
.soc-plan{display:flex;align-items:center;gap:5px;min-width:0;margin:-1px 6px 0;font-size:12px;font-weight:600;color:var(--secondary-text-color);white-space:nowrap;overflow:hidden}
.soc-plan span{min-width:0;overflow:hidden;text-overflow:ellipsis}.soc-plan small{font-size:.85em;font-weight:500}
.soc-plan ha-icon{--mdc-icon-size:14px;color:var(--h)}
/* A fault's reading and what to do wraps under the fault's name. */
.sl.status.status-alert-fault .status-main,.sl.status.status-wrap .status-main{height:auto;min-height:28px;flex-wrap:wrap;row-gap:0;padding:2px 0}
.sl.status.status-wrap .status-note{flex-basis:100%;padding-left:31px;white-space:normal;overflow:visible;line-height:1.2}
.sl.status.status-alert-fault .status-note{flex-basis:100%;padding-left:31px;white-space:normal;overflow:visible;line-height:1.2;color:var(--primary-text-color);opacity:.85}
/* Stop with nothing charging blocks the next charge: the sign is quieter until a charge runs. */
.act-btn.idle .act-stop-icon{filter:grayscale(.6);opacity:.8}
/* Clock: the zone that fixes a whole-hour drift. */
.time-sync.time-fix{border-color:color-mix(in srgb,#e74c3c 55%,transparent);background:color-mix(in srgb,#e74c3c 16%,transparent)}.time-sync.time-fix ha-icon{color:#e74c3c}
/* Counters: this month and last month over the tiles. */
.hist-month{box-sizing:border-box;display:flex;align-items:baseline;gap:6px;width:100%;min-width:0;min-height:24px;padding:0 6px 0 4px;margin:0;border:0;background:transparent;font-family:inherit;color:inherit;cursor:pointer;text-align:left;white-space:nowrap;overflow:hidden;-webkit-tap-highlight-color:transparent}
.hist-month ha-icon{--mdc-icon-size:15px;align-self:center;color:var(--h)}
.hist-month-cur{font-size:12.5px;font-weight:600;color:var(--secondary-text-color)}.hist-month-cur b{font-size:16px;font-weight:750;color:var(--primary-text-color)}
.hist-month small{margin-left:1px;font-size:.72em;font-weight:500;color:var(--secondary-text-color)}
.hist-month-prev{margin-left:auto;font-size:12.5px;font-weight:600;color:var(--secondary-text-color)}
/* Large (size: large): the values start ~1.4x via data-fit; heads, icons and rows follow. */
.big .meter-head,.big .tile-head,.big .soc-tile .tile-head{font-size:14px}.big .meter-head ha-icon,.big .tile-head ha-icon{--mdc-icon-size:18px}
.big .meter-item,.big .tile{padding:6px 10px 8px}
.panel.history.big .tiles.one .hist-tile{flex-direction:row;align-items:center;justify-content:space-between}
.panel.history.big .tiles.one .tile-head{width:auto;min-height:0}.panel.history.big .tiles.one .tile-body{width:auto;flex-direction:row;align-items:baseline;gap:8px}
.sl.session.big{padding:6px 10px}.big .session-label{font-size:16px}.big .session-label small{font-size:13px}
.big .info-item{height:auto}.big .session-row .info-item ha-icon{--mdc-icon-size:20px}
.big .soc-bar{height:12px;border-radius:6px}
.big .hist-month{min-height:30px}.big .hist-month-cur,.big .hist-month-prev{font-size:15px}.big .hist-month-cur b{font-size:21px}.big .hist-month ha-icon{--mdc-icon-size:19px}
/* One charge: the charger ignores schedules and limits, so where they are set the card says so
   in the amber that already means "kept, not applied" (Disable all), and offers the way back. */
.override{display:flex;align-items:center;gap:6px;min-height:34px;padding:2px 3px 2px 6px;border:1px solid color-mix(in srgb,#f39c12 45%,transparent);border-radius:10px;background:color-mix(in srgb,#f39c12 14%,transparent);font-size:12.5px;font-weight:600;line-height:1.25;color:var(--primary-text-color)}
.override>ha-icon{--mdc-icon-size:18px;color:#f39c12}
.override>span{flex:1;min-width:0}
.override-off{flex:none;height:28px;padding:0 10px;margin:0;border:1px solid color-mix(in srgb,#f39c12 60%,transparent);border-radius:9px;background:color-mix(in srgb,#f39c12 24%,transparent);font-family:inherit;font-size:12.5px;font-weight:700;color:var(--primary-text-color);white-space:nowrap;cursor:pointer;touch-action:manipulation;-webkit-tap-highlight-color:transparent}
.override-off:active{transform:scale(.96)}
.limits>.override{margin:0 0 1px}
.override.quiet{border-color:rgba(127,127,127,.25);background:rgba(127,127,127,.06);font-weight:500;color:var(--secondary-text-color)}.override.quiet>ha-icon{color:var(--secondary-text-color)}
.panel.sched.overridden .sched-row.on{border-color:color-mix(in srgb,var(--h) 22%,transparent);background:linear-gradient(160deg,rgba(255,255,255,.05),rgba(127,127,127,.04))}
.panel.sched.overridden .sched-row.on .sched-toggle ha-icon{color:var(--h);background:color-mix(in srgb,var(--h) 20%,transparent);box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--h) 28%,transparent)}
.panel.sched.overridden .sched-row.on .sched-time{text-decoration:line-through;text-decoration-color:color-mix(in srgb,#f39c12 80%,transparent);text-decoration-thickness:1.5px}
.limits-head ha-icon.override-flag,ha-icon.override-flag{--mdc-icon-size:15px;padding:0;margin:0 4px 0 0;background:none;box-shadow:none;color:#f39c12;vertical-align:-3px}
.limits-head .override-flag{margin-left:6px}
.fold-btn>.override-flag{margin:0 -2px 0 auto;vertical-align:baseline}.fold-sum.overridden{flex:0 1 auto}
.fold-sum.overridden s{text-decoration-color:color-mix(in srgb,#f39c12 80%,transparent);text-decoration-thickness:1.5px;color:var(--secondary-text-color)}

/* A plugged-in car at its goal: the goal and how to change it read clearly. */
.soc-reached .soc-tile:last-child .tile-sub{font-weight:550;color:var(--secondary-text-color)}
.soc-reached .soc-goal{font-weight:700;color:var(--primary-text-color)}

/* Theme surfaces: section hues stay on the badges; text uses HA's colours on tinted glass. */
ha-card{--ev-line:var(--ha-card-border-color,var(--divider-color,#80808038));--ev-tile:color-mix(in srgb,var(--primary-text-color) 5%,transparent)}
ha-card :is(.sl.fold,.sl.time:not(.time-bad),.sl.session,.panel.actions,.panel.adaptive,.limits,.panel.sched,.panel.history:not(.asking-reset)){
  background:color-mix(in srgb,var(--h) 5%,transparent);border-color:color-mix(in srgb,var(--ev-line) 75%,transparent)}
ha-card .panel.actions .act-btn:not(.on):not(.asking),ha-card .limit-tile.inactive:not(.saved){background:var(--ev-tile);border-color:transparent}
ha-card .panel.actions .act-btn:not(.on):not(.asking) .act-icon ha-icon{color:var(--secondary-text-color)}
ha-card[data-state=charging] .panel.soc:not(.soc-reached) .soc-tile{box-shadow:none;background:color-mix(in srgb,var(--h) 10%,transparent);border-color:color-mix(in srgb,var(--h) 34%,transparent)}
ha-card[data-theme=light]{--ev-ok:#096b40;--ev-alert:#aa231a}
ha-card[data-theme=light][data-state=charging]{--c:var(--ev-ok)}
ha-card[data-theme=light][data-state=paused]{--c:#915000}
ha-card[data-theme=light][data-state=fault]{--c:var(--ev-alert)}
ha-card[data-theme=light] .status-state:is(.charging,.paused,.fault){color:var(--c)}
ha-card[data-theme=light] :is(.safety-value.good,.limit-tile.active .limit-toggle,.status-one_charge.on .act-state){color:var(--ev-ok)}
ha-card[data-theme=light] :is(.meter-value.bad,.meter.idle .info-value.bad,.safety-value.bad,.time-bad .time-drift,.act-btn.status-stop_charging:is(.on,.asking) .act-state){color:var(--ev-alert)}
ha-card[data-theme=light] .panel.soc .soc-tile .tile-big b{color:color-mix(in srgb,var(--h) 42%,#111)}
ha-card[data-theme=light] .sl.current{--h:var(--primary-color,#1976a2)}
ha-card[data-theme=light] :is(.sl.time:not(.time-bad),.sl.fold-schedules,.panel.sched){--h:#5056ad}
ha-card[data-theme=light] .limits:not(.controls){--h:#915000}
ha-card[data-theme=light] .panel.adaptive{--h:#076b70}
ha-card[data-theme=light] :is(.limit-tile.active .limit-toggle,.disable-all.active,.adaptive-cap b,.limits.controls .limit-toggle,.panel.history .tile-head){color:var(--primary-text-color)}
ha-card[data-theme=light] .act-btn.on:not(.status-stop_charging) .act-state{color:var(--primary-text-color)}
ha-card[data-theme=light][data-state=charging] .meter-value:not(.bad){text-shadow:none;color:var(--ev-ok)}
ha-card[data-theme=light] .safety-ground i.good{background:var(--ev-ok)}
ha-card[data-theme=light] .sl.safety.safety-good>ha-icon{color:var(--ev-ok)}
ha-card :is(button,select,input):focus-visible{outline:2px solid var(--primary-color,#3498db);outline-offset:-2px}
@media(prefers-reduced-motion:reduce){ha-card[data-state],ha-card[data-state] *{animation:none!important;transition:none!important}}

/* Set to: the requested current in its own chip; the actual-current tick matches the thumb. */
.sl.current .readout>b.sv{box-sizing:border-box;min-width:53px;text-align:center;border-radius:9px;background:color-mix(in srgb,var(--h) 15%,transparent);padding:6px 5px}
.sl.current .label{font-size:13px}
.sl.current .mk{width:3px;box-shadow:0 0 0 1px #513103}

/* Finish time with Tomorrow or a date. */
.soc-tile .soc-finish{background:color-mix(in srgb,var(--h) 14%,transparent);padding:2px 5px;border-radius:6px;font-size:12px;letter-spacing:0}
.soc-tile .tile-head:has(.soc-finish){flex-wrap:wrap;row-gap:2px}
.soc-tile .soc-goal{color:var(--primary-text-color);font-weight:650}

/* Which limits are on, and the Disable all button. */
.limits-head .disable-all{min-height:28px;padding:0 8px;gap:3px;font-size:12px;color:var(--primary-text-color);border:1px solid color-mix(in srgb,var(--h) 32%,transparent)}
.limits-head .disable-all.active{background:color-mix(in srgb,var(--h) 18%,transparent)}
.limits-head .enabled-count{color:var(--primary-text-color);padding:3px 5px;background:color-mix(in srgb,var(--h) 14%,transparent);border-radius:6px;min-width:0;white-space:nowrap}
@container(max-width:330px){.limits-head .disable-all{padding:0 5px}.limits-head .disable-all ha-icon{display:none}.limits-head .enabled-count{margin:0;padding:2px 3px}}

/* REVE: locks on the limits that change only during a charge. */
.limit-toggle .session-lock{--mdc-icon-size:12px;position:absolute;right:0;top:50%;transform:translateY(-50%)}
.limit-tile.active:has(.session-lock) .session-lock{color:currentColor}
.limit-toggle:has(.session-lock)>span{padding-right:12px}
.limit-tile:has(.session-lock) :is(button.limit-toggle,button.limit-value-btn,.limit-value b){opacity:1}
.limit-tile.inactive:has(.session-lock) :is(button.limit-toggle,button.limit-value-btn,.limit-value b){color:var(--secondary-text-color)}
.limit-tile:has(.session-lock) .tile-unit{opacity:1}
.limits .override.quiet{padding:4px 6px;font-size:12px;line-height:1.3}
.limits .override.quiet strong{display:block;color:var(--primary-text-color);font-weight:650}
.limits-head .limits-note{white-space:normal;line-height:1.2;text-align:left}

/* Fault and overheating: the alert shield and the hot reading stand out. */
.sl.status.status-alert-fault .status-state{color:var(--primary-text-color)}
.sl.status.status-alert-fault .status-note{font-size:13px;line-height:1.35;text-wrap:pretty;opacity:1}
.sl.status.status-alert-fault .status-main>ha-icon,.sl.safety.safety-bad>ha-icon{color:#fff;background:color-mix(in srgb,var(--error-color,#cf342b) 85%,#000)}
.sl.safety.safety-bad .safety-row .safety-value.good{color:var(--primary-text-color)}
.sl.safety.safety-bad .safety-ground:has(i.bad){outline:2px dashed var(--primary-text-color);outline-offset:1px}
.sl.safety.safety-bad .safety-item:not([data-more-info=connection_quality]):has(.bad){border-radius:6px;background:color-mix(in srgb,var(--error-color,#cf342b) 85%,#000);box-shadow:0 0 0 2px color-mix(in srgb,var(--error-color,#cf342b) 85%,#000)}
.sl.safety.safety-bad .safety-item:not([data-more-info=connection_quality]):has(.bad) :is(ha-icon,.safety-value){color:white}
.sl.safety.safety-bad .safety-item:not([data-more-info=connection_quality]):has(.bad) svg{fill:white}
.sl.safety.safety-bad .safety-ground i.bad{background:white}
.sl.safety.safety-bad .safety-row{padding:3px;gap:4px;box-sizing:border-box}
.sl.safety.safety-bad .safety-item{min-height:20px}
`;

const MODERN_STYLE = `
/* The Modern look: the same markup, restyled. Every selector starts with &, which stands for the
   modern card, so nothing here reaches a classic one. A section is one borderless surface, the
   values sit on it directly, and only the state, the battery and what is switched on carry colour. */
&{--surface:color-mix(in srgb,var(--primary-text-color) 5.5%,transparent);--raised:color-mix(in srgb,var(--primary-text-color) 8%,transparent);--hair:color-mix(in srgb,var(--primary-text-color) 11%,transparent);
  gap:4px;padding:4px 5px 5px;border-radius:var(--ha-card-border-radius,20px);animation:none;
  background:var(--ha-card-background,var(--card-background-color,#1c1c1c))}
/* The state's light behind the card. Only its opacity moves, so the pulse costs no repaint. */
&::before{content:'';position:absolute;inset:0;z-index:-1;pointer-events:none;border-radius:inherit;
  background:radial-gradient(110% 210px at 12% 0,color-mix(in srgb,var(--c) 34%,transparent),transparent 72%),radial-gradient(80% 190px at 100% 90px,color-mix(in srgb,var(--c) 14%,transparent),transparent 75%);opacity:.75}
&[data-state=idle]::before{opacity:.5}
&[data-state=charging]::before{animation:modern-breathe 3.6s ease-in-out infinite}
@keyframes modern-breathe{0%,100%{opacity:.6}50%{opacity:1}}
& :is(.sl,.limits,.panel):not(.safety-bad,.time-bad,.asking-reset,.status-alert-fault,.status-alert-offline,.ask){border-color:transparent;background:var(--surface)}
& :is(.sl,.limits,.panel){border-radius:16px}
&[data-theme=light]{--surface:color-mix(in srgb,var(--primary-text-color) 4.5%,transparent)}
&[data-theme=light]::before{opacity:.45}

/* Lead icons are round and lose their outline. */
& :is(.sl>ha-icon,.limits-head>span ha-icon:not(.override-flag),.panel-title>ha-icon,.fold-btn>ha-icon:first-child,.fold-head>ha-icon:first-child,.limits-head>.fold-title>ha-icon:first-child){border-radius:50%;padding:4px;box-shadow:none;background:color-mix(in srgb,var(--h) 17%,transparent)}
& .sl{padding:2px 10px 2px 5px}
& .sl.fold{padding:2px 8px 2px 5px}
& .limits{padding:3px 4px 4px}
& .limits.folded{padding-bottom:3px}
& :is(.panel.adaptive,.panel.sched){padding:3px 5px 5px}

/* One-line sections in a row join into a single list with a hairline between them. */
& :is(.sl:not(.status,.safety-bad,.time-bad),.limits.folded,.panel.adaptive)+:is(.sl:not(.status,.safety-bad,.time-bad),.limits.folded,.panel.adaptive){margin-top:-4px;border-top-color:var(--hair);border-top-left-radius:0;border-top-right-radius:0}
& :is(.sl:not(.status,.safety-bad,.time-bad),.limits.folded,.panel.adaptive):has(+:is(.sl:not(.status,.safety-bad,.time-bad),.limits.folded,.panel.adaptive)){border-bottom-width:0;border-bottom-left-radius:0;border-bottom-right-radius:0}

/* Status: the headline, the reading under it, and a ring that turns while a charge runs. */
& .sl.status:not(.status-alert-fault,.status-alert-offline){background:transparent}
& .sl.status{padding:1px 8px 1px 5px}
& .status-main{gap:10px;min-height:37px;height:auto}
& .status-main>ha-icon{--mdc-icon-size:20px;position:relative;padding:8px;border-radius:50%;box-shadow:none;background:color-mix(in srgb,var(--c) 20%,transparent)}
&[data-state=charging] .sl.status>.status-main>ha-icon{animation:none}
&[data-state=charging] .status-main>ha-icon::before{content:'';position:absolute;inset:0;border-radius:50%;background:conic-gradient(from 0deg,transparent 25%,var(--c));
  -webkit-mask:radial-gradient(farthest-side,transparent calc(100% - 2.5px),#000 calc(100% - 2px));mask:radial-gradient(farthest-side,transparent calc(100% - 2.5px),#000 calc(100% - 2px));animation:modern-turn 2.4s linear infinite}
@keyframes modern-turn{to{transform:rotate(360deg)}}
& .status-state{font-size:19px;letter-spacing:-.01em;max-width:calc(100% - 47px)}
& .sl.status .status-main:has(.status-note){display:grid;grid-template-columns:auto auto minmax(0,1fr);align-content:center;align-items:baseline;gap:2px 0;padding:0}
& .status-main:has(.status-note)>ha-icon{grid-row:1/span 2;align-self:center;margin-right:10px}
& .status-main:has(.status-note)>.status-state{grid-column:2;max-width:100%;line-height:1.1}
& .status-main:has(.status-note)>.status-since{grid-column:3;margin-left:7px;color:var(--secondary-text-color)}
& .sl.status .status-note{grid-column:2/-1;padding-left:0;font-size:14px;line-height:1.2}
& .status-note::before{display:none}

/* Buttons: one raised pill each; a switched-on one fills with its colour. */
& .panel.actions{padding:0;gap:5px;background:none}
& .panel.actions .act-btn{min-height:44px;border-radius:16px}
& .panel.actions .act-btn:not(.on):not(.asking){background:var(--surface);border-color:transparent}
& .act-btn:is(.on,.asking){border-color:transparent;box-shadow:none;background:color-mix(in srgb,var(--b) 26%,transparent)}

/* Battery: one surface, larger figures, and a bar that is itself the battery. */
& .panel.soc{gap:4px;padding:4px 5px 7px;background:linear-gradient(150deg,color-mix(in srgb,var(--h) 20%,transparent),color-mix(in srgb,var(--h) 6%,transparent) 75%)}
& .panel.soc:is(.soc-idle,.soc-off){background:var(--surface)}
& .panel.soc .tiles.two{gap:0}
&[data-state] .panel.soc .soc-tile{border-color:transparent;background:transparent;box-shadow:none;padding:0 8px}
&[data-state] .panel.soc .soc-tile+.soc-tile{border-radius:0;border-left:1px solid var(--hair)}
& .soc-tile .tile-big{line-height:1.1;letter-spacing:-.02em}
& .soc-bar{height:15px;margin:0 7px;border-radius:5px;background:var(--raised)}
& .soc-base{border-radius:5px 0 0 5px;background:color-mix(in srgb,var(--h) 48%,transparent)}
& .soc-fill{overflow:hidden;border-radius:0 3px 3px 0;background:var(--h);box-shadow:none}
& .soc-base[style="width:0%"]+.soc-fill{border-radius:5px 3px 3px 5px}
/* A thin line every 10 %. */
& .soc-bar::before{content:'';position:absolute;inset:0;z-index:1;border-radius:inherit;pointer-events:none;background:repeating-linear-gradient(90deg,transparent 0 calc(10% - 1.5px),var(--ha-card-background,var(--card-background-color,#1c1c1c)) 0 10%);opacity:.7}
&[data-state=charging] .soc-fill{animation:none}
/* The energy of this charge, moving towards the target. */
&[data-state=charging] .soc-fill::after{content:'';position:absolute;inset:0;background:linear-gradient(100deg,transparent 20%,rgba(255,255,255,.45) 50%,transparent 80%);animation:modern-flow 2.4s ease-in-out infinite}
@keyframes modern-flow{0%{transform:translateX(-100%)}70%,100%{transform:translateX(100%)}}
& .soc-target{z-index:2;top:-3px;height:21px;width:3px}
& .big .soc-bar{height:20px}
& .big .soc-target{height:26px}

/* Meter: three figures on one surface, divided by a hairline. */
& .panel.meter{gap:0;padding:2px 0}
& .panel.meter .meter-item{border-radius:0;background:transparent}
& .panel.meter .meter-item+.meter-item{border-left:1px solid var(--hair)}
& .meter-head{font-size:12px}
&[data-state=charging] .meter-value:not(.bad){text-shadow:none}

/* Current: a rising scale with a mark per ampere and a slim needle. The arrow under it is the actual current. */
& .sl.current{min-height:40px}
& .sl.current .rw{margin:0 -4px 0 -8px}
& .amp-scale{display:block;position:absolute;left:11px;right:11px;top:4px;height:23px;pointer-events:none;
  background:linear-gradient(90deg,color-mix(in srgb,var(--h) 60%,transparent),var(--h)) 0 0/var(--fill,100%) 100% no-repeat,color-mix(in srgb,var(--primary-text-color) 15%,transparent);
  clip-path:polygon(0 68%,100% 0,100% 100%,0 100%);
  -webkit-mask:repeating-linear-gradient(90deg,#000 0 calc(100%/var(--marks) - 2px),transparent 0 calc(100%/var(--marks)));mask:repeating-linear-gradient(90deg,#000 0 calc(100%/var(--marks) - 2px),transparent 0 calc(100%/var(--marks)))}
& .sl.current input{position:relative}
& .sl.current input::-webkit-slider-runnable-track{height:36px;background:none}
& .sl.current input::-moz-range-track,& .sl.current input::-moz-range-progress{height:36px;background:none}
& .sl.current input::-webkit-slider-thumb{height:29px;margin-top:1px;border-radius:0;box-shadow:none;background:linear-gradient(var(--primary-text-color),var(--primary-text-color)) center/3px 100% no-repeat}
& .sl.current input::-moz-range-thumb{height:29px;border-radius:0;box-shadow:none;background:linear-gradient(var(--primary-text-color),var(--primary-text-color)) center/3px 100% no-repeat}
& .sl.current .mk{top:28px;width:10px;height:7px;border-radius:0;box-shadow:none;clip-path:polygon(50% 0,100% 100%,0 100%)}
& .sl.current .readout>b.sv{background:none;min-width:46px;padding:0}

/* Tiles inside a section, and switches drawn as switches. */
& :is(.limit-tile,.hist-tile){border-color:transparent;border-radius:12px;background:var(--raised)}
& .limits-grid{gap:3px}& .panel.history .tiles{gap:4px}
& .limit-tile.active{border-color:transparent;background:color-mix(in srgb,#2ecc71 20%,transparent)}
& button.limit-toggle i{top:3px;right:1px;width:17px;height:10px;border-radius:5px;opacity:1;box-shadow:none;background:color-mix(in srgb,var(--primary-text-color) 24%,transparent)}
& button.limit-toggle i::after{content:'';position:absolute;top:1.5px;left:1.5px;width:7px;height:7px;border-radius:50%;background:#fff}
& .limit-tile.active button.limit-toggle i{background:#2ecc71}
& .limit-tile.active button.limit-toggle i::after{left:8.5px}
& .limits-grid.suspended .limit-tile.saved button.limit-toggle i{background:#f39c12;opacity:.8}
& button.limit-toggle:not(:has(.session-lock))>span{padding-right:18px}
/* Four tiles on a small phone: a smaller switch leaves the longer Ukrainian names whole. */
@container (min-width:341px) and (max-width:380px){
  & .limits-grid.four .limit-toggle{font-size:10px}& .limits-grid.four .limit-tile{padding-left:1px;padding-right:1px}& .limits-grid.four button.limit-toggle:not(:has(.session-lock))>span{padding-right:13px}
  & .limits-grid.four button.limit-toggle i{top:4px;width:13px;height:8px}& .limits-grid.four button.limit-toggle i::after{top:1px;left:1px;width:6px;height:6px}
  & .limits-grid.four .limit-tile.active button.limit-toggle i::after{left:6px}
}
& :is(.disable-all,.adaptive-mode,.time-zone,.time-sync:not(.time-fix)){border-color:transparent;background:var(--raised)}
& .limits-head .disable-all.active{border-color:transparent;background:color-mix(in srgb,var(--h) 26%,transparent)}
& .time-sync.done{background:var(--h)}
& .panel.history{padding:5px}
& .sched-row{border-color:transparent;border-radius:12px;background:var(--raised)}
& .sched-row.on{border-color:transparent;background:color-mix(in srgb,var(--h) 20%,transparent)}
& .panel.sched.overridden .sched-row.on{border-color:transparent;background:var(--raised)}
& :is(.sched-toggle,.sched-num) ha-icon{border-radius:50%;box-shadow:none}
& .sched-lim{border-color:transparent}
& .override{border-color:transparent;border-radius:12px}
& .sl.safety.safety-good{background:var(--surface)}
`;
// The attribute is named twice to outrank the classic theme and state rules above it.
const MODERN_RULES = MODERN_STYLE.replaceAll('&', 'ha-card[data-look=modern][data-look]');

const ADVANCED_SECTIONS = ['advanced_info', 'advanced_controls'];

class EveusCardEditor extends HTMLElement {
  setConfig(config) {
    this._config = {...config, sections: [...sectionsOf(config)]};
    void this._resolve();
    this._render();
  }
  set hass(hass) { this._hass = hass; void this._resolve(); this._render(); }

  async _resolve() {
    const deviceId = this._config?.device_id || null;
    if (!this._config || !this._hass?.callWS || this._entityLookup?.deviceId === deviceId) return;
    const lookup = this._entityLookup = {deviceId};
    this._ids = undefined;
    let ids;
    try {
      const result = await cardEntities(this._hass, deviceId);
      ids = result?.entities ?? {};
    } catch {
      // Keep the editor usable until entity information is available.
    }
    if (this._entityLookup !== lookup) return;
    this._ids = ids;
    this._render();
  }
  get _hasSoc() { return this._ids && !!this._ids.soc_percent; }
  get _basic() { return this._config.mode ? this._config.mode === 'basic' : this._hasSoc === false; }
  _largeFits(section) {
    const reported = section === 'session' ? liveSessionReported((key) => this._hass?.states?.[this._ids?.[key]]) : undefined;
    return largeFits(this._config, section, reported);
  }
  get _foldDefault() { return this._config.sections.length >= FOLD_MIN_SECTIONS; }
  // Basic mode has no SOC: those rows stay in the config (back on switching to Advanced) but
  // are greyed, last, and out of the ordering.
  _na(key) { return this._basic && ADVANCED_SECTIONS.includes(key); }
  get _usable() { return this._config.sections.filter((s) => !this._na(s)); }

  // The editor speaks Home Assistant's language; the card's own `language` is a setting in it.
  _labels() { return EDITOR_I18N[langOf(null, this._hass)]; }
  _schema() {
    const l = this._labels();
    return [
      {name: 'device_id', selector: {device: {integration: 'eveus'}}},
      {name: 'mode', selector: {select: {options: [{value: 'advanced', label: l.advanced}, {value: 'basic', label: l.basic}]}}},
      {name: 'language', selector: {select: {mode: 'dropdown', options: Object.entries(l.languages).map(([value, label]) => ({value, label}))}}},
      {name: 'look', selector: {select: {options: [{value: 'modern', label: l.looks.modern}, {value: 'classic', label: l.looks.classic}]}}},
      {name: 'fold', selector: {boolean: {}}},
      {name: 'adapt', selector: {boolean: {}}},
    ];
  }
  _sizeOptionsHtml(key, sizes, size, fits) {
    if (sizes.length <= 1) return '';
    const l = this._labels();
    const options = sizes.map((s) => {
      const off = s === 'large' && !fits && size !== 'large';
      const help = off ? ` title="${l.largeHelp}"` : '';
      return `<label${help}><input type="radio" name="size-${key}" data-size="${key}.${s}"${s === size ? ' checked' : ''}${off ? ' disabled' : ''}><span>${l.sizes[s]}</span></label>`;
    }).join('');
    return `<div class="sizes"><span>${l.size}</span>${options}</div>`;
  }
  _sectionsHtml() {
    const l = this._labels(), on = this._config.sections, usable = this._usable;
    const rows = [...usable, ...SECTIONS.filter((s) => !on.includes(s) && !this._na(s)), ...SECTIONS.filter((s) => this._na(s))];
    return rows.map((key) => {
      const [name, hint] = l.names[key], shown = on.includes(key), i = usable.indexOf(key);
      if (this._na(key)) {
        return `<div class="row na"><label><input type="checkbox" data-toggle="${key}"${shown ? ' checked' : ''} disabled><span>${name}<small>${l.advOnly}</small></span></label></div>`;
      }
      const lock = shown && usable.length === 1 ? ' disabled' : '';
      const sizes = sizesOf(key), expandable = shown && ((ITEMS[key]?.length ?? 0) > minItems(key) || sizes.length > 1), open = expandable && this._open?.has(key);
      const expand = expandable ? `<button type="button" data-expand="${key}" class="${open ? 'open' : ''}" title="${l.itemsTitle}" aria-expanded="${!!open}"><ha-icon icon="mdi:tune-variant"></ha-icon></button>` : '';
      const hide = this._config.hide || [], left = (ITEMS[key] || []).filter((i) => !hide.includes(`${key}.${i}`)).length;
      const size = this._sizeOf(key), fits = this._largeFits(key);
      const sizeRow = this._sizeOptionsHtml(key, sizes, size, fits);
      const items = open ? `<div class="items">${(ITEMS[key] || []).map((i) => {
        const id = `${key}.${i}`, on = !hide.includes(id);
        return `<label><input type="checkbox" data-item="${id}"${on ? ' checked' : ''}${on && left <= minItems(key) ? ' disabled' : ''}><span>${l.items[key][i]}</span></label>`;
      }).join('')}${sizeRow}</div>` : '';
      const move = (dir, off) => `<button type="button" data-move="${key}" data-dir="${dir}"${off ? ' disabled' : ''} title="${dir < 0 ? l.up : l.down}"><ha-icon icon="mdi:chevron-${dir < 0 ? 'up' : 'down'}"></ha-icon></button>`;
      return `<div class="row${shown ? '' : ' off'}"><label><input type="checkbox" data-toggle="${key}"${shown ? ' checked' : ''}${lock}><span>${name}${hint ? `<small>${hint}</small>` : ''}</span></label>`
        + expand + (shown ? move(-1, i === 0) + move(1, i === usable.length - 1) : '') + '</div>' + items;
    }).join('');
  }
  _emit(sections) {
    // The first edit turns a saved layout into the sections it stood for.
    const {layout, ...rest} = this._config;
    this._config = {...rest, sections};
    this._render();
    this.dispatchEvent(new CustomEvent('config-changed', {detail: {config: this._config}, bubbles: true, composed: true}));
  }
  _toggle(key) {
    const on = this._config.sections;
    if (this._na(key)) return;
    if (on.includes(key)) { if (this._usable.length > 1) this._emit(on.filter((s) => s !== key)); }
    else this._emit([...on, key]);
  }
  // Swaps with the next usable neighbour, so a greyed SOC row in between never eats a tap.
  _move(key, dir) {
    const on = [...this._config.sections], usable = this._usable, k = usable.indexOf(key), other = usable[k + dir];
    if (k < 0 || !other) return;
    const i = on.indexOf(key), j = on.indexOf(other);
    [on[i], on[j]] = [on[j], on[i]];
    this._emit(on);
  }
  _resetOrder() { this._emit([...SECTIONS]); }
  // A foldable section follows the card's folding until it is given its own size.
  _sizeDefault(key) { return FOLDABLE.includes(key) && (this._config.fold ?? this._foldDefault) ? 'small' : 'normal'; }
  _sizeOf(key) { return this._config.size?.[key] ?? this._sizeDefault(key); }
  // Only what differs from the default is written; Large waits until the section shows two items or fewer.
  _setSize(key, value) {
    if (!sizesOf(key).includes(value) || (value === 'large' && !this._largeFits(key))) { this._render(); return; }
    const size = {...this._config.size};
    if (value === this._sizeDefault(key)) delete size[key]; else size[key] = value;
    this._writeSize(size);
  }
  _writeSize(size) {
    const rest = {...this._config};
    delete rest.size;
    delete rest.layout;
    this._config = Object.keys(size).length ? {...rest, size} : rest;
    this._render();
    this.dispatchEvent(new CustomEvent('config-changed', {detail: {config: this._config}, bubbles: true, composed: true}));
  }
  _expand(key) {
    this._open = this._open || new Set();
    if (!this._open.delete(key)) this._open.add(key);
    this._render();
  }
  // Items hide one at a time; a section keeps at least one (see minItems). An empty list is not written.
  _toggleItem(id) {
    const [section, item] = id.split('.'), hide = [...(this._config.hide || [])];
    if (!ITEMS[section]?.includes(item)) return;
    if (hide.includes(id)) hide.splice(hide.indexOf(id), 1);
    else if (ITEMS[section].filter((i) => !hide.includes(`${section}.${i}`)).length > minItems(section)) hide.push(id);
    else { this._render(); return; }
    const rest = {...this._config};
    delete rest.hide;
    delete rest.layout;
    this._config = hide.length ? {...rest, hide} : rest;
    // A shown item that makes the section too long for Large returns it to Normal.
    if (this._config.size?.[section] === 'large' && !this._largeFits(section)) {
      const size = {...this._config.size};
      delete size[section];
      // Counters default to Small on a long card. Removing Large alone
      // would fold them, rather than keep the now wider section at Normal.
      if (this._sizeDefault(section) === 'small') size[section] = 'normal';
      const kept = {...this._config};
      delete kept.size;
      this._config = Object.keys(size).length ? {...kept, size} : kept;
    }
    this._render();
    this.dispatchEvent(new CustomEvent('config-changed', {detail: {config: this._config}, bubbles: true, composed: true}));
  }

  _render() {
    if (!this._config || typeof document === 'undefined') return;
    if (!this._list) {
      this.innerHTML = `<style>${EDITOR_CSS}</style><div class="form"></div><div class="head"><b></b><button type="button" class="reset"></button></div><div class="list"></div>`;
      this._list = this.querySelector('.list');
      this.addEventListener('click', (e) => {
        const b = e.target.closest?.('button');
        if (b?.dataset.move) this._move(b.dataset.move, Number(b.dataset.dir));
        else if (b?.dataset.expand) this._expand(b.dataset.expand);
        else if (b?.classList.contains('reset')) this._resetOrder();
      });
      this.addEventListener('change', (e) => {
        if (e.target.dataset?.toggle) this._toggle(e.target.dataset.toggle);
        else if (e.target.dataset?.item) this._toggleItem(e.target.dataset.item);
        else if (e.target.dataset?.size) this._setSize(...e.target.dataset.size.split('.'));
      });
    }
    const l = this._labels();
    this.querySelector('.head b').textContent = l.head;
    this.querySelector('.head .reset').textContent = l.reset;
    this._list.innerHTML = this._sectionsHtml();
    if (!this._hass) return;
    if (!this._form) {
      this._form = document.createElement('ha-form');
      this._form.computeLabel = (f) => ({device_id: this._labels().device, mode: this._labels().mode, language: this._labels().language, look: this._labels().look, fold: this._labels().fold, adapt: this._labels().adapt})[f.name];
      this._form.computeHelper = (f) => ({mode: this._labels().modeHelp, look: this._labels().lookHelp, fold: this._labels().foldHelp, adapt: this._labels().adaptHelp})[f.name];
      this._form.addEventListener('value-changed', (e) => {
        e.stopPropagation();
        const {device_id, mode, language, look, fold, adapt} = e.detail.value, next = {...this._config};
        // "auto" is the default, so it is not written into the card's YAML.
        for (const [k, v] of Object.entries({device_id, mode, language})) { if (v && v !== 'auto') next[k] = v; else delete next[k]; }
        // Classic is the default, so only Modern is written.
        if (look === 'modern') next.look = look; else delete next.look;
        // Folding follows the card's length unless set the other way.
        if (typeof fold !== 'boolean' || fold === this._foldDefault) delete next.fold; else next.fold = fold;
        // On by default: only Off is written.
        if (adapt === false) next.adapt = false; else delete next.adapt;
        this._config = next;
        void this._resolve();
        this._render();
        this.dispatchEvent(new CustomEvent('config-changed', {detail: {config: next}, bubbles: true, composed: true}));
      });
      this.querySelector('.form').appendChild(this._form);
    }
    this._form.hass = this._hass;
    this._form.schema = this._schema();
    this._form.data = {device_id: this._config.device_id, mode: this._config.mode, language: this._config.language || 'auto', look: this._config.look || 'classic', fold: this._config.fold ?? this._foldDefault, adapt: this._config.adapt !== false};
  }
}
const EDITOR_CSS = `
.form{margin-bottom:12px}
.head{display:flex;align-items:center;justify-content:space-between;margin:0 0 6px}
.head button{border:0;background:none;color:var(--primary-color);font:inherit;cursor:pointer}
.row{display:flex;align-items:center;gap:4px;min-height:44px;border-bottom:1px solid var(--divider-color)}
.row label{display:flex;align-items:center;gap:10px;flex:1;min-width:0;cursor:pointer}
.row input{width:20px;height:20px;margin:0;accent-color:var(--primary-color)}
.row span{display:flex;flex-direction:column}.row small{color:var(--secondary-text-color)}
.row.off span{opacity:.55}.row.na{opacity:.4}.row.na label{cursor:default}
.row button{display:flex;width:40px;height:40px;align-items:center;justify-content:center;border:0;border-radius:50%;background:none;color:var(--primary-text-color);cursor:pointer}
.row button:disabled{opacity:.25;cursor:default}
.row button.open{color:var(--primary-color)}
.items{display:flex;flex-wrap:wrap;gap:4px 14px;padding:6px 0 10px 30px;border-bottom:1px solid var(--divider-color)}
.items label{display:flex;align-items:center;gap:6px;min-height:32px;cursor:pointer}
.items input{width:18px;height:18px;margin:0;accent-color:var(--primary-color)}
.sizes{display:flex;flex-wrap:wrap;align-items:center;gap:4px 14px;width:100%}.sizes>span{color:var(--secondary-text-color)}
.sizes label:has(input:disabled){opacity:.45;cursor:default}
`;
// The integration and a hand-added resource may both load this file: first copy wins.
if (!customElements.get?.('eveus-card')) {
  customElements.define('eveus-card', EveusCard);
  customElements.define('eveus-card-editor', EveusCardEditor);
}
window.customCards = window.customCards || [];
if (!window.customCards.some((c) => c.type === 'eveus-card')) {
  window.customCards.push({type: 'eveus-card', name: 'Eveus EV Charger', description: 'Mobile-first Eveus card: pick, hide and reorder its sections', preview: true});
}
