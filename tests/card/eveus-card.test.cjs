const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const sourcePath = require('node:path').join(__dirname, '../../custom_components/eveus/frontend/eveus-card.js');
const source = fs.readFileSync(sourcePath, 'utf8');
const runCard = (sandbox) => vm.runInNewContext(source, sandbox, {filename: sourcePath});
function setup(max = 16, step = 1) {
  const registry = {}, timers = new Map(); let timer = 0;
  class HTMLElement {
    attachShadow() { return this.shadowRoot = {innerHTML:'', addEventListener(){}, querySelector(){return null;}}; }
  }
  const sandbox = {HTMLElement, console, setTimeout(fn){timers.set(++timer, fn);return timer;}, clearTimeout(id){timers.delete(id);},
    customElements:{define:(k,v)=>registry[k]=v}, window:{customCards:[]}};
  runCard(sandbox);
  const card = new registry['eveus-card'](); card.setConfig({sections:['current']});
  const st = (state,attributes={})=>({state:String(state),attributes});
  const states = {'sensor.state':st('Charging'),'number.amps':st(10,{min:6,max,step}),'sensor.amps':st(8.4)};
  const calls=[];
  const hass = {states,callWS:async()=>({entities:{state:'sensor.state',charging_current:'number.amps',current:'sensor.amps'}}),
    callService:async(...args)=>{calls.push(args);}};
  card._ids={state:'sensor.state',charging_current:'number.amps',current:'sensor.amps'};card._resolved=true;card.hass=hass;
  const slide=(v,commit=true)=>card._onSlide({target:{dataset:{slide:'current'},value:String(v)}},commit);
  return {card,states,calls,hass,slide,timers};
}
for(const max of [16,32,40,48]) test(`model maximum ${max} A and actual current`,()=>{
  const {card,slide,calls}=setup(max);
  assert.match(card.shadowRoot.innerHTML,new RegExp(`max="${max}"`));
  assert.match(card.shadowRoot.innerHTML,/8.4 A/);
  slide(max+1); assert.equal(calls.length,0); assert.equal(card._draft,null);
});
test('increase waits for confirmation; decrease sends once; rendering never sends', async()=>{
  const {card,slide,calls,hass}=setup(32);
  card.hass=hass; assert.equal(calls.length,0);
  slide(24,false); slide(24); assert.equal(calls.length,0);assert.equal(card._asking,true);
  await card._confirm();assert.equal(calls.length,1);assert.equal(calls[0][2].value,24);
  await card._confirm();assert.equal(calls.length,1);
  const x=setup(); x.slide(8);assert.equal(x.calls.length,1);assert.equal(x.calls[0][2].value,8);
});
test('unanswered confirmation expires',()=>{
  const {card,slide,timers,calls}=setup();slide(14);
  for(const fn of [...timers.values()]) fn();
  assert.equal(card._draft,null);assert.equal(card._asking,false);assert.equal(calls.length,0);
});
test('bounds update without a state change cancels unsafe confirmation',async()=>{
  const {card,slide,states,hass,calls}=setup(32);slide(24);
  states['number.amps']={...states['number.amps'],attributes:{...states['number.amps'].attributes,max:16}};card.hass=hass;
  assert.match(card.shadowRoot.innerHTML,/max="16"/);
  await card._confirm();assert.equal(calls.length,0);
});
test('offline or unavailable number cannot send a pending confirmation',async()=>{
  for(const id of ['sensor.state','number.amps']) {
    const {card,slide,states,hass,calls}=setup();slide(14);states[id]={...states[id],state:'unavailable'};card.hass=hass;
    await card._confirm();slide(8);assert.equal(calls.length,0);assert.match(card.shadowRoot.innerHTML,/disabled/);
  }
});
test('missing bounds disable; fractional step is enforced',()=>{
  const x=setup();{const {max:_max,...rest}=x.states['number.amps'].attributes;x.states['number.amps']={...x.states['number.amps'],attributes:rest};}x.card.hass=x.hass;x.slide(14);
  assert.equal(x.calls.length,0);assert.match(x.card.shadowRoot.innerHTML,/disabled/);
  const y=setup(16,.5);y.slide(10.2);assert.equal(y.card._draft,null);y.slide(10.5);assert.equal(y.card._asking,true);
});
test('actual-current tick shows only while charging with a non-zero current; draft does not replace it',()=>{
  const {card,states,hass,slide}=setup();slide(14);assert.match(card.shadowRoot.innerHTML,/title="Actual current 8.4 A"/);
  states['sensor.amps']={...states['sensor.amps'],state:'0'};card.hass=hass;assert.match(card.shadowRoot.innerHTML,/class="markers"><\/div>/);
  states['sensor.amps']={...states['sensor.amps'],state:'unavailable'};card.hass=hass;assert.match(card.shadowRoot.innerHTML,/class="markers"><\/div>/);
  states['sensor.amps']={...states['sensor.amps'],state:'8.4'};states['sensor.state']={...states['sensor.state'],state:'Connected'};card.hass=hass;assert.match(card.shadowRoot.innerHTML,/class="markers"><\/div>/);
});
test('disconnect cancels confirmation and draft',async()=>{
  const {card,slide,calls}=setup();slide(14);card.disconnectedCallback();await card._confirm();assert.equal(calls.length,0);
});
test('rejected service restores actual setting and shows a dismissible error',async()=>{
  const {card,slide,hass}=setup();hass.callService=async()=>{throw Error('rejected');};slide(14);await card._confirm();
  assert.equal(card._draft,null);
  assert.match(card.shadowRoot.innerHTML,/<button class=\"message cmd-error\" role=\"alert\" data-dismiss-error[^>]*>Could not set current<\/button>/);
  card._onClick({target:{closest:(s) => s === '[data-dismiss-error]' ? {} : null}});
  assert.doesNotMatch(card.shadowRoot.innerHTML,/Could not set current/);
});
test('a refused current change error clears itself',async()=>{
  const {card,slide,hass,timers}=setup();hass.callService=async()=>{throw Error('rejected');};slide(14);await card._confirm();
  assert.match(card.shadowRoot.innerHTML,/Could not set current/);
  for(const fn of [...timers.values()]) fn();
  assert.doesNotMatch(card.shadowRoot.innerHTML,/Could not set current/);
});
test('moving the current slider preserves the refused-change timeout; a committed change clears it',async()=>{
  const first=setup();first.hass.callService=async()=>{throw Error('rejected');};first.slide(14);await first.card._confirm();
  first.slide(13,false);
  assert.match(first.card.shadowRoot.innerHTML,/Could not set current/);
  for(const fn of [...first.timers.values()]) fn();
  assert.doesNotMatch(first.card.shadowRoot.innerHTML,/Could not set current/);

  const next=setup();next.hass.callService=async()=>{throw Error('rejected');};next.slide(14);await next.card._confirm();
  next.slide(13);
  assert.equal(next.card._asking,true);
  assert.doesNotMatch(next.card.shadowRoot.innerHTML,/Could not set current/);
});

test('module label stays Current and actual reading is only a scale marker',()=>{
  const {card,states,hass}=setup();
  assert.match(card.shadowRoot.innerHTML,/class="mk"/);
  assert.doesNotMatch(card.shadowRoot.innerHTML,/class="actual"/);
  states['sensor.state']={...states['sensor.state'],state:'unavailable'};card.hass=hass;
  assert.match(card.shadowRoot.innerHTML,/class="label">Current</);
});

function setupLimits({advanced=true,suspended=false,online=true}={}) {
  const registry = {};
  class HTMLElement {
    attachShadow() { return this.shadowRoot = {innerHTML:'', addEventListener(){}, querySelector(){return null;}}; }
  }
  const sandbox = {HTMLElement, console, setTimeout, clearTimeout,
    customElements:{define:(k,v)=>registry[k]=v}, window:{customCards:[]}};
  runCard(sandbox);
  const card = new registry['eveus-card'](); card.setConfig({sections:['limits']});
  const st = (state,attributes={})=>({state:String(state),attributes});
  const states = {
    'sensor.state':st(online?'Charging':'unavailable'),
    'switch.disable':st(suspended?'on':'off'),
    'switch.energy':st('on'),'switch.time':st('off'),'switch.cost':st('on'),
    'number.energy':st(25,{min:0,max:100,step:1,unit_of_measurement:'kWh'}),
    'number.time':st(120,{min:0,max:1440,step:5,unit_of_measurement:'min'}),
    'number.cost':st(500,{min:0,max:10000,step:1,unit_of_measurement:'UAH'}),
  };
  const entities = {state:'sensor.state',limit_disable_all:'switch.disable',
    limit_energy_enabled:'switch.energy',limit_time_enabled:'switch.time',limit_cost_enabled:'switch.cost',
    limit_energy:'number.energy',limit_time:'number.time',limit_cost:'number.cost'};
  if (advanced) {
    states['switch.soc']=st('on');states['number.soc']=st(80,{min:0,max:100,step:1,unit_of_measurement:'%'});
    entities.limit_soc_enabled='switch.soc';entities.target_soc='number.soc';
    states['sensor.soc_pct']=st(44,{unit_of_measurement:'%'});entities.soc_percent='sensor.soc_pct'; // Advanced = the integration publishes an SOC
  }
  const calls=[];
  const hass={states,callWS:async()=>({entities}),callService:async(...args)=>{calls.push(args);}};
  card._ids=entities;card._resolved=true;card.hass=hass;
  return {card,states,calls,hass};
}

test('limits render four compact peer tiles in one row with the global override above',()=>{
  const {card}=setupLimits();
  const html=card.shadowRoot.innerHTML;
  assert.match(html,/class="limits-grid four /);
  assert.equal((html.match(/class="limit-tile/g)||[]).length,4);
  assert.match(html,/Disable all/);
  assert.match(html,/SOC/);assert.match(html,/Energy/);assert.match(html,/Time/);assert.match(html,/Cost/);
  // Units ride in the tile header so the number keeps its full size in a 4-wide row.
  assert.match(html,/Time<small class="tile-unit">min<\/small>[^]*data-fit>120<\/b>/);
});

test('Disable all calls only the existing global override and visibly suspends saved limits',async()=>{
  const {card,calls}=setupLimits({suspended:true});
  assert.match(card.shadowRoot.innerHTML,/limits-grid four suspended/);
  assert.doesNotMatch(card.shadowRoot.innerHTML,/limit-tile active/);
  await card._toggleLimit('limit_disable_all');
  assert.equal(JSON.stringify(calls),JSON.stringify([['switch','turn_off',{entity_id:'switch.disable'}]]));
});

test('limit toggles and thresholds use their existing switch and number entities',async()=>{
  const {card,calls}=setupLimits();
  await card._toggleLimit('limit_time_enabled');
  await card._stepLimit('limit_time',1);
  assert.equal(JSON.stringify(calls[0]),JSON.stringify(['switch','turn_on',{entity_id:'switch.time'}]));
  assert.equal(JSON.stringify(calls[1]),JSON.stringify(['number','set_value',{entity_id:'number.time',value:125}]));
});

test('a switch OFF command needs explicit off feedback', async () => {
  for (const feedback of ['unavailable', 'unknown', null]) {
    const {card, hass, states, calls, timers} = setupAll({
      sections: ['limits'], over: {limit_energy_enabled: ['switch.lee', 'on']},
    });
    await card._toggleLimit('limit_energy_enabled');
    await card._confirmGuard();
    assert.equal(calls[0]?.[1], 'turn_off');
    const timer = card._limitTimers.limit_energy_enabled;

    if (feedback === null) delete states['switch.lee'];
    else states['switch.lee'] = {state: feedback, attributes: {}};
    card.hass = hass;
    assert.equal(card._limitPending.limit_energy_enabled, false, `${feedback} cannot confirm off`);
    assert.ok(timers.has(timer));

    states['switch.lee'] = {state: 'on', attributes: {}};
    card.hass = hass;
    assert.ok(timers.has(timer));
    if (feedback === 'unavailable') {
      timers.get(timer)();
      assert.equal(card._commandError, 'timeout');
    } else {
      states['switch.lee'] = {state: 'off', attributes: {}};
      card.hass = hass;
      assert.equal(card._limitPending.limit_energy_enabled, undefined);
      assert.ok(!timers.has(timer));
    }
  }
});

test('reconfiguring clears pending limit feedback timers',()=>{
  const {card,timers}=setupAll({sections:['limits']});
  card._setLimitPending('limit_time',61);
  const previous=card._limitTimers.limit_time;
  assert.equal(timers.has(previous),true);
  card.setConfig({sections:['limits']});
  assert.equal(timers.has(previous),false);
  assert.equal(card._limitPending.limit_time,undefined);
});

test('a late failed limit command keeps feedback for a newer command',async()=>{
  const {card,hass}=setupAll({sections:['limits']});
  const pending=[];
  hass.callService=()=>new Promise((resolve,reject)=>pending.push({resolve,reject}));
  const first=card._stepLimit('limit_time',1);
  const second=card._stepLimit('limit_time',1);
  assert.equal(card._limitPending.limit_time,62);
  pending[0].reject(Error('first command failed'));
  await first;
  assert.equal(card._limitPending.limit_time,62);
  pending[1].resolve();
  await second;
});

test('a late failed select command keeps the newer choice',async()=>{
  const {card,hass}=setupAll({sections:['adaptive']});
  const pending=[];
  hass.callService=()=>new Promise((resolve,reject)=>pending.push({resolve,reject}));
  const first=card._selectOption('adaptive_mode','Auto');
  const second=card._selectOption('adaptive_mode','Power');
  assert.equal(card._limitPending.adaptive_mode,'Power');
  pending[0].reject(Error('first command failed'));
  await first;
  assert.equal(card._limitPending.adaptive_mode,'Power');
  pending[1].resolve();
  await second;
});

test('a late failed schedule-time command keeps the newer time',async()=>{
  const {card,hass}=setupAll({sections:['schedules'],over:SCHED});
  const pending=[];
  hass.callService=()=>new Promise((resolve,reject)=>pending.push({resolve,reject}));
  card._editingTime='schedule_1_start';card._timeValue='22:00';
  const first=card._commitTime();
  card._editingTime='schedule_1_start';card._timeValue='21:00';
  const second=card._commitTime();
  assert.equal(card._limitPending.schedule_1_start,'21:00:00');
  pending[0].reject(Error('first command failed'));
  await first;
  assert.equal(card._limitPending.schedule_1_start,'21:00:00');
  pending[1].resolve();
  await second;
});

test('Basic mode omits unsupported SOC and lets the three native limits fill the row',()=>{
  const {card}=setupLimits({advanced:false});
  const html=card.shadowRoot.innerHTML;
  assert.match(html,/class="limits-grid three /);
  assert.equal((html.match(/class="limit-tile/g)||[]).length,3);
  assert.doesNotMatch(html,/>SOC</);
});

test('offline limits remain informative but cannot operate',async()=>{
  const {card,calls}=setupLimits({online:false});
  assert.match(card.shadowRoot.innerHTML,/class="limits off"/);
  await card._toggleLimit('limit_energy_enabled');
  await card._stepLimit('limit_energy',1);
  assert.equal(calls.length,0);
});

test('tapping a limit value opens an inline editor bound to its entity bounds',()=>{
  const {card}=setupLimits();
  card._startLimitEdit('limit_time');
  const html=card.shadowRoot.innerHTML;
  assert.match(html,/data-limit-edit="limit_time"/);
  assert.match(html,/value="120"/);
  assert.match(html,/min="0"/);
  assert.match(html,/max="1440"/);
  assert.match(html,/step="5"/);
});

test('committing an inline edit rounds to the nearest step and clamps to bounds, then sends once',async()=>{
  const {card,calls}=setupLimits();
  card._startLimitEdit('limit_time');
  await card._commitLimitEdit('limit_time',503);
  assert.equal(JSON.stringify(calls[0]),JSON.stringify(['number','set_value',{entity_id:'number.time',value:505}]));
  assert.equal(card._editingLimit,null);
  const {card:c2,calls:c2calls}=setupLimits();
  c2._startLimitEdit('limit_cost');
  await c2._commitLimitEdit('limit_cost',99999);
  assert.equal(JSON.stringify(c2calls[0]),JSON.stringify(['number','set_value',{entity_id:'number.cost',value:10000}]));
});

test('an unparsable or unchanged inline edit sends nothing',async()=>{
  const {card,calls}=setupLimits();
  card._startLimitEdit('limit_energy');
  await card._commitLimitEdit('limit_energy','abc');
  assert.equal(calls.length,0);
  card._startLimitEdit('limit_energy');
  await card._commitLimitEdit('limit_energy',25);
  assert.equal(calls.length,0);
});

test('offline cannot open the inline editor',()=>{
  const {card}=setupLimits({online:false});
  card._startLimitEdit('limit_energy');
  assert.equal(card._editingLimit,null);
});

function setupSafety({online=true,box=20,plug=12,leak=0,conn=98,ground='Connected',protection='on',socket=null,currentMax=32,reve=false}={}) {
  const registry = {};
  class HTMLElement extends EventTarget {
    attachShadow() { return this.shadowRoot = {innerHTML:'', addEventListener(){}, querySelector(){return null;}}; }
  }
  const sandbox = {HTMLElement, CustomEvent, console, setTimeout, clearTimeout,
    customElements:{define:(k,v)=>registry[k]=v}, window:{customCards:[]}};
  runCard(sandbox);
  const card = new registry['eveus-card'](); card.setConfig({sections:['safety']});
  const st = (state,attributes={})=>({state:String(state),attributes});
  const states = {
    'sensor.state':st(online?'Charging':'unavailable'),
    'sensor.box':st(box,{unit_of_measurement:'°C'}),
    'sensor.plug':st(plug,{unit_of_measurement:'°C'}),
    'sensor.leak':st(leak,{unit_of_measurement:'mA'}),
    'sensor.conn':st(conn,{unit_of_measurement:'%'}),
    'sensor.ground':st(ground),
    'switch.protection':st(protection),
    'number.current':st(16,{min:7,max:socket==='on'?16:currentMax,step:1,unit_of_measurement:'A'}),
  };
  const entities = {state:'sensor.state',box_temperature:'sensor.box',plug_temperature:'sensor.plug',
    leakage_current:'sensor.leak',connection_quality:'sensor.conn',ground:'sensor.ground',ground_protection:'switch.protection',
    charging_current:'number.current'};
  if (socket !== null) { states['switch.socket']=st(socket); entities.household_socket_16_a='switch.socket'; }
  if (reve) { states['binary_sensor.reve']=st('on'); entities.reve_api='binary_sensor.reve'; }
  const calls=[];
  const hass={states,callWS:async()=>({entities}),callService:async(...args)=>{calls.push(args);}};
  card._ids=entities;card._resolved=true;card.hass=hass;
  return {card,states,calls,hass};
}

test('safety is one thin row (the .sl pattern, not a boxed limits grid), icon-identified items',()=>{
  const {card}=setupSafety();
  const html=card.shadowRoot.innerHTML;
  assert.match(html,/class="sl safety /);
  assert.doesNotMatch(html,/class="limits-grid/);
  assert.doesNotMatch(html,/class="limit-tile/);
  assert.match(html,/title="Box temperature/);assert.match(html,/title="Plug temperature/);
  assert.match(html,/title="Ground: tap to arm\/disarm protection"/);assert.match(html,/title="Leakage current/);
  assert.match(html,/20°/);assert.match(html,/12°/);assert.match(html,/>OK</);assert.match(html,/0<small>mA/);
});

test('normal readings render the good color, not bad',()=>{
  const {card}=setupSafety();
  const html=card.shadowRoot.innerHTML;
  assert.doesNotMatch(html,/safety-value bad/);
  assert.doesNotMatch(html,/<i class="bad">/);
});

test('high temperature turns only that reading bad, the other stays good',()=>{
  const {card}=setupSafety({box:85,plug:12});
  const html=card.shadowRoot.innerHTML;
  assert.match(html,/safety-value bad">85°/);
  assert.match(html,/safety-value good">12°/);
});

test('a high leakage reading is shown without colour: the charger trip is the alarm (#25)',()=>{
  const {card}=setupSafety({leak:32});
  assert.match(card.shadowRoot.innerHTML,/safety-value ">32<small>mA/);
  assert.equal(card._safetyStatus(),'good');
});

test('a fractional leakage reading keeps one decimal',()=>{
  const {card}=setupSafety({leak:0.34});
  assert.match(card.shadowRoot.innerHTML,/safety-value ">0\.3<small>mA/);
});

test('ground not connected is bad even while protection stays on',()=>{
  const {card}=setupSafety({ground:'Not Connected'});
  const html=card.shadowRoot.innerHTML;
  assert.match(html,/safety-value bad">Bad</);
  assert.match(html,/<i class="good">/);
});

test('ground protection off marks its dot bad and the toggle unchecked',()=>{
  const {card}=setupSafety({protection:'off'});
  const html=card.shadowRoot.innerHTML;
  assert.match(html,/<i class="bad">/);
  assert.match(html,/aria-checked="false"/);
});

test('toggling ground protection uses the existing switch entity',async()=>{
  const {card,calls}=setupSafety({protection:'off'});
  await card._toggleLimit('ground_protection');
  assert.equal(JSON.stringify(calls),JSON.stringify([['switch','turn_on',{entity_id:'switch.protection'}]]));
});

test('unknown readings show a dash with no color class',()=>{
  const {card,states,hass}=setupSafety();
  states['sensor.box']={...states['sensor.box'],state:'unknown'};
  states['sensor.ground']={...states['sensor.ground'],state:'unavailable'};
  states['switch.protection']={...states['switch.protection'],state:'unavailable'};
  card.hass=hass;
  const html=card.shadowRoot.innerHTML;
  assert.match(html,/safety-value ">—°/);
  assert.match(html,/safety-value ">—</);
  assert.match(html,/aria-label="Ground protection"[^>]*\bdisabled\b/);
});

test('a reading the firmware does not provide is hidden while the charger answers (REVE: plug, leakage)',()=>{
  const {card,states,hass}=setupSafety();
  states['sensor.plug']={...states['sensor.plug'],state:'unavailable'};
  states['sensor.leak']={...states['sensor.leak'],state:'unavailable'};
  card.hass=hass;
  const html=card.shadowRoot.innerHTML;
  assert.doesNotMatch(html,/data-more-info="plug_temperature"/);
  assert.doesNotMatch(html,/data-more-info="leakage_current"/);
  assert.match(html,/data-more-info="box_temperature"/);
  assert.match(html,/data-limit-toggle="ground_protection"/);
  assert.match(html,/data-more-info="connection_quality"/);
  assert.match(html,/class="sl safety safety-good"/);
});

test('while the charger is away every safety item stays in place, dashed',()=>{
  const {card,states,hass}=setupSafety({online:false});
  for (const id of ['sensor.box','sensor.plug','sensor.leak']) states[id]={...states[id],state:'unavailable'};
  card.hass=hass;
  const html=card.shadowRoot.innerHTML;
  for (const key of ['box_temperature','plug_temperature','leakage_current']) assert.match(html,new RegExp(`data-more-info="${key}"`));
});

test('offline safety row is visibly disabled and cannot toggle',async()=>{
  const {card,calls}=setupSafety({online:false});
  assert.match(card.shadowRoot.innerHTML,/class="sl safety off"/);
  await card._toggleLimit('ground_protection');
  assert.equal(calls.length,0);
});

test('every item has its own icon, matched to the entity it represents',()=>{
  const {card}=setupSafety();
  const html=card.shadowRoot.innerHTML;
  for (const icon of ['mdi:ev-station"','mdi:ev-plug-type2"','mdi:current-dc"']) {
    assert.match(html,new RegExp(icon.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')));
  }
  assert.match(html,/class="safety-ground-icon"/);
});

test('Connection quality icon reflects its own Excellent/Good/Fair/Poor/Critical brackets, independent of the good/bad text color',()=>{
  assert.match(setupSafety({conn:98}).card.shadowRoot.innerHTML,/mdi:wifi-strength-4"/);
  assert.match(setupSafety({conn:90}).card.shadowRoot.innerHTML,/mdi:wifi-strength-3"/);
  assert.match(setupSafety({conn:70}).card.shadowRoot.innerHTML,/mdi:wifi-strength-2"/);
  assert.match(setupSafety({conn:50}).card.shadowRoot.innerHTML,/mdi:wifi-strength-1"/);
  assert.match(setupSafety({conn:10}).card.shadowRoot.innerHTML,/mdi:wifi-strength-alert-outline"/);
});

test('tapping a read-only item fires hass-more-info for its own entity; tapping Ground still toggles',()=>{
  const {card}=setupSafety();
  const events=[];
  card.addEventListener('hass-more-info',(e)=>events.push(e.detail.entityId));
  card._moreInfo('box_temperature');
  card._moreInfo('leakage_current');
  card._moreInfo('connection_quality');
  assert.deepEqual(events,['sensor.box','sensor.leak','sensor.conn']);
  card._moreInfo('not_a_real_key');
  assert.equal(events.length,3);
});

test('Connection quality renders alongside the other readings, colored by its own metric, and never affects the card-wide alert',()=>{
  const strong=setupSafety({conn:98});
  assert.match(strong.card.shadowRoot.innerHTML,/safety-value good">98<small>%/);
  const weak=setupSafety({conn:40});
  assert.match(weak.card.shadowRoot.innerHTML,/safety-value bad">40<small>%/);
  assert.equal(weak.card._safetyStatus(),'good');
});

test('safety row tint: good when everything is fine, bad the moment one reading trips, none when offline — scoped to the row, not the whole card',()=>{
  const good=setupSafety();
  assert.match(good.card.shadowRoot.innerHTML,/class="sl safety safety-good"/);
  assert.doesNotMatch(good.card.shadowRoot.innerHTML,/<ha-card class=/);
  const bad=setupSafety({box:85});
  assert.match(bad.card.shadowRoot.innerHTML,/class="sl safety safety-bad"/);
  assert.doesNotMatch(bad.card.shadowRoot.innerHTML,/<ha-card class=/);
  const offline=setupSafety({online:false});
  assert.doesNotMatch(offline.card.shadowRoot.innerHTML,/class="[^"]*safety-(good|bad)/);
});

// ---------- Status, Actions and the card-level alert strip ----------
function setupStatus({state='Charging',reason='Charging',substate='No Limits',stop='off',one='off',ocpp='off',sections=['status','actions'],changed,reve=false}={}) {
  const registry = {}, timers = new Map(); let timer = 0;
  class HTMLElement extends EventTarget {
    attachShadow() { return this.shadowRoot = {innerHTML:'', addEventListener(){}, querySelector(){return null;}}; }
  }
  const sandbox = {HTMLElement, CustomEvent, console, Date, setTimeout(fn){timers.set(++timer, fn);return timer;}, clearTimeout(id){timers.delete(id);},
    customElements:{define:(k,v)=>registry[k]=v}, window:{customCards:[]}};
  runCard(sandbox);
  const card = new registry['eveus-card'](); card.setConfig({sections});
  const st = (s,attributes={})=>({state:String(s),attributes,last_changed:changed});
  const states = {'sensor.state':st(state),'sensor.reason':st(reason),'sensor.sub':st(substate),
    'switch.stop':st(stop),'switch.one':st(one),'switch.ocpp':st(ocpp)};
  const entities = {state:'sensor.state',not_charging_reason:'sensor.reason',substate:'sensor.sub',
    stop_charging:'switch.stop',one_charge:'switch.one',connect_to_ocpp:'switch.ocpp'};
  // REVE is the charger that has a REVE API sensor.
  if(reve){ states['binary_sensor.api']=st('on'); entities.reve_api='binary_sensor.api'; }
  const calls=[];
  const hass={states,callWS:async()=>({entities}),callService:async(...args)=>{calls.push(args);}};
  card._ids=entities;card._resolved=true;card.hass=hass;
  const html=()=>card.shadowRoot.innerHTML.replace(/<style>[\s\S]*?<\/style>/,'');
  return {card,states,calls,hass,timers,html,sandbox};
}

test('REVE has no OCPP button: the card offers One charge and Stop only, and Eveus firmware keeps all three',()=>{
  const r=setupStatus({sections:['actions'],reve:true});
  const a=r.html();
  assert.doesNotMatch(a,/connect_to_ocpp/);
  assert.doesNotMatch(a,/>OCPP</);
  for(const k of ['one_charge','stop_charging']) assert.match(a,new RegExp(`data-status-toggle="${k}"`));
  assert.match(a,/>One charge<[^]*>Stop</);
  // The switch is still there for anything else that uses it; the card just does not offer it.
  assert.equal(r.card._ids.connect_to_ocpp,'switch.ocpp');
  const e=setupStatus({sections:['actions']}).html();
  assert.match(e,/data-status-toggle="connect_to_ocpp"/);
});

test('status is one full-width row with state and note; OCPP/One/Stop live in their own Actions section',()=>{
  const s=setupStatus({sections:['status']}).html();
  assert.match(s,/class="sl status/);
  assert.match(s,/>Charging</);
  assert.doesNotMatch(s,/data-status-toggle/);
  const a=setupStatus({sections:['actions']}).html();
  assert.match(a,/class="panel actions/);
  for(const k of ['connect_to_ocpp','one_charge','stop_charging']) assert.match(a,new RegExp(`data-status-toggle="${k}"`));
  assert.match(a,/>OCPP<[^]*>One charge<[^]*>Stop</);
  assert.doesNotMatch(s+a,/limit_disable_all|Unlimited|No limit/);
});

test('actions say their state in words; a stopped charger offers resume',()=>{
  const a=setupStatus({sections:['actions'],state:'Standby',stop:'on',one:'on'}).html();
  assert.match(a,/act-btn status-one_charge on[^]*>On</);
  assert.match(a,/act-btn status-stop_charging on[^]*>Stopped<[^]*Tap to resume/);
  assert.match(a,/status-connect_to_ocpp[^]*>Off</);
  assert.match(setupStatus({sections:['actions']}).html(),/status-stop_charging[^]*>Stop<[^]*Tap to stop/);
});

test('state colour class: charging good, stopped paused, error bad',()=>{
  assert.match(setupStatus().html(),/status-state charging/);
  const stopped=setupStatus({state:'Standby',stop:'on',reason:'Stopped by User'}).html();
  assert.match(stopped,/status-state paused/);assert.match(stopped,/>Stopped</);
  assert.match(setupStatus({state:'Error',substate:'Grounding Error'}).html(),/status-state fault/);
});

test('not-charging reason is shown when it adds something, hidden when it repeats the state',()=>{
  assert.match(setupStatus({state:'Connected',reason:'Waiting for Car'}).html(),/status-note[^>]*>Waiting for Car</);
  assert.doesNotMatch(setupStatus({state:'Charge Complete',reason:'Charge Complete'}).html(),/status-note/);
  assert.doesNotMatch(setupStatus().html(),/status-note/);
});

test('state 5 that a schedule or limit caused leads with the reason, not "Charge Complete"',()=>{
  // Live 2026-09-26 07:01: the schedule window closed mid-charge; the charger said
  // Charge Complete while the car was not full.
  const held=setupStatus({state:'Charge Complete',reason:'Energy Limit Reached'}).html();
  assert.match(held,/status-state idle">Energy Limit Reached</);
  assert.doesNotMatch(held,/Charge Complete/);
  assert.doesNotMatch(held,/status-note/,'the reason is the headline; saying it twice adds nothing');
  // A stopped charger keeps its own headline, the reason goes underneath.
  const stopped=setupStatus({state:'Charge Complete',reason:'Energy Limit Reached',stop:'on'}).html();
  assert.match(stopped,/status-state paused">Stopped<[^]*status-note">Energy Limit Reached</);
  // Unknown reason: fall back to the charger's own state.
  assert.match(setupStatus({state:'Charge Complete',reason:'unavailable'}).html(),/status-state idle">Charge Complete</);
  assert.match(setupStatus({state:'Charge Complete',reason:'Charge Complete'}).html(),/status-state idle">Charge Complete</);
});

test('error shows its fault as the state text, falling back to Error',()=>{
  assert.match(setupStatus({state:'Error',substate:'Grounding Error'}).html(),/status-state fault">Grounding Error</);
  assert.match(setupStatus({state:'Error',substate:'unknown'}).html(),/status-state fault">Error</);
});

test('OCPP and One toggle their own switches immediately',async()=>{
  const {card,calls}=setupStatus();
  await card._statusToggle('connect_to_ocpp');
  await card._statusToggle('one_charge');
  assert.deepEqual(calls.map(c=>[c[1],c[2].entity_id]),[['turn_on','switch.ocpp'],['turn_on','switch.one']]);
});

test('Stop during charging asks first, confirms on second tap, expires after 4 s',async()=>{
  const {card,calls,timers,html}=setupStatus();
  await card._statusToggle('stop_charging');
  assert.equal(calls.length,0);assert.match(html(),/Sure\?/);
  await card._statusToggle('stop_charging');
  assert.deepEqual(calls.map(c=>[c[1],c[2].entity_id]),[['turn_on','switch.stop']]);
  const x=setupStatus();await x.card._statusToggle('stop_charging');
  for(const fn of [...x.timers.values()]) fn();
  assert.doesNotMatch(x.html(),/Sure\?/);
  await x.card._statusToggle('stop_charging');assert.equal(x.calls.length,0);
});

test('Stop when not charging, and resuming, send without asking',async()=>{
  const idle=setupStatus({state:'Connected'});await idle.card._statusToggle('stop_charging');
  assert.deepEqual(idle.calls.map(c=>c[1]),['turn_on']);
  const stopped=setupStatus({state:'Standby',stop:'on'});await stopped.card._statusToggle('stop_charging');
  assert.deepEqual(stopped.calls.map(c=>c[1]),['turn_off']);
});

test('offline status: readable, buttons disabled, nothing sent',async()=>{
  const {card,calls,html}=setupStatus({state:'unavailable'});
  assert.match(html(),/>Offline</);
  assert.doesNotMatch(html(),/data-status-toggle/,'with Status, offline buttons leave the card');
  const alone=setupStatus({state:'unavailable',sections:['actions']}).html();
  assert.match(alone,/data-status-toggle="stop_charging"[^>]*disabled/);
  await card._statusToggle('stop_charging');assert.equal(calls.length,0);
});

test('alert strip appears at the top when status is hidden and the charger is offline or in error',()=>{
  const ago=new Date(Date.now()-5*60000).toISOString();
  const off=setupStatus({state:'unavailable',sections:['current'],changed:ago}).html();
  assert.match(off,/<ha-card[^>]*><div class="alert-strip offline"/);
  assert.match(off,/Offline · 5m ago/);
  const err=setupStatus({state:'Error',substate:'Box Overheat',sections:['safety']}).html();
  assert.match(err,/<ha-card[^>]*><div class="alert-strip fault"[^]*Box Overheat/);
});

test('no alert strip when healthy, or when the status row already shows the alert',()=>{
  assert.doesNotMatch(setupStatus({sections:['current']}).html(),/alert-strip/);
  assert.doesNotMatch(setupStatus({state:'unavailable',sections:['status','current']}).html(),/alert-strip/);
  assert.doesNotMatch(setupStatus({state:'Error',sections:['current','status']}).html(),/alert-strip/);
});

// ---------- Meter, Battery SOC, SOC settings, Adaptive charging ----------
function setupAll({sections, mode, over={}, charging=true, locale, language, hide, fold, size, look}={}) {
  const registry = {}, timers = new Map(); let timer = 0;
  class HTMLElement extends EventTarget {
    attachShadow() { return this.shadowRoot = {innerHTML:'', addEventListener(){}, querySelector(){return null;}, querySelectorAll(){return [];}}; }
  }
  const sandbox = {HTMLElement, CustomEvent, console, Date, setTimeout(fn){timers.set(++timer, fn);return timer;}, clearTimeout(id){timers.delete(id);},
    customElements:{define:(k,v)=>registry[k]=v}, window:{customCards:[]}};
  runCard(sandbox);
  const card = new registry['eveus-card'](); card.setConfig({sections, ...(mode ? {mode} : {}), ...(language ? {language} : {}), ...(hide ? {hide} : {}), ...(fold === undefined ? {} : {fold}), ...(size ? {size} : {}), ...(look ? {look} : {})});
  const st = (s,attributes={})=>({state:String(s),attributes});
  const base = {
    state:['sensor.state', charging ? 'Charging' : 'Connected'],
    power:['sensor.power',3620,{unit_of_measurement:'W'}], current:['sensor.cur',15.9,{unit_of_measurement:'A'}], voltage:['sensor.voltage',227,{unit_of_measurement:'V'}],
    session_energy:['sensor.se',15.58,{unit_of_measurement:'kWh'}], session_cost:['sensor.sc',67.3,{unit_of_measurement:'UAH'}],
    session_time:['sensor.stime','5h 30m'],
    soc_percent:['sensor.soc',44,{unit_of_measurement:'%'}], time_to_target_soc:['sensor.eta', charging ? '2h 15m' : 'Not charging'],
    energy_to_target_soc:['sensor.etts',26.32,{unit_of_measurement:'kWh'}], cost_to_target_soc:['sensor.ctts',113.72,{unit_of_measurement:'UAH'}],
    charging_finish_time:['sensor.finish', charging ? '2026-09-22T18:40:00+00:00' : 'unavailable'],
    initial_soc:['number.isoc',25,{min:0,max:100,step:1,unit_of_measurement:'%'}],
    target_soc:['number.tsoc',75,{min:0,max:100,step:5,unit_of_measurement:'%'}],
    battery_capacity:['number.cap',75,{min:10,max:160,step:1,unit_of_measurement:'kWh'}],
    soc_correction:['number.corr',10.5,{min:0,max:20,step:.5,unit_of_measurement:'%'}],
    limit_disable_all:['switch.dis','off'], limit_soc_enabled:['switch.socen','on'],
    limit_energy:['number.le',100,{min:0,max:100,step:1,unit_of_measurement:'kWh'}], limit_energy_enabled:['switch.lee','off'],
    limit_time:['number.lt',60,{min:0,max:1440,step:1,unit_of_measurement:'min'}], limit_time_enabled:['switch.lte','off'],
    limit_cost:['number.lc',50,{min:0,max:10000,step:1,unit_of_measurement:'UAH'}], limit_cost_enabled:['switch.lce','off'],
    adaptive_mode:['select.am','Voltage',{options:['Off','Voltage','Auto','Power']}],
    undervoltage_threshold:['number.uv',210,{min:210,max:220,step:1,unit_of_measurement:'V'}],
    adaptive_current_limit:['sensor.acl',7,{unit_of_measurement:'A'}],
    time_drift:['sensor.drift',0,{unit_of_measurement:'s'}],
  };
  const merged={...base,...over};
  const states={}, entities={};
  for(const [k,v] of Object.entries(merged)) { if(!v) continue; entities[k]=v[0]; states[v[0]]=st(v[1],v[2]||{}); }
  const calls=[];
  const hass={states,callWS:async()=>({entities}),callService:async(...args)=>{calls.push(args);},...(locale ? {locale:{language:locale}} : {})};
  card._ids=entities;card._resolved=true;card.hass=hass;
  const html=()=>card.shadowRoot.innerHTML.replace(/<style>[\s\S]*?<\/style>/,'');
  return {card,states,calls,hass,timers,html};
}

test('meter reads like the charger screen: big voltage, power and actual current; no session',()=>{
  const {html}=setupAll({sections:['basic_info'],over:{current:['sensor.cur',15.9,{unit_of_measurement:'A'}]}});
  assert.match(html(),/class="panel meter"/);
  assert.match(html(),/data-more-info="voltage"[^]*>227<small>V[^]*data-more-info="power"[^]*>3\.6<small>kW[^]*data-more-info="current"[^]*>15\.9<small>A/);
  assert.doesNotMatch(html(),/session_energy|soc_percent/);
});
test('meter voltage outside the working band is bad; unknown readings are dashes',()=>{
  assert.match(setupAll({sections:['basic_info'],over:{voltage:['sensor.voltage',200]}}).html(),/meter-value bad"[^>]*>200/);
  assert.doesNotMatch(setupAll({sections:['basic_info']}).html(),/meter-value bad/);
  const x=setupAll({sections:['basic_info'],over:{power:['sensor.power','unavailable']}}).html();
  assert.match(x,/data-more-info="power"[^]*>—</);
});
test('Session is its own thin row: energy, cost (currency after, whole amounts) and duration as separate items',()=>{
  const {html}=setupAll({sections:['session']});
  assert.match(html(),/class="sl session"/);
  assert.match(html(),/>Session</);
  assert.match(html(),/data-more-info="session_energy"[^]*>16<small>kWh[^]*data-more-info="session_cost"[^]*>67<small>₴<\/small>[^]*data-more-info="session_time"[^]*>5h 30m</);
  assert.match(setupAll({sections:['session'],over:{session_cost:['sensor.sc',1234.5,{unit_of_measurement:'UAH'}]}}).html(),/>1\u202f235<small>₴/);
});
test('battery SOC: the battery tile leads with the SOC; the target tile with the time left and the finish time',()=>{
  const {html}=setupAll({sections:['advanced_info']});
  assert.match(html(),/class="panel soc soc-mid"/);
  assert.match(html(),/data-more-info="soc_percent"[^]*<b data-fit="26">≈44<small>%<\/small><\/b>[^]*from 25<small>%/);
  assert.match(html(),/data-more-info="time_to_target_soc"[^]*To 75<small>%[^]*class="soc-finish"[^>]*>\d{2}:\d{2}<[^]*<b data-fit="24">2h15m<\/b>/);
  assert.match(html(),/26<small>kWh[^]*114[^]*to go/);
  assert.match(html(),/soc-base" style="width:25%"/);
  assert.match(html(),/soc-fill" style="left:25%;width:19%"/);
  assert.match(html(),/soc-target" style="left:75%"/);
});
test('battery SOC idle: no time and no finish without a charge — the energy to go leads; reached says so; basic mode renders nothing',()=>{
  const cc={charging_current:['number.cc',12,{min:6,max:32,step:1,unit_of_measurement:'A'}]};
  const idle=setupAll({sections:['advanced_info'],charging:false,over:cc}).html();
  assert.doesNotMatch(idle,/Not charging|soc-finish|≈\d+h|\d{2}:\d{2}/);
  assert.match(idle,/To 75<small>%[^]*<b data-fit="24">26<small>kWh<\/small><\/b>[^]*114<small>₴<\/small> <span class="tile-note">to go/);
  assert.match(setupAll({sections:['advanced_info'],over:{soc_percent:['sensor.soc',80]}}).html(),/Target reached/);
  assert.doesNotMatch(setupAll({sections:['advanced_info'],mode:'basic'}).html(),/class="(sl|panel)/);
  assert.doesNotMatch(setupAll({sections:['advanced_controls'],mode:'basic'}).html(),/limit-tile/);
});
test('SOC settings wear the battery section colour',()=>{
  assert.match(setupAll({sections:['advanced_controls']}).html(),/class="limits controls soc-mid"/);
  assert.match(setupAll({sections:['advanced_controls'],charging:false}).html(),/class="limits controls soc-idle"/);
});
const HISTORY={total_energy:['sensor.tot',5290.16,{unit_of_measurement:'kWh'}],
  counter_a_energy:['sensor.ae',949.11,{unit_of_measurement:'kWh'}],counter_a_cost:['sensor.ac',3032.94,{unit_of_measurement:'UAH'}],
  counter_b_energy:['sensor.be',3694.81,{unit_of_measurement:'kWh'}],counter_b_cost:['sensor.bc',12669.33,{unit_of_measurement:'UAH'}],
  reset_counter_a:['button.ra','unknown'],reset_counter_b:['button.rb','unknown']};
test('History: Total, Counter A and Counter B with energy and cost, each opening More Info',()=>{
  const {html}=setupAll({sections:['history'],over:HISTORY});
  assert.match(html(),/class="panel history"/);
  assert.match(html(),/>Total<[^]*data-more-info="total_energy"[^]*5\u202f290<small>kWh/);
  assert.match(html(),/>Counter A<[^]*data-more-info="counter_a_energy"[^]*949<small>kWh[^]*3\u202f033/);
  assert.match(html(),/>Counter B<[^]*data-more-info="counter_b_energy"[^]*3\u202f695<small>kWh[^]*12\u202f669/);
  assert.match(html(),/data-reset="reset_counter_a"/);
  assert.doesNotMatch(html(),/data-reset="total/);
});
test('Counter reset asks first, presses the button only on confirm, and cancel or timeout sends nothing',async()=>{
  const x=setupAll({sections:['history'],over:HISTORY});
  await x.card._resetCounter('reset_counter_a');
  assert.equal(x.calls.length,0);
  assert.match(x.html(),/Reset Counter A\?[^]*data-reset-cancel[^]*data-reset-confirm="reset_counter_a"/);
  await x.card._resetCounter('reset_counter_a',true);
  assert.equal(JSON.stringify(x.calls),JSON.stringify([['button','press',{entity_id:'button.ra'}]]));
  assert.doesNotMatch(x.html(),/data-reset-confirm/);
  const y=setupAll({sections:['history'],over:HISTORY});
  await y.card._resetCounter('reset_counter_b');y.card._cancelReset();
  await y.card._resetCounter('reset_counter_b',true);
  await y.card._resetCounter('reset_counter_b');for(const fn of [...y.timers.values()]) fn();
  await y.card._resetCounter('reset_counter_b',true);
  assert.equal(y.calls.length,0);
  const z=setupAll({sections:['history'],over:{...HISTORY,state:['sensor.state','unavailable']}});
  assert.match(z.html(),/data-reset="reset_counter_a"[^>]*disabled/);
  await z.card._resetCounter('reset_counter_a');await z.card._resetCounter('reset_counter_a',true);
  assert.equal(z.calls.length,0);
});
test('default order is logical: state and actions, battery and its settings, power and current, adaptive, session and its limits, counters, safety',()=>{
  const x=setupAll({sections:['current']});
  assert.throws(()=>x.card.setConfig({sections:['bogus']}),/status, actions, advanced_info, advanced_controls, basic_info, current, adaptive, session, limits, schedules, time, history, safety/);
});
test('SOC settings: four number tiles with steppers and tap-to-edit, using entity bounds',async()=>{
  const {html,card,calls}=setupAll({sections:['advanced_controls']});
  for(const k of ['initial_soc','target_soc','battery_capacity','soc_correction']) assert.match(html(),new RegExp(`data-limit-step="${k}"`));
  assert.match(html(),/limits-grid four/);
  assert.match(html(),/Loss<small class="tile-unit">%<\/small>[^]*data-fit>10\.5<\/b>/);
  await card._stepLimit('soc_correction',1);
  assert.equal(JSON.stringify(calls.at(-1)),JSON.stringify(['number','set_value',{entity_id:'number.corr',value:11}]));
  await card._stepLimit('target_soc',1);
  assert.equal(calls.at(-1)[2].value,80);
});
test('Limits SOC tile stays editable next to SOC settings: Target SOC is the integration\'s own limit',()=>{
  const both=setupAll({sections:['limits','advanced_controls']}).html();
  const limits=both.slice(0,both.indexOf('aria-label="Advanced controls"'));
  assert.doesNotMatch(limits,/limit-value readonly/);
  assert.match(limits,/data-limit-step="target_soc"/);
  assert.match(limits,/data-limit-toggle="limit_soc_enabled"/);
  const alone=setupAll({sections:['limits']}).html();
  assert.match(alone,/data-limit-step="target_soc"/);
});
test('adaptive: named as adaptive charging, mode picker, threshold only in Voltage mode, read-only adaptive cap',async()=>{
  const v=setupAll({sections:['adaptive']});
  assert.match(v.html(),/class="panel adaptive"/);
  assert.match(v.html(),/>Adaptive charging</);
  assert.match(v.html(),/<select[^>]*data-select="adaptive_mode"/);
  assert.match(v.html(),/<option value="Voltage" selected>Voltage<\/option>/);
  assert.match(v.html(),/Slow down below[^]*data-limit-step="undervoltage_threshold"/);
  assert.match(v.html(),/data-more-info="adaptive_current_limit"[^]*>7<small>A/);
  await v.card._selectOption('adaptive_mode','Auto');
  assert.equal(JSON.stringify(v.calls.at(-1)),JSON.stringify(['select','select_option',{entity_id:'select.am',option:'Auto'}]));
  const off=setupAll({sections:['adaptive'],over:{adaptive_mode:['select.am','Off',{options:['Off','Voltage','Auto','Power']}]}}).html();
  assert.doesNotMatch(off,/undervoltage_threshold|adaptive_current_limit/);
  const power=setupAll({sections:['adaptive'],over:{adaptive_mode:['select.am','Power',{options:['Off','Voltage','Auto','Power']}]}}).html();
  assert.doesNotMatch(power,/undervoltage_threshold/);assert.match(power,/adaptive_current_limit/);
});
test('adaptive offline or unchanged option sends nothing',async()=>{
  const x=setupAll({sections:['adaptive'],over:{state:['sensor.state','unavailable']}});
  await x.card._selectOption('adaptive_mode','Auto');
  const y=setupAll({sections:['adaptive']});await y.card._selectOption('adaptive_mode','Voltage');await y.card._selectOption('adaptive_mode','Bogus');
  assert.equal(x.calls.length+y.calls.length,0);
  assert.match(x.html(),/<select[^>]*disabled/);
});

test('safety row carries its Safety label (hidden only by CSS on narrow cards)',()=>{
  const {card}=setupSafety();
  assert.match(card.shadowRoot.innerHTML,/class="label safety-label">Safety</);
});

test('SOC tiles: long press opens the setting (Battery → Initial SOC, target → Target SOC) and swallows the click',()=>{
  const x=setupAll({sections:['advanced_info']});
  assert.match(x.html(),/data-more-info="soc_percent" data-hold="initial_soc"/);
  assert.match(x.html(),/data-more-info="time_to_target_soc" data-hold="target_soc"/);
  const opened=[];x.card.addEventListener('hass-more-info',(e)=>opened.push(e.detail.entityId));
  const el=(hold,more)=>({closest:(sel)=>sel==='[data-hold]'?{dataset:{hold}}:sel==='[data-more-info]'?{dataset:{moreInfo:more}}:null});
  x.card._holdStart({target:el('initial_soc','soc_percent'),clientX:5,clientY:5});
  for(const fn of [...x.timers.values()]) fn();
  x.card._onClick({target:el('initial_soc','soc_percent')});
  assert.deepEqual([...opened],['number.isoc']);
  // A short tap still opens the reading itself.
  x.card._holdStart({target:el('target_soc','time_to_target_soc'),clientX:5,clientY:5});x.card._holdEnd();
  x.card._onClick({target:el('target_soc','time_to_target_soc')});
  assert.deepEqual([...opened],['number.isoc','sensor.eta']);
});
test('SOC settings are reachable from a keyboard without triggering the tile tap',()=>{
  const x=setupAll({sections:['advanced_info']});
  const opened=[];x.card.addEventListener('hass-more-info',(e)=>opened.push(e.detail.entityId));
  const event=(hold)=>({key:'Enter',altKey:true,target:{closest:(selector)=>selector==='[data-hold]'?{dataset:{hold}}:null},preventDefault(){this.prevented=true;}});
  const initial=event('initial_soc');x.card._onKeyDown(initial);
  const target=event('target_soc');x.card._onKeyDown(target);
  assert.deepEqual([...opened],['number.isoc','number.tsoc']);
  assert.equal(initial.prevented,true);assert.equal(target.prevented,true);
  assert.match(x.html(),/aria-keyshortcuts="Alt\+Enter"/);
});

// ---- Editor (composition pass) ----
function setupEditor(config) {
  const registry = {}, events = [];
  class HTMLElement {
    attachShadow() { return this.shadowRoot = {innerHTML:'', addEventListener(){}, querySelector(){return null;}}; }
    addEventListener() {}
    dispatchEvent(e) { events.push(e); return true; }
  }
  class CustomEvent { constructor(type, init) { this.type = type; Object.assign(this, init); } }
  const cards = [];
  const sandbox = {HTMLElement, CustomEvent, console, setTimeout(){return 0;}, clearTimeout(){},
    customElements:{define:(k,v)=>registry[k]=v, get:(k)=>registry[k]}, window:{customCards:cards}};
  runCard(sandbox);
  runCard({...sandbox}); // a second module copy (integration + /local) must not throw or double-list
  const Card = registry['eveus-card'];
  const editor = new registry['eveus-card-editor']();
  editor.setConfig(config);
  const last = () => events.at(-1)?.detail.config;
  return {Card, editor, events, last, cards};
}
test('card is listed once in the picker, stubs the full default card and offers an editor', () => {
  const {Card, cards} = setupEditor({sections:['current']});
  assert.equal(cards.length, 1);
  assert.equal(cards[0].name, 'Eveus EV Charger');
  assert.deepEqual([...Card.getStubConfig().sections], ['status','actions','advanced_info','advanced_controls','basic_info','current','adaptive','session','limits','schedules','time','history','safety']);
  assert.equal(typeof Card.getConfigElement, 'function');
});
test('a card without sections shows the whole default card', () => {
  const {Card} = setupEditor({});
  const card = new Card(); card.setConfig({});
  assert.equal(card._config.sections.length, 13);
});
test('editor lists enabled sections in order, then hidden ones, with readable names', () => {
  const {editor} = setupEditor({sections:['current','status']});
  const html = editor._sectionsHtml();
  assert.ok(html.indexOf('Current slider') < html.indexOf('Status'));
  assert.ok(html.indexOf('Status') < html.indexOf('Safety'));
  assert.match(html, /data-toggle="current" checked/);
  assert.match(html, /data-toggle="safety"(?! checked)/);
  assert.match(html, /data-move="current" data-dir="-1" disabled/); // first cannot go up
  assert.match(html, /data-move="status" data-dir="1" disabled/);   // last enabled cannot go down
});
test('editor hides, shows and reorders sections and reports the new config', () => {
  const {editor, last} = setupEditor({sections:['status','current','session'], device_id:'d1'});
  editor._move('session', -1);
  assert.deepEqual([...last().sections], ['status','session','current']);
  assert.equal(last().device_id, 'd1');
  editor._toggle('status');
  assert.deepEqual([...last().sections], ['session','current']);
  editor._toggle('safety');
  assert.deepEqual([...last().sections], ['session','current','safety']);
});
test('editor keeps at least one section and can restore the default order', () => {
  const {editor, last, events} = setupEditor({sections:['current']});
  editor._toggle('current');
  assert.equal(events.length, 0);
  assert.match(editor._sectionsHtml(), /data-toggle="current" checked disabled/);
  editor._resetOrder();
  assert.equal(last().sections.length, 13);
});
test('basic mode greys out the SOC sections in the editor without dropping them', () => {
  const all = ['status','advanced_info','current','advanced_controls','session'];
  const {editor, last} = setupEditor({sections: all, mode: 'basic'});
  const html = editor._sectionsHtml();
  assert.match(html, /class="row na"><label><input type="checkbox" data-toggle="advanced_info" checked disabled>/);
  assert.doesNotMatch(html, /data-move="advanced_info"/);
  assert.match(html, /advanced mode only/);
  assert.ok(html.indexOf('Battery SOC') > html.indexOf('Safety'), 'greyed rows go last');
  assert.match(html, /data-move="session" data-dir="1" disabled/); // last usable section
  editor._move('current', 1);                                       // skips the greyed SOC settings
  assert.deepEqual([...last().sections], ['status','advanced_info','session','advanced_controls','current']);
  editor._toggle('advanced_info');                                  // cannot be toggled in basic
  assert.deepEqual([...last().sections], ['status','advanced_info','session','advanced_controls','current']);
});
test('editor follows the integration when mode is empty: no SOC entity means basic', async () => {
  const {editor} = setupEditor({sections: ['advanced_info','current']});
  editor.hass = {callWS: async () => ({entities: {state: 'sensor.s'}})};
  await new Promise((r) => setImmediate(r));
  assert.match(editor._sectionsHtml(), /class="row na"/);
  const adv = setupEditor({sections: ['advanced_info','current']}).editor;
  adv.hass = {callWS: async () => ({entities: {soc_percent: 'sensor.soc'}})};
  await new Promise((r) => setImmediate(r));
  assert.doesNotMatch(adv._sectionsHtml(), /class="row na"/);
});
test('basic mode: Limits has no SOC tile (Energy, Time, Cost only)',()=>{
  const basic=setupAll({sections:['limits'],mode:'basic'}).html();
  assert.doesNotMatch(basic,/limit_soc_enabled|target_soc/);
  assert.match(basic,/data-limit-toggle="limit_energy_enabled"|Energy/);
});

const SCHED = {
  schedule_1_enabled:['switch.s1','on'], schedule_1_start:['time.s1a','23:00:00'], schedule_1_stop:['time.s1b','07:00:00'],
  schedule_1_current_limit_enabled:['switch.s1c','on'], schedule_1_current_limit:['number.s1c',16,{min:7,max:16,step:1,unit_of_measurement:'A'}],
  schedule_1_energy_limit_enabled:['switch.s1e','off'], schedule_1_energy_limit:['number.s1e',76.371,{min:0,max:100,step:1,unit_of_measurement:'kWh'}],
  schedule_2_enabled:['switch.s2','off'], schedule_2_start:['time.s2a','09:00:00'], schedule_2_stop:['time.s2b','18:00:00'],
  schedule_2_current_limit_enabled:['switch.s2c','on'], schedule_2_current_limit:['number.s2c',10,{min:7,max:16,step:1,unit_of_measurement:'A'}],
  schedule_2_energy_limit_enabled:['switch.s2e','off'], schedule_2_energy_limit:['number.s2e',0,{min:0,max:100,step:1,unit_of_measurement:'kWh'}],
};
const TIME = {
  time_zone:['select.tz','+3',{options:['-1','0','+1','+2','+3']}], time_drift:['sensor.drift',0,{unit_of_measurement:'s'}], sync_time:['button.sync','unknown'],
};
// ---- Ukrainian ----
const ALL = ['status','actions','advanced_info','advanced_controls','basic_info','current','adaptive','session','limits','schedules','time','history','safety'];
const FULL_OVER = {
  stop_charging:['switch.stop','off'], one_charge:['switch.one','off'], connect_to_ocpp:['switch.ocpp','on'],
  not_charging_reason:['sensor.reason','Charging'], soc_energy:['sensor.soce',33],
  total_energy:['sensor.tot',5290,{unit_of_measurement:'kWh'}],
  counter_a_energy:['sensor.ca',949,{unit_of_measurement:'kWh'}], counter_a_cost:['sensor.cac',3033,{unit_of_measurement:'UAH'}], reset_counter_a:['button.ra','unknown'],
  counter_b_energy:['sensor.cb',3695,{unit_of_measurement:'kWh'}], counter_b_cost:['sensor.cbc',12669,{unit_of_measurement:'UAH'}], reset_counter_b:['button.rb','unknown'],
  ground_protection:['switch.gp','on'], ground:['sensor.ground','Connected'], box_temperature:['sensor.bt',14], plug_temperature:['sensor.pt',6],
  leakage_current:['sensor.lk',0], connection_quality:['sensor.cq',100],
  charging_current:['number.cc',12,{min:6,max:32,step:1}],
  ...SCHED, ...TIME,
};
// Visible text plus the words a screen reader or tooltip speaks.
const spoken = (html) => [html.replace(/<[^>]+>/g, ' '), ...[...html.matchAll(/(?:title|aria-label)="([^"]*)"/g)].map((m) => m[1])].join(' ');
const ENGLISH = /\b(Session|Limits?|Counter|Voltage|Power|Current|Battery|Target|Safety|Stop|Stopped|Sure|Tap|Offline|Loading|Reset|Cancel|Disable|Adaptive|Slow|capped|cap|battery|go|all time|Total|Energy|Time|Cost|Initial|Capacity|Loss|Charging|Connected|On|Off|One|charge|Finish|est|details|Actual|Requested|Decrease|Increase|Set|Box|Plug|Ground|Leakage|Connection|Bad|reached|Hold)\b/;
test('uk: the whole card speaks Ukrainian when Home Assistant does', () => {
  const {html} = setupAll({sections: ALL, locale: 'uk', over: FULL_OVER, fold: false});
  const text = spoken(html());
  assert.doesNotMatch(text, ENGLISH, text.match(ENGLISH)?.[0]);
  const folded = spoken(setupAll({sections: ALL, locale: 'uk', over: FULL_OVER}).html());
  assert.doesNotMatch(folded, ENGLISH, folded.match(ENGLISH)?.[0]);
  for (const word of ['SOC', 'Розклади', 'Лічильники']) assert.ok(folded.includes(word), word);
  for (const word of ['Заряджання', 'Один заряд', 'Стоп', 'Батарея', 'Ціль', 'Напруга', 'Потужність', 'Струм',
    'Адаптивне заряджання', 'Сесія', 'Ліміти', 'Вимкнути всі', 'Енергія', 'Час', 'Вартість', 'Загалом', 'Лічильник A', 'Безпека']) {
    assert.ok(text.includes(word), word);
  }
  assert.match(html(), /2<small>год<\/small>\s*15<small>хв<\/small>/); // time to target
  assert.match(html(), /5<small>год<\/small>\s*30<small>хв<\/small>/); // session time
  assert.match(html(), /<option value="Voltage" selected>Напруга<\/option>/);
});
test('uk: language setting overrides Home Assistant both ways', () => {
  assert.match(setupAll({sections:['session'], locale:'uk', language:'en'}).html(), />Session</);
  assert.match(setupAll({sections:['session'], locale:'en', language:'uk'}).html(), />Сесія</);
  assert.match(setupAll({sections:['session']}).html(), />Session</); // no locale → English
});
test('uk: charger states, faults, reasons and offline age are translated', () => {
  const idle = setupAll({sections:['status'], locale:'uk', charging:false, over:{not_charging_reason:['sensor.r','Cable Not Connected'], state:['sensor.state','Standby']}}).html();
  assert.match(idle, />Очікування</); assert.match(idle, />Кабель не підключено</);
  const fault = setupAll({sections:['status'], locale:'uk', over:{state:['sensor.state','Error'], substate:['sensor.sub','Box Overheat']}}).html();
  assert.match(fault, />Перегрів корпусу</);
  const x = setupAll({sections:['status'], locale:'uk'}); x.states['sensor.state'] = {state:'unavailable', attributes:{}, last_changed:new Date(Date.now()-12*60000).toISOString()}; x.card.hass = x.hass;
  assert.match(x.html(), />Немає зв'язку</); assert.match(x.html(), />12 хв тому</);
  // an unknown value from newer firmware still shows, untranslated
  assert.match(setupAll({sections:['status'], locale:'uk', over:{state:['sensor.state','Warp Drive']}}).html(), />Warp Drive</);
});
test('uk: a unit taken from the entity is translated too (Limit Time reads хв, not min)', () => {
  const x = setupAll({sections:['limits'], locale:'uk', fold:false}).html();
  assert.match(x, /Час<small class="tile-unit">хв<\/small>/);
  assert.doesNotMatch(x, />min</);
  // a unit the card has no word for still shows as the entity gives it
  assert.match(x, /Енергія<small class="tile-unit">kWh<\/small>/);
});
test('uk: a connected ground reads OK, a missing one Немає', () => {
  const card = (ground) => { const x = setupSafety({ground}); x.hass.locale = {language:'uk'}; x.card.hass = x.hass; return x.card.shadowRoot.innerHTML; };
  assert.match(card('Connected'), /safety-value good">OK</);
  assert.match(card('Not Connected'), /safety-value bad">Немає</);
});
test('target tile keeps the % against its number: the goal is one inline run, not two flex items', () => {
  const {html} = setupAll({sections:['advanced_info']});
  assert.match(html(), /<span class="soc-goal">To 75<small>%<\/small><\/span>/);
});
test('uk: counter reset asks in Ukrainian; adaptive keeps sending the real option', async () => {
  const x = setupAll({sections:['history','adaptive'], locale:'uk', over: FULL_OVER});
  x.card._resetCounter('reset_counter_a');
  assert.match(x.html(), /Скинути лічильник A\?/); assert.match(x.html(), />Скасувати</); assert.match(x.html(), /обнулено/);
  await x.card._selectOption('adaptive_mode', 'Auto');
  assert.equal(JSON.stringify(x.calls.at(-1)), JSON.stringify(['select', 'select_option', {entity_id: 'select.am', option: 'Auto'}]));
});
test('uk: editor follows Home Assistant language and offers the card language', () => {
  const {editor} = setupEditor({sections:['current']});
  editor._hass = {locale:{language:'uk'}};
  const html = editor._sectionsHtml();
  assert.match(html, /Повзунок струму/); assert.match(html, /Безпека/); assert.doesNotMatch(html, /Current slider|Safety/);
  const names = editor._schema().map((f) => f.name);
  assert.equal(JSON.stringify(names), JSON.stringify(['device_id', 'mode', 'language', 'fold', 'adapt']));
  assert.equal(JSON.stringify(editor._schema()[2].selector.select.options.map((o) => o.label)), JSON.stringify(['Мова Home Assistant', 'Українська', 'English']));
  assert.equal(editor._labels().head, 'Розділи');
});

// ---- Saved dashboards from the four-layout card (4.24.0 and earlier) ----
const LEGACY = {
  compact: ['status','advanced_info','basic_info','session'],
  status: ['status','advanced_info','basic_info','session','safety'],
  control: ['status','actions','advanced_info','basic_info','current','session'],
  full: ALL,
};
test('a saved layout keeps working: each old layout opens as its matching sections', () => {
  const {Card} = setupEditor({});
  for (const [layout, sections] of Object.entries(LEGACY)) {
    const card = new Card(); card.setConfig({type: 'custom:eveus-card', layout, mode: 'basic', language: 'uk'});
    assert.equal(JSON.stringify(card._config.sections), JSON.stringify(sections), layout);
    assert.equal(card._config.mode, 'basic'); assert.equal(card._config.language, 'uk');
  }
  const card = new Card(); card.setConfig({layout: 'control', sections: ['safety']});
  assert.equal(JSON.stringify(card._config.sections), '["safety"]', 'explicit sections win');
  const odd = new Card(); odd.setConfig({layout: 'mystery'});
  assert.equal(odd._config.sections.length, 13, 'an unknown layout opens the full card');
});
test('the editor opens a saved layout as its sections and replaces it on the first change', () => {
  const {editor, last} = setupEditor({type: 'custom:eveus-card', layout: 'compact'});
  assert.match(editor._sectionsHtml(), /data-toggle="session" checked/);
  assert.match(editor._sectionsHtml(), /data-toggle="actions"(?! checked)/);
  editor._toggle('safety');
  assert.equal(last().layout, undefined);
  assert.equal(JSON.stringify(last().sections), JSON.stringify([...LEGACY.compact, 'safety']));
});

// ---- Schedules and charger time ----
const rowOf = (html, n) => html.split('class="sched-row')[n];
test('schedules: one row per schedule with its window, current cap and energy cap', () => {
  const {html, card, hass} = setupAll({sections:['schedules'], over:SCHED});
  card._nowHM = () => '12:00'; card.hass = hass; // outside both windows
  assert.equal((html().match(/class="sched-row/g) || []).length, 2);
  const one = rowOf(html(), 1), two = rowOf(html(), 2);
  assert.match(one, /^ on"/, 'an enabled schedule is lit');
  assert.doesNotMatch(two, /^ on"/, 'a disabled schedule stays neutral');
  assert.match(one, /data-limit-toggle="schedule_1_enabled" role="switch" aria-checked="true"/);
  assert.match(one, /data-time-edit-trigger="schedule_1_start"[^>]*>23:00</);
  assert.match(one, /data-time-edit-trigger="schedule_1_stop"[^>]*>07:00</);
  assert.match(one, /data-limit-toggle="schedule_1_current_limit_enabled"[^>]*aria-checked="true"/);
  assert.match(one, /data-limit-edit-trigger="schedule_1_current_limit"[\s\S]*?16<small>A<\/small>/);
  assert.match(one, /data-limit-edit-trigger="schedule_1_energy_limit"[\s\S]*?76<small>kWh<\/small>/);
  assert.match(one, /class="sched-lim active"/, 'cap on inside an enabled schedule is active');
  assert.match(two, /class="sched-lim saved"/, 'cap on inside a disabled schedule is only saved');
  assert.match(two, />09:00<[\s\S]*>18:00</);
});
test('schedules: a cap the firmware does not have is left out (REVE: no energy cap)', () => {
  const over = {...SCHED};
  for (const n of [1, 2]) {
    over[`schedule_${n}_energy_limit`] = [SCHED[`schedule_${n}_energy_limit`][0], 'unavailable'];
    over[`schedule_${n}_energy_limit_enabled`] = [SCHED[`schedule_${n}_energy_limit_enabled`][0], 'unavailable'];
  }
  const {html} = setupAll({sections:['schedules'], over});
  const one = rowOf(html(), 1);
  assert.doesNotMatch(one, /schedule_1_energy_limit/);
  assert.match(one, /data-limit-edit-trigger="schedule_1_current_limit"[\s\S]*?16<small>A<\/small>/);
});
test('schedules: toggles and caps use their own switch and number entities', async () => {
  const {card, calls} = setupAll({sections:['schedules'], over:SCHED});
  await card._toggleLimit('schedule_2_enabled');
  await card._toggleLimit('schedule_1_energy_limit_enabled');
  await card._commitLimitEdit('schedule_1_current_limit', '12');
  assert.equal(JSON.stringify(calls), JSON.stringify([
    ['switch','turn_on',{entity_id:'switch.s2'}], ['switch','turn_on',{entity_id:'switch.s1e'}],
    ['number','set_value',{entity_id:'number.s1c',value:12}]]));
});
test('schedule times: a changed time is sent once as HH:MM:SS after a short pause, or at once on blur', async () => {
  const {card, calls, timers, html} = setupAll({sections:['schedules'], over:SCHED});
  card._startTimeEdit('schedule_1_start');
  assert.match(card.shadowRoot.innerHTML, /<input type="time"[^>]*data-time-edit="schedule_1_start"[^>]*value="23:00"/, 'tap opens a time input');
  card._timeDraft('schedule_1_start', '22:15');
  card._timeDraft('schedule_1_start', '22:30');
  assert.equal(calls.length, 0, 'still typing');
  for (const fn of [...timers.values()]) await fn();
  assert.equal(JSON.stringify(calls), JSON.stringify([['time','set_value',{entity_id:'time.s1a',time:'22:30:00'}]]));
  assert.match(html(), /data-time-edit-trigger="schedule_1_start"[^>]*>22:30</, 'pending value shows until HA confirms');
  card._startTimeEdit('schedule_1_stop'); card._timeDraft('schedule_1_stop', '06:00'); await card._timeBlur('schedule_1_stop');
  assert.equal(JSON.stringify(calls.at(-1)), JSON.stringify(['time','set_value',{entity_id:'time.s1b',time:'06:00:00'}]));
  const n = calls.length;
  card._startTimeEdit('schedule_2_start'); card._timeDraft('schedule_2_start', '09:00'); await card._timeBlur('schedule_2_start');
  card._startTimeEdit('schedule_2_stop'); card._timeDraft('schedule_2_stop', ''); await card._timeBlur('schedule_2_stop');
  assert.equal(calls.length, n, 'unchanged or cleared time sends nothing');
});
test('schedules offline: readable, every control disabled, nothing sent', async () => {
  const {card, calls, html} = setupAll({sections:['schedules'], over:{...SCHED, state:['sensor.state','unavailable']}});
  assert.match(html(), /data-time-edit-trigger="schedule_1_start"[^>]*disabled/);
  assert.match(html(), /data-limit-toggle="schedule_1_enabled"[^>]*disabled/);
  card._startTimeEdit('schedule_1_start'); card._timeDraft('schedule_1_start', '01:00'); await card._timeBlur('schedule_1_start');
  await card._toggleLimit('schedule_1_enabled');
  assert.equal(calls.length, 0);
  assert.match(setupAll({sections:['schedules']}).html(), /No Eveus schedules found/);
});
test('time: zone picker, clock drift coloured by the Repairs threshold, and a sync button', async () => {
  const {card, calls, html} = setupAll({sections:['time'], over:TIME});
  assert.match(html(), /class="sl time/);
  assert.match(html(), /<option value="\+3" selected>UTC\+3<\/option>/);
  assert.match(html(), /<option value="0">UTC<\/option>/);
  assert.match(html(), /data-more-info="time_drift"[\s\S]*?class="time-drift good">\d{2}:\d{2}<\/span>/);
  await card._selectOption('time_zone', '+2');
  await card._syncTime();
  assert.equal(JSON.stringify(calls), JSON.stringify([['select','select_option',{entity_id:'select.tz',option:'+2'}], ['button','press',{entity_id:'button.sync'}]]));
  assert.match(html(), /class="time-sync done"/, 'the tap is acknowledged');
});
test('Sync Time waits for the service and suppresses duplicate presses', async () => {
  const {card, hass, html, calls, timers} = setupAll({sections: ['time'], over: TIME});
  let resolve;
  const reply = new Promise((done) => { resolve = done; });
  hass.callService = (...args) => { calls.push(args); return reply; };

  const first = card._syncTime();
  assert.ok(/data-sync[^>]* disabled/.test(html()), 'Sync Time should be disabled while pending');
  assert.doesNotMatch(html(), />Sent<\/span>/);
  void card._syncTime();
  assert.equal(calls.length, 1);

  resolve();
  await first;
  assert.match(html(), />Sent<\/span>/);
  assert.doesNotMatch(html(), /data-sync[^>]* disabled/);
  for (const fn of [...timers.values()]) fn();
  assert.doesNotMatch(html(), />Sent<\/span>/);
});

test('Sync Time ignores a rejected request from before disconnect', async () => {
  const {card, hass, html} = setupAll({sections: ['time'], over: TIME});
  const reject = [];
  hass.callService = () => new Promise((_, fail) => reject.push(fail));

  const first = card._syncTime();
  card.disconnectedCallback();
  card.connectedCallback();
  const second = card._syncTime();
  reject[0](Error('old sync failed'));
  await first;
  assert.ok(!html().includes('Command failed'), 'the old request must not show an error');
  assert.match(html(), /data-sync[^>]* disabled/);

  reject[1](Error('current sync failed'));
  await second;
  assert.match(html(), /Command failed/);
  assert.doesNotMatch(html(), /data-sync[^>]* disabled|>Sent<\/span>/);
});

test('time: a correct charger clock shows its own time, a wrong one its drift in red, an unknown one a dash', () => {
  // The charger's clock is Home Assistant's shifted by the drift; HA reads 16:03 here.
  const clock = {0:'16:03', 120:'16:05', [-599]:'15:53'};
  const at = (v, over = {}) => {
    const x = setupAll({sections:['time'], over:{...TIME, time_drift:['sensor.drift',v,{unit_of_measurement:'s'}], ...over}});
    x.card._nowHM = (o = 0) => clock[o] ?? '16:03'; x.card.hass = x.hass;
    return x.html();
  };
  const item = (h) => h.match(/<button class="time-item"[\s\S]*?<\/button>/)?.[0] ?? '';
  assert.match(item(at(120)), /data-more-info="time_drift"[\s\S]*icon="mdi:alarm"[\s\S]*class="time-drift good">16:05<\/span>/, 'the charger clock, still opening the drift');
  assert.match(item(at(0)), /class="time-drift good">16:03</);
  assert.match(item(at(-599)), /class="time-drift good">15:53</, 'just inside the threshold');
  assert.doesNotMatch(item(at(120)), /<small>/, 'no drift unit while the clock is right');
  assert.match(item(at(600)), /class="time-drift good">16:03</, 'exactly 10 minutes is not yet "more than 10", as in the Repairs notice');
  assert.match(item(at(630)), /icon="mdi:clock-alert-outline"[\s\S]*class="time-drift bad">\+11<small>min<\/small>/, 'past the threshold: the drift');
  assert.match(at(630), /class="sl time time-bad/);
  assert.match(at(630), /data-sync/, 'next to Sync');
  assert.match(item(at(900)), /class="time-drift bad">\+15<small>min<\/small>/);
  assert.match(item(at(-5400)), /class="time-drift bad">−1\.5<small>h<\/small>/);
  assert.match(item(at('unavailable')), /class="time-drift">—</);
  assert.match(item(at(120, {state:['sensor.state','unavailable']})), /class="time-drift">—</, 'offline: a dash');
  assert.doesNotMatch(at(120), /time-bad/);
});
test('time offline: nothing can be changed or pressed', async () => {
  const {card, calls, html} = setupAll({sections:['time'], over:{...TIME, state:['sensor.state','unavailable']}});
  assert.match(html(), /data-select="time_zone"[^>]*disabled/);
  assert.match(html(), /class="time-sync"[^>]*disabled/);
  await card._syncTime(); await card._selectOption('time_zone', '+2');
  assert.equal(calls.length, 0);
});
test('uk: schedules and time speak Ukrainian', () => {
  const {html} = setupAll({sections:['schedules','time'], over:{...SCHED, ...TIME, time_drift:['sensor.drift',-120,{unit_of_measurement:'s'}]}, locale:'uk'});
  assert.match(html(), /Розклад 1/);
  assert.match(html(), /Часовий пояс/);
  assert.match(html(), /class="time-drift good">\d{2}:\d{2}</, 'a right clock shows its time');
  const wrong = setupAll({sections:['time'], over:{...TIME, time_drift:['sensor.drift',-900,{unit_of_measurement:'s'}]}, locale:'uk'}).html();
  assert.match(wrong, /−15<small>хв<\/small>/);
  assert.match(html(), /Синхр/);
});

// ---- Finishing pass: digit groups, active schedule, hidden items ----
test('large readings group their digits with a narrow no-break space, in both languages: 5 290', () => {
  assert.match(setupAll({sections:['history'], over:HISTORY}).html(), /12\u202f669<small>₴/);
  const uk = setupAll({sections:['history','session'], over:{...HISTORY, session_cost:['sensor.sc',1234.5,{unit_of_measurement:'UAH'}]}, locale:'uk'}).html();
  assert.match(uk, /5 290<small>kWh/);
  assert.match(uk, /12 669<small>₴/);
  assert.match(uk, /1 235<small>₴/);
  assert.match(uk, />949<small>kWh/, 'three digits stay as they are');
});
test('a running schedule is marked now, by the charger clock, only while it is on', () => {
  const at = (hm, over = {}) => { const x = setupAll({sections:['schedules'], over:{...SCHED, ...over}}); x.card._nowHM = () => hm; x.card.hass = x.hass; return x.html(); };
  assert.match(rowOf(at('23:30'), 1), /^ on now"/, 'inside an overnight window');
  assert.match(rowOf(at('06:59'), 1), /^ on now"/, 'after midnight, before stop');
  assert.match(rowOf(at('07:00'), 1), /^ on"/, 'stop time is outside');
  assert.match(rowOf(at('12:00', {schedule_2_enabled:['switch.s2','off']}), 2), /^"/, 'a disabled schedule is never now');
  assert.match(rowOf(at('12:00', {schedule_2_enabled:['switch.s2','on']}), 2), /^ on now"/);
  const x = setupAll({sections:['schedules'], over:SCHED}); x.card.hass = {...x.hass, config:{time_zone:'Europe/Kyiv'}};
  assert.match(x.card._nowHM(), /^\d{2}:\d{2}$/);
});
test('schedule predictions follow the charger clock and stop when its drift is unknown or unsafe', () => {
  const x=setupAll({sections:['status','schedules'], charging:false, over:{...SCHED, not_charging_reason:['sensor.reason','Waiting for Schedule'], time_drift:['sensor.drift',120]}});
  const offsets=[];
  x.card._nowHM=(offset=0)=>{offsets.push(offset);return offset===120?'23:30':'23:28';};
  x.card.hass=x.hass;
  assert.match(rowOf(x.html(),1),/^ on now"/);
  assert.ok(offsets.includes(120),'schedule clock uses measured drift');
  x.states['sensor.drift']={...x.states['sensor.drift'],state:'630'};x.card.hass=x.hass;
  assert.doesNotMatch(rowOf(x.html(),1),/^ on now"/);
  assert.doesNotMatch(x.html(),/status-note">Waiting for Schedule · from/);
  x.states['sensor.drift']={...x.states['sensor.drift'],state:'unavailable'};x.card.hass=x.hass;
  assert.doesNotMatch(rowOf(x.html(),1),/^ on now"/);
});
test('masonry size follows rendered height, with a section-based estimate before first paint',()=>{
  const x=setupAll({sections:['status']});
  assert.ok(x.card.getCardSize()>=1);
  x.card._hass=null;
  x.card.setConfig({sections:ALL});
  assert.ok(x.card.getCardSize()>1,'a full card cannot claim 50 px');
  x.card.shadowRoot.querySelector=(q)=>q==='ha-card'?{getBoundingClientRect:()=>({height:511})}:null;
  assert.equal(x.card.getCardSize(),11);
  assert.equal(x.card.getGridOptions().rows,undefined,'sections view follows content height');
});
test('waiting for a schedule says when the next one starts', () => {
  const at = (hm, locale, over = {}) => { const x = setupAll({sections:['status'], charging:false, locale, over:{...SCHED, not_charging_reason:['sensor.reason','Waiting for Schedule'], ...over}}); x.card._nowHM = () => hm; x.card.hass = x.hass; return x.html(); };
  assert.match(at('20:00'), /status-note">Waiting for Schedule · from 23:00</);
  assert.match(at('20:00', 'uk'), /status-note">Очікує розкладу · з 23:00</);
  assert.match(at('08:00', undefined, {schedule_2_enabled:['switch.s2','on']}), /from 09:00</, 'the nearest enabled start wins');
  assert.match(at('20:00', undefined, {schedule_1_enabled:['switch.s1','off']}), /status-note">Waiting for Schedule</, 'no enabled schedule, no time');
  // Parked in Charge Complete by the closing window: the reason leads, the time follows.
  const parked = (hm, locale) => { const x = setupAll({sections:['status'], charging:false, locale, over:{...SCHED, state:['sensor.state','Charge Complete'], not_charging_reason:['sensor.reason','Waiting for Schedule']}}); x.card._nowHM = () => hm; x.card.hass = x.hass; return x.html(); };
  assert.match(parked('09:00'), /status-state idle">Waiting for Schedule<\/span><span class="status-note">from 23:00</);
  assert.match(parked('09:00', 'uk'), /status-state idle">Очікує розкладу<\/span><span class="status-note">з 23:00</);
});
test('hidden items drop out of their section and the row re-spreads', () => {
  const x = setupAll({sections:['actions','basic_info','history','limits','schedules','time','safety','session','advanced_controls'],
    over:{...FULL_OVER}, fold:false, hide:['actions.ocpp','basic_info.voltage','history.total','limits.cost','schedules.schedule_2','time.sync','safety.connection','session.time','advanced_controls.loss']}).html();
  assert.doesNotMatch(x, /data-status-toggle="connect_to_ocpp"/);
  assert.match(x, /class="panel actions" style="grid-template-columns:repeat\(2,minmax\(0,1fr\)\)"/);
  assert.doesNotMatch(x, /data-more-info="voltage"/);
  assert.match(x, /class="panel meter" style="grid-template-columns:repeat\(2,minmax\(0,1fr\)\)"/);
  assert.doesNotMatch(x, /data-more-info="total_energy"/); assert.match(x, /class="tiles two"/);
  assert.doesNotMatch(x, /data-limit-toggle="limit_cost_enabled"/); assert.match(x, /limits-grid three/);
  assert.equal((x.match(/class="sched-row/g) || []).length, 1);
  assert.doesNotMatch(x, /data-sync/);
  assert.doesNotMatch(x, /data-more-info="connection_quality"/);
  assert.doesNotMatch(x, /data-more-info="session_time"/);
  assert.doesNotMatch(x, /data-limit-step="soc_correction"/);
  const all = setupAll({sections:['actions'], over:{...FULL_OVER}}).html();
  assert.match(all, /class="panel actions" aria-label/, 'three buttons keep the stylesheet grid');
});
test('editor: expand a section to hide or show its items; the last item cannot be hidden', () => {
  const {editor, last} = setupEditor({sections:['time','current']});
  assert.doesNotMatch(editor._sectionsHtml(), /data-item=/, 'items are folded away');
  assert.match(editor._sectionsHtml(), /data-expand="time"/);
  assert.doesNotMatch(editor._sectionsHtml(), /data-expand="current"/, 'a section without items or sizes has nothing to set');
  editor._expand('time');
  const html = editor._sectionsHtml();
  assert.match(html, /data-item="time.zone" checked/); assert.match(html, /Time zone/);
  editor._toggleItem('time.sync');
  assert.deepEqual([...last().hide], ['time.sync']);
  editor._toggleItem('time.zone');
  assert.deepEqual([...last().hide], ['time.sync', 'time.zone']);
  editor._toggleItem('time.drift');
  assert.deepEqual([...last().hide], ['time.sync', 'time.zone'], 'drift is the last one left');
  assert.match(editor._sectionsHtml(), /data-item="time.drift" checked disabled/);
  editor._toggleItem('time.sync'); editor._toggleItem('time.zone');
  assert.equal(last().hide, undefined, 'nothing hidden, nothing written');
});
test('the card knows a light Home Assistant theme, so low-contrast hues can darken there only', () => {
  const x = setupAll({sections:['basic_info']});
  assert.match(x.html(), /<ha-card data-state="charging">/);
  x.card.hass = {...x.hass, themes:{darkMode:false}};
  assert.match(x.html(), /<ha-card data-state="charging" data-theme="light">/);
});

test('updates keep the same ha-card and replace only what is inside it (a new ha-card is empty for a frame and the page scrolls to the top)', () => {
  const x = setupAll({sections:['session']});
  const attrs = {}, inner = {html: ''};
  const haCard = {setAttribute:(k,v)=>{attrs[k]=v;}, removeAttribute:(k)=>{delete attrs[k];}, set innerHTML(v){inner.html=v;}, get innerHTML(){return inner.html;}};
  x.card.shadowRoot = {innerHTML:'<style>kept</style><ha-card></ha-card>', querySelector:(q)=>q==='ha-card'?haCard:null, querySelectorAll:()=>[], addEventListener(){}};
  x.states['sensor.se']={...x.states['sensor.se'],state:'16'}; x.card.hass = x.hass;
  assert.equal(x.card.shadowRoot.innerHTML, '<style>kept</style><ha-card></ha-card>');
  assert.match(inner.html, /class="sl session"/);
  assert.equal(attrs['data-state'], 'charging');
});
test('restoring focus after an update never scrolls the page', () => {
  const x = setupAll({sections:['limits']});
  let opts = 'none';
  const input = {focus:(o)=>{opts=o;}, select(){}};
  x.card._editingLimit = 'limit_energy';
  x.card.shadowRoot = {innerHTML:'', querySelector:(q)=>q.startsWith('[data-limit-edit=')?input:null, querySelectorAll:()=>[], addEventListener(){}};
  x.card._render();
  assert.deepEqual({...opts}, {preventScroll:true});
});
test('an open picker (time zone, adaptive mode) is not re-rendered away by live updates', async () => {
  const x = setupAll({sections:['time','adaptive'], over:TIME});
  x.card._selectFocus('time_zone');
  const before = x.card.shadowRoot.innerHTML;
  x.states['sensor.drift']={...x.states['sensor.drift'],state:'700'}; x.card.hass = x.hass;
  assert.equal(x.card.shadowRoot.innerHTML, before, 'frozen while the list is open');
  await x.card._selectOption('time_zone', '+2');
  assert.equal(JSON.stringify(x.calls.at(-1)), JSON.stringify(['select','select_option',{entity_id:'select.tz',option:'+2'}]));
  assert.match(x.html(), /\+12<small>min/, 'a choice ends the freeze');
  x.card._selectFocus('adaptive_mode'); x.card._selectBlur();
  x.states['sensor.drift']={...x.states['sensor.drift'],state:'1260'}; x.card.hass = x.hass;
  assert.match(x.html(), /\+21<small>min/, 'closing without a choice ends it too');
  x.card._selectFocus('adaptive_mode');
  for (const fn of [...x.timers.values()]) fn();
  x.states['sensor.drift']={...x.states['sensor.drift'],state:'1800'}; x.card.hass = x.hass;
  assert.match(x.html(), /time-drift bad">\+30<small>min/, 'a forgotten focus times out');
});

test('updates from other entities do not re-render the card; its own entities and the minute do', () => {
  const x = setupAll({sections:['session']});
  x.card.shadowRoot.innerHTML = 'SENTINEL';
  x.hass.states['light.kitchen'] = {state:'on', attributes:{}};
  x.card.hass = {...x.hass};
  assert.equal(x.card.shadowRoot.innerHTML, 'SENTINEL', 'someone else\'s light');
  x.states['sensor.se'] = {state:'16.2', attributes:{unit_of_measurement:'kWh'}}; x.card.hass = x.hass;
  assert.match(x.card.shadowRoot.innerHTML, /16<small>kWh/);
  x.card.shadowRoot.innerHTML = 'SENTINEL';
  // A minute other than the real one: a fixed '23:59' failed when the suite ran at 23:59.
  const next = x.card._nowHM() === '12:00' ? '12:01' : '12:00';
  x.card._nowHM = () => next; x.card.hass = x.hass;
  assert.notEqual(x.card.shadowRoot.innerHTML, 'SENTINEL', 'a new minute re-renders (offline age, running schedule)');
});
test('the charger clock re-renders on its own minute, not only on Home Assistant\'s', () => {
  const x = setupAll({sections:['time'], over:{...TIME, time_drift:['sensor.drift',30,{unit_of_measurement:'s'}]}});
  let charger = '16:04';
  x.card._nowHM = (o = 0) => o === 30 ? charger : '16:03'; x.card.hass = x.hass;
  assert.match(x.html(), /time-drift good">16:04</);
  charger = '16:05'; x.card.hass = x.hass;
  assert.match(x.html(), /time-drift good">16:05</, 'HA still reads 16:03');
});
test('a config change from the editor re-renders even when no state changed', async () => {
  const x = setupAll({sections:['session']});
  x.card.setConfig({sections:['session'], language:'uk'});
  await x.card._resolve();
  assert.match(x.html(), />Сесія</);
});

test('a failed entity lookup is asked again later instead of latching "no charger"', async()=>{
  const registry = {};
  let now = 1000;
  const FakeDate = class extends Date { static now() { return now; } };
  const sandbox = {HTMLElement: class { attachShadow() { return this.shadowRoot = {innerHTML:'', addEventListener(){}, querySelector(){return null;}}; } },
    console, Date: FakeDate, setTimeout(){return 0;}, clearTimeout(){}, customElements:{define:(k,v)=>registry[k]=v}, window:{customCards:[]}};
  runCard(sandbox);
  const card = new registry['eveus-card'](); card.setConfig({sections:['current']});
  let asks = 0, failing = true;
  const hass = {states:{'sensor.state':{state:'Charging',attributes:{}}}, callService:async()=>{},
    callWS:async()=>{ asks++; if (failing) throw Error('socket closed'); return {entities:{state:'sensor.state'}}; }};
  card.hass = hass; await new Promise((r)=>setImmediate(r));
  assert.equal(asks, 1); assert.equal(card._ids, null);
  card.hass = hass; await new Promise((r)=>setImmediate(r));
  assert.equal(asks, 1, 'no retry storm on every state change');
  failing = false; now += 60000;
  card.hass = hass; await new Promise((r)=>setImmediate(r));
  assert.equal(asks, 2);
  assert.deepEqual({...card._ids}, {state:'sensor.state'});
});

// ---- 2026-09-24 review: last session, fault guidance, limit state, why slower, schedule plan,
// ---- time-zone fix, month energy, tariff, folding, Stop wording, haptics.
const unplugged = {state:['sensor.state','Standby'], car_connected:['binary_sensor.car','off'],
  last_session_energy:['sensor.lse',15.56,{unit_of_measurement:'kWh',reason:'unplugged',finished_at:'2026-09-20T15:21:42+03:00'}],
  last_session_cost:['sensor.lsc',67.21,{unit_of_measurement:'UAH'}],
  last_session_duration:['sensor.lsd',19895,{unit_of_measurement:'s'}]};
test('last session figures start 15% smaller than the live session',()=>{
  const x=setupAll({sections:['session'],charging:false,over:unplugged});
  const fits=[...x.html().matchAll(/data-more-info="last_session_[a-z_]+"[^>]*>[^]*?data-fit="(\d+)"/g)].map((m)=>m[1]);
  assert.ok(fits.length>=3);
  assert.ok(fits.every((f)=>f==='13'),fits.join());
});

test('unplugged, the Session row is the last session: its energy, cost, duration and when it ended',()=>{
  const x=setupAll({sections:['session'],charging:false,over:unplugged});
  assert.match(x.html(),/>Last session<small>[^<]+<\/small>/);
  assert.match(x.html(),/data-more-info="last_session_energy"[^]*>16<small>kWh[^]*data-more-info="last_session_cost"[^]*>67<small>₴[^]*data-more-info="last_session_duration"[^]*>5h 31m</);
  assert.doesNotMatch(x.html(),/data-more-info="session_energy"/);
  const uk=setupAll({sections:['session'],charging:false,over:unplugged,language:'uk'});
  assert.match(uk.html(),/>Остання сесія<small>/);
  assert.match(uk.html(),/>5<small>год<\/small> 31<small>хв<\/small></);
  // Plugged in, the charger's own session is shown as before.
  const on=setupAll({sections:['session'],charging:false,over:{...unplugged,car_connected:['binary_sensor.car','on'],state:['sensor.state','Connected']}});
  assert.match(on.html(),/>Session</);assert.match(on.html(),/data-more-info="session_energy"/);
});
test('Last Session Duration reads in whatever unit the user picked for it',()=>{
  // HA shows a duration as "5h 31m" only in min/h/d, so a user may switch the sensor's
  // unit in its settings; the state is then converted (and rounded) in that unit.
  for (const [value, unit] of [[19895,'s'],[331.583333,'min'],[5.526389,'h'],[0.230266,'d'],[19895000,'ms']]) {
    const x=setupAll({sections:['session'],charging:false,over:{...unplugged,
      last_session_duration:['sensor.lsd',value,{unit_of_measurement:unit}]}});
    assert.match(x.html(),/data-more-info="last_session_duration"[^]*>5h 31m</, unit);
  }
  // 2 h stored as 1.9999999 h is still 2h 0m, not 1h 59m.
  const two=setupAll({sections:['session'],charging:false,over:{...unplugged,
    last_session_duration:['sensor.lsd',1.9999999,{unit_of_measurement:'h'}]}});
  assert.match(two.html(),/data-more-info="last_session_duration"[^]*>2h 00m</);
});
test('while plugged in, the Session row carries the active tariff price',()=>{
  const x=setupAll({sections:['session'],over:{active_rate_cost:['sensor.rate',2.16,{unit_of_measurement:'₴/kWh',rate_name:'Rate 2'}]}});
  assert.match(x.html(),/>Session<small[^>]*title="Rate 2"[^>]*>2\.16 ₴\/kWh<\/small>/);
  const uk=setupAll({sections:['session'],language:'uk',over:{active_rate_cost:['sensor.rate',2.16,{unit_of_measurement:'₴/kWh',rate_name:'Rate 2'}]}});
  assert.match(uk.html(),/title="Тариф 2"/);
});
test('a tariff name set in the charger app is shown as text, never as markup',()=>{
  // REVE takes the name from its app or its unauthenticated local interface.
  const name='"><img src=x onerror=alert(1)>';
  const x=setupAll({sections:['session'],over:{active_rate_cost:['sensor.rate',2.16,{unit_of_measurement:'₴/kWh',rate_name:name}]}});
  assert.doesNotMatch(x.html(),/<img/);
  assert.match(x.html(),/title="&quot;&gt;&lt;img src=x onerror=alert\(1\)&gt;"/);
  // A name that is also an Object member is still just the name.
  const proto=setupAll({sections:['session'],over:{active_rate_cost:['sensor.rate',2.16,{unit_of_measurement:'₴/kWh',rate_name:'constructor'}]}});
  assert.match(proto.html(),/class="session-rate" title="constructor"/);
});
test('a fault names the reading behind it and what to do',()=>{
  const hot=setupAll({sections:['status'],over:{state:['sensor.state','Error'],substate:['sensor.sub','Plug Overheat'],plug_temperature:['sensor.plug',86,{unit_of_measurement:'°C'}]}});
  assert.match(hot.html(),/status-state fault">Plug Overheat<[^]*status-note">plug 86° · limit 80° · wait for it to cool</);
  const low=setupAll({sections:['status'],over:{state:['sensor.state','Error'],substate:['sensor.sub','Low Voltage'],voltage:['sensor.voltage',181]}});
  assert.match(low.html(),/status-note">mains 181 V · wait for the mains voltage to return to normal</);
  const relay=setupAll({sections:['status'],language:'uk',over:{state:['sensor.state','Error'],substate:['sensor.sub','Relay Error']}});
  assert.match(relay.html(),/status-note">перезапустіть станцію; якщо повторюється — зверніться до сервісу</);
  // With the status row hidden, the alert strip carries the same detail.
  const strip=setupAll({sections:['session'],over:{state:['sensor.state','Error'],substate:['sensor.sub','Plug Overheat'],plug_temperature:['sensor.plug',86,{unit_of_measurement:'°C'}]}});
  assert.match(strip.html(),/alert-strip fault[^]*Plug Overheat · plug 86°/);
});
test('SOC limit below Target SOC 20 %: the toggle is disabled and says from what target it works',()=>{
  const low=setupAll({sections:['limits'],over:{limit_soc_enabled:['switch.socen','off'],target_soc:['number.tsoc',5,{min:0,max:100,step:5,unit_of_measurement:'%'}]}}).html();
  assert.match(low,/data-limit-toggle="limit_soc_enabled"[^>]*title="The SOC limit works from a Target SOC of 20 %"[^>]*disabled/);
  assert.match(low,/<small class="tile-unit">≥20 %<\/small>/);
  // From 20 % it is an ordinary toggle again.
  const at=setupAll({sections:['limits'],over:{limit_soc_enabled:['switch.socen','off'],target_soc:['number.tsoc',20,{min:0,max:100,step:5,unit_of_measurement:'%'}]}}).html();
  assert.doesNotMatch(at,/data-limit-toggle="limit_soc_enabled"[^>]*disabled/);
  assert.doesNotMatch(at,/≥20 %/);
  // A limit still on (Home Assistant turns it off a moment later) can be turned off.
  const on=setupAll({sections:['limits'],over:{target_soc:['number.tsoc',5,{min:0,max:100,step:5,unit_of_measurement:'%'}]}}).html();
  assert.doesNotMatch(on,/data-limit-toggle="limit_soc_enabled"[^>]*disabled/);
  const uk=setupAll({sections:['limits'],locale:'uk',over:{limit_soc_enabled:['switch.socen','off'],target_soc:['number.tsoc',0,{min:0,max:100,step:5,unit_of_measurement:'%'}]}}).html();
  assert.match(uk,/title="Ліміт SOC працює від Цільового SOC 20 %"/);
});
test('limits that are off read as off: dim values, a "none on" note, and no Disable all to press',()=>{
  const off=setupAll({sections:['limits'],over:{limit_soc_enabled:['switch.socen','off']}});
  assert.equal((off.html().match(/class="limit-tile inactive/g)||[]).length,4);
  assert.match(off.html(),/class="limits-note">none on</);
  assert.doesNotMatch(off.html(),/Disable all/);
  const one=setupAll({sections:['limits'],over:{limit_soc_enabled:['switch.socen','off'],limit_energy_enabled:['switch.lee','on']}});
  assert.match(one.html(),/Disable all/);assert.doesNotMatch(one.html(),/limits-note/);
  assert.equal((one.html().match(/class="limit-tile inactive/g)||[]).length,3);
  // Suspended keeps the button, so the limits can be switched back.
  const sus=setupAll({sections:['limits'],over:{limit_soc_enabled:['switch.socen','off'],limit_disable_all:['switch.dis','on']}});
  assert.match(sus.html(),/Disable all/);
});
test('charging slower than set: the status says why',()=>{
  const cc={charging_current:['number.cc',12,{min:6,max:16,step:1,unit_of_measurement:'A'}]};
  const adaptive=setupAll({sections:['status'],over:{...cc,current:['sensor.cur',7]}});
  assert.match(adaptive.html(),/status-note">7 of 12 A · adaptive mode</);
  const car=setupAll({sections:['status'],over:{...cc,current:['sensor.cur',9],adaptive_mode:['select.am','Off',{options:['Off','Voltage']}]}});
  assert.match(car.html(),/status-note">9 of 12 A · the car takes less</);
  const uk=setupAll({sections:['status'],language:'uk',over:{...cc,current:['sensor.cur',9],adaptive_mode:['select.am','Off',{options:['Off','Voltage']}]}});
  assert.match(uk.html(),/status-note">9 з 12 A · авто приймає менше</);
  // At the set current the note is the power instead.
  const full=setupAll({sections:['status','advanced_info'],over:{...cc,current:['sensor.cur',11.8],power:['sensor.power',2690]}});
  assert.match(full.html(),/status-note">2\.7 kW · 11\.8 A</);
});
test('while charging the status shows the power and the current; Basic mode or a hidden battery section adds the finish time',()=>{
  const cc={charging_current:['number.cc',16,{min:6,max:16,step:1}]};
  const x=setupAll({sections:['status'],over:{...cc,current:['sensor.cur',15.9]}});
  assert.match(x.html(),/status-note">3\.6 kW · 15\.9 A · until \d{2}:\d{2}</);
  const withBattery=setupAll({sections:['status','advanced_info'],over:{...cc,current:['sensor.cur',15.9]}});
  assert.match(withBattery.html(),/status-note">3\.6 kW · 15\.9 A</);
});
const plan=(over={})=>({car_connected:['binary_sensor.car','on'],charging_current:['number.cc',12,{min:6,max:16,step:1}],
  schedule_1_enabled:['switch.s1','on'],schedule_1_start:['time.s1a','23:00:00'],schedule_1_stop:['time.s1b','07:00:00'],...over});
test('plugged in and waiting for a schedule, the battery section says how far that schedule gets it (energy, not time)',()=>{
  const x=setupAll({sections:['advanced_info'],charging:false,over:plan()});
  assert.match(x.html(),/class="soc-plan"[^]*Schedule 1: up to ≈22<small>kWh<\/small> → ≈70<small>%/);
  const enough=setupAll({sections:['advanced_info'],charging:false,over:plan({charging_current:['number.cc',16,{min:6,max:16,step:1}]})});
  assert.match(enough.html(),/Schedule 1: enough for 75<small>%/);
  // The schedule's own current limit wins over the slider.
  const capped=setupAll({sections:['advanced_info'],charging:false,over:plan({schedule_1_current_limit:['number.s1c',10,{min:7,max:16,step:1}],schedule_1_current_limit_enabled:['switch.s1ce','on']})});
  assert.match(capped.html(),/up to ≈18<small>kWh/);
  assert.doesNotMatch(setupAll({sections:['advanced_info'],over:plan()}).html(),/soc-plan/,'not while charging');
  assert.doesNotMatch(setupAll({sections:['advanced_info'],charging:false,over:plan({car_connected:['binary_sensor.car','off']})}).html(),/soc-plan/,'not unplugged');
  assert.doesNotMatch(setupAll({sections:['advanced_info'],charging:false,over:plan({schedule_1_enabled:['switch.s1','off']})}).html(),/soc-plan/,'no schedule on');
  assert.match(setupAll({sections:['advanced_info'],charging:false,language:'uk',over:plan()}).html(),/Розклад 1: до ≈22<small>kWh/);
  // Only while the car waits: a fault or a finished charge has nothing to plan.
  for (const state of ['Error','Charge Complete','Paused']) {
    assert.doesNotMatch(setupAll({sections:['advanced_info'],charging:false,over:plan({state:['sensor.state',state]})}).html(),/soc-plan/,state);
  }
});
test('a clock off by whole hours offers the time zone that fixes it instead of Sync',async()=>{
  const tz={time_zone:['select.tz','+3',{options:['+1','+2','+3','+4']}],sync_time:['button.sync','unknown']};
  const x=setupAll({sections:['time'],over:{...tz,time_drift:['sensor.drift',3600]}});
  assert.match(x.html(),/data-zone-fix="\+2"[^]*>Set UTC\+2</);
  assert.match(x.html(),/data-sync/, 'Sync stays beside the zone hint');
  x.card._onClick({target:{closest:(s)=>s==='[data-zone-fix]'?{dataset:{zoneFix:'+2'}}:null}});
  await Promise.resolve();
  assert.deepEqual(JSON.parse(JSON.stringify(x.calls.at(-1))),['select','select_option',{entity_id:'select.tz',option:'+2'}]);
  const minutes=setupAll({sections:['time'],over:{...tz,time_drift:['sensor.drift',700]}});
  assert.match(minutes.html(),/data-sync/);assert.doesNotMatch(minutes.html(),/data-zone-fix/);
});
test('a zone fix is offered only when it is Home Assistant\'s offset; a charger already on it gets Sync',()=>{
  // Etc/GMT-2 is a fixed UTC+2, so the test does not depend on the date.
  const tz=(zone)=>({time_zone:['select.tz',zone,{options:['+1','+2','+3','+4']}],sync_time:['button.sync','unknown'],time_drift:['sensor.drift',3600]});
  const at=(zone)=>{const x=setupAll({sections:['time'],over:tz(zone)});x.card._lastSignature=x.card._lastRefs=null;x.card.hass={...x.hass,config:{time_zone:'Etc/GMT-2'}};return x;};
  const wrongZone=at('+3');
  assert.match(wrongZone.html(),/data-zone-fix="\+2"/,'the zone is wrong: setting HA\'s fixes it');
  const wrongClock=at('+2');
  assert.doesNotMatch(wrongClock.html(),/data-zone-fix/,'+1 would only hide a clock that is an hour off');
  assert.match(wrongClock.html(),/data-sync/);
});
// ---- Time zone: the first option follows Home Assistant (the Follow HA Time Zone switch).
const FOLLOW=(state)=>({...TIME,time_zone:['select.tz','+3',{options:['-1','0','+1','+2','+3']}],follow_ha_time_zone:['switch.follow',state]});
const callsOf=(x)=>JSON.parse(JSON.stringify(x.calls));
test('time zone: Auto is the first option and the current zone stays selected while it is off',()=>{
  const h=setupAll({sections:['time'],over:FOLLOW('off')}).html();
  assert.match(h,/<select class="time-zone"[^>]*>\s*<option value="__auto__">Auto: follow Home Assistant<\/option>\s*<option value="-1">/);
  assert.match(h,/<option value="\+3" selected>UTC\+3<\/option>/);
  assert.doesNotMatch(h,/<option value="__auto__" selected/);
});
test('time zone: with Auto on, it is the selected option and reads the offset the charger holds',()=>{
  const h=setupAll({sections:['time'],over:FOLLOW('on')}).html();
  assert.match(h,/<option value="__auto__" selected>Auto · UTC\+3<\/option>/);
  assert.doesNotMatch(h,/<option value="\+3" selected>/, 'only one option is selected');
  assert.match(h,/Following Home Assistant/, 'the tooltip says what Auto does');
});
test('time zone: with Auto on and the charger zone unknown, Auto is the only selected option',()=>{
  const h=setupAll({sections:['time'],over:{...FOLLOW('on'),time_zone:['select.tz','unknown',{options:['-1','0','+1','+2','+3']}]}}).html();
  assert.equal((h.match(/ selected>/g)||[]).length,1);
  assert.match(h,/<option value="__auto__" selected>Auto · —<\/option>/);
  assert.doesNotMatch(h,/<select[^>]*disabled/, 'Auto stays usable to turn off');
});
test('time zone: no Auto option when the integration has no such switch (older version)',()=>{
  const h=setupAll({sections:['time'],over:TIME}).html();
  assert.doesNotMatch(h,/__auto__/);
});
test('time zone: choosing Auto turns the switch on, paints at once, and sends no zone',async()=>{
  const x=setupAll({sections:['time'],over:FOLLOW('off')});
  let release;x.hass.callService=(d,sv,data)=>{x.calls.push([d,sv,data]);return new Promise((r)=>{release=r;});};
  const done=x.card._selectOption('time_zone','__auto__');
  assert.match(x.html(),/<option value="__auto__" selected>Auto · UTC\+3<\/option>/,'painted before HA answers');
  release();await done;
  assert.deepEqual(callsOf(x),[['switch','turn_on',{entity_id:'switch.follow'}]]);
});
test('time zone: choosing Auto while it is already on does nothing',async()=>{
  const x=setupAll({sections:['time'],over:FOLLOW('on')});
  await x.card._selectOption('time_zone','__auto__');
  assert.equal(x.calls.length,0);
});
test('time zone: a fixed zone while Auto is on turns Auto off first, then sets the zone',async()=>{
  const x=setupAll({sections:['time'],over:FOLLOW('on')});
  await x.card._selectOption('time_zone','+2');
  assert.deepEqual(callsOf(x),[['switch','turn_off',{entity_id:'switch.follow'}],['select','select_option',{entity_id:'select.tz',option:'+2'}]]);
});
test('time zone: switching chargers while Auto turns off cannot send the old choice to the new charger',async()=>{
  const x=setupAll({sections:['time'],over:FOLLOW('on')});
  let release;
  x.hass.callService=(d,sv,data)=>{x.calls.push([d,sv,data]);return x.calls.length===1?new Promise(r=>{release=r;}):Promise.resolve();};
  const done=x.card._selectOption('time_zone','+2');
  const next=setupAll({sections:['time'],over:{...FOLLOW('off'),time_zone:['select.other_tz','+3',{options:['+2','+3']}]}});
  x.hass.states=next.states;x.hass.callWS=next.hass.callWS;
  x.card.setConfig({sections:['time'],device_id:'other'});
  await x.card._resolve();
  assert.equal(x.card._online,true);
  assert.equal(x.card._ids.time_zone,'select.other_tz');
  release();await done;
  assert.deepEqual(callsOf(x),[['switch','turn_off',{entity_id:'switch.follow'}]]);
});
for(const latest of ['+1','__auto__']) test(`time zone: a delayed Auto-off reply cannot overwrite a newer ${latest} choice`,async()=>{
  const x=setupAll({sections:['time'],over:FOLLOW('on')});
  let release;
  x.hass.callService=(d,sv,data)=>{
    x.calls.push([d,sv,data]);
    return x.calls.length===1?new Promise(r=>{release=r;}):Promise.resolve();
  };
  const first=x.card._selectOption('time_zone','+2');
  await x.card._selectOption('time_zone',latest);
  const sent=callsOf(x);
  release();await first;
  assert.deepEqual(callsOf(x),sent,'the old choice must not send a late zone');
  assert.deepEqual(sent[1],latest==='__auto__'
    ?['switch','turn_on',{entity_id:'switch.follow'}]
    :['select','select_option',{entity_id:'select.tz',option:latest}]);
});
test('time zone: picking the zone the charger already holds still ends Auto',async()=>{
  const x=setupAll({sections:['time'],over:FOLLOW('on')});
  await x.card._selectOption('time_zone','+3');
  assert.deepEqual(callsOf(x),[['switch','turn_off',{entity_id:'switch.follow'}]]);
});
test('time zone: a fixed zone while Auto is off is just the zone, as before',async()=>{
  const x=setupAll({sections:['time'],over:FOLLOW('off')});
  await x.card._selectOption('time_zone','+2');
  assert.deepEqual(callsOf(x),[['select','select_option',{entity_id:'select.tz',option:'+2'}]]);
});
test('time zone: if turning Auto off fails, the zone is not sent',async()=>{
  const x=setupAll({sections:['time'],over:FOLLOW('on')});
  x.hass.callService=async(d,sv,data)=>{x.calls.push([d,sv,data]);if(d==='switch')throw new Error('no');};
  await x.card._selectOption('time_zone','+2');
  assert.deepEqual(callsOf(x),[['switch','turn_off',{entity_id:'switch.follow'}]]);
  assert.match(x.html(),/<option value="__auto__" selected>/,'back to Auto, as the switch still is');
});
test('time zone: with Auto on there is no Set button, only Sync, because the zone would be refused',()=>{
  const over={...FOLLOW('on'),time_drift:['sensor.drift',3600]};
  const x=setupAll({sections:['time'],over});
  assert.doesNotMatch(x.html(),/data-zone-fix/);
  assert.match(x.html(),/data-sync/);
  const off=setupAll({sections:['time'],over:{...FOLLOW('off'),time_drift:['sensor.drift',3600]}});
  assert.match(off.html(),/data-zone-fix="\+2"/, 'Auto off: the one-tap fix stays');
});
test('time zone: offline, Auto cannot be chosen',async()=>{
  const x=setupAll({sections:['time'],over:{...FOLLOW('off'),state:['sensor.state','unavailable']}});
  assert.match(x.html(),/data-select="time_zone"[^>]*disabled/);
  await x.card._selectOption('time_zone','__auto__');
  assert.equal(x.calls.length,0);
});
test('uk: Auto in the time zone list',()=>{
  const off=setupAll({sections:['time'],over:FOLLOW('off'),locale:'uk'}).html();
  assert.match(off,/<option value="__auto__">Авто: як у Home Assistant<\/option>/);
  const on=setupAll({sections:['time'],over:FOLLOW('on'),locale:'uk'}).html();
  assert.match(on,/<option value="__auto__" selected>Авто · UTC\+3<\/option>/);
});
test('Counters show this month and last month from the energy statistics',async()=>{
  const x=setupAll({sections:['history'],over:{total_energy:['sensor.total',5290.16,{unit_of_measurement:'kWh'}]}});
  const asked=[];
  x.hass.callWS=async(msg)=>{asked.push(msg);return msg.calendar?.offset===-1?{change:240.4}:{change:182.33};};
  await x.card._fetchMonth();
  assert.deepEqual(asked.map((m)=>[m.type,m.statistic_id,m.calendar.period,m.calendar.offset??0,m.types.join()]),
    [['recorder/statistic_during_period','sensor.total','month',0,'change'],['recorder/statistic_during_period','sensor.total','month',-1,'change']]);
  assert.match(x.html(),/class="hist-month"[^]*182<small>kWh[^]*240<small>kWh/);
  // Hidden like any other item.
  const hidden=setupAll({sections:['history'],hide:['history.month'],over:{total_energy:['sensor.total',5290.16]}});
  hidden.hass.callWS=async()=>({change:1});await hidden.card._fetchMonth();
  assert.doesNotMatch(hidden.html(),/hist-month/);
});
test('a long card folds its settings into one-line summaries that open on tap; short cards and fold: false do not',()=>{
  const all=['status','actions','advanced_info','advanced_controls','basic_info','current','adaptive','session','limits','schedules','time','history','safety'];
  const x=setupAll({sections:all,over:plan({total_energy:['sensor.total',5290.16]})});
  const h=x.html();
  assert.doesNotMatch(h,/limits-grid/);assert.match(h,/data-fold="limits"/);
  assert.match(h,/data-fold="advanced_controls"[^]*25<small>%<\/small> → 75<small>%/);
  assert.match(h,/data-fold="schedules"[^]*>1 23:00→07:00</);
  // The fold chevron ends the row, after the head's own controls.
  assert.match(h,/data-select="adaptive_mode"[^]*<\/select><button class="fold-chev-btn" data-fold="adaptive"/);
  assert.match(h,/data-fold="history"[^]*5 290<small>kWh/);
  x.card._onClick({target:{closest:(s)=>s==='[data-fold]'?{dataset:{fold:'limits'}}:null}});
  assert.match(x.html(),/limits-grid/);
  x.card._onClick({target:{closest:(s)=>s==='[data-fold]'?{dataset:{fold:'limits'}}:null}});
  assert.doesNotMatch(x.html(),/limits-grid/);
  const short=setupAll({sections:['limits','history']});
  assert.match(short.html(),/limits-grid/);assert.doesNotMatch(short.html(),/data-fold/);
  const x2=setupAll({sections:all});x2.card.setConfig({sections:all,fold:false});x2.card._ids=x.card._ids;x2.card._resolved=true;x2.card.hass=x2.hass;
  assert.match(x2.html(),/limits-grid/);assert.doesNotMatch(x2.html(),/data-fold/);
});
test('Stop says what a tap does when nothing is charging',()=>{
  const idle=setupStatus({state:'Connected',sections:['actions']});
  assert.match(idle.html(),/status-stop_charging idle[^]*>Tap to block</);
  assert.match(setupStatus({state:'Charging',sections:['actions']}).html(),/>Tap to stop</);
  assert.match(setupStatus({state:'Connected',sections:['actions'],stop:'on'}).html(),/>Tap to resume</);
});
test('taps give haptic feedback in the companion app',async()=>{
  const registry={},events=[];
  class HTMLElement extends EventTarget { attachShadow(){ return this.shadowRoot={innerHTML:'',addEventListener(){},querySelector(){return null;}}; } }
  const sandbox={HTMLElement,CustomEvent,console,Date,setTimeout(){return 0;},clearTimeout(){},customElements:{define:(k,v)=>registry[k]=v},
    window:{customCards:[],dispatchEvent:(e)=>events.push(`${e.type}:${e.detail}`)}};
  runCard(sandbox);
  const card=new registry['eveus-card']();card.setConfig({sections:['actions']});
  const entities={state:'sensor.state',one_charge:'switch.one'};
  card._ids=entities;card._resolved=true;
  card.hass={states:{'sensor.state':{state:'Connected',attributes:{}},'switch.one':{state:'off',attributes:{}}},callWS:async()=>({entities}),callService:async()=>{}};
  await card._statusToggle('one_charge');
  assert.deepEqual(events,['haptic:light']);
});
test('the editor offers folding and the month item',()=>{
  const {editor}=setupEditor({sections:['history']});
  assert.ok(editor._schema().some((f)=>f.name==='fold'));
  assert.match(source,/history: \['month', 'total', 'counter_a', 'counter_b'\]/);
});

// ---- Per-section size (issue #16): small folds one section, large enlarges a readout of two items ----
test('size: small folds that one section on a short card; normal keeps a section open on a long one',()=>{
  const short=setupAll({sections:['limits','schedules'],over:plan({}),size:{schedules:'small'}}).html();
  assert.match(short,/data-fold="schedules"/);assert.doesNotMatch(short,/data-fold="limits"/);assert.match(short,/limits-grid/);
  const all=['status','actions','advanced_info','advanced_controls','basic_info','current','adaptive','session','limits','schedules','time','history','safety'];
  const long=setupAll({sections:all,over:plan({}),size:{limits:'normal'}}).html();
  assert.match(long,/limits-grid/);assert.doesNotMatch(long,/data-fold="limits"/);assert.match(long,/data-fold="schedules"/);
});
test('size: large enlarges a readout section only while it shows two items or fewer',()=>{
  const two=setupAll({sections:['basic_info'],hide:['basic_info.voltage'],size:{basic_info:'large'}}).html();
  assert.match(two,/class="panel meter big"/);assert.match(two,/class="meter-value" data-fit="34"/);
  const three=setupAll({sections:['basic_info'],size:{basic_info:'large'}}).html();
  assert.doesNotMatch(three,/ big"/);assert.match(three,/data-fit="24"/);
  const session=setupAll({sections:['session'],hide:['session.time','session.rate'],size:{session:'large'}}).html();
  assert.match(session,/class="sl session big"/);assert.match(session,/data-fit="21"/);
  const soc=setupAll({sections:['advanced_info'],size:{advanced_info:'large'}}).html();
  assert.match(soc,/class="panel soc [^"]* big"/);
  assert.match(soc,/class="tile-sub" data-fit="14"/,'a sub-line grows a little, not 1.4x');assert.match(soc,/<b data-fit="36">/);
});
test('size: a section that cannot take that size is a config error',()=>{
  assert.throws(()=>setupAll({sections:['current'],size:{current:'large'}}),/size/);
  assert.throws(()=>setupAll({sections:['session'],size:{session:'small'}}),/size/);
  assert.throws(()=>setupAll({sections:['session'],size:{session:'huge'}}),/size/);
});
test('editor: the tune panel offers the sizes a section can take; Large waits for two items',()=>{
  const {editor,last}=setupEditor({sections:['session','schedules','current']});
  assert.doesNotMatch(editor._sectionsHtml(),/data-expand="current"/,'the slider has no sizes and no items');
  editor._expand('session');
  let html=editor._sectionsHtml();
  assert.match(html,/data-size="session.normal" checked/);assert.doesNotMatch(html,/data-size="session.small"/);
  assert.match(html,/data-size="session.large" disabled/);
  editor._toggleItem('session.time');editor._toggleItem('session.rate');
  assert.doesNotMatch(editor._sectionsHtml(),/data-size="session.large" disabled/);
  editor._setSize('session','large');
  assert.equal(last().size.session,'large');
  editor._toggleItem('session.rate');
  assert.equal(last().size,undefined,'a third item drops Large');
  editor._expand('schedules');
  assert.match(editor._sectionsHtml(),/data-size="schedules.small"/);assert.doesNotMatch(editor._sectionsHtml(),/data-size="schedules.large"/);
  editor._setSize('schedules','small');assert.equal(last().size.schedules,'small');
  editor._setSize('schedules','normal');assert.equal(last().size,undefined,'the default is not written');
});
test('editor: on a folding card a foldable section defaults to Small, and Normal is written',()=>{
  const all=['status','actions','advanced_info','advanced_controls','basic_info','current','adaptive','session','limits','schedules','time','history','safety'];
  const {editor,last}=setupEditor({sections:all});
  editor._expand('limits');
  assert.match(editor._sectionsHtml(),/data-size="limits.small" checked/);
  editor._setSize('limits','normal');assert.equal(last().size.limits,'normal');
  editor._setSize('limits','small');assert.equal(last().size,undefined);
});

test('fitted text clears fractional overflow even when DOM widths round equal', () => {
  const registry = {};
  class HTMLElement {
    attachShadow() { return this.shadowRoot = {innerHTML:'', addEventListener(){}, querySelector(){return null;}}; }
  }
  const querySelector = () => null;
  const clipped = {dataset:{fit:'12'},style:{},querySelector,clientWidth:154,
    get scrollWidth() { return Math.round(153.89 * parseFloat(this.style.fontSize) / 12); },
    getBoundingClientRect() { return {width:153.5}; }};
  const roomy = {dataset:{fit:'36'},style:{},querySelector,clientWidth:154,scrollWidth:79,
    getBoundingClientRect() { return {width:153.5}; }};
  const document = {createRange() { let el; return {
    selectNodeContents(value) { el=value; },
    getBoundingClientRect() { return {width:el===clipped ? 153.89 * parseFloat(el.style.fontSize)/12 : 79}; },
  }; }};
  const sandbox = {HTMLElement,document,console,setTimeout,clearTimeout,
    customElements:{define:(k,v)=>registry[k]=v},window:{customCards:[]}};
  runCard(sandbox);
  const card = new registry['eveus-card']();card.setConfig({sections:['advanced_info']});
  card.shadowRoot.querySelectorAll = (selector) => selector==='[data-fit]' ? [clipped,roomy] : [];
  card._fitLimitValues();
  assert.equal(clipped.style.fontSize,'11px','fractional overflow would still draw an ellipsis at 12px');
  assert.equal(roomy.style.fontSize,'36px','readings with room retain their configured Large size');
});

test('adding a third counter leaves a Large section open at Normal on a folding card', () => {
  const all=['status','actions','advanced_info','advanced_controls','basic_info','current','adaptive','session','limits','schedules','time','history','safety'];
  const {editor,last}=setupEditor({sections:all,size:{history:'large'},hide:['history.month','history.total']});
  editor._toggleItem('history.total');
  assert.equal(editor._sizeOf('history'),'normal','adding a counter must not collapse the section to Small');
  const config=last();
  assert.equal(config.size.history,'normal');
  const rendered=setupAll({...config,over:HISTORY}).html();
  assert.match(rendered,/class="panel history"/);
  assert.doesNotMatch(rendered,/fold-history|panel history big/);
});

test('a reattached card observes width changes again', () => {
  const {card}=setup();
  const seen=[];
  card._resizeObserver={disconnect(){seen.push('disconnect');},observe(el){seen.push(el);}};
  card.disconnectedCallback();
  card.connectedCallback();
  assert.deepEqual(seen,['disconnect',card],'dashboard navigation must not leave refitting detached');
});

test('empty or whitespace numeric input cancels without changing the battery capacity', async()=>{
  for (const raw of ['', '   ']) {
    const x=setupLimits();
    x.states['number.capacity']={state:'75',attributes:{min:10,max:160,step:1}};
    x.card._ids.battery_capacity='number.capacity';
    await x.card._commitLimitEdit('battery_capacity',raw);
    assert.equal(x.calls.length,0);
  }
});
test('weakening ground protection or limits needs explicit confirmation', async()=>{
  for (const [key,state] of [['ground_protection','on'],['limit_disable_all','off'],['limit_soc_enabled','on']]) {
    const x=setupLimits();x.states['switch.guard']={state,attributes:{}};x.card._ids[key]='switch.guard';
    await x.card._toggleLimit(key);
    assert.equal(x.calls.length,0);
    assert.match(x.card.shadowRoot.innerHTML,/data-guard-confirm/);
    await x.card._confirmGuard();
    assert.equal(x.calls.length,1);
  }
});
test('REVE has no Disable all: an unavailable switch shows no button', () => {
  const h = setupAll({sections:['limits'], over:{...MANUAL('off'), limit_energy_enabled:['switch.lee','on'], limit_disable_all:['switch.dis','unavailable']}}).html();
  assert.doesNotMatch(h, /data-limit-toggle="limit_disable_all"/);
  assert.match(setupAll({sections:['limits'], over:{limit_energy_enabled:['switch.lee','on']}}).html(), /data-limit-toggle="limit_disable_all"/, 'classic keeps it');
});
test('the confirmation opens in the top layer, above the cards below this one', async()=>{
  // 18.10: fixed at the screen bottom, it sat under the next dashboard card, which took the taps.
  const x=setupLimits();x.states['switch.guard']={state:'off',attributes:{}};x.card._ids.limit_disable_all='switch.guard';
  let shown=0;
  const ask={matches:()=>false,showPopover:()=>{shown++;},focus(){},select:undefined};
  x.card.shadowRoot.querySelector=(q)=>q==='.guard-ask'?ask:q==='[data-guard-confirm]'?{focus(){}}:null;
  await x.card._toggleLimit('limit_disable_all');
  assert.match(x.card.shadowRoot.innerHTML,/<div class="message guard-ask" popover="manual" role="alertdialog"/);
  assert.ok(shown>0,'shown as a popover');
});
test('rejected numeric service displays an actionable error',async()=>{
  const x=setupLimits();x.hass.callService=async()=>{throw Error('rejected');};
  await x.card._stepLimit('limit_time',1);
  assert.match(x.card.shadowRoot.innerHTML,/Command failed/);
});

test('cancelled guard and changed switch cannot send a stale confirmation',async()=>{
  const x=setupLimits();
  await x.card._toggleLimit('limit_soc_enabled');
  x.states['switch.soc']={...x.states['switch.soc'],state:'off'};
  await x.card._confirmGuard();
  assert.equal(x.calls.length,0);
  x.states['switch.soc']={...x.states['switch.soc'],state:'on'};
  await x.card._toggleLimit('limit_soc_enabled');
  x.card.disconnectedCallback();
  await x.card._confirmGuard();
  assert.equal(x.calls.length,0);
});
test('a valid zero remains a number edit and confirmation labels are translated',async()=>{
  for (const language of ['en','uk']) {
    const x=setupLimits(); x.card._config.language=language;
    await x.card._commitLimitEdit('limit_energy','0');
    assert.equal(x.calls[0][2].value,0);
    await x.card._toggleLimit('limit_soc_enabled');
    assert.match(x.card.shadowRoot.innerHTML,language==='uk'?/Підтвердити/:/Confirm/);
    assert.doesNotMatch(x.card.shadowRoot.innerHTML,/undefined/);
    x.card.disconnectedCallback();
  }
});

test('Escape cancels a safety confirmation and pending expiry explains uncertainty',async()=>{
  const x=setupLimits();await x.card._toggleLimit('limit_soc_enabled');
  x.card._onKeyDown({key:'Escape',target:{dataset:{}},preventDefault(){}});
  await x.card._confirmGuard();assert.equal(x.calls.length,0);
  const y=setup();y.card._setLimitPending('charging_current',12);
  for(const fn of [...y.timers.values()]) fn();
  assert.match(y.card.shadowRoot.innerHTML,/not confirmed/);
});

// ---- October 6 RC: device isolation, rename, motion, SOC source, command feedback ----
const deferred = () => { let resolve; const promise = new Promise((r) => { resolve = r; }); return {promise, resolve}; };
test('month statistics asked for one charger never land on another after switching device', async () => {
  const x = setupAll({sections:['history'], over:{total_energy:['sensor.total_a',5290.16]}});
  const pending = deferred();
  x.hass.callWS = (msg) => msg.type === 'eveus/card_entities'
    ? Promise.resolve({entities:{state:'sensor.state', total_energy:'sensor.total_b'}})
    : msg.statistic_id === 'sensor.total_a' ? pending.promise : Promise.resolve({change:7});
  const first = x.card._fetchMonth();
  x.card.setConfig({sections:['history'], device_id:'b'});
  x.card.hass = x.hass;
  await new Promise((r) => setImmediate(r));
  pending.resolve({change:999});
  await first;
  await new Promise((r) => setImmediate(r));
  assert.equal(x.card._ids.total_energy, 'sensor.total_b');
  assert.notEqual(x.card._month?.cur, 999);
  assert.equal(x.card._month?.cur, 7, 'the new charger gets its own month');
});
test('editor mode probe for a previous device cannot overwrite the current one', async () => {
  const {editor} = setupEditor({sections:['current'], device_id:'a'});
  const probeA = deferred();
  editor.hass = {callWS:(msg) => msg.device_id === 'a' ? probeA.promise : Promise.resolve({entities:{state:'sensor.state'}})};
  editor.setConfig({sections:['current'], device_id:'b'});
  await new Promise((r) => setImmediate(r));
  assert.equal(editor._hasSoc, false);
  probeA.resolve({entities:{soc_percent:'sensor.soc'}});
  await new Promise((r) => setImmediate(r));
  assert.equal(editor._hasSoc, false);
});
test('renaming an entity re-finds the charger entities without a page reload', async () => {
  const x = setupAll({sections:['session']});
  const subs = []; let unsubscribed = 0;
  x.hass.connection = {subscribeEvents:async (cb, type) => { subs.push([cb, type]); return () => { unsubscribed++; }; }};
  x.card.hass = x.hass;
  await new Promise((r) => setImmediate(r));
  assert.equal(subs.length, 1); assert.equal(subs[0][1], 'entity_registry_updated');
  x.card.hass = x.hass;
  assert.equal(subs.length, 1, 'one subscription per connected card');
  const renamed = {...x.card._ids, session_energy:'sensor.se_new'};
  x.states['sensor.se_new'] = x.states['sensor.se'];
  x.hass.callWS = async () => ({entities:renamed});
  subs[0][0]({data:{action:'update', entity_id:'sensor.unrelated', old_entity_id:'sensor.other'}});
  await new Promise((r) => setImmediate(r));
  assert.equal(x.card._ids.session_energy, 'sensor.se');
  subs[0][0]({data:{action:'update', entity_id:'sensor.se_new', old_entity_id:'sensor.se'}});
  await new Promise((r) => setImmediate(r));
  assert.equal(x.card._ids.session_energy, 'sensor.se_new');
  x.card.disconnectedCallback();
  await new Promise((r) => setImmediate(r));
  assert.equal(unsubscribed, 1);
});
test('registry creates discover deferred charger entities and coalesce during a lookup', async () => {
  const x = setupSafety();
  const original = {...x.card._ids};
  const withSocket = {...original, household_socket_16_a:'switch.socket'};
  const withReve = {...withSocket, reve_api:'binary_sensor.reve'};
  x.states['switch.socket'] = {state:'off', attributes:{}};
  x.states['binary_sensor.reve'] = {state:'on', attributes:{}};
  let registryEvent, lookups = 0;
  x.hass.connection = {subscribeEvents:async (cb) => { registryEvent = cb; return () => {}; }};
  const pending = deferred();
  x.hass.callWS = () => ++lookups === 1 ? pending.promise : Promise.resolve({entities:withReve});
  x.card.hass = x.hass;
  assert.doesNotMatch(x.card.shadowRoot.innerHTML, /data-limit-toggle="household_socket_16_a"/);

  registryEvent({data:{action:'create', entity_id:'switch.socket'}});
  assert.equal(lookups, 1, 'the socket create starts a lookup');
  registryEvent({data:{action:'create', entity_id:'binary_sensor.reve'}});
  registryEvent({data:{action:'create', entity_id:'sensor.other'}});
  assert.equal(lookups, 1, 'creates during the lookup queue a single follow-up');
  pending.resolve({entities:withSocket});
  await new Promise((r) => setImmediate(r));
  assert.equal(lookups, 2);
  assert.equal(x.card._ids.reve_api, 'binary_sensor.reve');
  assert.match(x.card.shadowRoot.innerHTML, /data-limit-toggle="household_socket_16_a"/);
});
test('reduced-motion preference stops animations and transitions', () => {
  const x = setupAll({sections:['status']});
  assert.match(x.card.shadowRoot.innerHTML, /@media \(prefers-reduced-motion: ?reduce\)\{[^}]*animation:none !important[^}]*transition:none !important/);
});
test('battery tile says where the Initial SOC came from', () => {
  const soc = (attributes) => setupAll({sections:['advanced_info'], over:{soc_percent:['sensor.soc',44,{unit_of_measurement:'%', ...attributes}]}}).html();
  assert.match(soc({soc_anchor_seeded:true, soc_anchor:'45.0% from sensor.car_soc'}), /class="soc-src car" title="Initial SOC from the car: 45.0% from sensor.car_soc"[^>]*><ha-icon icon="mdi:car"/);
  assert.match(soc({soc_anchor_seeded:false, soc_anchor:'set manually'}), /class="soc-src manual" title="Initial SOC set manually"[^>]*><ha-icon icon="mdi:hand-back-right-outline"/);
  assert.match(soc({soc_anchor_seeded:false, soc_anchor:'sensor.car_soc is "unavailable"'}), /class="soc-src stale" title="Car SOC not used \(sensor.car_soc is &quot;unavailable&quot;\); the manual value applies"[^>]*><ha-icon icon="mdi:car-off"/);
  assert.doesNotMatch(soc({}), /soc-src/);
  const uk = setupAll({sections:['advanced_info'], language:'uk', over:{soc_percent:['sensor.soc',44,{soc_anchor_seeded:true, soc_anchor:'45.0% from sensor.car_soc'}]}}).html();
  assert.match(uk, /title="Початковий SOC з авто: 45.0% from sensor.car_soc"/);
});
test('every control reports a refused command', async () => {
  const fail = async () => { throw Error('refused'); };
  const reset = setupAll({sections:['history'], over:HISTORY});
  reset.hass.callService = fail;
  await reset.card._resetCounter('reset_counter_a'); await reset.card._resetCounter('reset_counter_a', true);
  assert.match(reset.html(), /role="alert"[^>]*>Command failed/);
  const sync = setupAll({sections:['time'], over:TIME});
  sync.hass.callService = fail;
  await sync.card._syncTime();
  assert.match(sync.html(), /role="alert"[^>]*>Command failed/);
  assert.doesNotMatch(sync.html(), /time-sync done/);
});
test('an unconfirmed current change is reported instead of silently reverting', async () => {
  const {card, slide, timers} = setup();
  slide(8);
  await new Promise((r) => setImmediate(r));
  for (const fn of [...timers.values()]) fn();
  assert.equal(card._draft, null);
  assert.equal(card._commandError, 'timeout');
  assert.match(card.shadowRoot.innerHTML, /Change not confirmed/);
});
test('a rename during a running lookup triggers one more lookup', async () => {
  const x = setupAll({sections:['session']});
  const subs = [];
  x.hass.connection = {subscribeEvents:async (cb) => { subs.push(cb); return () => {}; }};
  x.card.hass = x.hass;
  await new Promise((r) => setImmediate(r));
  const slow = deferred(); let asked = 0;
  x.hass.callWS = () => { asked++; return asked === 1 ? slow.promise : Promise.resolve({entities:{...x.card._ids, session_energy:'sensor.se_final'}}); };
  x.card._resolved = false; x.card.hass = x.hass;
  subs[0]({data:{old_entity_id:'sensor.se'}});
  slow.resolve({entities:{...x.card._ids, session_energy:'sensor.se_stale'}});
  await new Promise((r) => setImmediate(r)); await new Promise((r) => setImmediate(r));
  assert.equal(asked, 2);
  assert.equal(x.card._ids.session_energy, 'sensor.se_final');
});
test('switching device forgets the previous charger month before the new one answers', async () => {
  const x = setupAll({sections:['history'], over:{total_energy:['sensor.total_a',5290.16]}});
  x.hass.callWS = async () => ({change:999});
  await x.card._fetchMonth();
  assert.equal(x.card._month.cur, 999);
  const never = new Promise(() => {});
  x.hass.callWS = (msg) => msg.type === 'eveus/card_entities' ? Promise.resolve({entities:{state:'sensor.state', total_energy:'sensor.total_b'}}) : never;
  x.card.setConfig({sections:['history'], device_id:'b'});
  x.card.hass = x.hass;
  await new Promise((r) => setImmediate(r));
  assert.equal(x.card._month, null);
  assert.doesNotMatch(x.html(), /999/);
});
// ---- October 6 RC review: rename during a month lookup, failed registry subscription ----
test('renaming the energy total while month statistics load keeps month totals refreshing', async () => {
  const x = setupAll({sections:['history'], over:{total_energy:['sensor.total_a',5290.16]}});
  const subs = [];
  x.hass.connection = {subscribeEvents:async (cb) => { subs.push(cb); return () => {}; }};
  const pending = deferred(); const asked = [];
  x.hass.callWS = (msg) => {
    if (msg.type === 'eveus/card_entities') return Promise.resolve({entities:{...x.card._ids, total_energy:'sensor.total_new'}});
    asked.push(msg.statistic_id);
    return msg.statistic_id === 'sensor.total_a' ? pending.promise : Promise.resolve({change:7});
  };
  x.card._monthAt = 0;
  x.card.hass = x.hass;
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(asked, ['sensor.total_a', 'sensor.total_a']);
  subs[0]({data:{action:'update', entity_id:'sensor.total_new', old_entity_id:'sensor.total_a'}});
  await new Promise((r) => setImmediate(r));
  assert.equal(x.card._ids.total_energy, 'sensor.total_new');
  pending.resolve({change:999});
  await new Promise((r) => setImmediate(r)); await new Promise((r) => setImmediate(r));
  x.card.hass = x.hass;
  await new Promise((r) => setImmediate(r)); await new Promise((r) => setImmediate(r));
  assert.ok(asked.includes('sensor.total_new'), 'the renamed total is asked for');
  assert.equal(x.card._monthBusy, false);
  assert.equal(x.card._month?.cur, 7);
});
test('a failed old registry subscription does not orphan the current one', async () => {
  const x = setupAll({sections:['session']});
  const first = deferred(); let unsubscribed = 0, subscribed = 0;
  x.hass.connection = {subscribeEvents:() => { subscribed++; return subscribed === 1
    ? first.promise.then(() => { throw Error('socket closed'); })
    : Promise.resolve(() => { unsubscribed++; }); }};
  x.card.hass = x.hass;
  x.card.disconnectedCallback();
  x.card.hass = x.hass;
  assert.equal(subscribed, 2);
  first.resolve();
  await new Promise((r) => setImmediate(r));
  x.card.hass = x.hass;
  assert.equal(subscribed, 2, 'the live subscription is kept, not duplicated');
  x.card.disconnectedCallback();
  await new Promise((r) => setImmediate(r));
  assert.equal(unsubscribed, 1);
});

// ---- One charge overrides schedules and limits ----
// The charger's "charge now" ignores every limit and schedule, so a user who sets a schedule
// with One charge left on sees the car charge at once and the schedule apparently ignored.
const ONE = (state) => ({one_charge:['switch.one', state]});
test('One charge on: Schedules says the schedules are ignored and offers to turn it off', async () => {
  const x = setupAll({sections:['schedules'], charging:false, over:{...SCHED, ...ONE('on')}});
  const h = x.html();
  assert.match(h, /class="panel sched overridden"/);
  assert.match(h, /class="override" role="note"[^]*One charge ignores the schedules[^]*<button class="override-off" data-status-toggle="one_charge"[^>]*>Turn off</);
  assert.doesNotMatch(rowOf(h, 1), /^ on now"/, 'a window One charge ignores is not marked running');
  // The tap paints at once (the notice goes) and sends the One charge switch, nothing else.
  let release; x.hass.callService = (...args) => { x.calls.push(args); return new Promise((r) => { release = r; }); };
  x.card._onClick({target:{closest:(s) => s === '[data-status-toggle]' ? {dataset:{statusToggle:'one_charge'}} : null}});
  assert.doesNotMatch(x.html(), /class="override"/, 'the notice goes on tap, before Home Assistant answers');
  assert.equal(JSON.stringify(x.calls), JSON.stringify([['switch','turn_off',{entity_id:'switch.one'}]]));
  release();
});
test('One charge notice: only when it is on, a schedule is on, and the charger answers', () => {
  assert.doesNotMatch(setupAll({sections:['schedules'], over:{...SCHED, ...ONE('off')}}).html(), /class="override"|overridden/);
  assert.doesNotMatch(setupAll({sections:['schedules'], over:{...SCHED, ...ONE('on'), schedule_1_enabled:['switch.s1','off']}}).html(), /class="override"/, 'no schedule on, nothing ignored');
  assert.doesNotMatch(setupAll({sections:['schedules'], over:{...SCHED, ...ONE('on'), state:['sensor.state','unavailable']}}).html(), /class="override"/);
  assert.match(setupAll({sections:['schedules'], locale:'uk', over:{...SCHED, ...ONE('on')}}).html(), /«Один заряд» ігнорує розклади[^]*>Вимкнути</);
});
test('One charge on: a folded Schedules row strikes the ignored windows through and says why', () => {
  const x = setupAll({sections:['schedules'], fold:true, over:{...SCHED, ...ONE('on')}});
  assert.match(x.html(), /data-fold="schedules"[^]*class="fold-sum overridden" title="One charge ignores the schedules"[^]*1 23:00→07:00/);
  assert.doesNotMatch(setupAll({sections:['schedules'], fold:true, over:{...SCHED, ...ONE('off')}}).html(), /overridden/);
});
test('One charge on: Limits shows the saved limits as suspended and says so', () => {
  const on = {...ONE('on'), limit_energy_enabled:['switch.lee','on']};
  const h = setupAll({sections:['limits'], over:on}).html();
  assert.match(h, /One charge ignores the limits/);
  assert.match(h, /limits-grid four suspended/);
  // Target SOC is stopped by Home Assistant, which One charge does not override: its lamp stays lit.
  assert.match(h, /limit-tile active">\s*<button class="limit-toggle" data-limit-toggle="limit_soc_enabled"/);
  assert.match(h, /limit-tile saved">\s*<button class="limit-toggle" data-limit-toggle="limit_energy_enabled"/);
  assert.doesNotMatch(setupAll({sections:['limits'], over:{...on, ...ONE('off')}}).html(), /class="override"/);
  const socOnly = setupAll({sections:['limits'], over:ONE('on')}).html();
  assert.doesNotMatch(socOnly, /class="override"|suspended/, 'only Target SOC on: One charge ignores nothing');
  assert.match(socOnly, /limit-tile active">\s*<button class="limit-toggle" data-limit-toggle="limit_soc_enabled"/);
  assert.doesNotMatch(setupAll({sections:['limits'], over:{...on, limit_disable_all:['switch.dis','on']}}).html(), /class="override"/, 'Disable all already says it');
});
test('One charge on: no schedule plan, and a schedule current cap is not blamed for a slow charge', () => {
  assert.doesNotMatch(setupAll({sections:['advanced_info'], charging:false, over:plan(ONE('on'))}).html(), /soc-plan/);
  const slow = {...SCHED, ...ONE('on'), current:['sensor.cur',9.9], charging_current:['number.cc',16,{min:6,max:16,step:1}],
    schedule_1_current_limit:['number.s1c',10,{min:7,max:16,step:1}], adaptive_mode:['select.am','Off',{options:['Off','Voltage']}]};
  const x = setupAll({sections:['status'], over:slow}); x.card._nowHM = () => '23:30'; x.card.hass = x.hass;
  assert.doesNotMatch(x.html(), /Schedule 1 limit/);
});

// ---- REVE manual mode: schedules and limits are ignored until the connector is replugged ----
const MANUAL = (state) => ({manual_mode:['binary_sensor.manual', state]});
test('Manual mode on: Schedules says so, strikes the windows through, and has nothing to turn off', () => {
  const x = setupAll({sections:['schedules'], charging:false, over:{...SCHED, ...MANUAL('on')}});
  const h = x.html();
  assert.match(h, /class="panel sched overridden"/);
  assert.match(h, /class="override" role="note"[^]*mdi:hand-back-right[^]*REVE manual mode ignores the schedules until the connector is replugged/);
  assert.doesNotMatch(h, /override-off|data-status-toggle="one_charge"/);
  assert.doesNotMatch(rowOf(h, 1), /^ on now"/);
  assert.match(setupAll({sections:['schedules'], locale:'uk', over:{...SCHED, ...MANUAL('on')}}).html(), /Ручний режим REVE ігнорує розклади до повторного підключення конектора/);
});
test('Manual mode notice: only when it is on, a schedule is on, and the charger answers', () => {
  assert.doesNotMatch(setupAll({sections:['schedules'], over:{...SCHED, ...MANUAL('off')}}).html(), /class="override"|overridden/);
  assert.doesNotMatch(setupAll({sections:['schedules'], over:{...SCHED, ...MANUAL('on'), schedule_1_enabled:['switch.s1','off']}}).html(), /class="override"/);
  assert.doesNotMatch(setupAll({sections:['schedules'], over:{...SCHED, ...MANUAL('on'), state:['sensor.state','unavailable']}}).html(), /class="override"/);
  assert.doesNotMatch(setupAll({sections:['schedules'], over:{...SCHED}}).html(), /class="override"/, 'a charger without the sensor says nothing');
});
test('REVE One charge: the manual-mode notice, no Turn off (turning it off keeps manual mode)', () => {
  // 18.10: on REVE One charge is manual mode; its Turn off brought neither schedules nor limits back.
  const h = setupAll({sections:['schedules', 'limits'], over:{...SCHED, ...ONE('on'), ...MANUAL('on'), limit_energy_enabled:['switch.lee','on']}}).html();
  assert.match(h, /REVE manual mode ignores the schedules until the connector is replugged/);
  assert.match(h, /REVE manual mode ignores the limits until the connector is replugged/);
  assert.doesNotMatch(h, /One charge ignores|override-off|data-status-toggle="one_charge"/);
  assert.match(h, /limit-tile active[^]*data-limit-toggle="limit_soc_enabled"/, 'Target SOC still works in manual mode');
});
test('Manual mode on: a folded Schedules row strikes the windows through and says why', () => {
  const x = setupAll({sections:['schedules'], fold:true, over:{...SCHED, ...MANUAL('on')}});
  assert.match(x.html(), /class="fold-sum overridden" title="REVE manual mode ignores the schedules until the connector is replugged"[^]*<s>1 23:00→07:00<\/s>/);
});
test('Manual mode on: the charger limits read as suspended, Target SOC stays on', () => {
  const on = {...MANUAL('on'), limit_energy_enabled:['switch.lee','on']};
  const h = setupAll({sections:['limits'], over:on}).html();
  assert.match(h, /REVE manual mode ignores the limits until the connector is replugged; they can be changed after that/);
  assert.match(h, /limits-grid four suspended/);
  assert.match(h, /limit-tile saved[^]*data-limit-toggle="limit_energy_enabled"/);
  assert.match(h, /limit-tile active[^]*data-limit-toggle="limit_soc_enabled"/);
  const socOnly = setupAll({sections:['limits'], over:{...on, limit_energy_enabled:['switch.lee','off']}}).html();
  assert.match(socOnly, /limit-tile active[^]*data-limit-toggle="limit_soc_enabled"/, 'manual mode leaves Target SOC alone');
  assert.match(socOnly, /class="override" role="note"[^]*they can be changed after that/, 'and says why the charger limits are locked');
  assert.doesNotMatch(setupAll({sections:['limits'], over:{...on, limit_disable_all:['switch.dis','on']}}).html(), /class="override"/, 'Disable all already says it');
});
test('Manual mode on: no schedule plan', () => {
  assert.doesNotMatch(setupAll({sections:['advanced_info'], charging:false, over:plan(MANUAL('on'))}).html(), /soc-plan/);
});

// ---- REVE: a limit is set, changed or switched only while charging, outside manual mode ----
const ENERGY_OFF = {limit_energy_enabled:['switch.lee','off']};
const LOCKED = (h, key) => /disabled/.test(h.match(new RegExp(`data-limit-toggle="${key}_enabled"[^>]*>`))[0])
  && [`data-limit-step="${key}" data-dir="-1"`, `data-limit-edit-trigger="${key}"`, `data-limit-step="${key}" data-dir="1"`]
    .every((attr) => /disabled/.test(h.match(new RegExp(`${attr}[^>]*>`))[0]));
const IDLE_NOTE = /<div class="override quiet" role="note"><ha-icon icon="mdi:lock-clock"><\/ha-icon><span><strong>Target SOC is editable now.<\/strong> Change energy, time and cost during charging or after a limit stop. They apply to this session only.<\/span><\/div>/;
const MANUAL_NOTE = /<div class="override" role="note"><ha-icon icon="mdi:hand-back-right"><\/ha-icon><span>REVE manual mode ignores the limits until the connector is replugged; they can be changed after that<\/span><\/div>/;
test('REVE idle: the charger limits are locked, Target SOC is not, and a note says why and when they work', () => {
  const h = setupAll({sections:['limits'], charging:false, over:{...MANUAL('off'), ...ENERGY_OFF, limit_soc_enabled:['switch.socen','off']}}).html();
  assert.match(h, IDLE_NOTE);
  for (const key of ['limit_energy', 'limit_time', 'limit_cost']) assert.ok(LOCKED(h, key), key);
  assert.doesNotMatch(h, /data-limit-toggle="limit_soc_enabled"[^>]*disabled|data-limit-step="target_soc"[^>]*disabled/, 'Target SOC is stopped by Home Assistant');
  assert.match(setupAll({sections:['limits'], charging:false, locale:'uk', over:{...MANUAL('off'), ...ENERGY_OFF, limit_soc_enabled:['switch.socen','off']}}).html(), /Цільовий SOC можна змінити зараз\./);
});
test('Target SOC in Limits and Advanced controls: a tap opens only the editor that was tapped', () => {
  for (const [scope, before] of [['limits', true], ['controls', false]]) {
    const {html, card} = setupAll({sections:['limits','advanced_controls']});
    const trigger = html().match(new RegExp(`data-limit-edit-trigger="target_soc"[^>]*data-limit-scope="${scope}"`));
    assert.ok(trigger, `${scope} trigger names its section`);
    card._startLimitEdit('target_soc', scope);
    const h = html(), split = h.indexOf('aria-label="Advanced controls"');
    const inputs = [...h.matchAll(/data-limit-edit="target_soc"/g)].map((m) => m.index);
    assert.equal(inputs.length, 1, `${scope}: one input`);
    assert.equal(inputs[0] < split, before, `${scope}: the input is in the tapped section`);
  }
});
test('REVE idle with only Target SOC shown: nothing is locked, so no lock note', () => {
  const h = setupAll({sections:['limits'], charging:false, hide:['limits.energy','limits.time','limits.cost'], over:{...MANUAL('off'), ...ENERGY_OFF, limit_soc_enabled:['switch.socen','off']}}).html();
  assert.doesNotMatch(h, /mdi:lock-clock/);
  assert.doesNotMatch(h, /data-limit-toggle="limit_soc_enabled"[^>]*disabled|data-limit-step="target_soc"[^>]*disabled/);
});
test('REVE idle, folded: the row says briefly when the limits work', () => {
  const h = setupAll({sections:['limits'], fold:true, charging:false, over:{...MANUAL('off'), ...ENERGY_OFF}}).html();
  assert.match(h, /<small class="limits-note" title="REVE keeps the Energy, Time and Cost limits only for the current charge: change them while the car is charging or a limit has stopped it. Target SOC works at any time">Only Target SOC is editable<\/small>/);
  assert.doesNotMatch(h, /class="override/);
});
test('REVE: a limit that is on is locked outside a charge too, and the note says why', () => {
  const h = setupAll({sections:['limits'], charging:false, over:{...MANUAL('off'), limit_energy_enabled:['switch.lee','on']}}).html();
  assert.ok(LOCKED(h, 'limit_energy'));
  assert.match(h, IDLE_NOTE);
});
test('REVE stopped by a limit outside manual mode: limits can be raised or switched, no note', () => {
  for (const reason of ['Energy Limit Reached', 'Time Limit Reached', 'Cost Limit Reached']) {
    const h = setupAll({sections:['limits'], charging:false, over:{...MANUAL('off'), limit_energy_enabled:['switch.lee','on'], not_charging_reason:['sensor.reason', reason]}}).html();
    assert.doesNotMatch(h, /data-limit-toggle="limit_energy_enabled"[^>]*disabled|data-limit-step="limit_energy"[^>]*disabled/, reason);
    assert.doesNotMatch(h, /class="override|Only Target SOC is editable|Locked until charging/, reason);
  }
  const manual = setupAll({sections:['limits'], charging:false, over:{...MANUAL('on'), limit_energy_enabled:['switch.lee','on'], not_charging_reason:['sensor.reason','Energy Limit Reached']}}).html();
  assert.ok(LOCKED(manual, 'limit_energy'), 'manual mode still locks them');
  // After a raise REVE holds Charge Complete / Waiting for Activation until the car takes current again.
  const raised = setupAll({sections:['limits'], charging:false, over:{...MANUAL('off'), limit_energy_enabled:['switch.lee','on'], state:['sensor.state','Charge Complete'], not_charging_reason:['sensor.reason','Waiting for Activation']}}).html();
  assert.doesNotMatch(raised, /data-limit-toggle="limit_energy_enabled"[^>]*disabled|data-limit-step="limit_energy"[^>]*disabled/, 'a raised limit stays open');
  const waiting = setupAll({sections:['limits'], charging:false, over:{...MANUAL('off'), limit_energy_enabled:['switch.lee','on'], not_charging_reason:['sensor.reason','Waiting for Activation']}}).html();
  assert.ok(LOCKED(waiting, 'limit_energy'), 'waiting before any charge stays locked');
  const done = setupAll({sections:['limits'], charging:false, over:{...MANUAL('off'), limit_energy_enabled:['switch.lee','on'], not_charging_reason:['sensor.reason','Charge Complete']}}).html();
  assert.ok(LOCKED(done, 'limit_energy'), 'a car that finished by itself does not unlock them');
});
test('REVE charging outside manual mode: every limit can be set and switched, no note', () => {
  for (const on of ['off', 'on']) {
    const h = setupAll({sections:['limits'], charging:true, over:{...MANUAL('off'), limit_energy_enabled:['switch.lee', on]}}).html();
    assert.doesNotMatch(h, /data-limit-toggle="limit_energy_enabled"[^>]*disabled/);
    assert.doesNotMatch(h, /data-limit-step="limit_energy"[^>]*disabled|data-limit-edit-trigger="limit_energy"[^>]*disabled/);
    assert.doesNotMatch(h, /class="override|Only Target SOC is editable|Locked until charging|manual mode/);
  }
});
test('REVE manual mode: the limits are locked and the note says why and until when', () => {
  for (const on of ['off', 'on']) {
    const h = setupAll({sections:['limits'], charging:true, over:{...MANUAL('on'), limit_energy_enabled:['switch.lee', on], limit_soc_enabled:['switch.socen','off']}}).html();
    assert.match(h, MANUAL_NOTE, on);
    assert.ok(LOCKED(h, 'limit_energy'));
    assert.doesNotMatch(h, /not in manual mode/);
  }
  assert.match(setupAll({sections:['limits'], charging:true, locale:'uk', over:{...MANUAL('on'), ...ENERGY_OFF}}).html(), /Ручний режим REVE ігнорує ліміти до повторного підключення конектора; змінити їх можна після цього/);
});
test('REVE manual mode, folded: the row says manual mode with the hand flag', () => {
  const h = setupAll({sections:['limits'], fold:true, charging:true, over:{...MANUAL('on'), ...ENERGY_OFF}}).html();
  assert.match(h, /<small class="limits-note" title="REVE manual mode ignores the limits until the connector is replugged; they can be changed after that">manual mode<\/small><ha-icon class="override-flag" icon="mdi:hand-back-right"/);
});
test('a charger without Manual Mode (other firmware) keeps every limit enabled', () => {
  const h = setupAll({sections:['limits'], charging:false, over:ENERGY_OFF}).html();
  assert.doesNotMatch(h, /data-limit-toggle="limit_energy_enabled"[^>]*disabled|data-limit-step="limit_energy"[^>]*disabled/);
  assert.doesNotMatch(h, /Only Target SOC is editable|Locked until charging|class="override/);
});

// ---- Polish pass: errors that outlive their moment, gestures, empty grids ----
test('a command error can be tapped away and clears itself; it never stays on the card for good', async () => {
  const x = setupAll({sections:['time'], over:TIME});
  x.hass.callService = async () => { throw Error('refused'); };
  await x.card._syncTime();
  assert.match(x.html(), /<button class="message cmd-error" role="alert" data-dismiss-error[^>]*>Command failed/);
  x.card._onClick({target:{closest:(s) => s === '[data-dismiss-error]' ? {} : null}});
  assert.doesNotMatch(x.html(), /Command failed/, 'a tap dismisses it');
  await x.card._syncTime();
  assert.match(x.html(), /Command failed/);
  for (const fn of [...x.timers.values()]) fn();
  assert.doesNotMatch(x.html(), /Command failed/, 'and it clears on its own');
});
test('a scroll gesture cancels a slider drag, not an increase waiting for confirmation', () => {
  const {card, slide} = setup(32);
  slide(24);
  assert.equal(card._asking, true);
  card._onPointerCancel();
  assert.equal(card._asking, true, 'scrolling the page keeps the Confirm button');
  slide(20, false);
  card._onPointerCancel();
  assert.equal(card._draft, null, 'a drag the browser took over is dropped');
  assert.equal(card._sliding, false);
});
test('Counters with only this month shown draw no empty tile grid', async () => {
  const x = setupAll({sections:['history'], hide:['history.total','history.counter_a','history.counter_b'], over:HISTORY});
  x.card._month = {cur:12.3, prev:40}; x.card._lastSignature = x.card._lastRefs = null; x.card.hass = x.hass;
  assert.match(x.html(), /hist-month/);
  assert.doesNotMatch(x.html(), /tiles undefined|class="tiles/);
});
test('the session tariff writes its currency as a symbol, whatever the currency', () => {
  const rate = (unit) => setupAll({sections:['session'], over:{car_connected:['binary_sensor.car','on'], active_rate_cost:['sensor.rate',0.25,{unit_of_measurement:unit, rate_name:'Primary Rate'}]}}).html();
  assert.match(rate('UAH/kWh'), /class="session-rate"[^>]*>0\.25 ₴\/kWh</);
  assert.match(rate('EUR/kWh'), /class="session-rate"[^>]*>0\.25 €\/kWh</);
});
test('the schedule time picker follows the theme: a dark picker on a light card hides its own icons', () => {
  const style = source.match(/const MODULAR_STYLE = `([^`]*)`/)[1];
  assert.match(style, /\.sched-time-input\{[^}]*color-scheme:dark/);
  assert.match(style, /ha-card\[data-theme=light\] \.sched-time-input\{color-scheme:light\}/);
});
test('Escape closes any open question: a counter reset or a stop that asks first', async () => {
  const esc = (card) => card._onKeyDown({key:'Escape', target:{dataset:{}}, preventDefault(){}});
  const r = setupAll({sections:['history'], over:HISTORY});
  await r.card._resetCounter('reset_counter_a');
  assert.match(r.html(), /reset-ask/);
  esc(r.card);
  assert.doesNotMatch(r.html(), /reset-ask/);
  const s = setupStatus({state:'Charging', sections:['actions']});
  await s.card._statusToggle('stop_charging');
  assert.match(s.html(), />Sure\?</);
  esc(s.card);
  assert.doesNotMatch(s.html(), />Sure\?</);
  assert.equal(s.calls.length, 0);
});
test('One charge on: only the schedules it ignores are struck through, and no next start is promised', () => {
  const x = setupAll({sections:['schedules'], fold:true, over:{...SCHED, ...ONE('on')}});
  assert.match(x.html(), /<s>1 23:00→07:00<\/s><i class="info-sep">·<\/i>2 Off/);
  const s = setupAll({sections:['status'], charging:false, over:{...SCHED, ...ONE('on'), not_charging_reason:['sensor.reason','Waiting for Schedule']}});
  s.card._nowHM = () => '20:00'; s.card.hass = s.hass;
  assert.doesNotMatch(s.html(), /from 23:00/);
});
test('the folded One charge flag is its own item in the centred row, not text inside the summary', () => {
  const h = setupAll({sections:['schedules'], fold:true, over:{...SCHED, ...ONE('on')}}).html();
  assert.match(h, /<\/span><ha-icon class="override-flag"[^>]*><\/ha-icon><span class="fold-sum overridden"/);
  assert.doesNotMatch(h, /class="fold-sum[^"]*"[^>]*><ha-icon class="override-flag"/);
});
test('a hass update that replaced none of this charger\'s state objects is not even compared', () => {
  // Home Assistant hands every card a new hass on any state change in the house; it replaces
  // the state object of an entity that changed and keeps every other one.
  const {card, states, hass} = setup();
  let compared = 0;
  const signature = card._signature.bind(card);
  card._signature = () => { compared += 1; return signature(); };
  card.hass = {...hass, states: {...states, 'light.kitchen': {state: 'on', attributes: {}}}};
  assert.equal(compared, 0);
  card.hass = {...hass, states: {...states, 'sensor.amps': {state: '9.1', attributes: {}}}};
  assert.equal(compared, 1);
  assert.match(card.shadowRoot.innerHTML, /9.1 A/);
});

// ---- REVE: every schedule with its days of the week, read over the integration's WebSocket ----
const reveSchedules = () => ({reve: true, read_age_seconds: 12, base_rate: 4.32, schedules: [
  {name: 'Night', start: 1380, end: 420, weekdays: [0, 1, 2, 3, 4, 5, 6], enabled: true, current_limit: 16, set: true},
  {name: '', start: 540, end: 1080, weekdays: [1, 2, 3, 4, 5], enabled: false, current_limit: null, set: true},
  {name: 'Weekend', start: 600, end: 720, weekdays: [0, 6], enabled: true, current_limit: 10, set: true},
  {name: 'Schedule 4', start: 0, end: 0, weekdays: [0, 1, 2, 3, 4, 5, 6], enabled: false, current_limit: null, set: false},
], rates: [
  {name: 'Night', start: 1380, end: 420, weekdays: [0, 1, 2, 3, 4, 5, 6], enabled: true, price: 2.16, set: true},
  {name: 'Rate 2', start: 0, end: 0, weekdays: [0, 1, 2, 3, 4, 5, 6], enabled: false, price: 0, set: false},
  {name: 'Peak', start: 480, end: 660, weekdays: null, enabled: false, price: 6.5, set: true},
]});
const reve = (over = {}) => plan({schedule_2_enabled: ['switch.s2', 'off'], schedule_2_start: ['time.s2a', '09:00:00'], schedule_2_stop: ['time.s2b', '18:00:00'],
  reve_api: ['binary_sensor.api', 'on'], manual_mode: ['binary_sensor.manual', 'off'], ...over});
async function setupReve({over = {}, hide, language, answer = reveSchedules} = {}) {
  const x = setupAll({sections: ['schedules'], charging: false, over: reve(over), hide, language});
  x.asked = [];
  x.hass.callWS = async (msg) => { x.asked.push(msg); return typeof answer === 'function' ? answer(msg) : answer; };
  x.card._deviceId = 'dev1';
  await x.card._fetchReveSchedules();
  return x;
}
test('REVE: the card asks for every schedule of its charger; classic firmware asks nothing', async () => {
  const x = await setupReve();
  assert.deepEqual(JSON.parse(JSON.stringify(x.asked)), [{type: 'eveus/reve_schedules', device_id: 'dev1'}]);
  const classic = setupAll({sections: ['schedules'], charging: false, over: plan()});
  const asked = [];
  classic.hass.callWS = async (msg) => { asked.push(msg); return {}; };
  classic.card._lastRefs = classic.card._lastSignature = null; classic.card.hass = classic.hass;
  await Promise.resolve();
  assert.equal(asked.filter((m) => m.type === 'eveus/reve_schedules').length, 0);
});
test('REVE: a card with Status but no Schedules section still knows every schedule for its hint', () => {
  // Review D3: "Waiting for Schedule · from HH:MM" looks at weekdays and schedules 3 and up.
  const status = setupAll({sections: ['status'], charging: false, over: reve()});
  assert.equal(status.card._wantsReveSchedules, true);
  const none = setupAll({sections: ['actions'], charging: false, over: reve()});
  assert.equal(none.card._wantsReveSchedules, false);
});
// What the charger answers to one changed day: the schedule's days with that day switched.
const daysAfter = (msg) => { const d = new Set(reveSchedules().schedules[msg.schedule - 1].weekdays); msg.on ? d.add(msg.weekday) : d.delete(msg.weekday); return [...d].sort((p, q) => p - q); };
const openDays = (x, n) => x.card._onClick({target: {closest: (s) => s === '[data-days-edit]' ? {dataset: {daysEdit: String(n)}} : null}});
test('REVE: each schedule row says its days in a word; a tap opens them for change', async () => {
  const x = await setupReve();
  assert.match(x.html(), /data-days-edit="1"[^>]*>Every day</);
  assert.match(x.html(), /data-days-edit="2"[^>]*>Weekdays</);
  assert.doesNotMatch(x.html(), /data-weekday=/, 'closed until asked');
  openDays(x, 2);
  assert.match(x.html(), /data-days-edit="2" aria-expanded="true"/);
  assert.doesNotMatch(x.html(), /data-weekday="1:/);
  openDays(x, 2);
  assert.doesNotMatch(x.html(), /data-weekday=/, 'a second tap closes them');
  const uk = await setupReve({language: 'uk'});
  assert.match(uk.html(), /data-days-edit="1"[^>]*>Щодня</);
  assert.match(uk.html(), /data-days-edit="2"[^>]*>Будні</);
});
test('REVE: the open days run Monday first; days that are off are not pressed', async () => {
  const x = await setupReve();
  openDays(x, 2);
  const row2 = x.html().match(/data-weekday="2:\d"[^>]*>[^<]*/g);
  assert.deepEqual(row2.map((b) => b.match(/>(.*)$/)[1]), ['Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa', 'Su']);
  assert.match(x.html(), /data-weekday="2:1" aria-pressed="true"/);
  assert.match(x.html(), /data-weekday="2:0" aria-pressed="false"/);
  const uk = await setupReve({language: 'uk'});
  openDays(uk, 1);
  assert.match(uk.html(), /data-weekday="1:1"[^>]*>Пн</);
  assert.match(uk.html(), /data-weekday="1:0"[^>]*>Нд</);
});
test('REVE: a tapped day shows at once and is written as that one day, not the whole set', async () => {
  let release;
  const x = await setupReve({answer: (msg) => msg.type === 'eveus/reve_schedule_weekdays'
    ? new Promise((resolve) => { release = () => resolve({weekdays: daysAfter(msg)}); }) : reveSchedules()});
  openDays(x, 2);
  x.card._onClick({target: {closest: (s) => s === '[data-weekday]' ? {dataset: {weekday: '2:6'}} : null}});
  assert.deepEqual(JSON.parse(JSON.stringify(x.asked.at(-1))), {type: 'eveus/reve_schedule_weekdays', device_id: 'dev1', schedule: 2, weekday: 6, on: true});
  assert.match(x.html(), /data-weekday="2:6" aria-pressed="true"/, 'painted while the write is still pending');
  release(); await new Promise((r) => setImmediate(r));
  assert.match(x.html(), /data-weekday="2:6" aria-pressed="true"/);
});
test('REVE: a config change while the schedules are being read does not stop later reads', async () => {
  const releases = [];
  const x = await setupReve();
  x.hass.callWS = (msg) => { x.asked.push(msg); return new Promise((resolve) => { releases.push(() => resolve(reveSchedules())); }); };
  const reading = x.card._fetchReveSchedules();
  assert.equal(x.card._reveBusy, true);
  x.card.setConfig({sections: ['schedules']});
  assert.equal(x.card._reveBusy, false, 'the answer for the old config is dropped, so nothing is left waiting for it');
  assert.equal(x.card._reveAt, 0);
  assert.equal(x.card._reveSchedules, null, 'the old charger\'s schedules are not shown for the new config');
  releases.forEach((release) => release()); await reading;
  assert.equal(x.card._reveBusy, false);
  assert.equal(x.card._reveSchedules, null);
});
test('REVE: days tapped on two schedules at once both settle on what the charger holds', async () => {
  const releases = [];
  const x = await setupReve({answer: (msg) => msg.type === 'eveus/reve_schedule_weekdays'
    ? new Promise((resolve) => { releases.push(() => resolve({weekdays: daysAfter(msg)})); }) : reveSchedules()});
  openDays(x, 1);
  x.card._onClick({target: {closest: (s) => s === '[data-weekday]' ? {dataset: {weekday: '1:6'}} : null}});
  x.card._onClick({target: {closest: (s) => s === '[data-weekday]' ? {dataset: {weekday: '2:6'}} : null}});
  releases.forEach((release) => release());
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(JSON.parse(JSON.stringify(x.card._dayPending)), {}, 'no tap is left pinned once its write has answered');
  // Changed in the charger\'s app afterwards: the next read shows it.
  x.card._reveSchedules = x.card._reveSchedules.map((item, i) => i === 0 ? {...item, weekdays: [2]} : item);
  x.card._render();
  assert.match(x.html(), /data-days-edit="1"[^>]*>Tu</);
});
test('REVE: a schedule is now, and next, only on its own days; a window past midnight belongs to the day it began', async () => {
  const x = await setupReve();
  // Schedule 1 runs 23:00-07:00 on Tuesdays only (0 = Sunday).
  x.card._reveSchedules = x.card._reveSchedules.map((item, i) => i === 0 ? {...item, weekdays: [2]} : item);
  const at = (hm, day) => { x.card._nowHM = () => hm; x.card._scheduleDay = () => day; x.card._render(); return rowOf(x.html(), 1); };
  assert.match(at('23:30', 2), /^ on now"/, 'Tuesday night');
  assert.match(at('06:00', 3), /^ on now"/, 'Wednesday morning: the window began on Tuesday');
  assert.match(at('23:30', 3), /^ on"/, 'Wednesday night: not one of its days');
  assert.match(at('06:00', 2), /^ on"/, 'Tuesday morning: that window began on Monday');
  x.card._nowHM = () => '20:00';
  x.card._scheduleDay = () => 3;
  assert.equal(x.card._nextSchedule(), 3, 'no start tonight on a Wednesday: schedule 1 waits for Tuesday, the Weekend one starts on Saturday');
  x.card._scheduleDay = () => 2;
  assert.equal(x.card._nextSchedule(), 1);
});
test('REVE: an old charger weekday reply cannot change the next write to a new charger', async () => {
  const slow = deferred();
  const x = await setupReve({answer: (msg) => msg.type === 'eveus/reve_schedule_weekdays'
    ? slow.promise : reveSchedules()});
  const oldWrite = x.card._toggleWeekday('1:6');
  const entities = {...x.card._ids};
  x.hass.callWS = async (msg) => {
    x.asked.push(msg);
    if (msg.type === 'eveus/card_entities') return {entities, device_id: 'dev2'};
    if (msg.type === 'eveus/reve_schedule_weekdays') return {weekdays: daysAfter(msg)};
    return {...reveSchedules(), schedules: [{...reveSchedules().schedules[0], weekdays: [1, 3]}]};
  };
  x.card.setConfig({sections: ['schedules'], device_id: 'dev2'});
  // The new charger has a different schedule. An old reply must not supply
  // the base for the next full-set write to this one.
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(JSON.parse(JSON.stringify(x.card._reveSchedules[0].weekdays)), [1, 3]);
  slow.resolve({weekdays: [0, 1, 2, 3, 4, 5]});
  await oldWrite;
  await x.card._toggleWeekday('1:5');
  assert.deepEqual(JSON.parse(JSON.stringify(x.asked.at(-1))), {
    type: 'eveus/reve_schedule_weekdays', device_id: 'dev2', schedule: 1, weekday: 5, on: true,
  });
});
test('REVE: a late failed weekday write cannot clear a new charger pending change', async () => {
  let rejectOld;
  const oldReply = new Promise((_, reject) => { rejectOld = reject; });
  const newReply = deferred();
  const x = await setupReve({answer: (msg) => msg.type === 'eveus/reve_schedule_weekdays'
    ? oldReply : reveSchedules()});
  const oldWrite = x.card._toggleWeekday('1:6');
  const entities = {...x.card._ids};
  x.hass.callWS = async (msg) => {
    if (msg.type === 'eveus/card_entities') return {entities, device_id: 'dev2'};
    if (msg.type === 'eveus/reve_schedule_weekdays') return newReply.promise;
    return {...reveSchedules(), schedules: [{...reveSchedules().schedules[0], weekdays: [1, 3]}]};
  };
  x.card.setConfig({sections: ['schedules'], device_id: 'dev2'});
  await new Promise((r) => setImmediate(r));
  const newWrite = x.card._toggleWeekday('1:5');
  rejectOld(new Error('old charger refused'));
  await oldWrite;
  assert.deepEqual(JSON.parse(JSON.stringify(x.card._dayPending[1])), [1, 3, 5]);
  assert.equal(x.card._commandError, false);
  newReply.resolve({weekdays: [1, 3, 5]});
  await newWrite;
  assert.deepEqual(JSON.parse(JSON.stringify(x.card._dayPending)), {});
});
test('REVE: a refused day on one schedule goes back although another schedule was tapped after it', async () => {
  const x = await setupReve({answer: (msg) => {
    if (msg.type === 'eveus/reve_schedule_weekdays') { if (msg.schedule === 1) return Promise.reject(new Error('failed')); return {weekdays: daysAfter(msg)}; }
    return reveSchedules();
  }});
  openDays(x, 1);
  x.card._onClick({target: {closest: (s) => s === '[data-weekday]' ? {dataset: {weekday: '1:6'}} : null}});
  x.card._onClick({target: {closest: (s) => s === '[data-weekday]' ? {dataset: {weekday: '2:6'}} : null}});
  await new Promise((r) => setImmediate(r));
  assert.match(x.html(), /data-weekday="1:6" aria-pressed="true"/, 'schedule 1 ran every day and the refused tap took Saturday off');
});
test('REVE: a write that succeeds is not reported as failed because a read failed meanwhile', async () => {
  let release;
  const x = await setupReve({answer: (msg) => msg.type === 'eveus/reve_schedule_weekdays'
    ? new Promise((resolve) => { release = () => resolve({weekdays: daysAfter(msg)}); }) : reveSchedules()});
  openDays(x, 2);
  x.card._onClick({target: {closest: (s) => s === '[data-weekday]' ? {dataset: {weekday: '2:6'}} : null}});
  x.card._reveSchedules = null;
  release(); await new Promise((r) => setImmediate(r));
  assert.doesNotMatch(x.html(), /cmd-error/);
});
test('REVE: the last day of a schedule cannot be turned off', async () => {
  const x = await setupReve({answer: () => ({...reveSchedules(), schedules: [{...reveSchedules().schedules[0], weekdays: [3]}]})});
  await x.card._fetchReveSchedules();
  const before = x.asked.length;
  x.card._onClick({target: {closest: (s) => s === '[data-weekday]' ? {dataset: {weekday: '1:3'}} : null}});
  assert.equal(x.asked.length, before);
});
test('REVE: a refused day change goes back and says so', async () => {
  const x = await setupReve({answer: (msg) => { if (msg.type === 'eveus/reve_schedule_weekdays') throw new Error('failed'); return reveSchedules(); }});
  openDays(x, 2);
  x.card._onClick({target: {closest: (s) => s === '[data-weekday]' ? {dataset: {weekday: '2:6'}} : null}});
  await new Promise((r) => setImmediate(r));
  assert.match(x.html(), /data-weekday="2:6" aria-pressed="false"/);
  assert.match(x.html(), /cmd-error/);
});
test('REVE: schedules beyond the second are listed read-only, with their days in words', async () => {
  const x = await setupReve();
  assert.match(x.html(), /class="sched-row extra on" title="Weekend"[^]*<b>3<\/b>[^]*10:00[^]*12:00[^]*<span class="sched-days-sum">Weekends<\/span>[^]*10<small>A/);
  assert.doesNotMatch(x.html(), /data-weekday="3:|data-days-edit="3"/);
});
test('REVE: days other than a whole week, the working week or the weekend are listed', async () => {
  const x = await setupReve({answer: () => ({...reveSchedules(), schedules: [{...reveSchedules().schedules[0], weekdays: [0, 2, 4]}]})});
  assert.match(x.html(), /data-days-edit="1"[^>]*>Tu Th Su</);
});
test('Escape closes the open days', async () => {
  const x = await setupReve();
  openDays(x, 1);
  x.card._onKeyDown({key: 'Escape', preventDefault() {}, target: {dataset: {}}});
  assert.doesNotMatch(x.html(), /data-weekday=/);
});
test('REVE: days, the extra schedules and the tariffs can be hidden', async () => {
  const x = await setupReve({hide: ['schedules.days', 'schedules.more', 'schedules.rates']});
  assert.doesNotMatch(x.html(), /sched-day/);
  assert.doesNotMatch(x.html(), /sched-row extra/);
  assert.doesNotMatch(x.html(), /sched-row rate/);
});
test('REVE: an empty schedule slot is not listed', async () => {
  const x = await setupReve();
  assert.doesNotMatch(x.html(), /<b>4<\/b>/);
  assert.doesNotMatch(x.html(), /title="Schedule 4"/);
});
test('REVE: the tariffs that are set are listed read-only with their price and days', async () => {
  const x = await setupReve({over: {active_rate_cost: ['sensor.rate', 4.32, {unit_of_measurement: 'UAH/kWh', rate_name: 'Primary Rate'}]}});
  const h = x.html();
  assert.match(h, /class="sched-row rate on" title="Night"[^]*23:00[^]*07:00[^]*Every day[^]*2\.16 ₴\/kWh/);
  assert.match(h, /class="sched-row rate" title="Peak"[^]*08:00[^]*11:00[^]*6\.50 ₴\/kWh/);
  assert.doesNotMatch(h, /title="Rate 2"/);
  assert.doesNotMatch(h, /class="sched-days?[ "]/, 'no day buttons on a tariff');
  // None set up: nothing about tariffs at all.
  const none = await setupReve({answer: () => ({...reveSchedules(), rates: reveSchedules().rates.map((r) => ({...r, set: false}))})});
  assert.doesNotMatch(none.html(), /sched-row rate/);
});
test('REVE: while its interface does not answer, the schedules say they are the last read', async () => {
  const x = await setupReve({over: {reve_api: ['binary_sensor.api', 'off']}});
  x.states['binary_sensor.api'] = {...x.states['binary_sensor.api'], last_changed: '2026-10-18T11:35:00Z'};
  x.card._lastRefs = x.card._lastSignature = null; x.card.hass = x.hass;
  assert.match(x.html(), /class="override quiet" role="note"[^]*REVE interface not answering since \d\d:\d\d; showing the schedules last read/);
  const ok = await setupReve();
  assert.doesNotMatch(ok.html(), /not answering/);
});

// ---- Not charging: the readings that carry nothing make room ----
const IDLE_METER = {state:['sensor.state','Standby'], power:['sensor.power',0,{unit_of_measurement:'W'}], current:['sensor.cur',0,{unit_of_measurement:'A'}]};
test('meter, nothing flowing: one slim voltage row instead of two zero tiles',()=>{
  const x=setupAll({sections:['basic_info'],charging:false,over:IDLE_METER}).html();
  assert.match(x,/class="sl meter idle"/);
  assert.match(x,/data-more-info="voltage"[^]*>227<small>V/);
  assert.doesNotMatch(x,/data-more-info="(power|current)"/);
  assert.match(setupAll({sections:['basic_info'],charging:false,over:{...IDLE_METER,voltage:['sensor.voltage',200]}}).html(),/info-value bad"[^>]*>200/);
});
test('meter: any power or current, or a hidden voltage, keeps the three tiles',()=>{
  assert.match(setupAll({sections:['basic_info']}).html(),/class="panel meter"/);
  assert.match(setupAll({sections:['basic_info'],charging:false,over:{...IDLE_METER,current:['sensor.cur',2.1,{unit_of_measurement:'A'}]}}).html(),/class="panel meter"/);
  assert.match(setupAll({sections:['basic_info'],charging:false,over:IDLE_METER,hide:['basic_info.voltage']}).html(),/class="panel meter"/);
});
test('battery tile: "from" only once the SOC has moved off where the session started',()=>{
  const still=setupAll({sections:['advanced_info'],charging:false,over:{soc_percent:['sensor.soc',25.2,{unit_of_measurement:'%'}]}}).html();
  assert.doesNotMatch(still,/from 25/);
  assert.match(setupAll({sections:['advanced_info']}).html(),/from 25<small>%/);
});
test('to go before the charge: the cost with its price per kWh',()=>{
  const idle=setupAll({sections:['advanced_info'],charging:false}).html();
  assert.match(idle,/<span class="nw">114<small>₴<\/small> <span class="tile-note">to go<\/span><\/span><span class="per-kwh"><i class="info-sep">·<\/i>4\.32<small>₴\/kWh<\/small><\/span>/);
  assert.doesNotMatch(setupAll({sections:['advanced_info']}).html(),/₴\/kWh/);
});
test('limits without Limit: disable all (REVE does not create it): the limits are there, the disable-all button is not',()=>{
  const x=setupAll({sections:['limits'],charging:true,over:{limit_disable_all:null,limit_energy_enabled:['switch.lee','on']}}).html();
  assert.doesNotMatch(x,/No Eveus limit controls found/);
  assert.match(x,/data-limit-toggle="limit_energy_enabled"/);
  assert.doesNotMatch(x,/limit_disable_all/);
});

// ---- Status: when the charger entered its state (State sensor `since`) ----

function setupSince({state='Charging',reason='Charging',since,stop='off',language,tz='Europe/Kyiv'}={}) {
  const x=setupStatus({state,reason,stop,sections:['status']});
  if(language){const ids=x.card._ids;x.card.setConfig({sections:['status'],language});x.card._ids=ids;x.card._resolved=true;}
  x.hass.config={time_zone:tz};
  // Home Assistant hands over a new state object when an entity changes; the card skips the same one.
  x.states['sensor.state']={...x.states['sensor.state'],attributes:since===undefined?{}:{since}};
  x.card.hass=x.hass;
  return x;
}
// 2026-10-21 23:30 in Kyiv (UTC+3 until the clocks change on the 25th).
const atNow=(fn)=>{const real=Date.now;Date.now=()=>Date.parse('2026-10-21T20:30:00Z');try{return fn();}finally{Date.now=real;}};

test('a charge says when it started, in Home Assistant\'s zone',()=>{
  const html=atNow(()=>setupSince({since:'2026-10-21T16:05:00+00:00'}).html());
  assert.match(html,/status-since">since 19:05<\/span>/);
  assert.doesNotMatch(html,/status-note/,'no power or finish to show: nothing beside it, so no divider either');
});

test('the start follows the state, and the power follows the start',()=>{
  const html=atNow(()=>{
    const x=setupSince({since:'2026-10-21T16:05:00+00:00'});
    x.states['sensor.pw']={state:'3200',attributes:{}};x.card._ids.power='sensor.pw';x.card.hass=x.hass;
    return x.html();
  });
  assert.match(html,/status-state charging">Charging<\/span><span class="status-since">since 19:05<\/span><span class="status-note">3\.2 kW</);
});

test('the start leads the power and the finish',()=>{
  const html=atNow(()=>{
    const x=setupSince({since:'2026-10-21T16:05:00+00:00'});
    x.states['sensor.pw']={state:'3200',attributes:{}};x.states['sensor.ttt']={state:'1h 30m',attributes:{}};x.states['sensor.fin']={state:'2026-10-22T02:10:00+03:00',attributes:{}};
    x.states['sensor.cur']={state:'7',attributes:{}};
    Object.assign(x.card._ids,{power:'sensor.pw',current:'sensor.cur',time_to_target_soc:'sensor.ttt',charging_finish_time:'sensor.fin'});x.card.hass=x.hass;
    return x.html();
  });
  assert.match(html,/status-since">since 19:05<\/span><span class="status-note">3\.2 kW · 7 A · until tomorrow 02:10</);
});

test('a charge from yesterday says yesterday, from this week the weekday, from before it the date — always with the time',()=>{
  const note=(since,extra={})=>atNow(()=>setupSince({since,...extra}).html());
  assert.match(note('2026-10-20T16:05:00+00:00'),/status-since">since yesterday 19:05</);
  assert.match(note('2026-10-18T16:05:00+00:00'),/status-since">since Sun 19:05</);
  assert.match(note('2026-10-13T16:05:00+00:00'),/status-since">since 13 Oct 19:05</);
  assert.match(note('2026-10-20T16:05:00+00:00',{language:'uk'}),/status-since">з вчора 19:05</);
  assert.match(note('2026-10-13T16:05:00+00:00',{language:'uk'}),/status-since">з 13 жовт\.? 19:05</);
});

test('"yesterday" is the calendar day in Home Assistant\'s zone, not 24 hours',()=>{
  // It is 23:30 on the 21st in Kyiv.
  assert.match(atNow(()=>setupSince({since:'2026-10-20T21:30:00+00:00'}).html()),/status-since">since 00:30</);
  assert.match(atNow(()=>setupSince({since:'2026-10-20T20:50:00+00:00'}).html()),/status-since">since yesterday 23:50</);
});

test('a finished charge says when it finished',()=>{
  const html=atNow(()=>setupSince({state:'Charge Complete',reason:'Charge Complete',since:'2026-10-21T00:15:00+00:00'}).html());
  assert.match(html,/status-state idle">Charge Complete<[^]*status-since">at 03:15</);
});

test('a charge that finished on an earlier day names the day and drops "at"',()=>{
  const done=(since,extra={})=>atNow(()=>setupSince({state:'Charge Complete',reason:'Charge Complete',since,...extra}).html());
  assert.match(done('2026-10-20T00:15:00+00:00'),/status-since">yesterday 03:15</);
  assert.match(done('2026-10-18T00:15:00+00:00'),/status-since">Sun 03:15</);
  assert.match(done('2026-10-13T00:15:00+00:00'),/status-since">13 Oct 03:15</);
  assert.match(done('2026-10-20T00:15:00+00:00',{language:'uk'}),/status-since">вчора 03:15</);
});

test('a finished charge with a reason the card cannot name still says when',()=>{
  const html=atNow(()=>setupSince({state:'Charge Complete',reason:'unavailable',since:'2026-10-21T00:15:00+00:00'}).html());
  assert.match(html,/status-since">at 03:15</);
});

test('no time where the state is not a finished charge, a running one or no car',()=>{
  const since='2026-10-21T00:15:00+00:00';
  // A schedule or limit parked it: the reason leads and the car is not full.
  assert.doesNotMatch(atNow(()=>setupSince({state:'Charge Complete',reason:'Energy Limit Reached',since}).html()),/ at |since/);
  assert.doesNotMatch(atNow(()=>setupSince({state:'Charge Complete',reason:'Energy Limit Reached',stop:'on',since}).html()),/ at 0|since/);
  assert.doesNotMatch(atNow(()=>setupSince({state:'Connected',reason:'Waiting for Car',since}).html()),/since|at 03/);
});

test('no car: the state says since when, and the reason follows it',()=>{
  const html=atNow(()=>setupSince({state:'Standby',reason:'Cable Not Connected',since:'2026-10-21T06:32:00+00:00'}).html());
  assert.match(html,/status-state idle">Standby<\/span><span class="status-since">since 09:32<\/span><span class="status-note">Cable Not Connected</);
  assert.match(atNow(()=>setupSince({state:'Standby',reason:'Cable Not Connected',since:'2026-10-20T06:32:00+00:00'}).html()),/status-since">since yesterday 09:32</);
  assert.match(atNow(()=>setupSince({state:'Standby',reason:'Cable Not Connected',language:'uk',since:'2026-10-21T06:32:00+00:00'}).html()),
    /status-state idle">Очікування<\/span><span class="status-since">з 09:32<\/span><span class="status-note">Кабель не підключено</);
});

test('no car: no time when it is unknown, or when Stop is what the row names',()=>{
  assert.doesNotMatch(atNow(()=>setupSince({state:'Standby',reason:'Cable Not Connected'}).html()),/status-since/);
  // "Stopped since 09:32" would date the Stop by the unplug.
  assert.doesNotMatch(atNow(()=>setupSince({state:'Standby',reason:'Cable Not Connected',stop:'on',since:'2026-10-21T06:32:00+00:00'}).html()),/status-since/);
});

// ---- Status: power and current beside a running charge can be hidden (status.power) ----

function chargingWith({hide,slow=false,finish=false}={}) {
  return atNow(()=>{
    const x=setupSince({since:'2026-10-21T16:05:00+00:00'});
    if(hide){const ids=x.card._ids;x.card.setConfig({sections:['status'],hide});x.card._ids=ids;x.card._resolved=true;}
    x.states['sensor.pw']={state:'3200',attributes:{}};x.states['sensor.cur']={state:slow?'6':'7',attributes:{}};
    x.states['sensor.set']={state:'16',attributes:{}};
    Object.assign(x.card._ids,{power:'sensor.pw',current:'sensor.cur',charging_current:'sensor.set'});
    if(finish){
      x.states['sensor.ttt']={state:'1h 30m',attributes:{}};x.states['sensor.fin']={state:'2026-10-22T02:10:00+03:00',attributes:{}};
      Object.assign(x.card._ids,{time_to_target_soc:'sensor.ttt',charging_finish_time:'sensor.fin'});
    }
    if(!slow)x.states['sensor.set']={state:'7',attributes:{}};
    x.card.hass={...x.hass};
    return x.html();
  });
}

test('power and current show beside a running charge by default',()=>{
  assert.match(chargingWith(),/status-since">since 19:05<\/span><span class="status-note">3\.2 kW · 7 A</);
});

test('status.power hidden: no power or current, the finish stays',()=>{
  const html=chargingWith({hide:['status.power'],finish:true});
  assert.match(html,/status-since">since 19:05<\/span><span class="status-note">until tomorrow 02:10<\/span>/);
  assert.doesNotMatch(html,/kW|7 A/);
});

test('status.power hidden with nothing else to say: no divider and no empty note',()=>{
  const html=chargingWith({hide:['status.power']});
  assert.match(html,/status-since">since 19:05<\/span><\/button>/);
  assert.doesNotMatch(html,/status-note/);
});

test('status.power hidden: why the charge runs slow still shows',()=>{
  assert.match(chargingWith({hide:['status.power'],slow:true}),/status-note">6 of 16 A · the car takes less</);
});

test('editor: Status offers Power · current, the only item, and it can be hidden because the state stays',()=>{
  const {editor, last} = setupEditor({sections:['status','time']});
  assert.match(editor._sectionsHtml(), /data-expand="status"/);
  editor._expand('status');
  const html = editor._sectionsHtml();
  assert.match(html, /data-item="status.power" checked><span>Power · current</);
  editor._toggleItem('status.power');
  assert.deepEqual([...last().hide], ['status.power']);
  assert.match(editor._sectionsHtml(), /data-item="status.power"><span>/, 'unticked and still tickable');
  editor._toggleItem('status.power');
  assert.equal(last().hide, undefined);
  // Other sections still keep their last item.
  editor._expand('time');
  editor._toggleItem('time.sync'); editor._toggleItem('time.zone'); editor._toggleItem('time.drift');
  assert.deepEqual([...last().hide], ['time.sync', 'time.zone']);
});

test('editor: the Status item reads in Ukrainian',()=>{
  const {editor} = setupEditor({sections:['status']});
  editor._hass = {locale:{language:'uk'}};
  editor._expand('status');
  assert.match(editor._sectionsHtml(), /data-item="status.power" checked><span>Потужність · струм</);
});

test('a missing, unreadable or future time shows nothing',()=>{
  for(const since of [undefined,'','yesterday',42,null,'2026-10-22T20:30:00Z']){
    assert.doesNotMatch(atNow(()=>setupSince({since}).html()),/status-(note|since)/,String(since));
    assert.doesNotMatch(atNow(()=>setupSince({state:'Charge Complete',reason:'Charge Complete',since}).html()),/status-(note|since)/,String(since));
  }
});

test('the time reads in Ukrainian',()=>{
  assert.match(atNow(()=>setupSince({language:'uk',since:'2026-10-21T16:05:00+00:00'}).html()),/status-since">з 19:05</);
  assert.match(atNow(()=>setupSince({language:'uk',state:'Charge Complete',reason:'Charge Complete',since:'2026-10-21T00:15:00+00:00'}).html()),/status-since">о 03:15</);
});

// ---- REVE_PLUS 1.0.3: manual mode can be turned off without replugging (23.10) ----
// The notes read as on Eveus firmware, each with Turn off: One charge and Stop turn their own
// switch off; manual mode from the app turns Stop off, which also takes the station out of it.
const LEAVABLE = (state) => ({manual_mode:['binary_sensor.manual', state, {can_turn_off:true}]});
const STOPPED = (state) => ({stop_charging:['switch.stop', state]});
test('REVE 1.0.3 One charge: the One charge notice with Turn off, like Eveus firmware', () => {
  const h = setupAll({sections:['schedules', 'limits'], over:{...SCHED, ...ONE('on'), ...STOPPED('off'), ...LEAVABLE('on'), limit_energy_enabled:['switch.lee','on']}}).html();
  assert.match(h, /One charge ignores the schedules<\/span><button class="override-off" data-status-toggle="one_charge"/);
  assert.match(h, /One charge ignores the limits<\/span><button class="override-off" data-status-toggle="one_charge"/);
  assert.doesNotMatch(h, /replugged/);
});
test('REVE 1.0.3 Stop: Stop ignores the schedules and limits, Turn off releases it', () => {
  const x = setupAll({sections:['schedules', 'limits'], charging:false, over:{...SCHED, ...ONE('off'), ...STOPPED('on'), ...LEAVABLE('on'), limit_energy_enabled:['switch.lee','on']}});
  const h = x.html();
  assert.match(h, /Stop ignores the schedules<\/span><button class="override-off" data-status-toggle="stop_charging"/);
  assert.match(h, /Stop ignores the limits<\/span><button class="override-off" data-status-toggle="stop_charging"/);
  assert.doesNotMatch(h, /replugged/);
  assert.match(setupAll({sections:['schedules'], locale:'uk', charging:false, over:{...SCHED, ...ONE('off'), ...STOPPED('on'), ...LEAVABLE('on')}}).html(), /«Стоп» ігнорує розклади<\/span><button class="override-off"[^>]*>Вимкнути</);
});
test('REVE 1.0.3 manual mode from the app: the manual-mode notice with Turn off, which turns Stop off', () => {
  const x = setupAll({sections:['schedules'], over:{...SCHED, ...ONE('off'), ...STOPPED('off'), ...LEAVABLE('on')}});
  const h = x.html();
  assert.match(h, /REVE manual mode ignores the schedules<\/span><button class="override-off" data-manual-off/);
  assert.doesNotMatch(h, /replugged/);
  x.card._onClick({target:{closest:(s) => s === '[data-manual-off]' ? {dataset:{}} : null}});
  assert.equal(JSON.stringify(x.calls.at(-1)), JSON.stringify(['switch', 'turn_off', {entity_id:'switch.stop'}]));
  assert.match(setupAll({sections:['schedules'], locale:'uk', over:{...SCHED, ...ONE('off'), ...STOPPED('off'), ...LEAVABLE('on')}}).html(), /Ручний режим REVE ігнорує розклади<\/span><button class="override-off" data-manual-off[^>]*>Вимкнути</);
});
test('REVE 1.0.3, manual mode off: no notice', () => {
  assert.doesNotMatch(setupAll({sections:['schedules'], over:{...SCHED, ...STOPPED('off'), ...LEAVABLE('off')}}).html(), /class="override"/);
});

// ---- Status row: the state is never cut while the note can give way ----
// A shrinking state lost a sub-pixel share of every overflow, and the ellipsis turned that
// into "Заряджан…" beside a long "since yesterday" (measured live at 390 px, 2026-10-30).
test('the status state does not shrink; only a state wider than the row beside the icon ends in an ellipsis',()=>{
  const css=['MODULAR_STYLE','SURFACE_STYLE'].map((name)=>source.match(new RegExp(`const ${name} = \`([^\`]*)\``))[1]).join('');
  const rules=[...css.matchAll(/\.status-state\{([^}]*)\}/g)].map((m)=>m[1]);
  const last=(prop)=>rules.map((r)=>r.match(new RegExp(`(?:^|;)${prop}:([^;]+)`))?.[1]).filter(Boolean).at(-1);
  assert.equal(last('flex-shrink'),'0');
  assert.match(css,/& \.status-state\{[^}]*max-width:calc\(100% - 47px\)/,'47 px = the icon badge and its gap');
});

// ---- Status row: a note that does not fit beside the state takes its own line ----
// The narrow layout wrapped the note's text in place, beside the state: with a long "since"
// that left a one-word column ("Cable / Not / Conne…") that overflowed the row (live, 320 px).
function fitRow(noteWidths) {
  const x=setupStatus({sections:['status']});
  const classes=new Set(), measured=[];
  const row={classList:{add:(c)=>classes.add(c),remove:(c)=>classes.delete(c),contains:(c)=>classes.has(c)},
    querySelector:(q)=>q==='.status-note'?note:null};
  const note={get scrollWidth(){measured.push(classes.has('status-wrap'));return noteWidths.text;},get clientWidth(){return noteWidths.box;}};
  x.card.shadowRoot={innerHTML:'',querySelectorAll:()=>[],querySelector:(q)=>q==='.sl.status'?row:null};
  return {x,classes,measured,note,noteWidths};
}

test('a status note cut short moves to its own line; one that fits stays beside the state',()=>{
  const r=fitRow({text:206,box:107});
  r.x.card._fitLimitValues();
  assert.ok(r.classes.has('status-wrap'));
  r.noteWidths.text=100;
  r.x.card._fitLimitValues();
  assert.ok(!r.classes.has('status-wrap'),'a wider card or a shorter note returns to one line');
});

test('the note is measured on one line, not in the two-line layout it may already have',()=>{
  const r=fitRow({text:206,box:107});
  r.x.card._fitLimitValues(); r.x.card._fitLimitValues();
  assert.deepEqual(r.measured,[false,false]);
});

test('a status row without a note keeps one line',()=>{
  const x=setupStatus({sections:['status']});
  const classes=new Set(['status-wrap']);
  const row={classList:{add:(c)=>classes.add(c),remove:(c)=>classes.delete(c)},querySelector:()=>null};
  x.card.shadowRoot={innerHTML:'',querySelectorAll:()=>[],querySelector:(q)=>q==='.sl.status'?row:null};
  x.card._fitLimitValues();
  assert.ok(!classes.has('status-wrap'));
});

// "Заряджання завершено вчора 17:17" ran 16 px past a 360 px card and lost its minutes.
test('without a note, a time that does not fit beside the state moves under it',()=>{
  const x=setupStatus({sections:['status']});
  const classes=new Set(), measured=[], width={text:329,box:313};
  const main={get scrollWidth(){measured.push(classes.has('status-wrap'));return width.text;},get clientWidth(){return width.box;}};
  const row={classList:{add:(c)=>classes.add(c),remove:(c)=>classes.delete(c)},querySelector:(q)=>q==='.status-main'?main:null};
  x.card.shadowRoot={innerHTML:'',querySelectorAll:()=>[],querySelector:(q)=>q==='.sl.status'?row:null};
  x.card._fitLimitValues();
  assert.ok(classes.has('status-wrap'));
  width.box=343;
  x.card._fitLimitValues();
  assert.ok(!classes.has('status-wrap'),'a wider card brings it back');
  assert.ok(measured.length&&measured.every((wrapped)=>!wrapped),'measured on one line');
  assert.match(source,/\.status-wrap \.status-main:not\(:has\(\.status-note\)\)>\.status-since\{grid-column:2/);
});

test('two-line status: the note spans the row under the state, without the divider; narrow cards no longer squeeze it beside',()=>{
  assert.match(source,/\.sl\.status\.status-wrap \.status-main\{[^}]*flex-wrap:wrap/);
  assert.match(source,/\.sl\.status\.status-wrap \.status-note\{flex-basis:100%;white-space:normal/);
  assert.doesNotMatch(source,/\.status-note::before/);
  const narrow=source.match(/@container \(max-width:340px\)\{\n[^]*?\n\}/)[0];
  assert.doesNotMatch(narrow,/\.status-note\{/);
});

// ---- Battery SOC: "to go" leaves when the numbers need its room ----
// "21.3kWh · 92₴ залишилось" was one unbreakable line: at the 11 px floor it still ran 16-23 px
// past the tile at 320 px and 2.7 px at 360 (live, 2026-10-30). No second line: drop the word.
function fitNote({text,box,note=true}) {
  const x=setupStatus({sections:['status']});
  const word={hidden:false};
  const el={dataset:{fit:'12'},style:{},querySelector:(q)=>q==='.tile-note'&&note?word:null,
    get scrollWidth(){return text(parseFloat(this.style.fontSize),word.hidden);},get clientWidth(){return box;}};
  x.card.shadowRoot={innerHTML:'',querySelectorAll:(q)=>q==='[data-fit]'?[el]:[],querySelector:()=>null};
  return {x,el,word};
}

test('to go: a word that does not fit even at the smallest size is dropped, and the numbers return to their size',()=>{
  // 137 px with the word at 11 px in a 120 px tile; 100 px without it at 12 px.
  const r=fitNote({text:(px,hidden)=>hidden?100:137,box:120});
  r.x.card._fitLimitValues();
  assert.equal(r.word.hidden,true);
  assert.equal(r.el.style.fontSize,'12px');
});

test('to go: a word that fits once the line is smaller stays',()=>{
  const r=fitNote({text:(px)=>px>11?130:118,box:120});
  r.x.card._fitLimitValues();
  assert.equal(r.word.hidden,false);
  assert.equal(r.el.style.fontSize,'11px');
});

test('to go: a dropped word comes back on a wider card',()=>{
  let box=120;
  const word={hidden:false};
  const x=setupStatus({sections:['status']});
  const el={dataset:{fit:'12'},style:{},querySelector:(q)=>q==='.tile-note'?word:null,
    get scrollWidth(){return word.hidden?100:137;},get clientWidth(){return box;}};
  x.card.shadowRoot={innerHTML:'',querySelectorAll:(q)=>q==='[data-fit]'?[el]:[],querySelector:()=>null};
  x.card._fitLimitValues();
  assert.equal(word.hidden,true);
  box=160; x.card._fitLimitValues();
  assert.equal(word.hidden,false);
});

test('to go: a value without a word still only shrinks',()=>{
  const r=fitNote({text:()=>137,box:120,note:false});
  r.x.card._fitLimitValues();
  assert.equal(r.el.style.fontSize,'11px');
});

// ---- The card fits the charger's state: offline it is the status and the last charge; with no car,
// readings about a charge leave. Only on a card that has Status, which says why; the order never changes. ----
const ALL_SECTIONS=['status','actions','advanced_info','advanced_controls','basic_info','current','adaptive','session','limits','schedules','time','history','safety'];
const lastSession={last_session_energy:['sensor.lse',32.3,{unit_of_measurement:'kWh',finished_at:'2026-11-07T05:01:00+00:00'}],
  last_session_cost:['sensor.lsc',77.89,{unit_of_measurement:'UAH'}],last_session_duration:['sensor.lsd',32580,{unit_of_measurement:'s'}]};
const offlineOver=(extra={})=>({state:['sensor.state','unavailable'],power:['sensor.power','unavailable'],current:['sensor.cur','unavailable'],
  voltage:['sensor.voltage','unavailable'],session_energy:['sensor.se','unavailable'],...extra});
const sectionLabels=(h)=>[...h.matchAll(/<section class="[^"]*" aria-label="([^"]*)"/g)].map((m)=>m[1]);
test('offline: a card with Status shows only Status and the last session',()=>{
  const h=setupAll({sections:ALL_SECTIONS,over:offlineOver(lastSession)}).html();
  assert.deepEqual(sectionLabels(h),['Status','Last session']);
  assert.match(h,/32<small>kWh/);
});
test('offline with no last session: Status alone',()=>{
  assert.deepEqual(sectionLabels(setupAll({sections:ALL_SECTIONS,over:offlineOver()}).html()),['Status']);
});
test('offline: a card without Status keeps its sections',()=>{
  const h=setupAll({sections:['limits','session'],over:offlineOver(lastSession)}).html();
  assert.match(h,/aria-label="Charging limits"/);
});
test('standby: Battery and Meter leave; Time, Safety, Last session and the order stay',()=>{
  const over={...lastSession,state:['sensor.state','Standby'],car_connected:['binary_sensor.car','off']};
  const h=setupAll({sections:ALL_SECTIONS,charging:false,over}).html(), labels=sectionLabels(h);
  for(const gone of ['Battery charge','Basic information']) assert.ok(!labels.includes(gone),gone);
  for(const kept of ['Status','Last session','Charging limits','Charger clock']) assert.ok(labels.includes(kept),kept);
  assert.match(h,/No Eveus safety telemetry found/,'Safety stays (this fixture has no safety sensors)');
  assert.deepEqual(labels,['Status','Actions','SOC settings','Advanced controls','Charging current','Adaptive charging','Last session','Charging limits','Schedules','Charger clock','Counters','History'].filter((l)=>labels.includes(l)),'configured order');
  assert.ok(h.indexOf('Last session')<h.indexOf('No Eveus safety telemetry found'));
});
test('standby with a wrong clock keeps Time; a connected car keeps everything',()=>{
  const standby={state:['sensor.state','Standby'],car_connected:['binary_sensor.car','off']};
  assert.ok(sectionLabels(setupAll({sections:ALL_SECTIONS,charging:false,over:{...standby,time_drift:['sensor.drift',900,{unit_of_measurement:'s'}]}}).html()).includes('Charger clock'));
  const plugged=sectionLabels(setupAll({sections:ALL_SECTIONS,charging:false,over:{car_connected:['binary_sensor.car','on']}}).html());
  for(const kept of ['Battery charge','Basic information','Charger clock']) assert.ok(plugged.includes(kept),kept);
});
test('adapt: false keeps every section in standby',()=>{
  const over={state:['sensor.state','Standby'],car_connected:['binary_sensor.car','off']};
  const x=setupAll({sections:ALL_SECTIONS,charging:false,over});
  x.card._config={...x.card._config,adapt:false};x.card._lastSignature=x.card._lastRefs=null;x.card._render();
  assert.ok(sectionLabels(x.html()).includes('Battery charge'));
  const off=setupAll({sections:ALL_SECTIONS,over:offlineOver(lastSession)});
  off.card._config={...off.card._config,adapt:false};off.card._render();
  assert.ok(sectionLabels(off.html()).includes('Charging limits'));
});
test('offline since: the moment the recorder saw the charger stop answering, across a restart',async()=>{
  const x=setupAll({sections:['status'],over:offlineOver()});
  const went=Date.now()-(3*60+10)*60000, restart=Date.now()-2*60000;
  x.states['sensor.state']={state:'unavailable',attributes:{},last_changed:new Date(restart).toISOString()};
  const asked=[];
  x.hass.callWS=async(msg)=>{asked.push(msg);
    if(msg.type==='history/history_during_period') return {'sensor.state':[{s:'Charging',lu:(went-3600000)/1000},{s:'unavailable',lu:went/1000},{s:'unavailable',lu:restart/1000}]};
    return {entities:x.card._ids};};
  x.card.hass={...x.hass};
  for(let i=0;i<5;i++) await new Promise((r)=>setImmediate(r));
  const q=asked.find((m)=>m.type==='history/history_during_period');
  assert.ok(q,'asks the recorder');assert.deepEqual([...q.entity_ids],['sensor.state']);assert.equal(q.no_attributes,true);assert.equal(q.minimal_response,true);
  const d=new Date(went), hm=`${String(d.getHours()).padStart(2,'0')}:${String(d.getMinutes()).padStart(2,'0')}`;
  assert.match(x.html(),new RegExp(`class="status-since">since (yesterday )?${hm}<`));
  assert.match(x.html(),/class="status-note">3h ago</);
  const n=asked.length;x.card.hass={...x.hass};for(let i=0;i<3;i++) await new Promise((r)=>setImmediate(r));
  assert.equal(asked.filter((m)=>m.type==='history/history_during_period').length,1,'asked once per outage');
  assert.ok(asked.length>=n);
});
test('offline since: no answer, or no online reading in the window, keeps the age from the state',async()=>{
  const x=setupAll({sections:['status'],over:offlineOver()});
  x.states['sensor.state']={state:'unavailable',attributes:{},last_changed:new Date(Date.now()-5*60000).toISOString()};
  x.hass.callWS=async(msg)=>msg.type==='history/history_during_period'?{'sensor.state':[{s:'unavailable',lu:Date.now()/1000-86400}]}:{entities:x.card._ids};
  x.card.hass={...x.hass};for(let i=0;i<5;i++) await new Promise((r)=>setImmediate(r));
  assert.doesNotMatch(x.html(),/status-since/);assert.match(x.html(),/class="status-note">5m ago</);
});
test('editor: Fit to state is on by default and only Off is written',()=>{
  const {editor}=setupEditor({sections:['status','limits']});
  assert.ok(editor._schema().some((f)=>f.name==='adapt'));
  assert.match(source,/adapt: this._config.adapt !== false/);
  assert.match(source,/if \(adapt === false\) next.adapt = false; else delete next.adapt;/);
});
test('a folded summary shrinks to fit instead of cutting off (larger phone text)',()=>{
  const h=setupAll({sections:ALL_SECTIONS,charging:false,over:{car_connected:['binary_sensor.car','on']}}).html();
  const sums=[...h.matchAll(/<span class="fold-sum[^"]*"[^>]*>/g)].map((m)=>m[0]);
  assert.ok(sums.length>0);
  for(const s of sums) assert.match(s,/data-fit="13"/);
});
// ---- Stopped says since when, like Charging and Standby: when Stop went on, from the recorder ----
const hmOf=(ms)=>{const d=new Date(ms);return `${String(d.getHours()).padStart(2,'0')}:${String(d.getMinutes()).padStart(2,'0')}`;};
const settle=async()=>{for(let i=0;i<5;i++) await new Promise((r)=>setImmediate(r));};
const stoppedCard=(rows,lastChanged)=>{
  const x=setupAll({sections:['status'],charging:false,over:{state:['sensor.state','Standby'],stop_charging:['switch.stop','on'],car_connected:['binary_sensor.car','on']}});
  x.states['switch.stop']={state:'on',attributes:{},last_changed:new Date(lastChanged).toISOString()};
  const asked=[];
  x.hass.callWS=async(msg)=>{asked.push(msg);return msg.type==='history/history_during_period'?{'switch.stop':rows}:{entities:x.card._ids};};
  x.card.hass={...x.hass};
  return {...x,asked};
};
test('Stopped since: the first On of the current Stop, across a restart and an outage',async()=>{
  const t1=Date.now()-5*3600000, t2=Date.now()-3600000, t3=Date.now()-3000000;
  const x=stoppedCard([{s:'off',lu:(t1-3600000)/1000},{s:'on',lu:t1/1000},{s:'unavailable',lu:t2/1000},{s:'on',lu:t3/1000}],t3);
  await settle();
  const q=x.asked.find((m)=>m.type==='history/history_during_period');
  assert.ok(q);assert.deepEqual([...q.entity_ids],['switch.stop']);
  assert.match(x.html(),new RegExp(`status-state paused">Stopped</span><span class="status-since">since (yesterday )?${hmOf(t1)}<`));
});
test('Stopped since: a Stop the recorder has not stored yet is dated by the switch',async()=>{
  const now=Date.now()-60000;
  const x=stoppedCard([{s:'off',lu:(now-7200000)/1000}],now);
  await settle();
  assert.match(x.html(),new RegExp(`status-since">since ${hmOf(now)}<`));
});
test('Stopped since: no history at all, or a Stop older than the window, shows no time',async()=>{
  const x=stoppedCard([],Date.now()-60000);await settle();
  assert.doesNotMatch(x.html(),/status-since/);
  const y=stoppedCard([{s:'on',lu:Date.now()/1000-86400}],Date.now()-60000);await settle();
  assert.doesNotMatch(y.html(),/status-since/);
});

// ---- REVE: the last session's lowest and highest mains voltage, one tile in the last-session row.
const voltages={last_session_min_voltage:['sensor.lmin',221,{unit_of_measurement:'V'}],
  last_session_max_voltage:['sensor.lmax',231,{unit_of_measurement:'V'}]};
test('the last session shows its voltage range as one tile that opens the minimum',()=>{
  const x=setupAll({sections:['session'],charging:false,over:{...unplugged,...voltages}});
  assert.match(x.html(),/data-more-info="last_session_min_voltage"[^]*>221–231<small>V<\/small>/);
  assert.match(x.html(),/data-more-info="last_session_duration"[^]*data-more-info="last_session_min_voltage"/);
});
test('the voltage tile reads on only one value, and is absent without either or when hidden',()=>{
  const onlyMax=setupAll({sections:['session'],charging:false,over:{...unplugged,last_session_max_voltage:voltages.last_session_max_voltage,last_session_min_voltage:['sensor.lmin','unknown']}});
  assert.match(onlyMax.html(),/>231<small>V<\/small>/);
  const none=setupAll({sections:['session'],charging:false,over:{...unplugged,last_session_min_voltage:['sensor.lmin','unknown'],last_session_max_voltage:['sensor.lmax','unknown']}});
  assert.doesNotMatch(none.html(),/last_session_min_voltage/);
  const classic=setupAll({sections:['session'],charging:false,over:unplugged});
  assert.doesNotMatch(classic.html(),/last_session_min_voltage/);
  const hidden=setupAll({sections:['session'],charging:false,hide:['session.voltage'],over:{...unplugged,...voltages}});
  assert.doesNotMatch(hidden.html(),/last_session_min_voltage/);
});
test('the voltage tile belongs to the last session: not shown while charging',()=>{
  const live=setupAll({sections:['session'],charging:true,over:voltages});
  assert.doesNotMatch(live.html(),/last_session_min_voltage/);
});

// ---- REVE 1.0.6: the running session's lowest and highest voltage, one tile in the live row.
const liveVolts={session_min_voltage:['sensor.smin',223,{unit_of_measurement:'V'}],
  session_max_voltage:['sensor.smax',230,{unit_of_measurement:'V'}]};
test('the live session shows its voltage range after energy, cost and time',()=>{
  for (const charging of [true,false]) {
    const x=setupAll({sections:['session'],charging,over:liveVolts}).html();
    assert.match(x,/data-more-info="session_time"[^]*data-more-info="session_min_voltage"[^>]*>[^]*>223–230<small>V<\/small>/);
    assert.match(x,/title="Session: lowest–highest voltage — /);
  }
  const uk=setupAll({sections:['session'],language:'uk',over:liveVolts}).html();
  assert.match(uk,/title="Сесія: мін.–макс. напруга — /);
});
test('the live voltage tile: one value, none, hidden, offline',()=>{
  const one=setupAll({sections:['session'],over:{...liveVolts,session_min_voltage:['sensor.smin','unknown']}}).html();
  assert.match(one,/data-more-info="session_max_voltage"[^]*>230<small>V<\/small>/);
  const none=setupAll({sections:['session'],over:{session_min_voltage:['sensor.smin','unknown'],session_max_voltage:['sensor.smax','unknown']}}).html();
  assert.doesNotMatch(none,/session_m(in|ax)_voltage/);
  assert.doesNotMatch(setupAll({sections:['session']}).html(),/session_m(in|ax)_voltage/);
  assert.doesNotMatch(setupAll({sections:['session'],hide:['session.voltage'],over:liveVolts}).html(),/session_m(in|ax)_voltage/);
  const off=setupAll({sections:['session'],over:{...liveVolts,state:['sensor.state','unavailable'],session_min_voltage:['sensor.smin','unavailable'],session_max_voltage:['sensor.smax','unavailable']}}).html();
  assert.doesNotMatch(off,/data-more-info="session_m(in|ax)_voltage"/);
});
test('unplugged, the last session keeps its own range and the live one is not drawn',()=>{
  const x=setupAll({sections:['session'],charging:false,over:{...unplugged,...voltages,...liveVolts}}).html();
  assert.match(x,/>221–231<small>V<\/small>/);
  assert.doesNotMatch(x,/data-more-info="session_m(in|ax)_voltage"/);
});
test('size: with a live voltage range, Large counts it as an item',()=>{
  const three=setupAll({sections:['session'],hide:['session.time','session.rate'],size:{session:'large'},over:liveVolts}).html();
  assert.doesNotMatch(three,/ big"/);
  const two=setupAll({sections:['session'],hide:['session.time','session.rate','session.cost'],size:{session:'large'},over:liveVolts}).html();
  assert.match(two,/class="sl session big"/);assert.match(two,/>223–230<small>V/);
});

// ---- REVE: the session's highest box temperature, one tile after the voltage range.
const liveTemp={session_max_box_temperature:['sensor.stemp',23,{unit_of_measurement:'°C'}]};
const lastTemp={last_session_max_box_temperature:['sensor.ltemp',20,{unit_of_measurement:'°C'}]};
test('the live session shows its highest box temperature after the voltage range',()=>{
  const x=setupAll({sections:['session'],over:{...liveVolts,...liveTemp}}).html();
  assert.match(x,/data-more-info="session_min_voltage"[^]*data-more-info="session_max_box_temperature"[^>]*title="Session: highest box temperature — [^]*>23<small>°C<\/small>/);
  const uk=setupAll({sections:['session'],language:'uk',over:liveTemp}).html();
  assert.match(uk,/title="Сесія: макс. температура корпусу — /);
  const zero=setupAll({sections:['session'],over:{session_max_box_temperature:['sensor.stemp',0,{unit_of_measurement:'°C'}]}}).html();
  assert.match(zero,/>0<small>°C<\/small>/,'0 °C is a reading');
});
test('the temperature tile: unknown, hidden, unplugged',()=>{
  assert.doesNotMatch(setupAll({sections:['session'],over:{session_max_box_temperature:['sensor.stemp','unknown']}}).html(),/session_max_box_temperature/);
  assert.doesNotMatch(setupAll({sections:['session'],hide:['session.temp'],over:liveTemp}).html(),/session_max_box_temperature/);
  const out=setupAll({sections:['session'],charging:false,over:{...unplugged,...voltages,...lastTemp,...liveTemp}}).html();
  assert.match(out,/data-more-info="last_session_min_voltage"[^]*data-more-info="last_session_max_box_temperature"[^>]*title="Last session: highest box temperature — [^]*>20<small>°C<\/small>/);
  assert.doesNotMatch(out,/data-more-info="session_max_box_temperature"/);
  assert.doesNotMatch(setupAll({sections:['session'],charging:false,hide:['session.temp'],over:{...unplugged,...lastTemp}}).html(),/last_session_max_box_temperature/);
});
test('size: the temperature counts against Large only where the charger reports it live',()=>{
  const classic=setupAll({sections:['session'],hide:['session.time','session.rate'],size:{session:'large'}}).html();
  assert.match(classic,/class="sl session big"/);
  const three=setupAll({sections:['session'],hide:['session.time','session.rate','session.voltage'],size:{session:'large'},over:liveTemp}).html();
  assert.doesNotMatch(three,/ big"/);
  const two=setupAll({sections:['session'],hide:['session.time','session.rate','session.cost','session.voltage'],size:{session:'large'},over:liveTemp}).html();
  assert.match(two,/class="sl session big"/);assert.match(two,/>23<small>°C/);
});
test('size: REVE before 1.0.6 has the session extremes unavailable, so Large still fits',()=>{
  const older={session_min_voltage:['sensor.smin','unavailable'],session_max_voltage:['sensor.smax','unavailable'],session_max_box_temperature:['sensor.stemp','unavailable']};
  const x=setupAll({sections:['session'],hide:['session.time','session.rate'],size:{session:'large'},over:older}).html();
  assert.match(x,/class="sl session big"/);
  const between=setupAll({sections:['session'],hide:['session.time','session.rate'],size:{session:'large'},over:{...older,session_max_box_temperature:['sensor.stemp','unknown']}}).html();
  assert.doesNotMatch(between,/ big"/,'on 1.0.6 between sessions the layout keeps counting it');
});

for (const fits of [false, true]) {
  const firmware = fits ? 'older REVE' : 'REVE 1.0.6';
  test(`editor and card agree on Session Large for ${firmware}`, async () => {
    const config = {sections:['session'], device_id:'selected-reve', ...(fits ? {} : {mode:'advanced'})};
    const extremes = {...liveVolts, ...liveTemp};
    const over = fits ? Object.fromEntries(Object.entries(extremes).map(([key, [id]]) => [key, [id, 'unavailable']])) : extremes;
    const {card, hass, html} = setupAll({...config, over});
    const selected = await hass.callWS();
    const other = setupAll({over:fits ? {session_max_box_temperature:['sensor.other_reve_temp', 31]} : {}});
    const otherMapping = await other.hass.callWS();
    Object.assign(hass.states, {'sensor.other_reve_temp': other.states['sensor.other_reve_temp']});
    hass.callWS = async (msg) => {
      assert.equal(msg.type, 'eveus/card_entities');
      return msg.device_id === config.device_id ? selected : otherMapping;
    };
    const {editor, events, last} = setupEditor(config);
    editor.hass = hass;
    await new Promise((resolve) => setImmediate(resolve));
    editor._expand('session');
    editor._toggleItem('session.time');
    editor._toggleItem('session.rate');

    const largeSession = /class="sl session big"/;
    const disabledLarge = /data-size="session.large" disabled/;
    card.setConfig({...last(), size:{session:'large'}});
    await new Promise((resolve) => setImmediate(resolve));
    assert.match(html(), /class="sl session(?: big)?"/);
    assert.equal(largeSession.test(html()), fits);
    assert.equal(disabledLarge.test(editor._sectionsHtml()), !fits, 'the editor must match the rendered size');

    const edits = events.length;
    editor._setSize('session', 'large');
    if (fits) {
      assert.equal(last().size.session, 'large');
      card.setConfig(last());
      await new Promise((resolve) => setImmediate(resolve));
      assert.match(html(), largeSession);
    } else {
      assert.equal(events.length, edits, 'an oversized selection must not be saved');
      editor._toggleItem('session.cost');
      editor._toggleItem('session.temp');
      editor._setSize('session', 'large');
      assert.equal(last().size.session, 'large', 'energy and voltage fit');
      card.setConfig(last());
      await new Promise((resolve) => setImmediate(resolve));
      assert.match(html(), largeSession);

      editor._toggleItem('session.temp');
      assert.equal(last().size, undefined, 'showing a third reported item restores Normal');
      card.setConfig(last());
      await new Promise((resolve) => setImmediate(resolve));
      assert.match(html(), /class="sl session"/);
    }
  });
}

test('whole energy and cost readouts keep the original measurements for More Info',()=>{
  for (const language of ['en','uk']) {
    const live=setupAll({sections:['session','advanced_info'],language,over:{
      session_energy:['sensor.se',49.8,{unit_of_measurement:'kWh'}],
      session_cost:['sensor.sc',153.49,{unit_of_measurement:'UAH'}],
      energy_to_target_soc:['sensor.etts',26.32,{unit_of_measurement:'kWh'}],
      soc_energy:['sensor.stored',33.6,{unit_of_measurement:'kWh'}],
    }});
    assert.match(live.html(),/data-more-info="session_energy"[^]*>50<small>kWh/);
    assert.match(live.html(),/data-more-info="session_cost"[^]*>153<small>₴/);
    assert.doesNotMatch(live.html(),/49\.8<small>kWh|153\.49<small>|26\.3<small>kWh|33\.6<small>kWh/);
    assert.equal(live.states['sensor.se'].state,'49.8');
    const last=setupAll({sections:['session'],charging:false,language,over:{...unplugged,
      last_session_energy:['sensor.lse',49.8,{unit_of_measurement:'kWh'}],
      last_session_cost:['sensor.lsc',153.49,{unit_of_measurement:'UAH'}],
    }});
    assert.match(last.html(),/data-more-info="last_session_energy"[^]*>50<small>kWh/);
    assert.match(last.html(),/data-more-info="last_session_cost"[^]*>153<small>₴/);
    assert.match(live.card._kwh(0),/^0<small>kWh/);
    assert.match(live.card._kwh(0.4),/^0<small>kWh/);
    assert.match(live.card._kwh(0.6),/^1<small>kWh/);
    const missing=setupAll({sections:['session'],over:{session_energy:['sensor.se','unavailable'],session_cost:['sensor.sc','unknown']}});
    assert.match(missing.html(),/data-more-info="session_energy"[^]*>—<\/span>/);
    assert.match(missing.html(),/data-more-info="session_cost"[^]*>—<\/span>/);
  }
});

test('session row shares a fitted font size and grows back together at a wider width',()=>{
  const x=setupAll({sections:['session']});
  let width=40, wrapped=false;
  const make=(natural)=>({dataset:{fit:'15'},style:{},querySelector:()=>null,
    get clientWidth(){return wrapped?100:width;},
    get scrollWidth(){return natural*parseFloat(this.style.fontSize)/15;}});
  const values=[make(36),make(48),make(54),make(44)];
  const row={querySelectorAll:()=>values,parentElement:{classList:{remove(){wrapped=false;},add(){wrapped=true;}}}};
  x.card.shadowRoot.querySelectorAll=(selector)=>selector==='[data-fit]'?values:selector==='.session-row'?[row]:[];
  x.card._fitLimitValues();
  assert.deepEqual(values.map(v=>v.style.fontSize),['11px','11px','11px','11px']);
  width=20;x.card._fitLimitValues();
  assert.equal(wrapped,true,'a row that cannot fit at the minimum size gets its own line');
  assert.deepEqual(values.map(v=>v.style.fontSize),['15px','15px','15px','15px']);
  width=100;x.card._fitLimitValues();
  assert.equal(wrapped,false,'a wider card restores the single line');
  assert.deepEqual(values.map(v=>v.style.fontSize),['15px','15px','15px','15px']);
});

test('standby and stopped share section configuration with the clock in both adapt modes',()=>{
  for(const adapt of [true,false]) {
    const render=(stopped)=>{
      const x=setupAll({sections:ALL_SECTIONS,charging:false,over:{...lastSession,
        state:['sensor.state',stopped?'Connected':'Standby'],
        car_connected:['binary_sensor.car',stopped?'on':'off'],
        stop_charging:['switch.stop',stopped?'on':'off'],
      }});
      x.card._config={...x.card._config,adapt};x.card._lastSignature=x.card._lastRefs=null;x.card._render();
      return sectionLabels(x.html()).map(label=>label==='Last session'?'Session':label);
    };
    assert.deepEqual(render(true),render(false));
    assert.ok(render(true).includes('Charger clock'));
    assert.equal(render(true).includes('Battery charge'),!adapt);
  }
});

// ---- Audit 2026-11-12 #06: readings in whatever unit the user set a sensor to show ----
test('safety: a healthy Fahrenheit or Kelvin temperature is not a fault, a hot one is',()=>{
  const x=setupSafety();
  x.states['sensor.box']={state:'104',attributes:{unit_of_measurement:'°F'}};
  x.states['sensor.plug']={state:'303.15',attributes:{unit_of_measurement:'K'}};
  x.card.hass=x.hass;
  assert.equal(x.card._safetyStatus(),'good');
  x.states['sensor.box']={state:'185',attributes:{unit_of_measurement:'°F'}};
  x.card.hass=x.hass;
  assert.equal(x.card._safetyStatus(),'bad');
});
test('safety: leakage shown in A reads in mA',()=>{
  const x=setupSafety();
  x.states['sensor.leak']={state:'0.04',attributes:{unit_of_measurement:'A'}};
  x.card.hass=x.hass;
  assert.equal(x.card._safetyReadings().leak,40);
});
test('safety: a reading in a unit that is not its measurement is no reading',()=>{
  const x=setupSafety();
  x.states['sensor.box']={state:'500',attributes:{unit_of_measurement:'W'}};
  x.card.hass=x.hass;
  assert.equal(x.card._safetyReadings().box,null);
});
test('power shown in kW, voltage in kV and energy in Wh read as the card units',()=>{
  const x=setupAll({sections:['basic_info','session'],over:{
    power:['sensor.power',3.62,{unit_of_measurement:'kW'}],
    voltage:['sensor.voltage',0.227,{unit_of_measurement:'kV'}],
    session_energy:['sensor.se',15580,{unit_of_measurement:'Wh'}]}});
  const html=x.html();
  assert.match(html,/3\.6<small>kW/);
  assert.match(html,/227<small>V/);
  assert.match(html,/16<small>kWh|15\.6<small>kWh/);
});

test('changing charger discards a schedule edit before its debounce can write', async () => {
  const key = 'schedule_1_start';
  const x = setupAll({sections:['schedules'], over:SCHED});
  x.card._startTimeEdit(key);
  x.card._timeDraft(key, '19:23');
  const entities = {...x.card._ids, [key]:'time.second_charger'};
  x.states[entities[key]] = {state:'09:00:00', attributes:{}};
  x.hass.callWS = async () => ({entities});
  x.card.setConfig({sections:['schedules'], device_id:'second'});
  await new Promise((resolve) => setImmediate(resolve));
  for (const callback of [...x.timers.values()]) await callback();
  assert.deepEqual(x.calls, []);
  assert.equal(x.card._ids[key], 'time.second_charger');
  assert.doesNotMatch(x.html(), /<input type="time"/);
});

test('a stop confirmation belongs to the charger on which it was requested', async () => {
  const x = setupAll({sections:['actions'], over:{stop_charging:['switch.first_stop','off']}});
  await x.card._statusToggle('stop_charging');
  const entities = {...x.card._ids, stop_charging:'switch.second_stop'};
  x.states[entities.stop_charging] = {state:'off', attributes:{}};
  x.hass.callWS = async () => ({entities});
  x.card.setConfig({sections:['actions'], device_id:'second'});
  await new Promise((resolve) => setImmediate(resolve));
  await x.card._statusToggle('stop_charging');
  assert.deepEqual(x.calls, []);
  await x.card._statusToggle('stop_charging');
  assert.equal(x.calls[0][2].entity_id, 'switch.second_stop');
});

test('monthly energy is requested in the kWh shown on the card', async () => {
  const x = setupAll({sections:['history'], over:{total_energy:['sensor.total',50000,{unit_of_measurement:'Wh'}]}});
  x.hass.callWS = async (msg) => ({change:msg.units?.energy === 'kWh' ? 12 : 12000});
  await x.card._fetchMonth();
  assert.match(x.html(), /hist-month-cur[^]*?<b>12<small>kWh/);
});

test('write-only schedules and limits start unknown and the card can send the first command', async()=>{
  const setup = (attributes) => setupAll({sections:['schedules','limits'], mode:'basic', fold:true, over:{
    schedule_1_enabled:['switch.s1','unknown',attributes],
    schedule_1_start:['time.s1start','23:00:00'],
    schedule_1_stop:['time.s1stop','07:00:00'],
    limit_disable_all:['switch.dis','unknown',attributes],
    limit_energy_enabled:['switch.lee','unknown',attributes],
  }});
  const legacy = setup({assumed_state:true});
  assert.match(legacy.card._foldInfo('schedules').sum,/1 —/);
  assert.match(legacy.html(),/class="limits-note">—</);
  assert.doesNotMatch(legacy.html(),/none on/i);
  assert.match(legacy.html(),/data-limit-toggle="limit_disable_all"/);
  await legacy.card._toggleLimit('schedule_1_enabled');
  assert.deepEqual(legacy.calls.map(([domain, service, data]) => [domain, service, data.entity_id]),
    [['switch','turn_on','switch.s1']]);

  const modern = setup({});
  assert.match(modern.card._foldInfo('schedules').sum,/1 Off/);
  assert.match(modern.html(),/none on/i);
  await modern.card._toggleLimit('schedule_1_enabled');
  assert.equal(modern.calls.length,0);
});

test('adaptive voltage stepper uses the number entity range and step', async()=>{
  for (const [min, step, value] of [[150, 5, 190], [210, 1, 215]]) {
    const setup = (state) => setupAll({sections:['adaptive'], over:{
      undervoltage_threshold:['number.uv',state,{min,max:220,step,unit_of_measurement:'V'}],
    }});
    const mid = setup(value);
    await mid.card._stepLimit('undervoltage_threshold',-1);
    assert.equal(mid.calls.at(-1)[2].value,value-step);
    await mid.card._stepLimit('undervoltage_threshold',1);
    assert.equal(mid.calls.at(-1)[2].value,value);
    const low = setup(min), high = setup(220);
    await low.card._stepLimit('undervoltage_threshold',-1);
    await high.card._stepLimit('undervoltage_threshold',1);
    assert.equal(low.calls.length+high.calls.length,0);
  }
});


test('REVE leakage is a plain reading: no colour and no part in the safety tint',()=>{
  for (const leak of [0,3,45]) {
    const {card}=setupSafety({reve:true,leak});
    const html=card.shadowRoot.innerHTML;
    assert.match(html,new RegExp(`data-more-info="leakage_current"[^>]*>[\\s\\S]*?<span class="safety-value ">${leak}<small>mA`));
    assert.equal(card._safetyReadings().leakCls,'');
  }
  const high=setupSafety({reve:true,leak:45});
  assert.equal(high.card._safetyStatus(),'good');
  const onlyLeak=setupSafety({reve:true,leak:3,box:null,plug:null,ground:'unknown',protection:'unknown'});
  assert.equal(onlyLeak.card._safetyReadings().anyKnown,false);
});

test('classic leakage is information only too (#25)',()=>{
  assert.equal(setupSafety({leak:3}).card._safetyReadings().leakCls,'');
  const high=setupSafety({leak:45});
  assert.equal(high.card._safetyReadings().leakCls,'');
  assert.equal(high.card._safetyStatus(),'good');
});

test('a REVE leak fault names no leakage reading, classic still does',()=>{
  const reve=setupSafety({reve:true,leak:3});
  assert.doesNotMatch(reve.card._faultDetail('Current Leak High'),/mA/);
  assert.match(reve.card._faultDetail('Current Leak High'),/electrician|електрик/);
  const classic=setupSafety({leak:3});
  assert.match(classic.card._faultDetail('Current Leak High'),/3 mA/);
});

test('REVE firmware from the entity lookup keeps a 50 mA reading informational without reve_api access',async()=>{
  const x=setupSafety({leak:50});
  const entities={...x.card._ids};
  x.hass.callWS=async()=>({entities,reve:true});
  await x.card._resolve();
  assert.equal(x.card._ids.reve_api,undefined);
  const detail=x.card._faultDetail('Current Leak High');
  assert.deepEqual({
    reading:x.card.shadowRoot.innerHTML.match(/class="safety-value [^"]*">50<small>mA/)?.[0],
    tint:x.card._safetyStatus(),
    faultNamesLeak:/mA/.test(detail),
  },{
    reading:'class="safety-value ">50<small>mA',
    tint:'good',
    faultNamesLeak:false,
  });
  assert.match(detail,/electrician/);
});

test('classic 3.x firmware from the entity lookup names the leakage in a fault, without a tint',async()=>{
  const x=setupSafety({leak:30});
  const entities={...x.card._ids};
  x.hass.callWS=async()=>({entities,reve:false});
  x.card.setConfig({sections:['safety']});
  x.card.hass=x.hass;
  await new Promise((r)=>setImmediate(r));
  assert.match(x.card.shadowRoot.innerHTML,/class="safety-value ">30<small>mA/);
  assert.equal(x.card._safetyStatus(),'good');
  assert.match(x.card._faultDetail('Current Leak High'),/30 mA/);
});

test('household socket 16 A shows only when the charger reports the setting',()=>{
  const without=setupSafety();
  assert.doesNotMatch(without.card.shadowRoot.innerHTML,/household_socket_16_a/);
  const on=setupSafety({socket:'on'});
  assert.match(on.card.shadowRoot.innerHTML,/data-limit-toggle="household_socket_16_a"[^>]*>[\s\S]*?safety-value[^"]*">16<small>A/);
  const off=setupSafety({socket:'off'});
  assert.match(off.card.shadowRoot.innerHTML,/data-limit-toggle="household_socket_16_a"[^>]*>[\s\S]*?safety-value[^"]*">32<small>A/);
});

test('socket 16 A to full current asks first; back to 16 A is immediate',async()=>{
  const on=setupSafety({socket:'on'});
  await on.card._toggleLimit('household_socket_16_a');
  assert.equal(on.calls.length,0);
  assert.match(on.card.shadowRoot.innerHTML,/data-guard-confirm/);
  await on.card._confirmGuard();
  assert.deepEqual(on.calls.map(c=>c.slice(0,2)),[['switch','turn_off']]);
  const off=setupSafety({socket:'off'});
  await off.card._toggleLimit('household_socket_16_a');
  assert.equal(JSON.stringify(off.calls.map(c=>c.slice(0,3))),JSON.stringify([['switch','turn_on',{entity_id:'switch.socket'}]]));
  // The tap paints the new mode before the state comes back.
  assert.match(off.card.shadowRoot.innerHTML,/safety-value[^"]*">16<small>A/);
});

test('socket mode on from the start asks for the full charger current, not an invented amount',async()=>{
  for (const lang of ['en','uk']) {
    const on=setupSafety({socket:'on',currentMax:48});
    on.card._config={...on.card._config,language:lang};
    await on.card._toggleLimit('household_socket_16_a');
    const html=on.card.shadowRoot.innerHTML;
    assert.match(html,lang==='en'?/Allow the full charger current\?/:/Дозволити повний струм зарядки\?/);
    assert.doesNotMatch(html,/32 A|32 А/);
  }
});

test('socket confirmation uses full current after a 16 A adapter is removed while socket mode is on',async()=>{
  const off=setupSafety({socket:'off',currentMax:16});
  assert.match(off.card.shadowRoot.innerHTML,/data-limit-toggle="household_socket_16_a"[^>]*>[\s\S]*?safety-value[^"]*">16<small>A/);
  off.states['switch.socket']={state:'on',attributes:{}};
  // Removing the adapter leaves Charging Current capped at 16 A by socket mode.
  off.card.hass={...off.hass,states:{...off.states}};
  await off.card._toggleLimit('household_socket_16_a');
  const question=off.card.shadowRoot.innerHTML.match(/role="alertdialog" aria-label="([^"]*)"/)?.[1];
  assert.match(question,/Allow the full charger current\?/);
  await off.card._confirmGuard();
  off.states['switch.socket']={state:'off',attributes:{}};
  off.states['number.current']={...off.states['number.current'],attributes:{...off.states['number.current'].attributes,max:32}};
  off.card.hass={...off.hass,states:{...off.states}};
  assert.match(off.card.shadowRoot.innerHTML,/data-limit-toggle="household_socket_16_a"[^>]*>[\s\S]*?safety-value[^"]*">32<small>A/);
});

test('a remembered full current belongs to its charger',async()=>{
  const card=setupSafety({socket:'off',currentMax:16});
  // The card is pointed at another charger whose socket mode is already on.
  const next={...card.states,'switch.socket2':{state:'on',attributes:{}},'number.current2':{state:'16',attributes:{min:7,max:16,step:1,unit_of_measurement:'A'}}};
  card.card._ids={...card.card._ids,household_socket_16_a:'switch.socket2',charging_current:'number.current2'};
  card.card.hass={...card.hass,states:next};
  await card.card._toggleLimit('household_socket_16_a');
  const html=card.card.shadowRoot.innerHTML;
  assert.match(html,/Allow the full charger current\?/);
  assert.doesNotMatch(html,/Allow 16 A\?/);
});

test('socket full current follows the charger: a 16 A charger shows 16A, never an invented 32A',()=>{
  const small=setupSafety({socket:'off',currentMax:16});
  assert.match(small.card.shadowRoot.innerHTML,/safety-value[^"]*">16<small>A/);
  assert.doesNotMatch(small.card.shadowRoot.innerHTML,/32<small>A/);
});

// ---- Time row: the time zone stays whole; the row gives up its extras first ----
// On a phone the zone select shrank and clipped "Auto · UTC+2" (2026-11-25).
function fitTimeRow(widths) {
  const x=setupStatus({sections:['time']});
  const classes=new Set();
  const section={classList:{add:(c)=>classes.add(c),remove:(...cs)=>cs.forEach((c)=>classes.delete(c)),contains:(c)=>classes.has(c)}};
  const saved={'time-tight':widths.icon,'time-tighter':widths.label,'time-tightest':widths.sync,'time-narrowest':widths.icons||0};
  const row={parentElement:section,get clientWidth(){return widths.box;},
    get scrollWidth(){return widths.full-[...classes].reduce((s,c)=>s+(saved[c]||0),0);}};
  x.card.shadowRoot={innerHTML:'',querySelector:()=>null,querySelectorAll:(q)=>q==='.time-row'?[row]:[]};
  return {x,classes,widths};
}

test('a time row too narrow for the zone drops the zone icon, then the label, then the Sync text',()=>{
  const r=fitTimeRow({full:330,box:300,icon:18,label:40,sync:36});
  r.x.card._fitLimitValues();
  assert.deepEqual([...r.classes].sort(),['time-tight','time-tighter']);
  r.widths.box=320;
  r.x.card._fitLimitValues();
  assert.deepEqual([...r.classes],['time-tight'],'re-measured from the full row');
  r.widths.box=400;
  r.x.card._fitLimitValues();
  assert.deepEqual([...r.classes],[],'a wide card keeps everything');
});

test('the time zone select is as wide as the text it shows and its row never squeezes it',()=>{
  // A native select is as wide as its longest option ("Auto: follow Home Assistant") even while it
  // shows "UTC+3"; squeezed, it clipped "Auto · UTC+2" on a phone. The room beyond the text (padding,
  // border, the platform's arrow) is what the select itself adds to its longest option.
  const r=fitTimeRow({full:200,box:300,icon:0,label:0,sync:0});
  // Layout widths (offsetWidth): a dashboard that scales the card (transform) shrinks only the
  // rendered rectangles, which would make the select too narrow for its text.
  const em=(t)=>t.length*8, chrome=38, scaled=(w)=>({width:w*0.75});
  const sizer={textContent:'',get offsetWidth(){return em(this.textContent);},getBoundingClientRect(){return scaled(em(this.textContent));}};
  const options=[{textContent:'Auto: follow Home Assistant'},{textContent:'UTC+3'}];
  const select={style:{width:'99px'},selectedIndex:1,options,parentElement:{querySelector:(q)=>q==='.time-zone-sizer'?sizer:null},
    get offsetWidth(){return this.style.width?parseFloat(this.style.width):em(options[0].textContent)+chrome;},
    getBoundingClientRect(){return scaled(this.offsetWidth);}};
  r.x.card.shadowRoot.querySelectorAll=(q)=>q==='.time-row'?[]:q==='.time-zone'?[select]:[];
  r.x.card._fitLimitValues();
  assert.equal(select.style.width,`${em('UTC+3')+chrome+2}px`);
  assert.equal(sizer.textContent,'UTC+3','the sizer ends on the shown text, within the select');
  assert.match(source,/\.time-zone-wrap\{[^}]*flex:none/);
});

test('a row still too narrow drops the clock and fix icons last, keeping every text',()=>{
  const r=fitTimeRow({full:380,box:300,icon:18,label:30,sync:20,icons:36});
  r.x.card._fitLimitValues();
  assert.deepEqual([...r.classes].sort(),['time-narrowest','time-tight','time-tighter','time-tightest']);
  assert.match(source,/\.sl\.time\.time-narrowest \.time-item ha-icon,\.sl\.time\.time-narrowest \.time-fix ha-icon\{display:none\}/);
});

test('the time zone fix keeps its text when the row hides Sync text',()=>{
  assert.match(source,/\.sl\.time\.time-tightest \.time-sync:not\(\.time-fix\) span\{display:none\}/);
});

test('Sync Time retry clears the previous error', async () => {
  const {card, hass, html} = setupAll({sections: ['time'], over: TIME});
  hass.callService = async () => { throw Error('sync failed'); };
  await card._syncTime();
  assert.match(html(), /Command failed/);

  hass.callService = async () => {};
  await card._syncTime();
  assert.match(html(), />Sent<\/span>/);
  assert.doesNotMatch(html(), /Command failed/);
});

// ---------- F079: a confirmation belongs to the intent, not to the button ----------
test('F079: a Sure? tap does not undo a Stop that was set from outside meanwhile', async () => {
  const x = setupStatus();
  await x.card._statusToggle('stop_charging');
  x.states['switch.stop'] = {state:'on', attributes:{}};
  x.card.hass = x.hass;
  assert.match(x.html(), /data-status-toggle="stop_charging" data-status-want="off"/, 'the button now says Resume');
  await x.card._statusToggle('stop_charging', 'on'); // the tap of the button that said Sure?
  assert.deepEqual(x.calls, [], 'never turns the outside Stop off');
});
test('F079: the confirmed Stop goes to the entity that was asked about, even if the card now points elsewhere', async () => {
  const x = setupStatus();
  await x.card._statusToggle('stop_charging');
  x.card._ids = {...x.card._ids, stop_charging:'switch.other_stop'};
  x.states['switch.other_stop'] = {state:'off', attributes:{}};
  x.card.hass = x.hass;
  await x.card._statusToggle('stop_charging');
  assert.deepEqual(x.calls, []);
});
test('F079: a stale "Turn off" sends nothing when the switch is already off, and never turns it on', async () => {
  for (const key of ['one_charge', 'stop_charging']) {
    const x = setupStatus({one:'off', stop:'off', state:'Standby'});
    await x.card._statusToggle(key, 'off');
    assert.deepEqual(x.calls, [], key);
  }
  const x = setupStatus({one:'on'});
  await x.card._statusToggle('one_charge', 'off');
  assert.deepEqual(x.calls.map((c) => [c[1], c[2].entity_id]), [['turn_off', 'switch.one']]);
});
test('F079: status buttons carry the action they show', () => {
  const a = setupStatus({sections:['actions'], one:'on', stop:'off'}).html();
  assert.match(a, /data-status-toggle="one_charge" data-status-want="off"/);
  assert.match(a, /data-status-toggle="stop_charging" data-status-want="on"/);
  const o = setupAll({sections:['schedules'], charging:false, over:{...SCHED, ...ONE('on')}}).html();
  assert.match(o, /data-status-toggle="one_charge" data-status-want="off"/);
});

// ---------- F040: a refused current change is reported even after the entity echoed the request ----------
test('F040: the refusal message shows when the entity already published the requested value', async () => {
  const {card,slide,states,hass} = setup();
  let reject; hass.callService = () => new Promise((_, r) => { reject = r; });
  slide(8);
  states['number.amps'] = {...states['number.amps'], state:'8'};
  card.hass = hass;
  assert.equal(card._sent, false, 'the echo frees the slider');
  states['number.amps'] = {...states['number.amps'], state:'10'};
  reject(Error('rejected')); await new Promise((r) => setImmediate(r));
  assert.match(card.shadowRoot.innerHTML, /Could not set current/);
});
test('F040: an accepted change shows no message', async () => {
  const {card,slide,states,hass} = setup();
  let accept; hass.callService = () => new Promise((r) => { accept = r; });
  slide(8);
  states['number.amps'] = {...states['number.amps'], state:'8'};
  card.hass = hass; accept(); await new Promise((r) => setImmediate(r));
  assert.doesNotMatch(card.shadowRoot.innerHTML, /Could not set current/);
});

// ---------- F101: a removed or disabled entity is dropped without a page reload ----------
test('F101: removing or disabling a charger entity re-reads the entity list, an unrelated one does not', async () => {
  const x = setupAll({sections:['session']});
  let registryEvent, lookups = 0;
  x.hass.connection = {subscribeEvents:async (cb) => { registryEvent = cb; return () => {}; }};
  const without = Object.fromEntries(Object.entries(x.card._ids).filter(([k]) => k !== 'session_energy'));
  x.hass.callWS = async () => { lookups++; return {entities: without}; };
  x.card.hass = x.hass;
  registryEvent({data:{action:'remove', entity_id:'sensor.unrelated'}});
  registryEvent({data:{action:'update', entity_id:'sensor.unrelated', changes:{name:'x'}}});
  assert.equal(lookups, 0);
  registryEvent({data:{action:'remove', entity_id:'sensor.se'}});
  await new Promise((r) => setImmediate(r));
  assert.equal(lookups, 1);
  assert.equal(x.card._ids.session_energy, undefined);
  registryEvent({data:{action:'update', entity_id:'sensor.state', changes:{disabled_by:null}}});
  await new Promise((r) => setImmediate(r));
  assert.equal(lookups, 2, 'a disabled flag changing on an entity of the card');
});

// ---------- F102: the month names always belong to the month the numbers were taken for ----------
test('F102: after midnight on the 1st the numbers are asked again at once and keep their own month name meanwhile', async () => {
  const x = setupAll({sections:['history'], over:{total_energy:['sensor.total', 5290.16, {unit_of_measurement:'kWh'}]}});
  let key = '2026-11', asked = 0, release;
  x.card._monthKey = () => key;
  x.hass.callWS = async (msg) => { asked++; return msg.calendar?.offset === -1 ? {change:240.4} : {change:182.33}; };
  await x.card._fetchMonth();
  assert.match(x.html(), /hist-month-cur">November <b>182[^]*October 240/);
  asked = 0; key = '2026-12';
  const gate = new Promise((resolve) => { release = resolve; });
  x.hass.callWS = async (msg) => { asked++; await gate; return msg.calendar?.offset === -1 ? {change:182.33} : {change:3.1}; };
  x.card.hass = x.hass;
  assert.equal(asked, 2, 'asked again although 15 minutes have not passed');
  assert.match(x.html(), /hist-month-cur">November <b>182[^]*October 240/, 'old numbers keep the old month names until the new ones arrive');
  release(); await new Promise((r) => setImmediate(r));
  assert.match(x.html(), /hist-month-cur">December <b>3[^]*November 182/);
});
test('F102: with no statistics yet for the new month, last month is still shown', async () => {
  const x = setupAll({sections:['history'], over:{total_energy:['sensor.total', 5290.16, {unit_of_measurement:'kWh'}]}});
  x.card._monthKey = () => '2026-12';
  x.hass.callWS = async (msg) => msg.calendar?.offset === -1 ? {change:182.33} : {change:null};
  await x.card._fetchMonth();
  assert.match(x.html(), /class="hist-month"[^]*hist-month-prev">November 182/);
  assert.doesNotMatch(x.html(), /hist-month-cur/);
});

// ---------- F103: one text for the same duration, age, date and safety colour ----------
test('F103: a live and a finished session over a day read the same, as the integration writes it', () => {
  const live = setupAll({sections:['session'], over:{session_time:['sensor.stime','1d 02h 05m']}}).html();
  assert.match(live, /data-more-info="session_time"[^]*>1d 02h 05m</);
  const last = setupAll({sections:['session'], charging:false, over:{last_session_energy:['sensor.lse',15.5,{unit_of_measurement:'kWh'}],
    last_session_duration:['sensor.lsd',93900,{unit_of_measurement:'s'}], car_connected:['binary_sensor.car','off']}}).html();
  assert.match(last, /data-more-info="last_session_duration"[^]*>1d 02h 05m</);
  const short = setupAll({sections:['session'], charging:false, over:{last_session_energy:['sensor.lse',15.5,{unit_of_measurement:'kWh'}],
    last_session_duration:['sensor.lsd',18300,{unit_of_measurement:'s'}], car_connected:['binary_sensor.car','off']}}).html();
  assert.match(short, /data-more-info="last_session_duration"[^]*>5h 05m</);
});
test('F103: an age past a day is counted in days', () => {
  const t = setupAll({sections:['status']}).card._t;
  assert.equal(t.ago(50), '50m ago'); assert.equal(t.ago(119), '1h ago'); assert.equal(t.ago(60 * 50), '2d ago');
  const uk = setupAll({sections:['status'], language:'uk'}).card._t;
  assert.equal(uk.ago(60 * 50), '2 дн тому'); assert.equal(uk.ago(5 * 60), '5 год тому');
});
test('F103: the last session and the status date a moment by one rule, with the year once it is not this one', () => {
  const x = setupAll({sections:['session'], charging:false});
  const at = new Date(Date.now() - 400 * 86400000);
  assert.match(x.card._stamp(at).text, new RegExp(`\\b${at.getFullYear()}\\b`));
  const recent = new Date(Date.now() - 20 * 86400000);
  if (recent.getFullYear() === new Date().getFullYear()) assert.doesNotMatch(x.card._stamp(recent).text, /\b20\d\d\b/);
  const finished = new Date(Date.now() - 3 * 86400000).toISOString();
  const last = setupAll({sections:['session'], charging:false, over:{last_session_energy:['sensor.lse',15.5,{unit_of_measurement:'kWh',finished_at:finished}], car_connected:['binary_sensor.car','off']}});
  assert.ok(last.html().includes(`<small>${last.card._stamp(new Date(finished)).text}</small>`), last.html().match(/session-label[^]*?<\/span>/)?.[0]);
});
test('F103: the safety colour judges the number that is shown', () => {
  const warm = setupSafety({box:79.6, plug:79.4, conn:60.4});
  const html = warm.card.shadowRoot.innerHTML;
  assert.match(html, /safety-value bad">80°/, '79.6 is shown as 80° and is judged as 80');
  assert.match(html, /safety-value good">79°/);
  assert.match(html, /safety-value bad">60<small>%/);
});

// ---------- F037: Target SOC is the integration's own number: editable with the charger offline ----------
test('F037: Target SOC can be stepped and edited while the charger is offline; charger limits cannot', async () => {
  const {card, calls} = setupLimits({online:false});
  const html = card.shadowRoot.innerHTML;
  assert.doesNotMatch(html, /data-limit-step="target_soc"[^>]*disabled/);
  assert.match(html, /data-limit-step="limit_time"[^>]*disabled/);
  await card._stepLimit('target_soc', 1);
  assert.deepEqual(calls.map((c) => [c[0], c[1], c[2].entity_id, c[2].value]), [['number', 'set_value', 'number.soc', 81]]);
  await card._stepLimit('limit_time', 1);
  assert.equal(calls.length, 1);
  card._startLimitEdit('target_soc');
  assert.equal(card._editingLimit, 'target_soc');
  card._editingLimit = null; card._startLimitEdit('limit_time');
  assert.equal(card._editingLimit, null);
  await card._commitLimitEdit('target_soc', '90');
  assert.equal(calls.at(-1)[2].value, 90);
});

test('the SOC limit toggle works while the charger is offline, like Target SOC; charger limits do not', async () => {
  const {card, calls} = setupLimits({online:false});
  const html = card.shadowRoot.innerHTML;
  assert.doesNotMatch(html, /data-limit-toggle="limit_soc_enabled"[^>]*disabled/);
  assert.match(html, /data-limit-toggle="limit_energy_enabled"[^>]*disabled/);
  await card._toggleLimit('limit_soc_enabled');
  assert.equal(calls.length, 0, 'turning a limit off still asks first');
  await card._confirmGuard();
  assert.deepEqual(calls.map((c) => [c[0], c[1], c[2].entity_id]), [['switch', 'turn_off', 'switch.soc']]);
  await card._toggleLimit('limit_energy_enabled', true);
  assert.equal(calls.length, 1);
});

// ---------- F011: the next start is looked for over the whole week and in every enabled schedule ----------
test('F011: a schedule that runs on some days is found on its next day, however far away', async () => {
  const x = await setupReve({over:{...SCHED, schedule_1_enabled:['switch.s1','on'], not_charging_reason:['sensor.reason','Waiting for Schedule']}});
  x.card._reveSchedules = x.card._reveSchedules.map((item, i) => i === 0 ? {...item, weekdays:[6]} : i === 1 ? {...item, weekdays:[1]} : {...item, enabled:false});
  x.card._nowHM = () => '20:00'; x.card._scheduleDay = () => 3; // Wednesday evening: Saturday 23:00, not tomorrow
  assert.equal(x.card._nextSchedule(), 1);
  const status = setupAll({sections:['status'], charging:false, over:{...SCHED, not_charging_reason:['sensor.reason','Waiting for Schedule']}});
  status.card._reveSchedules = x.card._reveSchedules; status.card._nowHM = () => '20:00'; status.card._scheduleDay = () => 3; status.card.hass = status.hass;
  assert.match(status.html(), /status-note">Waiting for Schedule · from 23:00</);
});
test('F011: the minute a schedule starts it is still the next one', async () => {
  const x = await setupReve({over:{...SCHED, schedule_1_enabled:['switch.s1','on']}});
  x.card._reveSchedules = x.card._reveSchedules.map((item, i) => i === 0 ? {...item, weekdays:[2]} : item);
  x.card._nowHM = () => '23:00'; x.card._scheduleDay = () => 2;
  assert.equal(x.card._nextSchedule(), 1);
  assert.equal(x.card._nextScheduleStart(), '23:00');
});
test('F011: REVE schedules beyond the second count, and feed the battery plan', async () => {
  const over = {...SCHED, schedule_1_enabled:['switch.s1','off'], schedule_2_enabled:['switch.s2','off'], not_charging_reason:['sensor.reason','Waiting for Schedule']};
  const x = await setupReve({over});
  x.card._nowHM = () => '08:00'; x.card._scheduleDay = () => 1;
  // The fixture's third schedule is the Weekend one, 10:00-12:00 on Sunday and Saturday.
  assert.equal(x.card._nextSchedule(), 3);
  assert.equal(x.card._nextScheduleStart(), '10:00');
  x.card._scheduleDay = () => 6; // Saturday morning: today, two hours ahead
  assert.equal(x.card._nextScheduleStart(), '10:00');
  const planned = await setupReve({over:{...plan({schedule_1_enabled:['switch.s1','off']}), reve_api:['binary_sensor.api','on'], manual_mode:['binary_sensor.manual','off'],
    soc_percent:['sensor.soc',44,{unit_of_measurement:'%'}], energy_to_target_soc:['sensor.etts',26.32,{unit_of_measurement:'kWh'}], battery_capacity:['number.cap',75,{min:10,max:160,step:1,unit_of_measurement:'kWh'}]}});
  planned.card._nowHM = () => '08:00'; planned.card._scheduleDay = () => 6;
  assert.equal(planned.card._plan()?.n, 3);
});

// ---------- F083 / F081: the zone hint beside Sync; one 10-minute boundary; no hint for a fractional zone ----------
test('F083: the zone hint never replaces Sync Time, and hiding Sync still hides it', () => {
  const tz = {time_zone:['select.tz','+3',{options:['+1','+2','+3','+4']}], sync_time:['button.sync','unknown'], time_drift:['sensor.drift',3600]};
  const both = setupAll({sections:['time'], over:tz}).html();
  assert.match(both, /data-zone-fix="\+2"/); assert.match(both, /data-sync/);
  const noSync = setupAll({sections:['time'], hide:['time.sync'], over:tz}).html();
  assert.match(noSync, /data-zone-fix="\+2"/); assert.doesNotMatch(noSync, /data-sync/);
});
test('F083: a fractional Home Assistant zone gets no whole-hour zone hint', () => {
  const tz = {time_zone:['select.tz','+3',{options:['+1','+2','+3','+4','+5']}], sync_time:['button.sync','unknown'], time_drift:['sensor.drift',3600]};
  const x = setupAll({sections:['time'], over:tz});
  x.card._lastSignature = x.card._lastRefs = null; x.card.hass = {...x.hass, config:{time_zone:'Asia/Kolkata'}};
  assert.doesNotMatch(x.html(), /data-zone-fix/); assert.match(x.html(), /data-sync/);
});
test('F083: the card calls a drift bad by the Repairs rule, strictly more than 10 minutes', () => {
  const at = (v) => setupAll({sections:['time'], over:{time_drift:['sensor.drift', v, {unit_of_measurement:'s'}]}}).html();
  assert.doesNotMatch(at(600), /time-bad/); assert.match(at(630), /time-bad/);
});
test('F081: Auto (follow Home Assistant) is not offered for a fractional zone, which the integration cannot send', () => {
  const at = (zone, follow) => { const x = setupAll({sections:['time'], over:FOLLOW(follow)}); x.card._lastSignature = x.card._lastRefs = null; x.card.hass = {...x.hass, config:{time_zone:zone}}; return x.html(); };
  assert.match(at('Etc/GMT-2', 'off'), /value="__auto__"/);
  assert.doesNotMatch(at('Asia/Kolkata', 'off'), /value="__auto__"/);
  assert.match(at('Asia/Kolkata', 'on'), /value="__auto__" selected/, 'already on: still shown, so it can be turned off');
});
test('a registry refresh that moves a default card to another charger drops the open edit', async () => {
  const tick = () => new Promise((r) => setImmediate(r));
  for (const moves of [false, true]) {
    const x = setupLimits();
    let registryEvent;
    x.hass.connection = {subscribeEvents:async (cb) => { registryEvent = cb; return () => {}; }};
    const a = {...x.card._ids};
    x.hass.callWS = async () => ({entities:a, device_id:'a'});
    await x.card._resolve();
    x.card.hass = x.hass;
    await tick();
    x.card._startLimitEdit('target_soc', 'limits');
    assert.equal(x.card._editingLimit, 'target_soc');
    const b = Object.fromEntries(Object.entries(a).map(([k, id]) => [k, id.replace('.', '.b_')]));
    for (const [k, id] of Object.entries(b)) x.states[id] = {...x.states[a[k]]};
    x.states['number.b_soc'] = {...x.states['number.soc'], state:'60'};
    x.hass.callWS = async () => moves ? {entities:b, device_id:'b'} : {entities:a, device_id:'a'};
    registryEvent({data:{action:'remove', entity_id:'switch.cost'}});
    await tick();
    if (moves) {
      assert.equal(x.card._editingLimit, null, 'the edit begun for charger A must not survive the move to B');
    } else {
      assert.equal(x.card._editingLimit, 'target_soc', 'the same charger keeps the open edit');
      await x.card._commitLimitEdit('target_soc', '90');
      assert.equal(JSON.stringify(x.calls), JSON.stringify([['number', 'set_value', {entity_id:'number.soc', value:90}]]));
    }
    x.card.disconnectedCallback();
  }
});

test('R-03: a move to another charger redraws every section, so no open control of the old one survives', async () => {
  const tick = () => new Promise((r) => setImmediate(r));
  const x = setupLimits();
  let registryEvent;
  x.hass.connection = {subscribeEvents:async (cb) => { registryEvent = cb; return () => {}; }};
  const a = {...x.card._ids};
  x.hass.callWS = async () => ({entities:a, device_id:'a'});
  await x.card._resolve();
  x.card.hass = x.hass;
  await tick();
  // In a browser _patch keeps every section whose markup is unchanged, an open <select> included.
  const haCard = {setAttribute(){}, removeAttribute(){}, innerHTML:''};
  const query = x.card.shadowRoot.querySelector;
  x.card.shadowRoot.querySelector = (selector) => selector === 'ha-card' ? haCard : query.call(x.card.shadowRoot, selector);
  const seen = [];
  const patch = x.card._patch.bind(x.card);
  x.card._patch = (haCard, body) => { seen.push(x.card._parts); return patch(haCard, body); };
  x.card._parts = ['drawn for charger A'];
  const b = Object.fromEntries(Object.entries(a).map(([k, id]) => [k, id.replace('.', '.b_')]));
  for (const [k, id] of Object.entries(b)) x.states[id] = {...x.states[a[k]]};
  x.hass.callWS = async () => ({entities:b, device_id:'b'});
  registryEvent({data:{action:'remove', entity_id:'switch.cost'}});
  await tick();
  assert.ok(seen.length > 0, 'the move redraws the card');
  assert.equal(seen[0], null, 'the first draw for charger B must not reuse sections drawn for A');
  x.card.disconnectedCallback();
});

// ---- Card round 2026-12-15: ideas 2, 3, 5, 6, 8, 9, 11 from the 61-eveus-card proposal ----
test('idea 2: a stopped car at its Target SOC keeps the battery and says how to change the goal', () => {
  const stopped = (over) => setupAll({sections:ALL_SECTIONS, charging:false, over:{
    state:['sensor.state','Connected'], car_connected:['binary_sensor.car','on'], stop_charging:['switch.stop','on'], ...over}}).html();
  const reached = stopped({soc_percent:['sensor.soc',80]});
  assert.ok(sectionLabels(reached).includes('Battery charge'));
  assert.match(reached, /Target reached<\/b><\/span>\s*<span class="tile-sub" data-fit="12">Hold to edit target</);
  assert.ok(!sectionLabels(stopped({})).includes('Battery charge'), 'below the goal the Stop hides it as before');
  assert.ok(!sectionLabels(stopped({soc_percent:['sensor.soc',80], limit_soc_enabled:['switch.socen','off']})).includes('Battery charge'), 'no SOC limit');
  assert.ok(!sectionLabels(stopped({soc_percent:['sensor.soc',80], limit_disable_all:['switch.dis','on']})).includes('Battery charge'), 'limits suspended');
  assert.match(setupAll({sections:['advanced_info'], locale:'uk', over:{soc_percent:['sensor.soc',80]}}).html(), /Утримуйте для зміни/);
});
test('idea 5: the slider is always labelled Current, whatever the charger state; the tick sits under the 22 px thumb centre', () => {
  const {card} = setup();
  const h = card.shadowRoot.innerHTML;
  assert.match(h, /class="label">Current</);
  const [, pct, px] = h.match(/class="mk" style="left:calc\(([\d.]+)% \+ ([-\d.]+)px\)"/);
  assert.ok(Math.abs(Number(px) - (11 - 22 * Number(pct) / 100)) < 1e-9, `${pct}% + ${px}px`);
  for (const state of [16,'unavailable'])
    assert.match(setupAll({sections:['current'], locale:'uk', over:{charging_current:['number.cc',state,{min:6,max:16,step:1}]}}).html(), /class="label">Струм</, String(state));
  assert.doesNotMatch(source, /Set to'|Задано/);
});
test('idea 6: a finish after midnight says Tomorrow, later days the date, today only the time', () => {
  const at = (finish, language) => atNow(() => {
    const x = setupAll({sections:['advanced_info'], ...(language ? {locale:language} : {}), over:{charging_finish_time:['sensor.finish', finish]}});
    x.hass.config = {time_zone:'Europe/Kyiv'}; x.card._lastSignature = x.card._lastRefs = null; x.card._render();
    return x.html().match(/class="soc-finish"[^>]*>([^<]*)</)[1];
  });
  assert.equal(at('2026-10-21T21:16:00Z'), 'Tomorrow 00:16');
  assert.equal(at('2026-10-21T21:16:00Z', 'uk'), 'Завтра 00:16');
  assert.equal(at('2026-10-21T20:50:00Z'), '23:50');
  assert.equal(at('2026-10-22T22:10:00Z'), '23.10 01:10');
});
test('R-12: a status-only card says Tomorrow or the date in its finish time too', () => {
  const at = (finish, language) => atNow(() => {
    const x = setupAll({sections:['status'], ...(language ? {locale:language} : {}), over:{charging_finish_time:['sensor.finish', finish]}});
    x.hass.config = {time_zone:'Europe/Kyiv'}; x.card._lastSignature = x.card._lastRefs = null; x.card._render();
    return x.html();
  });
  assert.match(at('2026-10-21T21:16:00Z'), /until tomorrow 00:16/);
  assert.match(at('2026-10-21T21:16:00Z', 'uk'), /до завтра 00:16/);
  assert.match(at('2026-10-22T22:10:00Z'), /until 23\.10 01:10/);
  assert.match(at('2026-10-21T20:50:00Z'), /until 23:50/);
});
test('idea 8: a folded Limits row says which limits are on; the button reads Disable all in both states', () => {
  const folded = (over, locale) => setupAll({sections:['limits'], fold:true, ...(locale ? {locale} : {}), over}).html();
  assert.match(folded({}), /class="limits-note enabled-count"[^>]*>SOC 75%</);
  assert.match(folded({limit_energy_enabled:['switch.lee','on']}), /class="limits-note enabled-count"[^>]*>2 on</);
  assert.match(folded({limit_energy_enabled:['switch.lee','on']}, 'uk'), />Увімкнено · 2</);
  assert.doesNotMatch(setupAll({sections:['limits']}).html(), /enabled-count/, 'an open section shows the tiles instead');
  for (const dis of ['off', 'on']) {
    const uk = setupAll({sections:['limits'], locale:'uk', over:{limit_disable_all:['switch.dis', dis]}}).html();
    assert.match(uk, /<span>Вимкнути всі<\/span><i><\/i>/, dis);
    assert.doesNotMatch(uk, /Відновити|Без лімітів/, dis);
  }
});
test('idea 9: REVE idle names what can change now and marks the locked tiles with a lock', () => {
  const idle = {...MANUAL('off'), ...ENERGY_OFF};
  const h = setupAll({sections:['limits'], charging:false, over:idle}).html();
  assert.match(h, /mdi:lock-clock"><\/ha-icon><span><strong>Target SOC is editable now.<\/strong> Change energy, time and cost during charging or after a limit stop. They apply to this session only.<\/span>/);
  for (const key of ['limit_energy', 'limit_time', 'limit_cost'])
    assert.match(h, new RegExp(`data-limit-toggle="${key}_enabled"[^>]*>\\s*<span[^]*?</span><ha-icon class="session-lock" icon="mdi:lock-outline"></ha-icon>`), key);
  assert.doesNotMatch(h.match(/data-limit-toggle="limit_soc_enabled"[^>]*>((?:(?!<\/button>)[^])*)<\/button>/)[1], /session-lock/, 'Target SOC is never locked');
  assert.match(setupAll({sections:['limits'], fold:true, charging:false, over:idle}).html(), /class="limits-note" title="[^"]*">Only Target SOC is editable</);
  assert.match(setupAll({sections:['limits'], fold:true, charging:false, hide:['limits.soc'], over:idle}).html(), /class="limits-note" title="[^"]*">Locked until charging</);
  const uk = setupAll({sections:['limits'], charging:false, locale:'uk', over:idle}).html();
  assert.match(uk, /<strong>Цільовий SOC можна змінити зараз.<\/strong> Енергію, час і вартість змінюйте під час заряджання або після зупинки за лімітом. Вони діють одну сесію./);
});
test('idea 11: the safety shield says alert, check or unknown', () => {
  const icon = (x) => x.card.shadowRoot.innerHTML.match(/<section class="sl safety[^"]*"[^>]*>\s*<ha-icon icon="([^"]+)"/)[1];
  assert.equal(icon(setupSafety()), 'mdi:shield-check');
  assert.equal(icon(setupSafety({plug:86})), 'mdi:shield-alert');
});
test('R-11: a firmware fault turns the safety shield to alert even with normal readings', () => {
  const x = setupSafety();
  x.states['sensor.state'] = {state:'Error', attributes:{}};
  x.card._lastSignature = x.card._lastRefs = null; x.card.hass = x.hass;
  const h = x.card.shadowRoot.innerHTML;
  assert.match(h, /<section class="sl safety safety-bad"[^>]*>\s*<ha-icon icon="mdi:shield-alert"/);
  assert.doesNotMatch(h, /<section class="sl safety safety-good"|<ha-icon icon="mdi:shield-check"/);
});
test('one look: no option, no marker, no switch in the editor; a card saved with one still loads',()=>{
  const plain=setupAll({sections:ALL_SECTIONS}).html();
  for(const look of ['modern','classic'])assert.equal(setupAll({sections:ALL_SECTIONS,look}).html(),plain);
  assert.match(plain,/<ha-card data-state="charging">/);
  assert.doesNotMatch(source,/data-look|LOOKS|MODERN_|lookHelp/);
  const {Card,editor}=setupEditor({sections:['status']});
  assert.ok(!('look' in Card.getStubConfig()));
  assert.ok(!editor._schema().some((f)=>f.name==='look'));
});
test('one look: every surface rule starts at the card and outranks the base sheet',()=>{
  const css=source.match(/const SURFACE_STYLE = `([^`]*)`/)[1].replace(/\/\*[\s\S]*?\*\//g,'').replace(/@keyframes [\w-]+\{(?:[^{}]*\{[^{}]*\})*\}/g,'');
  const split=(list)=>{let depth=0,part='';const out=[];for(const c of list){if(c==='(')depth++;if(c===')')depth--;if(c===','&&!depth){out.push(part);part='';}else part+=c;}return [...out,part];};
  const selectors=[...css.matchAll(/([^{}]+)\{/g)].map((m)=>m[1].trim()).filter((s)=>!s.startsWith('@'));
  assert.ok(selectors.length>20);
  for(const selector of selectors) for(const part of split(selector)) assert.match(part.trim(),/^&/,part);
});
test('current slider: the fill starts at the lowest current, ends at the highest and follows the finger',()=>{
  const at=(value,min=7,max=16)=>{
    const x=setup(max);
    x.states['number.amps']={state:String(value),attributes:{min,max,step:1}};x.card.hass={...x.hass};
    return Number(x.card.shadowRoot.innerHTML.match(/--n:([\d.]+)/)[1]);
  };
  assert.equal(at(7),0);assert.equal(at(16),1);assert.ok(Math.abs(at(10)-1/3)<1e-9);assert.equal(at('unavailable'),0);
  const {card}=setup(16),set={},rail={style:{setProperty:(k,v)=>{set[k]=v;}}};
  card._onSlide({target:{dataset:{slide:'current'},value:'11',parentElement:rail}},false);
  assert.deepEqual({...set},{'--n':'0.5'});
});
test('current slider: no knob, only a line in the fill',()=>{
  const css=source.match(/const SURFACE_STYLE = `([^`]*)`/)[1];
  for(const thumb of ['-webkit-slider-thumb','-moz-range-thumb'])assert.match(css,new RegExp(`& \\.sl\\.current input::${thumb}\\{[^}]*opacity:0`));
  assert.doesNotMatch(source,/amp-scale|--marks|--lit/);
  const radius=(part)=>css.match(new RegExp(`\\.rw::${part}\\{[^}]*border-radius:([^;}]+)`))[1];
  assert.equal(radius('after'),'11px','both ends of the fill are rounded alike');assert.equal(radius('before'),radius('after'));
});
test('battery tiles: the hold dot stays in the tile padding, clear of a full-width caption',()=>{
  const css=source.match(/const SURFACE_STYLE = `([^`]*)`/)[1];
  const pad=Number(css.match(/\.panel\.soc \.soc-tile\{[^}]*padding:0 (\d+)px/)[1]);
  const right=Number(css.match(/& \.soc-tile\[data-hold\]::before\{right:(\d+)px\}/)?.[1] ?? 5), dot=4;
  assert.ok(pad-right-dot>=2,`${pad-right-dot} px between the caption and the dot`);
});
test('schedule times grow back on a wider card, beside rate rows that have no size of their own',()=>{
  let box=90;
  const x=setupStatus({sections:['status']});
  const row=(dataset)=>({dataset,style:{},querySelector:()=>null,
    get scrollWidth(){return Math.round(parseFloat(this.style.fontSize)*6.4);},get clientWidth(){return box;}});
  const schedule=row({fit:'17'}), rate=row({}), all=[schedule,rate];
  x.card.shadowRoot={innerHTML:'',querySelector:()=>null,
    querySelectorAll:(q)=>q==='.sched-window'?all:q==='[data-fit]'?[schedule]:[]};
  x.card._fitLimitValues();
  assert.deepEqual(all.map((el)=>el.style.fontSize),['14px','14px'],'one size for the table');
  box=200; x.card._fitLimitValues();
  assert.deepEqual(all.map((el)=>el.style.fontSize),['17px','17px']);
});
