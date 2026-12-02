// The settings page, built on the phone as a data: URL so nothing is loaded from the internet.
// The saved token is never put into the page: leave the box empty to keep it.

function esc(v) {
  return String(v == null ? '' : v)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function text(id, label, value, hint) {
  return '<label>' + label + '<input id="' + id + '" type="text" autocapitalize="off" autocorrect="off" value="' +
    esc(value) + '">' + (hint ? '<div class="hint">' + hint + '</div>' : '') + '</label>';
}

function build(s) {
  var hasToken = !!s.token;
  var html = '<!DOCTYPE html><html><head><meta charset="utf-8">' +
    '<meta name="viewport" content="width=device-width,initial-scale=1">' +
    '<title>Home Mind</title><style>' +
    'body{font-family:-apple-system,Helvetica,sans-serif;margin:0;padding:16px;background:#f2f2f7;color:#111}' +
    'h1{font-size:22px;margin:4px 0 12px}h2{font-size:13px;text-transform:uppercase;color:#666;margin:20px 0 6px}' +
    '.card{background:#fff;border-radius:10px;padding:4px 12px}' +
    'label{display:block;padding:10px 0;border-bottom:1px solid #eee;font-size:15px}label:last-child{border-bottom:0}' +
    'input[type=text],input[type=password],input[type=url],input[type=time],input[type=number]{display:block;width:100%;box-sizing:border-box;margin-top:6px;padding:9px;font-size:16px;border:1px solid #ccc;border-radius:7px}' +
    '.row{display:flex;align-items:center;justify-content:space-between}.hint{font-size:12px;color:#777;margin-top:4px}' +
    'button{width:100%;margin-top:20px;padding:13px;font-size:17px;border:0;border-radius:10px;background:#0a5cc2;color:#fff}' +
    '</style></head><body>' +
    '<h1>Home Mind</h1>' +

    '<h2>Home Assistant</h2><div class="card">' +
    '<label>Address<input id="url" type="url" autocapitalize="off" autocorrect="off" placeholder="https://xxxx.ui.nabu.casa" value="' + esc(s.url) + '">' +
    '<div class="hint">Use the address that works away from home, like your Nabu Casa link.</div></label>' +
    '<label>Long-lived access token<input id="token" type="password" autocapitalize="off" autocorrect="off" placeholder="' +
    (hasToken ? 'Saved. Leave empty to keep it' : 'Paste the token here') + '" value="">' +
    '<div class="hint">Kept on this phone only. Sent only to your Home Assistant.</div></label>' +
    (hasToken ? '<label class="row">Forget the saved token<input id="forget" type="checkbox"></label>' : '') +
    text('agent', 'Conversation agent', s.agent) +
    text('person', 'Person', s.person, 'Used for home or away when the phone can\'t give a location.') +
    '<label class="row">Use this phone\'s location<input id="gps" type="checkbox"' + (s.gps ? ' checked' : '') + '></label>' +
    '</div>' +

    '<h2>Voice</h2><div class="card">' +
    text('stt', 'Speech-to-text', s.stt, 'stt.faster_whisper runs on your own Home Assistant. stt.home_assistant_cloud uses Nabu Casa.') +
    text('sttLang', 'Language', s.sttLang, 'Whisper wants "en". The cloud one wants "en-US".') +
    text('journal', 'Journal calendar', s.journal, 'Journal entries are saved here word for word.') +
    '</div>' +

    '<h2>Times of day</h2><div class="card">' +
    '<label>Morning starts<input id="morning" type="time" value="' + esc(s.morning) + '"></label>' +
    '<label>Afternoon starts<input id="day" type="time" value="' + esc(s.day) + '"></label>' +
    '<label>Evening starts<input id="evening" type="time" value="' + esc(s.evening) + '"></label>' +
    '<label>Wind-down, minutes before bedtime<input id="windMin" type="number" min="0" max="240" value="' + esc(s.windMin) + '">' +
    '<div class="hint">Bedtime comes from Steady\'s bedtime in Home Assistant. Night runs from bedtime until morning.</div></label>' +
    '</div>' +

    '<button id="save">Save</button>' +
    '<script>' +
    'function v(id){var e=document.getElementById(id);return e?e.value:"";}' +
    'function c(id){var e=document.getElementById(id);return !!(e&&e.checked);}' +
    'document.getElementById("save").onclick=function(){' +
    'var d={url:v("url"),token:v("token"),forgetToken:c("forget"),agent:v("agent"),person:v("person"),gps:c("gps"),' +
    'stt:v("stt"),sttLang:v("sttLang"),journal:v("journal"),' +
    'morning:v("morning"),day:v("day"),evening:v("evening"),windMin:v("windMin")};' +
    'document.location="pebblejs://close#"+encodeURIComponent(JSON.stringify(d));};' +
    '</script></body></html>';
  return 'data:text/html;charset=utf-8,' + encodeURIComponent(html);
}

module.exports = { build: build };
