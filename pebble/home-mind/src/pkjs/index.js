// Home Mind for Pebble: phone side.
// Reads Home Assistant, decides what the watch should show for the time of day
// and where you are, runs actions, and sends what you say to the Home Mind agent.
// Voice: the watch microphone is streamed here and written down by Home
// Assistant's own speech-to-text (stt.faster_whisper by default, which runs on
// your Home Assistant). Timers you ask for run on the watch.
// The Home Assistant address and token stay in this phone's storage and are only
// ever sent to your Home Assistant.

var configPage = require('./config');
var voice = require('./voice');

// ---------- settings ----------

var DEFAULTS = {
  url: '',
  token: '',
  agent: 'conversation.home_mind',
  person: 'person.yitzchuk_n_rosenblat',
  gps: true,
  morning: '05:00',
  day: '11:00',
  evening: '17:00',
  windMin: 60,
  stt: 'stt.faster_whisper',
  sttLang: 'en',
  journal: 'calendar.mind_journal'
};

// Entities this app reads or presses. Change them here if you rename things in Home Assistant.
var ENT = {
  home: 'zone.home',
  weather: 'weather.forecast_home',
  climate: 'climate.bedroom_temp',
  lights: 'light.bedroom_lights',
  ready: 'input_number.steady_readiness',
  fog: 'input_select.steady_fog_risk',
  sleep: 'input_number.steady_sleep_hours',
  steps: 'input_number.steady_steps',
  bedtime: 'input_datetime.steady_bedtime',
  printStatus: 'sensor.a1_print_status',
  printProgress: 'sensor.a1_print_progress',
  printLeft: 'sensor.a1_remaining_time',
  wakeDone: 'input_button.steady_wake_done',
  windDown: 'input_button.steady_wind_down',
  bedtimeBtn: 'input_button.steady_bedtime',
  nightlight: 'input_button.steady_nightlight',
  morningSummary: 'button.home_mind_send_the_morning_summary',
  eveningBrief: 'button.home_mind_send_the_evening_brief'
};

var THEME = { morning: 0, day: 1, evening: 2, wind: 3, night: 4, away: 5, setup: 6 };
var CMD = { refresh: 1, ask: 2, act: 3, streamBegin: 4, streamEnd: 5, streamCancel: 6, reset: 7 };
var TIMER_OP = { start: 1, cancel: 2, status: 3 };

function loadSettings() {
  var s = {};
  try {
    s = JSON.parse(localStorage.getItem('hm_settings') || '{}') || {};
  } catch (e) {
    s = {};
  }
  var out = {};
  for (var k in DEFAULTS) {
    if (DEFAULTS.hasOwnProperty(k)) {
      out[k] = s.hasOwnProperty(k) ? s[k] : DEFAULTS[k];
    }
  }
  out.url = String(out.url || '').replace(/\s+/g, '').replace(/\/+$/, '');
  return out;
}

function saveSettings(s) {
  localStorage.setItem('hm_settings', JSON.stringify(s));
}

var settings = loadSettings();

// ---------- sending to the watch ----------

var queue = [];
var sending = false;

function send(msg) {
  queue.push({ msg: msg, tries: 0 });
  pump();
}

function pump() {
  if (sending || !queue.length) {
    return;
  }
  sending = true;
  var item = queue[0];
  Pebble.sendAppMessage(item.msg, function () {
    queue.shift();
    sending = false;
    pump();
  }, function () {
    item.tries++;
    if (item.tries >= 3) {
      queue.shift();
    }
    sending = false;
    setTimeout(pump, 400);
  });
}

function status(text) {
  send({ Status: String(text).substring(0, 60) });
}

// ---------- Home Assistant ----------

function ha(method, path, body, cb) {
  if (!settings.url || !settings.token) {
    cb({ code: 'setup' }, null);
    return;
  }
  var xhr = new XMLHttpRequest();
  var done = false;
  function finish(err, data) {
    if (!done) {
      done = true;
      cb(err, data);
    }
  }
  xhr.open(method, settings.url + path, true);
  xhr.setRequestHeader('Authorization', 'Bearer ' + settings.token);
  xhr.setRequestHeader('Content-Type', 'application/json');
  xhr.timeout = path.indexOf('/api/conversation') === 0 ? 120000 : (path.indexOf('/api/services/calendar') === 0 ? 30000 : 12000);
  xhr.onload = function () {
    if (xhr.status >= 200 && xhr.status < 300) {
      var data = null;
      try {
        data = xhr.responseText ? JSON.parse(xhr.responseText) : null;
      } catch (e) {
        data = null;
      }
      finish(null, data);
    } else {
      finish({ code: xhr.status }, null);
    }
  };
  xhr.onerror = function () { finish({ code: 'net' }, null); };
  xhr.ontimeout = function () { finish({ code: 'timeout' }, null); };
  xhr.send(body ? JSON.stringify(body) : null);
}

function errorText(err) {
  if (!err) {
    return '';
  }
  if (err.code === 'setup') {
    return 'Add your Home Assistant in settings';
  }
  if (err.code === 401 || err.code === 403) {
    return 'Token was refused, check settings';
  }
  if (err.code === 404) {
    return 'Not found in Home Assistant';
  }
  if (err.code === 'timeout') {
    return 'Home Assistant took too long';
  }
  if (err.code === 'net') {
    return "Can't reach Home Assistant";
  }
  return 'Home Assistant error ' + err.code;
}

function fetchStates(ids, cb) {
  var states = {};
  var left = ids.length;
  var firstErr = null;
  ids.forEach(function (id) {
    ha('GET', '/api/states/' + id, null, function (err, data) {
      if (err && err.code !== 404 && !firstErr) {
        firstErr = err;
      }
      states[id] = err ? null : data;
      left--;
      if (left === 0) {
        cb(firstErr, states);
      }
    });
  });
}

function callService(domain, service, entityId, cb) {
  ha('POST', '/api/services/' + domain + '/' + service, { entity_id: entityId }, cb);
}

// ---------- location ----------

function getPosition(cb) {
  if (!settings.gps || !navigator.geolocation) {
    cb(null);
    return;
  }
  var answered = false;
  var timer = setTimeout(function () {
    if (!answered) {
      answered = true;
      cb(null);
    }
  }, 9000);
  navigator.geolocation.getCurrentPosition(function (pos) {
    if (!answered) {
      answered = true;
      clearTimeout(timer);
      cb(pos);
    }
  }, function () {
    if (!answered) {
      answered = true;
      clearTimeout(timer);
      cb(null);
    }
  }, { timeout: 8000, maximumAge: 300000, enableHighAccuracy: false });
}

function metersBetween(lat1, lon1, lat2, lon2) {
  var R = 6371000;
  var toRad = Math.PI / 180;
  var dLat = (lat2 - lat1) * toRad;
  var dLon = (lon2 - lon1) * toRad;
  var a = Math.sin(dLat / 2) * Math.sin(dLat / 2) +
    Math.cos(lat1 * toRad) * Math.cos(lat2 * toRad) * Math.sin(dLon / 2) * Math.sin(dLon / 2);
  return 2 * R * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
}

function milesText(m) {
  var mi = m / 1609.34;
  return (mi < 10 ? mi.toFixed(1) : String(Math.round(mi))) + ' mi';
}

// Returns { place: 'home' | 'near' | 'away' | 'unknown', label, distance }.
function decideLocation(st, pos) {
  var person = st[settings.person];
  var zone = st[ENT.home];
  var personState = person ? String(person.state) : '';

  if (pos && zone && zone.attributes && zone.attributes.latitude != null) {
    var d = metersBetween(pos.coords.latitude, pos.coords.longitude,
      zone.attributes.latitude, zone.attributes.longitude);
    var radius = Math.max(Number(zone.attributes.radius) || 100, 75);
    if (d <= radius + 60) {
      return { place: 'home', label: 'Home', distance: d };
    }
    if (d <= 800) {
      return { place: 'near', label: 'Near home', distance: d };
    }
    var where = (personState && personState !== 'not_home' && personState !== 'home' &&
      personState !== 'unknown' && personState !== 'unavailable') ? personState : 'Away';
    return { place: 'away', label: where, distance: d };
  }

  if (personState === 'home') {
    return { place: 'home', label: 'Home', distance: 0 };
  }
  if (/near.?home/i.test(personState)) {
    return { place: 'near', label: 'Near home', distance: null };
  }
  if (personState === 'not_home') {
    return { place: 'away', label: 'Away', distance: null };
  }
  if (personState && personState !== 'unknown' && personState !== 'unavailable') {
    return { place: 'away', label: personState, distance: null };
  }
  return { place: 'unknown', label: 'Location unknown', distance: null };
}

// ---------- time of day ----------

function hmToMin(text, fallback) {
  var m = /^(\d{1,2}):(\d{2})/.exec(String(text || ''));
  if (!m) {
    return fallback;
  }
  return (parseInt(m[1], 10) % 24) * 60 + parseInt(m[2], 10);
}

function minToClock(min) {
  min = ((min % 1440) + 1440) % 1440;
  var h = Math.floor(min / 60);
  var m = min % 60;
  var ap = h < 12 ? 'AM' : 'PM';
  var h12 = h % 12 === 0 ? 12 : h % 12;
  return h12 + ':' + (m < 10 ? '0' : '') + m + ' ' + ap;
}

// Phases run in order around the clock; each lasts until the next one starts.
function decidePhase(nowMin, bedtimeMin) {
  var phases = [
    { id: 'morning', title: 'Morning', start: hmToMin(settings.morning, 300) },
    { id: 'day', title: 'Afternoon', start: hmToMin(settings.day, 660) },
    { id: 'evening', title: 'Evening', start: hmToMin(settings.evening, 1020) },
    { id: 'wind', title: 'Wind-down', start: (bedtimeMin - (Number(settings.windMin) || 60) + 1440) % 1440 },
    { id: 'night', title: 'Night', start: bedtimeMin }
  ];
  for (var i = 0; i < phases.length; i++) {
    var s = phases[i].start;
    var e = phases[(i + 1) % phases.length].start;
    var len = (e - s + 1440) % 1440;
    if (len > 0 && (nowMin - s + 1440) % 1440 < len) {
      return phases[i];
    }
  }
  return phases[0];
}

// ---------- facts ----------

function num(st, id) {
  var e = st[id];
  if (!e) {
    return null;
  }
  var n = parseFloat(e.state);
  return isNaN(n) ? null : n;
}

function stateOf(st, id) {
  var e = st[id];
  if (!e || e.state === 'unknown' || e.state === 'unavailable') {
    return null;
  }
  return String(e.state);
}

var CONDITIONS = {
  'clear-night': 'clear', 'sunny': 'sunny', 'partlycloudy': 'part cloudy', 'cloudy': 'cloudy',
  'rainy': 'rain', 'pouring': 'heavy rain', 'snowy': 'snow', 'snowy-rainy': 'sleet', 'fog': 'fog',
  'hail': 'hail', 'lightning': 'storms', 'lightning-rainy': 'storms', 'windy': 'windy',
  'windy-variant': 'windy', 'exceptional': 'alert'
};

function fact(label, value) {
  return value == null || value === '' ? null : { label: label, value: String(value) };
}

function weatherFact(st) {
  var w = st[ENT.weather];
  if (!w || !w.attributes || w.attributes.temperature == null) {
    return null;
  }
  var cond = CONDITIONS[w.state] || String(w.state).replace(/-/g, ' ');
  return fact('Outside', Math.round(w.attributes.temperature) + '° ' + cond);
}

function bedroomFact(st) {
  var c = st[ENT.climate];
  if (!c || !c.attributes || c.attributes.current_temperature == null) {
    return null;
  }
  var v = Math.round(c.attributes.current_temperature) + '°';
  if (c.attributes.hvac_action === 'heating') {
    v += ' heating';
  } else if (c.attributes.hvac_action === 'cooling') {
    v += ' cooling';
  }
  return fact('Bedroom', v);
}

function printerFact(st) {
  var s = stateOf(st, ENT.printStatus);
  if (!s || !/running|pause|prepare/i.test(s)) {
    return null;
  }
  var pct = num(st, ENT.printProgress);
  var left = num(st, ENT.printLeft);
  var v = (pct != null ? Math.round(pct) + '%' : '');
  if (/pause/i.test(s)) {
    v = 'paused ' + v;
  } else if (left != null && left > 0) {
    var mins = Math.round(left * 60);
    v += ', ' + (mins >= 60 ? Math.floor(mins / 60) + 'h' + (mins % 60) + 'm' : mins + 'm');
  }
  return fact('Printer', v);
}

function readyFact(st) {
  var r = num(st, ENT.ready);
  if (r == null) {
    return null;
  }
  var fog = stateOf(st, ENT.fog);
  return fact('Ready', Math.round(r) + (fog ? ', fog ' + fog.toLowerCase() : ''));
}

function sleepFact(st) {
  var h = num(st, ENT.sleep);
  return h == null ? null : fact('Sleep', h.toFixed(1) + ' h');
}

function stepsFact(st) {
  var n = num(st, ENT.steps);
  return n == null ? null : fact('Steps', String(Math.round(n)).replace(/\B(?=(\d{3})+(?!\d))/g, ','));
}

function lightsFact(st) {
  var s = stateOf(st, ENT.lights);
  return s ? fact('Lights', s === 'on' ? 'on' : 'off') : null;
}

function bedtimeFact(bedMin, nowMin, phaseId) {
  if (phaseId === 'wind') {
    var left = (bedMin - nowMin + 1440) % 1440;
    return fact('Bedtime', left === 0 ? 'now' : 'in ' + left + ' min');
  }
  return fact('Bedtime', minToClock(bedMin));
}

function val(f) {
  return f ? f.value : null;
}

function joinDot(list) {
  return list.filter(function (x) { return !!x; }).join(' · ');
}

function tempOnly(st, id, attr) {
  var e = st[id];
  if (!e || !e.attributes || e.attributes[attr] == null) {
    return null;
  }
  return Math.round(e.attributes[attr]) + '°';
}

// The print in one headline ("Print 31%") and what's left ("2h26m left"), or null.
function printInfo(st) {
  var s = stateOf(st, ENT.printStatus);
  if (!s || !/running|pause|prepare/i.test(s)) {
    return null;
  }
  if (/pause/i.test(s)) {
    return { big: 'Print paused', left: null };
  }
  var pct = num(st, ENT.printProgress);
  var left = num(st, ENT.printLeft);
  var leftText = null;
  if (left != null && left > 0) {
    var mins = Math.round(left * 60);
    leftText = (mins >= 60 ? Math.floor(mins / 60) + 'h' + (mins % 60) + 'm' : mins + 'm') + ' left';
  }
  return { big: pct != null ? 'Print ' + Math.round(pct) + '%' : 'Printing', left: leftText };
}

// One big thing for right now, and one short line under it.
function focus(st, phaseId, loc, bedMin, nowMin) {
  var weather = val(weatherFact(st));
  var outside = tempOnly(st, ENT.weather, 'temperature');
  var bedroom = tempOnly(st, ENT.climate, 'current_temperature');
  var lightsOn = stateOf(st, ENT.lights) === 'on';
  var pr = printInfo(st);

  if (loc.place === 'away' || loc.place === 'near') {
    var big = loc.distance != null ? milesText(loc.distance) + ' away' :
      (loc.place === 'near' ? 'Almost home' : (weather || 'Away'));
    return { big: big, small: joinDot([lightsOn ? 'Lights left on' : 'Lights off', bedroom && 'bedroom ' + bedroom]) };
  }
  if (phaseId === 'morning') {
    var ready = num(st, ENT.ready);
    var sleep = num(st, ENT.sleep);
    var fog = stateOf(st, ENT.fog);
    if (ready != null) {
      return { big: 'Ready ' + Math.round(ready),
        small: joinDot([sleep != null && 'Slept ' + sleep.toFixed(1) + ' h', fog && 'fog ' + fog.toLowerCase()]) };
    }
    return { big: weather || (bedroom && 'Bedroom ' + bedroom) || 'Good morning', small: bedroom && 'Bedroom ' + bedroom };
  }
  if (phaseId === 'day') {
    if (pr) {
      return { big: pr.big, small: joinDot([pr.left, weather]) };
    }
    return { big: weather || (bedroom && 'Bedroom ' + bedroom) || 'Afternoon', small: weather && bedroom ? 'Bedroom ' + bedroom : '' };
  }
  if (phaseId === 'evening') {
    if (pr) {
      return { big: pr.big, small: joinDot([pr.left, 'bed ' + minToClock(bedMin)]) };
    }
    return { big: 'Bed ' + minToClock(bedMin), small: joinDot([bedroom && 'Bedroom ' + bedroom, outside && outside + ' out']) };
  }
  if (phaseId === 'wind') {
    var leftMin = (bedMin - nowMin + 1440) % 1440;
    return { big: leftMin === 0 ? 'Bedtime now' : 'Bed in ' + leftMin + ' min',
      small: joinDot([bedroom && 'Bedroom ' + bedroom, lightsOn && 'lights on', pr && pr.big]) };
  }
  return { big: bedroom ? 'Bedroom ' + bedroom : (weather || 'Night'),
    small: pr ? joinDot([pr.big, pr.left]) : (outside && outside + ' outside') };
}

// ---------- actions ----------

var currentActions = [];

function talk() { return { kind: 'v', label: 'Talk to Home Mind' }; }
function remember() { return { kind: 'r', label: 'Remember…', prefix: 'Remember: ' }; }
function askAction(label, text) { return { kind: 'a', label: label, text: text }; }
function press(label, entity, done) {
  var domain = entity.split('.')[0];
  return { kind: 'p', label: label, domain: domain, service: 'press', entity: entity, done: done };
}
function lights(label, service, done) {
  return { kind: 'p', label: label, domain: 'light', service: service, entity: ENT.lights, done: done };
}
function refreshAction() { return { kind: 'f', label: 'Refresh' }; }

// Talk always comes first. The watch shows the next two on the main screen and
// puts the rest under "More", so the order matters: put what fits right now first.
function buildActions(phaseId, place) {
  var list = [talk()];
  var home = place === 'home' || place === 'unknown';
  var today = askAction("What's next today?", "What's next on my calendar today?");
  var tomorrow = askAction("What's tomorrow?", "What's on my calendar tomorrow?");

  if (!home) {
    list.push(askAction('Is home OK?', 'Is everything okay at home?'));
    if (place === 'near') {
      list.push(lights('Lights on', 'turn_on', 'Bedroom lights on'));
    }
    list.push(lights('Lights off', 'turn_off', 'Bedroom lights off'));
    list.push(phaseId === 'morning' || phaseId === 'day' ? today : tomorrow);
    list.push(remember());
  } else if (phaseId === 'morning') {
    list.push(press('Wake done', ENT.wakeDone, 'Wake done'));
    list.push(askAction("What's on today?", "What's on my calendar today?"));
    list.push(askAction('How am I today?', 'How am I doing today?'));
    list.push(press('Morning summary', ENT.morningSummary, 'Morning summary sent'));
    list.push(remember());
  } else if (phaseId === 'day') {
    list.push(remember());
    list.push(askAction('What should I eat?', 'What should I eat next?'));
    list.push(today);
    list.push(lights('Bedroom lights', 'toggle', 'Bedroom lights switched'));
  } else if (phaseId === 'evening') {
    list.push(press('Evening brief', ENT.eveningBrief, 'Evening brief sent'));
    list.push(lights('Bedroom lights', 'toggle', 'Bedroom lights switched'));
    list.push(tomorrow);
    list.push(remember());
  } else if (phaseId === 'wind') {
    list.push(press('Start wind-down', ENT.windDown, 'Wind-down started'));
    list.push(press('Bedtime', ENT.bedtimeBtn, 'Bedtime, lights off'));
    list.push(press('Nightlight', ENT.nightlight, 'Nightlight on'));
    list.push(askAction('Tomorrow prep', 'Is there anything I should get ready for tomorrow?'));
    list.push(remember());
  } else {
    list.push(press('Nightlight', ENT.nightlight, 'Nightlight on'));
    list.push(press('Bedtime', ENT.bedtimeBtn, 'Bedtime, lights off'));
    list.push(remember());
  }
  list.push(refreshAction());
  return list.slice(0, 10);
}

// ---------- building the card ----------

var STATE_IDS = [settings.person];
for (var key in ENT) {
  if (ENT.hasOwnProperty(key) && ENT[key].indexOf('button.') !== 0 && ENT[key].indexOf('input_button.') !== 0) {
    STATE_IDS.push(ENT[key]);
  }
}

function sendSetupCard(message) {
  currentActions = [talk(), refreshAction()];
  send({
    Title: 'Home Mind',
    Facts: message,
    Sub: 'Open its settings in the Pebble app',
    Actions: 'vTalk to Home Mind\nfRefresh',
    Theme: THEME.setup
  });
}

var refreshing = false;

var DEMO_STATES = {
  'zone.home': { state: '1', attributes: {} },
  'weather.forecast_home': { state: 'partlycloudy', attributes: { temperature: 41 } },
  'climate.bedroom_temp': { state: 'heat', attributes: { current_temperature: 68, hvac_action: 'heating' } },
  'input_number.steady_readiness': { state: '72' },
  'input_number.steady_sleep_hours': { state: '7.2' },
  'input_select.steady_fog_risk': { state: 'Low' },
  'input_datetime.steady_bedtime': { state: '22:30:00' },
  'light.bedroom_lights': { state: 'on' }
};
DEMO_STATES[DEFAULTS.person] = { state: 'home' };

function refresh() {
  settings = loadSettings();
  STATE_IDS[0] = settings.person;
  if (settings.url === 'demo') {
    buildCard(DEMO_STATES, null);   // only for screenshots of the build
    return;
  }
  if (!settings.url || !settings.token) {
    sendSetupCard('Not set up yet');
    return;
  }
  if (refreshing) {
    return;
  }
  refreshing = true;
  var pos = null;
  var st = null;
  var stErr = null;
  var waiting = 2;
  function both() {
    waiting--;
    if (waiting > 0) {
      return;
    }
    refreshing = false;
    if (stErr && !st[ENT.home] && !st[settings.person]) {
      status(errorText(stErr));
      return;
    }
    buildCard(st, pos);
  }
  getPosition(function (p) { pos = p; both(); });
  fetchStates(STATE_IDS, function (err, states) { stErr = err; st = states; both(); });
}

function buildCard(st, pos) {
  var now = new Date();
  var nowMin = now.getHours() * 60 + now.getMinutes();
  var bedMin = hmToMin(stateOf(st, ENT.bedtime), 22 * 60 + 30);
  var phase = decidePhase(nowMin, bedMin);
  var loc = decideLocation(st, pos);
  var away = loc.place === 'away' || loc.place === 'near';

  var f = focus(st, phase.id, loc, bedMin, nowMin);

  currentActions = buildActions(phase.id, loc.place);

  var theme = away ? THEME.away : THEME[phase.id];
  send({
    // Title: the header. Facts: the one big line. Sub: the short line under it.
    Title: away ? (loc.place === 'near' ? 'Near home' : loc.label) : phase.title,
    Facts: f.big,
    Sub: f.small || '',
    Actions: currentActions.map(function (a) { return a.kind + a.label; }).join('\n'),
    Theme: theme
  });
}


// ---------- talking to Home Mind ----------

var conversationId = null;
var lastAskAt = 0;

function plainPunct(str) {
  return String(str).replace(/[‘’]/g, "'").replace(/[“”]/g, '"')
    .replace(/[–—]/g, '-').replace(/…/g, '...').replace(/·/g, '-');
}

function sendReply(text) {
  var clean = plainPunct(String(text || '').replace(/\r/g, '')).trim();
  if (!clean) {
    clean = '(No answer came back.)';
  }
  if (clean.length > 2800) {
    clean = clean.substring(0, 2790) + '...';
  }
  var size = 500;
  var parts = Math.max(1, Math.ceil(clean.length / size));
  for (var i = 0; i < parts; i++) {
    send({
      Text: clean.substring(i * size, (i + 1) * size),
      Part: i,
      Final: i === parts - 1 ? 1 : 0
    });
  }
}

function echoOf(heard) {
  if (!heard) {
    return '';
  }
  var e = heard.length > 140 ? heard.substring(0, 137) + '...' : heard;
  return '"' + e + '"\n\n';
}

function askHomeMind(text, heard, note) {
  if (settings.url === 'demo') {
    setTimeout(function () { sendReply(echoOf(heard) + 'Demo answer for: ' + text); }, 800);
    return;
  }
  if (!settings.url || !settings.token) {
    sendReply('Add your Home Assistant address and token in this app\'s settings in the Pebble phone app first.');
    return;
  }
  // A new conversation after 10 quiet minutes, so old context doesn't leak into new questions.
  if (Date.now() - lastAskAt > 10 * 60 * 1000) {
    conversationId = null;
  }
  lastAskAt = Date.now();
  var body = { text: text, language: 'en', agent_id: settings.agent || DEFAULTS.agent };
  if (conversationId) {
    body.conversation_id = conversationId;
  }
  ha('POST', '/api/conversation/process', body, function (err, data) {
    if (err) {
      sendReply(echoOf(heard) + errorText(err) + '.');
      return;
    }
    if (data && data.conversation_id) {
      conversationId = data.conversation_id;
    }
    var speech = '';
    try {
      speech = data.response.speech.plain.speech;
    } catch (e) {
      speech = '';
    }
    sendReply(echoOf(heard) + (speech || 'Done.') + (note || ''));
    // Things Home Mind did (lights and so on) show up on the card a moment later.
    setTimeout(refresh, 2500);
  });
}

function pad(n) { return (n < 10 ? '0' : '') + n; }

// Local time with UTC offset, e.g. 2026-11-02T20:06:00-05:00
function localIso(d) {
  var off = -d.getTimezoneOffset();
  var sign = off >= 0 ? '+' : '-';
  off = Math.abs(off);
  return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()) + 'T' +
    pad(d.getHours()) + ':' + pad(d.getMinutes()) + ':' + pad(d.getSeconds()) +
    sign + pad(Math.floor(off / 60)) + ':' + pad(off % 60);
}

// Saves a journal entry word for word as a calendar event at the time it was spoken.
function saveJournal(text, note) {
  var now = new Date();
  var end = new Date(now.getTime() + 5 * 60000);
  var title = text.length > 40 ? text.substring(0, 40) + '...' : text;
  ha('POST', '/api/services/calendar/create_event', {
    entity_id: settings.journal || DEFAULTS.journal,
    summary: 'Journal: ' + title,
    description: text,
    start_date_time: localIso(now),
    end_date_time: localIso(end)
  }, function (err) {
    if (err) {
      sendReply("Couldn't save to your journal: " + errorText(err) + '.\n\n' + text);
      return;
    }
    var words = text.split(/\s+/).length;
    sendReply('Saved to your journal (' + words + ' words):\n\n' +
      (text.length > 600 ? text.substring(0, 597) + '...' : text) + (note || ''));
  });
}

// What you said: a watch timer, a journal entry, or a message for Home Mind.
function handleSpoken(text, kind, note, streamed) {
  var r = voice.route(text, kind);
  if (r.timer) {
    var echo = text.length > 120 ? text.substring(0, 117) + '...' : text;
    var msg = { TimerOp: TIMER_OP[r.timer.op], Heard: echo };
    if (r.timer.op === 'start') {
      msg.TimerSecs = r.timer.secs;
      msg.TimerName = r.timer.name;
    } else if (r.timer.op === 'cancel') {
      msg.TimerName = r.timer.name;
    }
    send(msg);
    return;
  }
  if (r.journal != null) {
    status('Saving to your journal');
    saveJournal(r.journal, note);
    return;
  }
  if (streamed) {
    status('Heard: ' + text);
  }
  askHomeMind(r.ask, text, note);
}

function runAction(index) {
  var a = currentActions[index];
  if (!a || a.kind !== 'p') {
    status('That button changed, refreshing');
    refresh();
    return;
  }
  callService(a.domain, a.service, a.entity, function (err) {
    if (err) {
      status(errorText(err));
      return;
    }
    status(a.done || 'Done');
    setTimeout(refresh, 2500);
  });
}

// ---------- microphone stream ----------
// Firmware 4.43+ streams the watch mic here as 16 kHz, 16-bit mono PCM in
// 'audiostream' events. It's buffered and sent to Home Assistant's
// speech-to-text. Long recordings go in ~45 s pieces while you're still
// talking, so there's no length limit.

var SAMPLE_RATE = 16000;
var SEGMENT_BYTES = SAMPLE_RATE * 2 * 45;
var stream = null;
var pendingLevels = [];
var levelInFlight = false;

function chunkLevel(bytes) {
  var n = bytes.length >> 1;
  if (!n) {
    return 0;
  }
  var view = new DataView(bytes.buffer, bytes.byteOffset, n * 2);
  var sum = 0;
  for (var i = 0; i < n; i += 2) {
    var v = view.getInt16(i * 2, true);
    sum += v * v;
  }
  var rms = Math.sqrt(sum / Math.ceil(n / 2));
  if (rms < 1) {
    return 0;
  }
  var db = 20 * Math.log(rms / 32768) / Math.LN10;   // dBFS, about -90..0
  var level = Math.round((db + 60) * 100 / 50);       // -60 dB = 0, -10 dB = 100
  return level < 0 ? 0 : (level > 100 ? 100 : level);
}

function sendLevels() {
  if (levelInFlight || !pendingLevels.length || !stream || !stream.active) {
    return;
  }
  var batch = pendingLevels.splice(0, pendingLevels.length).slice(-4);
  levelInFlight = true;
  Pebble.sendAppMessage({ Levels: batch },
    function () { levelInFlight = false; sendLevels(); },
    function () { levelInFlight = false; });
}

function phoneCanStream() {
  var root = typeof globalThis !== 'undefined' ? globalThis :
    (typeof window !== 'undefined' ? window : null);
  return !!root && typeof root.signalAudioStream === 'function';
}

var KIND_NAMES = ['ask', 'remember', 'idea', 'journal', 'reminder', 'event', 'timer', 'think'];

function stamp(d) {
  return d.getFullYear() + pad(d.getMonth() + 1) + pad(d.getDate()) + '-' +
    pad(d.getHours()) + pad(d.getMinutes()) + pad(d.getSeconds());
}

function streamBegin(kind) {
  pendingLevels = [];
  stream = {
    kind: kind, active: true, ended: false, done: false, chunks: [], levels: [], bytes: 0,
    texts: [], seq: 0, pending: 0, error: null, totalBytes: 0, nChunks: 0, peak: 0, watchSecs: 0,
    name: stamp(new Date()) + '-' + (KIND_NAMES[kind] || 'voice')
  };
}

function streamCancel() {
  if (stream) {
    stream.active = false;
    stream.done = true;
  }
  stream = null;
}

function decodeBase64(text) {
  if (typeof atob !== 'function') {
    return null;
  }
  var bin = atob(text);
  var out = new Uint8Array(bin.length);
  for (var i = 0; i < bin.length; i++) {
    out[i] = bin.charCodeAt(i);
  }
  return out;
}

function onAudio(e) {
  if (!stream || !stream.active) {
    return;
  }
  var data = e && (e.data !== undefined ? e.data : (e.payload && e.payload.data));
  var bytes = null;
  if (typeof data === 'string') {
    bytes = decodeBase64(data);
  } else if (data && data.byteLength !== undefined) {
    bytes = new Uint8Array(data.slice(0));
  }
  if (!bytes || !bytes.length) {
    return;
  }
  stream.chunks.push(bytes);
  stream.bytes += bytes.length;
  stream.totalBytes += bytes.length;
  stream.nChunks++;
  var lvl = chunkLevel(bytes);
  if (lvl > stream.peak) {
    stream.peak = lvl;
  }
  stream.levels.push(lvl);
  pendingLevels.push(lvl);
  if (pendingLevels.length >= 2) {
    sendLevels();
  }
  if (stream.bytes >= SEGMENT_BYTES) {
    flushSegment(stream, true);
  }
}

// Split long recordings at the quietest 100 ms in the last ~6 s, so a word
// isn't cut in half between two pieces. The rest carries into the next piece.
function flushSegment(s, midStream) {
  if (!s.bytes) {
    return;
  }
  var cut = s.chunks.length;
  if (midStream && s.chunks.length > 80) {
    var best = cut - 1;
    var bestLevel = 101;
    for (var j = s.chunks.length - 60; j < s.chunks.length; j++) {
      if (s.levels[j] < bestLevel) {
        bestLevel = s.levels[j];
        best = j;
      }
    }
    cut = best + 1;
  }
  var take = s.chunks.slice(0, cut);
  var size = 0;
  for (var t = 0; t < take.length; t++) {
    size += take[t].length;
  }
  var pcm = new Uint8Array(size);
  var off = 0;
  for (var i = 0; i < take.length; i++) {
    pcm.set(take[i], off);
    off += take[i].length;
  }
  s.chunks = s.chunks.slice(cut);
  s.levels = s.levels.slice(cut);
  s.bytes -= size;
  var index = s.seq++;
  s.pending++;
  var partName = s.name + (midStream || index > 0 ? '-p' + (index + 1) : '');
  transcribe(pcm, partName, function (err, text) {
    s.pending--;
    if (err) {
      s.error = err;
    } else {
      s.texts[index] = text;
    }
    maybeFinish(s);
  });
}

var B64 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';
function toBase64(u8) {
  var out = [];
  var i;
  var n = u8.length;
  var chunk = '';
  for (i = 0; i + 2 < n; i += 3) {
    var v = (u8[i] << 16) | (u8[i + 1] << 8) | u8[i + 2];
    chunk += B64[(v >> 18) & 63] + B64[(v >> 12) & 63] + B64[(v >> 6) & 63] + B64[v & 63];
    if (chunk.length >= 8192) {
      out.push(chunk);
      chunk = '';
    }
  }
  if (i < n) {
    var a = u8[i];
    var b = i + 1 < n ? u8[i + 1] : 0;
    var w = (a << 16) | (b << 8);
    chunk += B64[(w >> 18) & 63] + B64[(w >> 12) & 63] + (i + 1 < n ? B64[(w >> 6) & 63] : '=') + '=';
  }
  out.push(chunk);
  return out.join('');
}

function wavHeader(dataLen) {
  var b = new ArrayBuffer(44);
  var v = new DataView(b);
  function str(o, s) { for (var i = 0; i < s.length; i++) { v.setUint8(o + i, s.charCodeAt(i)); } }
  str(0, 'RIFF'); v.setUint32(4, 36 + dataLen, true); str(8, 'WAVE');
  str(12, 'fmt '); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, SAMPLE_RATE, true); v.setUint32(28, SAMPLE_RATE * 2, true);
  v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  str(36, 'data'); v.setUint32(40, dataLen, true);
  return new Uint8Array(b);
}

function sttEntity() {
  return settings.stt || DEFAULTS.stt;
}

// Preferred path: the pebble_stt bridge in Home Assistant, which takes the
// audio as base64 text (the iPhone Pebble app mangles raw binary uploads).
// Without the bridge (404), HA's built-in /api/stt is used.
function transcribe(pcm, name, cb) {
  if (!settings.url || !settings.token) {
    cb('not set up');
    return;
  }
  var xhr = new XMLHttpRequest();
  xhr.open('POST', settings.url + '/api/pebble_stt', true);
  xhr.setRequestHeader('Authorization', 'Bearer ' + settings.token);
  xhr.setRequestHeader('Content-Type', 'application/json');
  xhr.timeout = 90000;
  xhr.onload = function () {
    var r = null;
    try {
      r = JSON.parse(xhr.responseText);
    } catch (e) {
      r = null;
    }
    if (xhr.status === 404 && !(r && r.detail)) {
      transcribeDirect(pcm, cb);
      return;
    }
    if (xhr.status >= 200 && xhr.status < 300 && r && r.result === 'success') {
      cb(null, String(r.text || '').trim());
      return;
    }
    cb((r && (r.detail || r.result)) || ('HTTP ' + xhr.status));
  };
  xhr.onerror = function () { cb("couldn't reach Home Assistant"); };
  xhr.ontimeout = function () { cb('speech-to-text took too long'); };
  xhr.send(JSON.stringify({ audio: toBase64(pcm), entity_id: sttEntity(), language: settings.sttLang || DEFAULTS.sttLang,
    name: name, save: true }));
}

function transcribeDirect(pcm, cb) {
  var wav = new Uint8Array(44 + pcm.length);
  wav.set(wavHeader(pcm.length), 0);
  wav.set(pcm, 44);
  var xhr = new XMLHttpRequest();
  xhr.open('POST', settings.url + '/api/stt/' + sttEntity(), true);
  xhr.setRequestHeader('Authorization', 'Bearer ' + settings.token);
  xhr.setRequestHeader('X-Speech-Content', 'format=wav; codec=pcm; sample_rate=' + SAMPLE_RATE +
    '; bit_rate=16; channel=1; language=' + (settings.sttLang || DEFAULTS.sttLang));
  xhr.timeout = 90000;
  xhr.onload = function () {
    if (xhr.status < 200 || xhr.status >= 300) {
      cb('HA ' + xhr.status + ': ' + String(xhr.responseText || '').substring(0, 80));
      return;
    }
    var r = null;
    try {
      r = JSON.parse(xhr.responseText);
    } catch (e) {
      cb('unreadable answer');
      return;
    }
    if (r.result && r.result !== 'success') {
      cb('speech-to-text error');
      return;
    }
    cb(null, String(r.text || '').trim());
  };
  xhr.onerror = function () { cb("couldn't reach Home Assistant"); };
  xhr.ontimeout = function () { cb('speech-to-text took too long'); };
  xhr.send(wav.buffer);
}

function streamEnd(watchSecs) {
  var s = stream;
  if (!s || !s.active) {
    return;
  }
  s.watchSecs = watchSecs || 0;
  s.active = false;
  s.ended = true;
  var secs = Math.round(s.totalBytes / (SAMPLE_RATE * 2));
  var parts = s.seq + (s.bytes > 0 ? 1 : 0);
  status('Writing down ' + secs + ' s' + (parts > 1 ? ' (' + parts + ' parts)' : '') + '...');
  flushSegment(s, false);
  maybeFinish(s);
}

function maybeFinish(s) {
  if (s.done || !s.ended || s.pending > 0) {
    return;
  }
  s.done = true;
  if (stream === s) {
    stream = null;
  }
  var text = s.texts.filter(function (t) { return t; }).join(' ').trim();
  if (!text) {
    sendReply(s.error ? 'Speech-to-text failed:\n' + s.error + '\n\nIt used ' + sttEntity() + '.' :
      "Didn't hear anything.\n\n(" + s.nChunks + ' audio pieces, loudest ' + s.peak + '/100)');
    return;
  }
  // How much of what you said actually arrived from the watch.
  var gotSecs = s.totalBytes / (SAMPLE_RATE * 2);
  var note = '';
  if (s.watchSecs >= 3 && gotSecs < s.watchSecs * 0.9) {
    note = '\n\n[Audio gap: got ' + Math.round(gotSecs) + ' of ' + s.watchSecs + ' s from the watch.]';
  }
  handleSpoken(text, s.kind, note, true);
}

try {
  Pebble.addEventListener('audiostream', onAudio);
  Pebble.addEventListener('audiostreamstart', function () {});
  Pebble.addEventListener('audiostreamstop', function () {});
} catch (e) {
  console.log('Mic stream events unavailable: ' + e);
}

// ---------- events ----------

Pebble.addEventListener('ready', function () {
  // Tell the watch whether this phone app can take a microphone stream.
  // Core's Pebble app has signalAudioStream from 1.16.0.1; older phone apps
  // drop the watch connection if asked, so the watch must not ask them.
  send({ Stream: phoneCanStream() ? 1 : 0 });
  refresh();
});

Pebble.addEventListener('appmessage', function (e) {
  var p = e.payload || {};
  var cmd = p.Cmd;
  var idx = typeof p.ActionId === 'number' ? p.ActionId : -1;
  var kind = typeof p.Kind === 'number' ? p.Kind : 0;
  if (cmd === CMD.refresh) {
    refresh();
  } else if (cmd === CMD.ask) {
    var a = idx >= 0 ? currentActions[idx] : null;
    var text = String(p.Text || '');
    if (a && a.kind === 'a') {
      askHomeMind(a.text, null);
      return;
    }
    if (a && a.kind === 'r') {
      kind = voice.KIND.remember;
    }
    if (!text) {
      sendReply('That question changed, try again.');
      refresh();
      return;
    }
    handleSpoken(text, kind);
  } else if (cmd === CMD.act) {
    runAction(idx);
  } else if (cmd === CMD.streamBegin) {
    streamBegin(kind);
  } else if (cmd === CMD.streamEnd) {
    streamEnd(parseInt(p.Text, 10) || 0);
  } else if (cmd === CMD.streamCancel) {
    streamCancel();
  } else if (cmd === CMD.reset) {
    conversationId = null;
  }
});

Pebble.addEventListener('showConfiguration', function () {
  Pebble.openURL(configPage.build(loadSettings()));
});

Pebble.addEventListener('webviewclosed', function (e) {
  if (!e || !e.response) {
    return;
  }
  var data;
  try {
    data = JSON.parse(decodeURIComponent(e.response));
  } catch (err) {
    return;
  }
  var s = loadSettings();
  s.url = String(data.url || '').replace(/\s+/g, '').replace(/\/+$/, '');
  if (data.forgetToken) {
    s.token = '';
  } else if (data.token) {
    s.token = String(data.token).trim();
  }
  s.agent = String(data.agent || DEFAULTS.agent).trim();
  s.person = String(data.person || DEFAULTS.person).trim();
  s.gps = !!data.gps;
  s.stt = String(data.stt || DEFAULTS.stt).trim();
  s.sttLang = String(data.sttLang || DEFAULTS.sttLang).trim();
  s.journal = String(data.journal || DEFAULTS.journal).trim();
  s.morning = data.morning || DEFAULTS.morning;
  s.day = data.day || DEFAULTS.day;
  s.evening = data.evening || DEFAULTS.evening;
  s.windMin = Math.max(0, Math.min(240, parseInt(data.windMin, 10) || DEFAULTS.windMin));
  saveSettings(s);
  settings = s;
  conversationId = null;

  if (!s.url || !s.token) {
    sendSetupCard('Not set up yet');
    return;
  }
  // Check the connection once so you know right away whether it worked.
  ha('GET', '/api/', null, function (err) {
    status(err ? errorText(err) : 'Connected to Home Assistant');
    refresh();
  });
});
