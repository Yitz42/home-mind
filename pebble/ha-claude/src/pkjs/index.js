// Phone-side half of HA Claude. Runs inside the Pebble phone app and talks to
// Home Assistant over plain HTTPS (REST API), so it works on iPhone too.
var DEFAULTS = require('./config');

var CMD_ASK = 1;
var CMD_LIST = 2;
var CMD_RESET = 3;
var CMD_NOTE_START = 4;
var CMD_NOTE_CHUNK = 5;
var CMD_NOTE_SEND = 6;
var CMD_STREAM_BEGIN = 7;
var CMD_STREAM_END = 8;
var CMD_STREAM_CANCEL = 9;

// Voice kinds (watch sends these as LIST with the stream commands)
var KIND_ASK = 0, KIND_IDEA = 1, KIND_NOTE = 2, KIND_JOURNAL = 3;

// Long note pieces are kept here (and in localStorage as a safety copy) until sent.
var notePieces = [];
var noteTarget = 0;   // 0 = send to Jeeves, 1 = save to Mind Journal

function saveDraft() {
  try { localStorage.setItem('noteDraft', JSON.stringify(notePieces)); } catch (e) {}
}

var LISTS = [
  { id: 'todo.ideas_projects', name: 'Projects' },
  { id: 'todo.ideas_book_and_framework', name: 'Book & Framework' },
  { id: 'todo.ideas_random', name: 'Random' }
];

var MAX_BYTES = 1800;        // watch inbox is 2048 bytes; leave room for dictionary overhead
var conversationId = null;   // keeps follow-up questions in the same chat

// ------------------------------------------------------------------ settings

function getSetting(key) {
  var v = null;
  try { v = localStorage.getItem(key); } catch (e) {}
  return v ? v : DEFAULTS[key];
}

function setSetting(key, value) {
  try { localStorage.setItem(key, value); } catch (e) {}
}

function baseUrl() {
  return String(getSetting('haUrl') || '').trim().replace(/\/+$/, '');
}

// ------------------------------------------------------------------ helpers

// Byte length of a string once encoded as UTF-8 (what the watch buffer counts).
function utf8Len(str) {
  var n = 0;
  for (var i = 0; i < str.length; i++) {
    var c = str.charCodeAt(i);
    if (c < 0x80) n += 1;
    else if (c < 0x800) n += 2;
    else if (c >= 0xD800 && c <= 0xDBFF) { n += 4; i++; }  // surrogate pair
    else n += 3;
  }
  return n;
}

// Cut a string so its UTF-8 form fits in maxBytes (adding "..." if cut).
function fitBytes(str, maxBytes) {
  if (utf8Len(str) <= maxBytes) return str;
  var lo = 0, hi = str.length;
  while (lo < hi) {               // longest prefix that fits
    var mid = (lo + hi + 1) >> 1;
    if (utf8Len(str.substring(0, mid)) <= maxBytes - 3) lo = mid; else hi = mid - 1;
  }
  return str.substring(0, lo) + '...';
}

// Plain ASCII punctuation is smaller on the wire and always in the watch font.
function asciiPunct(str) {
  return str.replace(/[\u2018\u2019]/g, "'").replace(/[\u201C\u201D]/g, '"')
            .replace(/[\u2013\u2014]/g, '-').replace(/\u2026/g, '...');
}

function sendToWatch(text, isStatus, maxBytes) {
  var key = isStatus ? 'STATUS' : 'TEXT';
  var limit = maxBytes || MAX_BYTES;
  var body = fitBytes(asciiPunct(String(text || '')), limit);
  var msg = {};
  msg[key] = body;
  Pebble.sendAppMessage(msg, function () {}, function (e) {
    console.log('sendAppMessage failed (' + utf8Len(body) + ' bytes): ' + JSON.stringify(e));
    // A real reply must get through: retry once at half the size.
    if (!isStatus && limit > 400) sendToWatch(text, false, limit >> 1);
  });
}

function sendStatus(text) { sendToWatch(text, true, 200); }

function haRequest(method, path, body, onSuccess) {
  var url = baseUrl();
  var token = getSetting('token');
  if (!url || !token) {
    sendToWatch('Not set up yet. In the Pebble phone app, open HA Claude settings and enter your Home Assistant URL and token.');
    return;
  }

  var xhr = new XMLHttpRequest();
  xhr.open(method, url + path, true);
  xhr.setRequestHeader('Authorization', 'Bearer ' + token);
  xhr.setRequestHeader('Content-Type', 'application/json');
  xhr.timeout = 45000;

  xhr.onload = function () {
    if (xhr.status >= 200 && xhr.status < 300) {
      var data;
      try { data = JSON.parse(xhr.responseText); } catch (e) {
        sendToWatch('Home Assistant sent a response I could not read.');
        return;
      }
      onSuccess(data);
    } else if (xhr.status === 401) {
      sendToWatch('Home Assistant rejected the token (401). Check the token in settings.');
    } else {
      sendToWatch('Home Assistant error ' + xhr.status + '.');
    }
  };
  xhr.onerror = function () {
    sendToWatch('Could not reach Home Assistant. Check the URL and your phone\'s connection.');
  };
  xhr.ontimeout = function () {
    sendToWatch('Home Assistant took too long to answer. Try again.');
  };

  xhr.send(body ? JSON.stringify(body) : null);
}

// ------------------------------------------------------------------ actions

function ask(text, heard, note) {
  var body = { text: text, language: 'en', agent_id: getSetting('agentId') };
  if (conversationId) body.conversation_id = conversationId;

  haRequest('POST', '/api/conversation/process', body, function (r) {
    if (r.conversation_id) conversationId = r.conversation_id;
    var speech = r.response && r.response.speech && r.response.speech.plain &&
                 r.response.speech.plain.speech;
    var reply = speech || 'Done.';
    // Echo only the start of what was heard, so the reply always fits.
    var echo = heard && heard.length > 140 ? heard.substring(0, 137) + '...' : heard;
    sendToWatch((echo ? '"' + echo + '"\n\n' + reply : reply) + (note || ''));
  });
}

function showList(index) {
  var list = LISTS[index];
  if (!list) return;
  haRequest('POST', '/api/services/todo/get_items?return_response',
    { entity_id: list.id, status: ['needs_action'] },
    function (r) {
      var res = r.service_response && r.service_response[list.id];
      var items = (res && res.items) || [];
      if (!items.length) {
        sendToWatch(list.name + '\n\nNo ideas here yet.');
        return;
      }
      var lines = items.map(function (i) { return '- ' + i.summary; });
      sendToWatch(list.name + ' (' + items.length + ')\n\n' + lines.join('\n'));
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

// Saves the entry word-for-word as a calendar event at the time it was spoken.
function saveJournal(text, note) {
  var now = new Date();
  var end = new Date(now.getTime() + 5 * 60000);
  var title = text.length > 40 ? text.substring(0, 40) + '...' : text;
  haRequest('POST', '/api/services/calendar/create_event', {
    entity_id: getSetting('journalCalendar'),
    summary: 'Journal: ' + title,
    description: text,
    start_date_time: localIso(now),
    end_date_time: localIso(end)
  }, function () {
    var words = text.split(/\s+/).length;
    sendToWatch('Saved to your Mind Journal (' + words + ' words):\n\n' +
                (text.length > 600 ? text.substring(0, 597) + '...' : text) + (note || ''));
  });
}

// ------------------------------------------------------------------ microphone stream
// Firmware 4.43+ streams the watch mic here as 16 kHz, 16-bit mono PCM in
// 'audiostream' events. We buffer it and send it to Home Assistant's
// speech-to-text (REST: POST /api/stt/<entity>). Long recordings are sent in
// ~45 s segments while you are still talking, so there is no length limit.

var SAMPLE_RATE = 16000;
var SEGMENT_BYTES = SAMPLE_RATE * 2 * 45;
var stream = null;

// Mic level meter: one level (0-100) per 100 ms chunk, sent to the watch in
// small batches, never more than one message in flight.
var pendingLevels = [];
var levelInFlight = false;

function chunkLevel(bytes) {
  var n = bytes.length >> 1;
  if (!n) return 0;
  var view = new DataView(bytes.buffer, bytes.byteOffset, n * 2);
  var sum = 0;
  for (var i = 0; i < n; i += 2) {           // every other sample is plenty
    var v = view.getInt16(i * 2, true);
    sum += v * v;
  }
  var rms = Math.sqrt(sum / Math.ceil(n / 2));
  if (rms < 1) return 0;
  var db = 20 * Math.log(rms / 32768) / Math.LN10;   // dBFS, about -90..0
  var level = Math.round((db + 60) * 100 / 50);       // -60 dB = 0, -10 dB = 100
  return level < 0 ? 0 : (level > 100 ? 100 : level);
}

function chunkLevelBE(bytes) {
  var n = bytes.length >> 1;
  if (!n) return 0;
  var view = new DataView(bytes.buffer, bytes.byteOffset, n * 2);
  var sum = 0;
  for (var i = 0; i < n; i += 2) { var v = view.getInt16(i * 2, false); sum += v * v; }
  var rms = Math.sqrt(sum / Math.ceil(n / 2));
  if (rms < 1) return 0;
  var level = Math.round((20 * Math.log(rms / 32768) / Math.LN10 + 60) * 2);
  return level < 0 ? 0 : (level > 100 ? 100 : level);
}

function sendLevels() {
  if (levelInFlight || !pendingLevels.length || !stream || !stream.active) return;
  var batch = pendingLevels.splice(0, pendingLevels.length).slice(-4);
  levelInFlight = true;
  Pebble.sendAppMessage({ LEVELS: batch },
    function () { levelInFlight = false; sendLevels(); },
    function () { levelInFlight = false; });
}

function phoneCanStream() {
  var root = typeof globalThis !== 'undefined' ? globalThis :
    (typeof window !== 'undefined' ? window : null);
  return !!root && typeof root.signalAudioStream === 'function';
}

var KIND_NAMES = ['ask', 'idea', 'note', 'journal'];

function stamp(d) {
  return d.getFullYear() + pad(d.getMonth() + 1) + pad(d.getDate()) + '-' +
         pad(d.getHours()) + pad(d.getMinutes()) + pad(d.getSeconds());
}

function streamBegin(kind) {
  pendingLevels = [];
  stream = { kind: kind, active: true, ended: false, done: false,
             chunks: [], bytes: 0, texts: [], seq: 0, pending: 0, error: null,
             // diagnostics
             nChunks: 0, totalBytes: 0, sumLE: 0, sumBE: 0, variant: null,
             levels: [], watchSecs: 0,
             name: stamp(new Date()) + '-' + (KIND_NAMES[kind] || 'voice'), dataType: 'none', peak: 0, rate: null, sentBytes: 0 };
}

function streamCancel() {
  if (stream) { stream.active = false; stream.done = true; }
  stream = null;
}

function decodeBase64(text) {
  if (typeof atob !== 'function') return null;
  var bin = atob(text);
  var out = new Uint8Array(bin.length);
  for (var i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

function onAudio(e) {
  if (!stream || !stream.active) return;
  var data = e && (e.data !== undefined ? e.data : (e.payload && e.payload.data));
  stream.dataType = data === null ? 'null' : (typeof data === 'string' ? 'string' :
    (data && data.constructor ? data.constructor.name : typeof data));
  var bytes = null;
  if (typeof data === 'string') bytes = decodeBase64(data);
  else if (data && data.byteLength !== undefined) bytes = new Uint8Array(data.slice(0));
  if (!bytes || !bytes.length) return;
  stream.chunks.push(bytes);
  stream.bytes += bytes.length;
  stream.nChunks++;
  stream.totalBytes += bytes.length;
  var lvl = chunkLevel(bytes);
  stream.sumLE += lvl;
  stream.sumBE += chunkLevelBE(bytes);
  if (lvl > stream.peak) stream.peak = lvl;
  stream.levels.push(lvl);
  pendingLevels.push(lvl);
  if (pendingLevels.length >= 2) sendLevels();
  if (stream.bytes >= SEGMENT_BYTES) flushSegment(stream, true);
}

function wavHeader(dataLen) {
  var b = new ArrayBuffer(44), v = new DataView(b);
  function str(o, s) { for (var i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); }
  str(0, 'RIFF'); v.setUint32(4, 36 + dataLen, true); str(8, 'WAVE');
  str(12, 'fmt '); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, SAMPLE_RATE, true); v.setUint32(28, SAMPLE_RATE * 2, true);
  v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  str(36, 'data'); v.setUint32(40, dataLen, true);
  return new Uint8Array(b);
}

// Split long recordings at the quietest 100 ms in the last ~6 s, so a word
// isn't cut in half between two pieces. The rest carries into the next piece.
function flushSegment(s, midStream) {
  if (!s.bytes) return;
  var cut = s.chunks.length;
  if (midStream && s.chunks.length > 80) {
    var best = cut - 1, bestLevel = 101;
    for (var j = s.chunks.length - 60; j < s.chunks.length; j++) {
      if (s.levels[j] < bestLevel) { bestLevel = s.levels[j]; best = j; }
    }
    cut = best + 1;
  }
  var take = s.chunks.slice(0, cut);
  var size = 0;
  for (var t = 0; t < take.length; t++) size += take[t].length;
  var pcm = new Uint8Array(size);
  var off = 0;
  for (var i = 0; i < take.length; i++) { pcm.set(take[i], off); off += take[i].length; }
  s.chunks = s.chunks.slice(cut);
  s.levels = s.levels.slice(cut);
  s.bytes -= size;
  var index = s.seq++;
  s.pending++;
  s.sentBytes += pcm.length;
  var partName = s.name + (midStream || index > 0 ? '-p' + (index + 1) : '');
  transcribe(pcm, s, partName, function (err, text) {
    s.pending--;
    if (err) s.error = err;
    else s.texts[index] = text;
    maybeFinish(s);
  });
}

// Ways of uploading the audio. The first one that Home Assistant accepts is
// remembered and tried first next time.
//  raw-ab:  raw PCM, sent as ArrayBuffer      (what HA's own pipeline uses)
//  raw-u8:  raw PCM, sent as Uint8Array       (in case the phone's XHR only handles typed arrays)
//  wav-ab:  WAV header + PCM, as ArrayBuffer
//  swap-ab: raw PCM with the byte order swapped (in case it arrives big-endian)
var VARIANTS = ['raw-ab', 'raw-u8', 'wav-ab', 'wav-u8', 'swap-ab'];

function variantOrder() {
  var best = getSetting('sttVariant');
  var order = VARIANTS.slice();
  if (best && order.indexOf(best) > 0) { order.splice(order.indexOf(best), 1); order.unshift(best); }
  return order;
}

function buildBody(pcm, variant) {
  if (variant === 'wav-ab' || variant === 'wav-u8') {
    var wav = new Uint8Array(44 + pcm.length);
    wav.set(wavHeader(pcm.length), 0);
    wav.set(pcm, 44);
    return variant === 'wav-u8' ? wav : wav.buffer;
  }
  if (variant === 'swap-ab') {
    var sw = new Uint8Array(pcm.length);
    for (var i = 0; i + 1 < pcm.length; i += 2) { sw[i] = pcm[i + 1]; sw[i + 1] = pcm[i]; }
    return sw.buffer;
  }
  if (variant === 'raw-u8') return pcm;
  return pcm.buffer.slice(pcm.byteOffset, pcm.byteOffset + pcm.length);
}

var B64 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';
function toBase64(u8) {
  var out = [], i, n = u8.length, chunk = '';
  for (i = 0; i + 2 < n; i += 3) {
    var v = (u8[i] << 16) | (u8[i + 1] << 8) | u8[i + 2];
    chunk += B64[(v >> 18) & 63] + B64[(v >> 12) & 63] + B64[(v >> 6) & 63] + B64[v & 63];
    if (chunk.length >= 8192) { out.push(chunk); chunk = ''; }
  }
  if (i < n) {
    var a = u8[i], b = i + 1 < n ? u8[i + 1] : 0;
    var w = (a << 16) | (b << 8);
    chunk += B64[(w >> 18) & 63] + B64[(w >> 12) & 63] +
             (i + 1 < n ? B64[(w >> 6) & 63] : '=') + '=';
  }
  out.push(chunk);
  return out.join('');
}

// Preferred path: the pebble_stt bridge in Home Assistant, which takes the
// audio as base64 text (the iPhone Pebble app mangles raw binary uploads).
// If the bridge isn't installed (404), fall back to HA's built-in /api/stt.
function transcribe(pcm, s, name, cb) {
  var url = baseUrl();
  var token = getSetting('token');
  if (!url || !token) { cb('not set up'); return; }
  var xhr = new XMLHttpRequest();
  xhr.open('POST', url + '/api/pebble_stt', true);
  xhr.setRequestHeader('Authorization', 'Bearer ' + token);
  xhr.setRequestHeader('Content-Type', 'application/json');
  xhr.timeout = 60000;
  xhr.onload = function () {
    var r = null;
    try { r = JSON.parse(xhr.responseText); } catch (e) {}
    if (xhr.status === 404 && !(r && r.detail)) {   // bridge not installed
      transcribeDirect(pcm, s, cb);
      return;
    }
    if (s && r) { s.bridgeBytes = r.received_bytes; s.bridgeLevel = r.level_dbfs; }
    if (xhr.status >= 200 && xhr.status < 300 && r && r.result === 'success' && r.text) {
      if (s) s.variant = 'bridge';
      cb(null, String(r.text).trim());
      return;
    }
    cb('bridge: ' + ((r && (r.detail || r.result)) || ('HTTP ' + xhr.status)) +
       (r && r.received_bytes !== undefined ? ' (HA got ' + Math.round(r.received_bytes / 1024) +
        ' KB, ' + r.level_dbfs + ' dBFS)' : ''));
  };
  xhr.onerror = function () { cb('could not reach Home Assistant'); };
  xhr.ontimeout = function () { cb('speech-to-text timed out'); };
  xhr.send(JSON.stringify({ audio: toBase64(pcm), entity_id: getSetting('sttEntity'),
                            language: getSetting('sttLanguage'), name: name, save: true }));
}

function transcribeDirect(pcm, s, cb) {
  var order = variantOrder();
  var tried = [];
  function attempt(k) {
    if (k >= order.length) { cb('all upload formats failed (' + tried.join(', ') + ')'); return; }
    var variant = order[k];
    sttRequest(buildBody(pcm, variant), variant === 'wav-ab' ? 'wav' : 'wav', function (err, text) {
      if (!err && text) {
        if (getSetting('sttVariant') !== variant) setSetting('sttVariant', variant);
        if (s) s.variant = variant;
        cb(null, text);
        return;
      }
      tried.push(variant + ': ' + (err || 'empty'));
      // Network/auth problems won't be fixed by another format.
      if (err && /^(HA 40[13]|could not reach|not set up)/.test(err)) { cb(err); return; }
      attempt(k + 1);
    });
  }
  attempt(0);
}

function sttRequest(body, format, cb) {
  var url = baseUrl();
  var token = getSetting('token');
  if (!url || !token) { cb('not set up'); return; }
  var xhr = new XMLHttpRequest();
  xhr.open('POST', url + '/api/stt/' + getSetting('sttEntity'), true);
  xhr.setRequestHeader('Authorization', 'Bearer ' + token);
  xhr.setRequestHeader('X-Speech-Content', 'format=' + format + '; codec=pcm; sample_rate=' +
    SAMPLE_RATE + '; bit_rate=16; channel=1; language=' + getSetting('sttLanguage'));
  xhr.timeout = 60000;
  xhr.onload = function () {
    var raw = String(xhr.responseText || '').substring(0, 80);
    if (xhr.status < 200 || xhr.status >= 300) { cb('HA ' + xhr.status + ': ' + raw); return; }
    var r;
    try { r = JSON.parse(xhr.responseText); } catch (e) { cb('bad response'); return; }
    if (r.result && r.result !== 'success') { cb('HA error'); return; }
    cb(null, String(r.text || '').trim());
  };
  xhr.onerror = function () { cb('could not reach Home Assistant'); };
  xhr.ontimeout = function () { cb('speech-to-text timed out'); };
  xhr.send(body);
}

function streamEnd(watchSecs) {
  var s = stream;
  if (!s || !s.active) return;
  s.watchSecs = watchSecs || 0;
  s.active = false;
  s.ended = true;
  var secs = Math.round((s.totalBytes) / (SAMPLE_RATE * 2));
  var parts = s.seq + (s.bytes > 0 ? 1 : 0);
  sendStatus('Transcribing ' + secs + ' s of audio' + (parts > 1 ? ' (' + parts + ' parts)' : '') + '...');
  flushSegment(s);
  maybeFinish(s);
}

function maybeFinish(s) {
  if (s.done || !s.ended || s.pending > 0) return;
  s.done = true;
  if (stream === s) stream = null;
  var text = s.texts.filter(function (t) { return t; }).join(' ').trim();
  if (!text) {
    var diag = '\n\nAudio: ' + s.nChunks + ' chunks, ' + Math.round(s.totalBytes / 1024) + ' KB, ' +
      s.dataType + ', peak ' + s.peak + '/100' + (s.rate ? ', ' + s.rate + ' Hz' : '') +
      '\nAvg level LE/BE: ' + Math.round(s.sumLE / Math.max(1, s.nChunks)) + '/' +
      Math.round(s.sumBE / Math.max(1, s.nChunks)) +
      '\nUploaded: ' + Math.round(s.sentBytes / 1024) + ' KB';
    sendToWatch((s.error ? 'Speech-to-text failed.\n' + s.error : "Didn't hear anything.") + diag);
    return;
  }
  // How much of what you said actually arrived from the watch.
  var gotSecs = s.totalBytes / (SAMPLE_RATE * 2);
  var lossNote = '';
  if (s.watchSecs >= 3 && gotSecs < s.watchSecs * 0.9) {
    lossNote = '\n\n[Audio gap: got ' + Math.round(gotSecs) + ' of ' + s.watchSecs +
               ' s from the watch. Recording saved as ' + s.name + ']';
  }
  s.lossNote = lossNote;
  sendStatus(s.kind === KIND_JOURNAL ? 'Saving to your journal...' : 'Heard you. Thinking...');
  if (s.kind === KIND_JOURNAL) saveJournal(text, lossNote);
  else if (s.kind === KIND_IDEA) ask('idea: ' + text, text, lossNote);
  else ask(text, text, lossNote);
}

try {
  Pebble.addEventListener('audiostream', onAudio);
  Pebble.addEventListener('audiostreamstart', function (e) {
    var rate = e && (e.sampleRate || (e.payload && e.payload.sampleRate));
    if (stream && rate) stream.rate = rate;
    console.log('audiostreamstart ' + JSON.stringify(e && (e.payload || e)));
  });
  Pebble.addEventListener('audiostreamstop', function () {});
} catch (e) {
  console.log('Mic stream events unavailable: ' + e);
}

// ------------------------------------------------------------------ events

Pebble.addEventListener('ready', function () {
  console.log('HA Claude JS ready');
  // Tell the watch whether this phone app can take a microphone stream.
  // Core's Pebble app defines signalAudioStream from 1.16.0.1; older phone
  // apps drop the watch connection if asked, so the watch must not ask them.
  Pebble.sendAppMessage({ STREAM: phoneCanStream() ? 1 : 0 });
});

Pebble.addEventListener('appmessage', function (e) {
  var p = e.payload || {};
  var cmd = p.CMD;
  if (cmd === CMD_ASK) {
    ask(p.TEXT || '');
  } else if (cmd === CMD_LIST) {
    showList(p.LIST || 0);
  } else if (cmd === CMD_RESET) {
    conversationId = null;
  } else if (cmd === CMD_STREAM_BEGIN) {
    streamBegin(p.LIST || 0);
  } else if (cmd === CMD_STREAM_END) {
    streamEnd(parseInt(p.TEXT, 10) || 0);
  } else if (cmd === CMD_STREAM_CANCEL) {
    streamCancel();
  } else if (cmd === CMD_NOTE_START) {
    notePieces = [];
    noteTarget = p.LIST || 0;
    saveDraft();
  } else if (cmd === CMD_NOTE_CHUNK) {
    if (p.TEXT) notePieces.push(p.TEXT);
    saveDraft();
  } else if (cmd === CMD_NOTE_SEND) {
    var full = notePieces.join(' ').trim();
    notePieces = [];
    saveDraft();
    if (!full) sendToWatch('The note was empty.');
    else if ((p.LIST || noteTarget) === 1) saveJournal(full);
    else ask(full);
  }
});

// ------------------------------------------------------------------ settings page

function escapeHtml(s) {
  return String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

function settingsPage() {
  var hasToken = !!getSetting('token');
  return '<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">' +
    '<style>body{font-family:-apple-system,sans-serif;padding:16px;background:#111;color:#eee}' +
    'label{display:block;margin-top:16px;font-weight:600}' +
    'input{width:100%;box-sizing:border-box;padding:10px;margin-top:6px;font-size:16px;border-radius:8px;border:1px solid #555;background:#222;color:#eee}' +
    'button{margin-top:24px;width:100%;padding:14px;font-size:17px;border:0;border-radius:8px;background:#2a6df4;color:#fff}' +
    'p{color:#aaa;font-size:13px}</style></head><body>' +
    '<h2>HA Claude settings</h2>' +
    '<label>Home Assistant URL</label><input id="url" value="' + escapeHtml(getSetting('haUrl')) + '">' +
    '<label>Long-lived access token</label><input id="token" type="password" placeholder="' +
      (hasToken ? 'Saved (leave blank to keep)' : 'Paste token') + '">' +
    '<p>Create one in Home Assistant: Profile &rarr; Security &rarr; Long-lived access tokens.</p>' +
    '<label>Conversation agent</label><input id="agent" value="' + escapeHtml(getSetting('agentId')) + '">' +
    '<button onclick="save()">Save</button>' +
    '<script>function save(){var d={haUrl:document.getElementById("url").value.trim(),' +
    'token:document.getElementById("token").value.trim(),agentId:document.getElementById("agent").value.trim()};' +
    'document.location="pebblejs://close#"+encodeURIComponent(JSON.stringify(d));}</script>' +
    '</body></html>';
}

Pebble.addEventListener('showConfiguration', function () {
  Pebble.openURL('data:text/html,' + encodeURIComponent(settingsPage()));
});

Pebble.addEventListener('webviewclosed', function (e) {
  if (!e || !e.response) return;
  var d;
  try { d = JSON.parse(decodeURIComponent(e.response)); } catch (err) {
    try { d = JSON.parse(e.response); } catch (err2) {
      console.log('Bad settings response');
      return;
    }
  }
  if (d.haUrl) setSetting('haUrl', d.haUrl);
  if (d.token) setSetting('token', d.token);
  if (d.agentId) setSetting('agentId', d.agentId);
  conversationId = null;
});
