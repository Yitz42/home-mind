// What to do with something you said: run a watch timer, save a journal entry,
// or send it to Home Mind (worded so Home Mind's own commands pick it up).
// Plain functions so they can be tested in node.

var KIND = { ask: 0, remember: 1, idea: 2, journal: 3, reminder: 4, event: 5, timer: 6, think: 7 };

var ONES = {
  zero: 0, one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7, eight: 8, nine: 9, ten: 10,
  eleven: 11, twelve: 12, thirteen: 13, fourteen: 14, fifteen: 15, sixteen: 16, seventeen: 17,
  eighteen: 18, nineteen: 19
};
var TENS = { twenty: 20, thirty: 30, forty: 40, fifty: 50, sixty: 60, seventy: 70, eighty: 80, ninety: 90 };
var UNIT = '(hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)';

// "Twenty-five minutes" -> "25 minutes", "a minute" -> "1 minute".
function wordsToDigits(text) {
  var s = ' ' + String(text || '').toLowerCase().replace(/[‐-―-]/g, ' ') + ' ';
  s = s.replace(/\b(twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)\s+(one|two|three|four|five|six|seven|eight|nine)\b/g,
    function (m, t, o) { return String(TENS[t] + ONES[o]); });
  s = s.replace(/\b(twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)\b/g, function (m, t) { return String(TENS[t]); });
  s = s.replace(/\b(zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen)\b/g,
    function (m, o) { return String(ONES[o]); });
  s = s.replace(/\b(half\s+)?an?\s+(hour|minute|second)\b/g, function (m, half, u) { return half ? m : '1 ' + u; });
  return s.replace(/\s+/g, ' ');
}

function unitSecs(u) {
  u = u.charAt(0);
  return u === 'h' ? 3600 : (u === 'm' ? 60 : 1);
}

// Total seconds and the text with the length taken out, or null.
function findDuration(text) {
  var s = wordsToDigits(text);
  var total = 0;
  var found = false;
  function take(rx, fn) {
    s = s.replace(rx, function () {
      found = true;
      total += fn.apply(null, arguments);
      return ' ';
    });
  }
  take(/\bhalf an? (hour|minute)\b/g, function (m, u) { return u === 'hour' ? 1800 : 30; });
  take(new RegExp('\\b(\\d+(?:\\.\\d+)?) and a half ' + UNIT + '\\b', 'g'),
    function (m, n, u) { return (parseFloat(n) + 0.5) * unitSecs(u); });
  take(new RegExp('\\b(\\d+(?:\\.\\d+)?)\\s*' + UNIT + '\\b\\.?(?: and a half\\b)?', 'g'),
    function (m, n, u) { return (parseFloat(n) + (/and a half/.test(m) ? 0.5 : 0)) * unitSecs(u); });
  if (!found || total <= 0 || total > 86400) {
    return null;
  }
  return { secs: Math.round(total), rest: s };
}

var FILLER = /\b(hey|ok|okay|please|can you|could you|would you|will you|set|start|make|create|put|add|give me|i need|i want|a|an|the|my|me|timer|for|of|on|called|named|and|to|up|with|just|new|minutes?|mins?|hours?|seconds?)\b/g;

function timerName(rest) {
  var n = String(rest || '').replace(FILLER, ' ').replace(/[^a-z0-9' ]+/g, ' ').replace(/\s+/g, ' ').trim();
  if (!n) {
    return 'Timer';
  }
  n = n.charAt(0).toUpperCase() + n.slice(1);
  return n.length > 23 ? n.substring(0, 23).trim() : n;
}

var CANCEL = /\b(cancel|stop|delete|clear|remove|kill|end)\b/;
var STATUS = /\b(how (much|long)|time left|left on|remaining)\b/;

// For a timer request: { op: 'start', secs, name } | { op: 'cancel', name } | { op: 'status' }.
function timerCommand(text, forced) {
  var t = String(text || '').toLowerCase();
  var hasTimer = /\btimers?\b/.test(t);
  if (!hasTimer && !forced) {
    return null;
  }
  if (CANCEL.test(t)) {
    var name = /\ball\b/.test(t) ? 'all' : timerName(t.replace(CANCEL, ' ').replace(/\btimers\b/g, ' '));
    return { op: 'cancel', name: name === 'Timer' ? '' : name };
  }
  if (STATUS.test(t)) {
    return { op: 'status' };
  }
  var d = findDuration(t);
  if (!d) {
    return forced ? { op: 'start', secs: 0, name: '' } : null;
  }
  return { op: 'start', secs: d.secs, name: timerName(d.rest) };
}

// "Remind me in 10 minutes to check the oven" -> a watch timer named "Check the oven".
// Reminders at a clock time or on a day go to Home Mind instead.
function remindIn(text) {
  var t = String(text || '').toLowerCase().replace(/[.!?]+$/, '');
  var m = /^(?:hey |ok |okay |please )*(?:remind me|tell me|ping me|buzz me)\s+(?:in|after)\s+(.+?)\s+(?:to|that|about)\s+(.+)$/.exec(t) ||
    /^(?:in|after)\s+(.+?)\s*,?\s+(?:remind me|tell me|ping me|buzz me)\s+(?:to|that|about)\s+(.+)$/.exec(t);
  if (!m) {
    return null;
  }
  var d = findDuration(m[1]);
  if (!d || d.rest.replace(/\s+/g, '') !== '') {
    return null;
  }
  return { op: 'start', secs: d.secs, name: timerName(m[2].replace(/^(i |to )/, '')) };
}

function startsWith(rx, text) {
  return rx.test(String(text || '').trim().toLowerCase());
}

// Returns { timer } | { journal: text } | { ask: text } for what was said in a voice mode.
function route(text, kind) {
  var t = String(text || '').trim();
  if (kind === KIND.journal) {
    return { journal: t };
  }
  if (kind === KIND.timer) {
    return { timer: timerCommand(t, true) };
  }
  if (kind === KIND.ask || kind === KIND.reminder) {
    var r = remindIn(t);
    if (r) {
      return { timer: r };
    }
  }
  if (kind === KIND.ask) {
    var c = timerCommand(t, false);
    if (c) {
      return { timer: c };
    }
    return { ask: t };
  }
  if (kind === KIND.reminder) {
    return { ask: startsWith(/^(remind|add|create|set)\b/, t) ? t : 'Remind me to ' + t.replace(/^to\s+/i, '') };
  }
  if (kind === KIND.event) {
    return { ask: startsWith(/^(add|schedule|book|put|create)\b/, t) ? t : 'Schedule ' + t };
  }
  if (kind === KIND.remember) {
    return { ask: startsWith(/^remember\b/, t) ? t : 'Remember: ' + t };
  }
  if (kind === KIND.think) {
    // Home Mind answers "let me get back to you" and sends a bigger model's answer to the phone
    return { ask: startsWith(/^(think about (it|this)|take your time)\b/, t) ? t : 'Think about it: ' + t };
  }
  if (kind === KIND.idea) {
    return { ask: startsWith(/^(\w+\s+){0,3}idea\b/, t) ? t : 'Idea: ' + t };
  }
  return { ask: t };
}

module.exports = { KIND: KIND, route: route, timerCommand: timerCommand, remindIn: remindIn, findDuration: findDuration };
