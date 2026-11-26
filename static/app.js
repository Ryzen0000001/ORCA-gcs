'use strict'
const $ = id => document.getElementById(id)
const API = (new URLSearchParams(location.search).get('api') || window.ORCA_API || '').replace(/\/$/, '')
const WS_URL = (API ? API.replace(/^http/, 'ws') : (location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host) + '/ws'
// kode tombol -> [nama tombol di backend, sumbu, PWM]
const KEYS = { KeyW: ['w', 'forward', 1700], KeyS: ['s', 'forward', 1300], KeyA: ['a', 'lateral', 1300], KeyD: ['d', 'lateral', 1700],
  ArrowUp: ['Up', 'throttle', 1700], ArrowDown: ['Down', 'throttle', 1300], ArrowLeft: ['Left', 'yaw', 1300], ArrowRight: ['Right', 'yaw', 1700] }
const AXES = ['forward', 'lateral', 'throttle', 'yaw']
const NODES = ['depth', 'attitude', 'proximity', 'bridge', 'final', 'qualification']
const STALE_S = 2
// [id, label, unit, topik untuk umur data (hanya sensor kontinu)]
const TILES = [['depth', 'Depth', 'm', 'depth'], ['pressure', 'Pressure', 'mbar', 'depth'], ['roll', 'Roll', '°', 'attitude'], ['pitch', 'Pitch', '°', 'attitude'],
  ['yaw', 'Yaw', '°', 'attitude'], ['proximity', 'Proximity', ''], ['mission', 'Mission', '']]
const st = { link: false, manual: false, arm: 'disarm', armed: null, held: new Set(), lastRx: 0, age: {}, camPort: 8081, wsUp: false, ws: null }
let holdTimer

$('tiles').innerHTML = TILES.map(([id, label]) => `<div class="card tile"><div class="small mut">${label}</div><div class="v mono" id="v-${id}">—</div><div class="small mono" id="a-${id}">&nbsp;</div></div>`).join('')
$('nodes').innerHTML = NODES.map(k => `<div class="d-flex align-items-center gap-2 mb-1"><span class="nm">${k.toUpperCase()}</span><b class="mut small me-auto" id="p-${k}">OFF</b>
  <button class="btn nb cb gray" data-a="start" data-n="${k}">START</button><button class="btn nb cb stop" data-a="stop" data-n="${k}">STOP</button></div>`).join('')

const now = () => new Date().toTimeString().slice(0, 8)
const addLog = (t, m) => {
  const d = $('log')
  d.append(Object.assign(document.createElement('div'), { textContent: `${t} ${m}` }))
  while (d.childElementCount > 200) d.firstChild.remove()
  d.scrollTop = d.scrollHeight
}
const toast = m => {
  const d = Object.assign(document.createElement('div'), { className: 'alert alert-danger py-2 px-3 mb-2 shadow-sm', textContent: m })
  $('toast').append(d); setTimeout(() => d.remove(), 4000)
}
const get = p => fetch(API + p).then(r => r.json()).catch(() => null)
async function call(path, body) {   // POST ke backend; error (400/503/429, dst.) ditampilkan sebagai toast
  try {
    const r = await fetch(API + path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: body && JSON.stringify(body) })
    const j = await r.json().catch(() => ({}))
    if (!r.ok) throw new Error(j.detail?.[0]?.msg || j.detail || r.statusText)
    return j
  } catch (e) { toast(e.message); return null }
}
const send = o => st.ws?.readyState === 1 && st.ws.send(JSON.stringify(o))

// ---- WebSocket: semua event berbentuk {type, data} ----
function connectWS() {
  const ws = st.ws = new WebSocket(WS_URL)
  ws.onmessage = e => onMsg(JSON.parse(e.data))
  ws.onclose = () => {
    if (st.wsUp) addLog(now(), 'Backend terputus, mencoba lagi...')
    st.wsUp = false; setLink(false); setTimeout(connectWS, 2000)
  }
}
function onMsg({ type, data: d }) {
  if (type === 'state') {   // snapshot penuh saat (re)connect
    st.wsUp = true; st.camPort = d.connection.camera_http_port
    $('host').value = d.connection.host; $('port').value = d.connection.port
    $('log').replaceChildren(); d.logs.forEach(l => addLog(l.timestamp, l.message))
    setLink(d.connection.connected); setManualState(d.manual); telemetry(d.telemetry)
    send({ type: 'manual_keys', held_keys: [] })   // bersihkan tombol yang mungkin tersisa di backend
  } else if (type === 'link') { setLink(d.connected); setManualState(d.manual) }
  else if (type === 'telemetry') telemetry(d)
  else if (type === 'log') addLog(d.timestamp, d.message)
  else if (type === 'record_done') pollMedia()
}

function setLink(on) {
  st.link = on
  const b = $('linkBadge'); b.textContent = on ? 'CONNECTED' : 'DISCONNECTED'; b.className = 'pill ' + (on ? 'ok' : 'bad')
  if (!on) { st.armed = null; setManualState({ enabled: false, arm_state: 'disarm' }) }
  updateButtons()
}
function setManualState(m) {
  st.manual = m.enabled; st.arm = m.arm_state; $('manual').checked = m.enabled
  if (!m.enabled) release()
  armBadge(); updateButtons()
}
function armBadge() {
  const [t, c] = !st.link ? ['ARM: —', ''] : st.armed != null ? (st.armed ? ['ARMED', 'bad'] : ['DISARMED', 'ok'])
    : st.arm === 'arm' ? ['ARM: REQ', 'warn'] : ['ARM: OFF', '']
  const e = $('armBadge'); e.textContent = t; e.className = 'pill ' + c
}
function updateButtons() {
  $('manual').disabled = !st.link
  $('connect').disabled = st.link   // hubungkan ulang = TCP putus = Jetson DISARM
  $('armBtn').disabled = !(st.link && st.manual)
  $('disarmBtn').disabled = !st.link
  document.querySelectorAll('.nb').forEach(b => b.disabled = !st.link)
}

// ---- telemetri ----
function telemetry(d) {
  const raw = d.raw || {}, upd = raw.sensor?.updated || {}
  if (raw.timestamp) st.lastRx = performance.now()
  // umur data dihitung dari jam Jetson (timestamp paket - waktu update topik), bukan sensor_age backend (beda jam)
  st.age = Object.fromEntries(['depth', 'attitude'].map(t => [t, upd[t] == null || raw.timestamp == null ? null : raw.timestamp - upd[t]]))
  for (const [id, , unit] of TILES) {
    const v = d[id]
    $('v-' + id).textContent = typeof v === 'number' ? `${v.toFixed(2)} ${unit}` : (v || '—')
  }
  if (typeof raw.armed === 'boolean') st.armed = raw.armed   // aktif otomatis bila jetson_server melaporkan 'armed'
  NODES.forEach(k => { const e = $('p-' + k), on = d.processes?.[k]; e.textContent = on ? 'RUN' : 'OFF'; e.style.color = on ? '#10B981' : '' })
  armBadge(); renderAges()
}
function renderAges() {   // terus bertambah walau paket berhenti, sehingga data basi terlihat
  const extra = st.lastRx ? (performance.now() - st.lastRx) / 1000 : 0
  for (const [id, , , topic] of TILES) {
    if (!topic) continue
    const age = st.age[topic] == null ? null : st.age[topic] + extra, a = $('a-' + id)
    a.textContent = age == null ? 'NO DATA' : `${age.toFixed(1)} s`
    a.className = 'small mono ' + (age == null || age > STALE_S ? 'text-danger fw-semibold' : 'mut')
  }
}
setInterval(renderAges, 500)

// ---- kamera (proxy MJPEG backend) & rekaman ----
const loadCam = () => { $('cam').src = `${API}/api/camera/stream?t=${Date.now()}` }
$('cam').onerror = () => setTimeout(loadCam, 3000)
$('camReload').onclick = async () => { await call('/api/camera/reconnect'); loadCam() }
$('rec').onclick = async () => { await call('/api/recording/start'); pollMedia() }
$('recStop').onclick = async () => { await call('/api/recording/stop'); pollMedia() }
async function pollMedia() {
  const [c, r] = await Promise.all([get('/api/camera/status'), get('/api/recording/status')])
  $('camStatus').textContent = 'CAMERA: ' + (c ? c.status : 'BACKEND OFFLINE')
  $('fps').textContent = c?.status === 'LIVE' ? `FPS: ${c.fps.toFixed(1)}` : 'FPS: —'
  $('camMsg').hidden = c?.status === 'LIVE'
  $('camMsg').textContent = !c ? 'Backend tidak terhubung' : { STOPPED: 'KAMERA TERHENTI', RECONNECTING: 'VIDEO TERPUTUS / RECONNECTING...' }[c.status] || 'Menghubungkan ke stream kamera...'
  if (r) { $('recStatus').textContent = r.status; $('rec').disabled = r.active; $('recStop').disabled = !r.active }
}
setInterval(pollMedia, 1000)

// ---- kontrol manual (backend yang mengirim frame 10 Hz ke Jetson; browser hanya mengirim tombol yang ditekan) ----
function frame() {
  const f = { forward: 1500, lateral: 1500, throttle: 1500, yaw: 1500 }, n = {}
  for (const c of st.held) { const [, ax, pwm] = KEYS[c]; (n[ax] ??= []).push(pwm) }
  for (const ax in n) if (n[ax].length === 1) f[ax] = n[ax][0]   // dua tombol berlawanan = netral
  return f
}
function renderKeys() {
  document.querySelectorAll('#keys kbd').forEach(k => k.classList.toggle('on', st.held.has(k.dataset.k)))
  const f = frame(); $('frame').textContent = st.manual ? AXES.map(a => `${a} ${f[a]}`).join('  ') : '—'
}
function sendKeys() {
  const f = frame()
  send({ type: 'manual_keys', held_keys: [...st.held].map(c => KEYS[c]).filter(([, a, p]) => f[a] === p).map(k => k[0]) })
}
const keysChanged = () => { renderKeys(); sendKeys() }
const release = () => { st.held.clear(); keysChanged() }
async function disarm() {
  release()
  const j = await call('/api/manual/disarm'); if (j) setManualState(j.data)
}

addEventListener('keydown', e => {
  if (!st.manual || e.target.matches('input:not([type=checkbox]),textarea')) return
  if (e.code === 'Space') { e.preventDefault(); if (!e.repeat) disarm() }
  else if (e.code in KEYS) { e.preventDefault(); if (!st.held.has(e.code)) { st.held.add(e.code); keysChanged() } }
})
addEventListener('keyup', e => {
  if (e.code === 'Space' && st.manual) e.preventDefault()
  if (st.held.delete(e.code)) keysChanged()
})
addEventListener('blur', release)   // tab latar belakang/pindah jendela: kosongkan tombol agar tidak "nyangkut"
addEventListener('pagehide', release)
document.addEventListener('visibilitychange', () => document.hidden && release())

// ---- tombol ----
$('manual').onchange = async e => {
  const j = await call('/api/manual/toggle', { enabled: e.target.checked })
  setManualState(j ? j.data : { enabled: st.manual, arm_state: st.arm })   // gagal: kembalikan switch
}
$('disarmBtn').onclick = disarm
$('connect').onclick = () => call('/api/connection', { host: $('host').value.trim(), port: +$('port').value, camera_http_port: st.camPort })
const armBtn = $('armBtn')
armBtn.onpointerdown = () => {
  if (armBtn.disabled) return
  armBtn.classList.add('hold')
  holdTimer = setTimeout(async () => {
    armBtn.classList.remove('hold')
    const j = await call('/api/manual/arm'); if (j) setManualState(j.data)
  }, 1000)
}
armBtn.onpointerup = armBtn.onpointerleave = armBtn.onpointercancel = () => { clearTimeout(holdTimer); armBtn.classList.remove('hold') }
document.addEventListener('click', e => {
  const b = e.target.closest('.nb'); if (!b) return
  call(`/api/nodes/${b.dataset.n}/${b.dataset.a}`); b.blur()   // aturan "matikan manual dulu" ditolak backend (toast)
})

// ---- pembatas kolom kiri/kanan (seperti PanedWindow): min kanan 280, min kiri 600 ----
const split = $('split')
split.onpointerdown = e => {
  split.setPointerCapture(e.pointerId)
  split.onpointermove = m => {
    const p = $('panes').getBoundingClientRect()
    $('right').style.width = Math.max(280, Math.min(p.right - 14 - m.clientX - 4, p.width - 28 - 608)) + 'px'
  }
}
split.onpointerup = () => split.onpointermove = null

connectWS(); loadCam(); pollMedia()
