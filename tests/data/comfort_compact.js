// Three more compact layouts for the bedroom comfort rows (heat, humidity, fan), drawn with the page's own styles,
// for Yitz to pick from. Only the pages test uses this; the chosen one then goes into index.html.
(D => {
  const C = {heater: '#f59e0b', humid: '#14b8a6', purifier: '#6b8fe8'};
  const I = {heater: HI.therm, humid: HI.humidifier, purifier: HI.fan};
  const N = {heater: 'Heat', humid: 'Humidity', purifier: 'Fan'};
  const U = {heater: '°', humid: '%', purifier: '%'};
  const OPT = {
    heater: [['Manual'], ['Away'], ['Comfort', 1], ['Home'], ['Sleep']],
    humid: [['40%'], ['45%', 1], ['50%']],
    purifier: [['Auto', 1], ['Manual'], ['Night']],
  };
  const PICK = {heater: 'Comfort', humid: '45%', purifier: 'Auto'};
  const SUB = {heater: 'room 66°', humid: 'room 38%', purifier: 'air good'};
  const ids = ['heater', 'humid', 'purifier'];
  const pc = id => { const d = D[id]; return Math.max(6, (d.level - d.min) / (d.max - d.min) * 100); };
  const sw = id => `<button class="sw sm on" style="--sw:${C[id]};flex:none" aria-label="on"></button>`;
  const chip = (id, [l, on]) => `<button style="flex:none;height:26px;padding:0 10px;border-radius:99px;font:inherit;font-size:12px;border:1px solid ${on ? C[id] : 'var(--line)'};background:${on ? C[id] : 'none'};color:${on ? '#fff' : 'var(--ink)'};font-weight:${on ? 600 : 400}">${l}</button>`;
  const bar = (id, h, inner) => `<div style="position:relative;flex:1;min-width:0;height:${h}px;border-radius:${h / 3}px;overflow:hidden;background:color-mix(in srgb, var(--bg) 70%, var(--card));border:1px solid var(--line)">`
    + `<div style="position:absolute;left:0;top:0;bottom:0;width:${pc(id)}%;background:${C[id]};opacity:.9"></div>`
    + `<div style="position:absolute;inset:0;display:flex;align-items:center;gap:8px;padding:0 12px">${inner}</div></div>`;
  const label = (t, sub) => `<div style="margin:18px 4px 8px;display:flex;align-items:baseline;gap:8px"><b style="font:800 18px var(--head);color:var(--ink)">${t}</b><span style="font-size:12px;color:var(--mute)">${sub}</span></div>`;
  const card = html => `<div class="card" style="padding:12px 14px">${html}</div>`;

  // A: one bar per device with its name and value inside, and its options as one line of small chips under it
  const A = card(ids.map((id, i) => `<div style="${i ? 'margin-top:12px' : ''}">`
    + `<div style="display:flex;align-items:center;gap:10px">${bar(id, 40, `<span style="color:var(--ink);display:flex">${svg(I[id], 18, 2)}</span><b style="font-size:14px;color:var(--ink)">${N[id]}</b><span style="margin-left:auto;font:700 15px var(--head);color:var(--ink)">${D[id].level}${U[id]}</span>`)}${sw(id)}</div>`
    + `<div style="display:flex;gap:6px;margin-top:6px;overflow-x:auto;scrollbar-width:none">${OPT[id].map(o => chip(id, o)).join('')}</div></div>`).join(''));

  // B: just the three bars; the chosen option shows in the bar and a tap on the name opens the rest (Heat shown open)
  const B = card(ids.map((id, i) => `<div style="${i ? 'margin-top:8px' : ''}">`
    + `<div style="display:flex;align-items:center;gap:10px">${bar(id, 44, `<span style="color:var(--ink);display:flex">${svg(I[id], 18, 2)}</span><b style="font-size:14px;color:var(--ink)">${N[id]}</b><span style="font-size:12px;color:var(--ink);opacity:.75">${PICK[id]} ▾</span><span style="margin-left:auto;font:700 15px var(--head);color:var(--ink)">${D[id].level}${U[id]}</span>`)}${sw(id)}</div>`
    + (id === 'heater' ? `<div style="display:flex;gap:6px;margin:6px 0 2px;flex-wrap:wrap">${OPT[id].map(o => chip(id, o)).join('')}</div>` : '') + '</div>').join(''));

  // C: a name line with the value, a picker and the switch, then a thin slider with a knob
  const C3 = card(ids.map((id, i) => `<div style="${i ? 'margin-top:12px;padding-top:12px;border-top:1px solid var(--line)' : ''}">`
    + `<div style="display:flex;align-items:center;gap:8px"><span style="color:${C[id]};display:flex">${svg(I[id], 18, 2)}</span><b style="font-size:14px;color:var(--ink)">${N[id]}</b>`
    + `<span style="font-size:12px;color:var(--mute)">${SUB[id]}</span>`
    + `<button style="margin-left:auto;height:28px;padding:0 10px;border-radius:99px;border:1px solid var(--line);background:none;color:var(--ink);font:inherit;font-size:12px">${PICK[id]} ▾</button>${sw(id)}</div>`
    + `<div style="display:flex;align-items:center;gap:10px;margin-top:8px"><div style="position:relative;flex:1;height:6px;border-radius:3px;background:color-mix(in srgb, var(--bg) 60%, var(--line))">`
    + `<div style="position:absolute;left:0;top:0;bottom:0;width:${pc(id)}%;border-radius:3px;background:${C[id]}"></div>`
    + `<div style="position:absolute;left:calc(${pc(id)}% - 11px);top:-8px;width:22px;height:22px;border-radius:50%;background:#fff;border:2px solid ${C[id]};box-shadow:0 1px 4px rgba(0,0,0,.2)"></div></div>`
    + `<b style="width:42px;text-align:right;font:700 15px var(--head);color:var(--ink)">${D[id].level}${U[id]}</b></div></div>`).join(''));

  document.body.insertAdjacentHTML('beforeend', '<div id="cf_compact" style="position:fixed;inset:0;z-index:100;background:var(--bg);padding:0 14px 14px;overflow:auto">'
    + label('A', 'bars with chips under each') + A + label('B', 'bars only, tap the name for options') + B
    + label('C', 'thin slider, options in a picker') + C3 + '</div>');
  return document.querySelectorAll('#cf_compact .card').length;
})
