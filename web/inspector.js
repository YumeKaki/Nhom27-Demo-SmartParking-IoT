const clock = new Intl.DateTimeFormat('vi-VN', {
  timeZone:'Asia/Ho_Chi_Minh', hour:'2-digit', minute:'2-digit', second:'2-digit', hourCycle:'h23'
});
export function ict(at) {
  const t = Date.parse(at);
  return Number.isFinite(t) ? `${clock.format(t)} ICT` : '—';
}
const kind = m => m.topic.split('/').pop().toUpperCase();
const text = v => typeof v === 'object' ? JSON.stringify(v) : String(v);
const fields = obj => Object.entries(obj || {}).map(([k,v]) => `${k}=${text(v)}`).join(' ');

// Compare the actual report, ignoring only the snapshot's publication timestamp.
function signature(payload) {
  const snap = payload.snapshot;
  if (!snap?.run_id || !Number.isInteger(snap.seq)) return null;
  const {generated_at, ...business} = snap;
  return JSON.stringify({...payload, snapshot:business}, (_,v) =>
    v && typeof v === 'object' && !Array.isArray(v)
      ? Object.fromEntries(Object.keys(v).sort().map(k => [k,v[k]])) : v);
}

export function rows(messages, filter, raw) {
  const visible = [];
  let previous, heartbeat = false;
  for (const m of messages) {
    const type = kind(m);
    if (filter !== 'ALL' && filter !== (type === 'HEARTBEAT' ? 'STATUS' : type)) continue;
    if (type === 'HEARTBEAT') {
      if (!raw || heartbeat) continue;
      heartbeat = true; // Raw exposes the latest heartbeat payload once.
    }
    const row = {m, count:1};
    if (type === 'TELEMETRY' && !raw) {
      row.key = signature(m.payload);
      if (row.key && previous?.key === row.key) { previous.count++; continue; }
      previous = row;
    }
    visible.push(row);
  }
  return visible;
}

export function drawLog(container, messages, filter, raw) {
  const fragment = document.createDocumentFragment();
  for (const {m,count} of rows(messages, filter, raw)) {
    const p = m.payload, s = p.snapshot, result = p.result;
    const id = p.command_id ?? result?.command_id;
    const item = document.createElement('div');
    item.className = 'message-item';
    const line = (tag,value) => {
      const el = document.createElement(tag);
      el.textContent = value;
      item.append(el);
      return el;
    };
    line('code', `${ict(m.at)} · ${m.topic}${count > 1 ? ` ×${count}` : ''}`);
    if (raw) line('pre',JSON.stringify(p,null,2));
    else {
      const short = typeof id === 'string' && id.length > 14 ? `${id.slice(0,8)}…${id.slice(-4)}` : id;
      const detail = line('span', [
        `action=${p.action ?? result?.action ?? '—'}`, `command_id=${short ?? '—'}`,
        `seq=${p.seq ?? s?.seq ?? '—'}`, kind(m)==='ACK' && `ACK=${p.status ?? '—'}`,
        typeof result?.accepted === 'boolean' && `accepted=${result.accepted}`,
        p.reason ?? result?.reason, p.slot, p.sensor, typeof p.online === 'boolean' && `online=${p.online}`
      ].filter(Boolean).join(' · '));
      if (id) detail.title = id;
      if (s) line('span', [
        fields(s.sensors), fields(s.counts), `entry=${s.entry?.state ?? '—'} exit=${s.exit?.state ?? '—'}`,
        `fault=${text(s.sensor_faults ?? '—')}`, fields(Object.fromEntries(
          Object.entries({...p,...s}).filter(([k]) => /quality|stale|network_online/i.test(k))))
      ].filter(Boolean).join(' · '));
    }
    fragment.append(item);
  }
  container.replaceChildren(fragment.childNodes.length ? fragment : 'Chưa có gói phù hợp');
}
