'use strict'
const $ = id => document.getElementById(id)
const KEYS = { KeyW: ['forward', 1700], KeyS: ['forward', 1300], KeyA: ['lateral', 1300], KeyD: ['lateral', 1700],
  ArrowUp: ['throttle', 1700], ArrowDown: ['throttle', 1300], ArrowLeft: ['yaw', 1300], ArrowRight: ['yaw', 1700] }
const AXES = ['forward', 'lateral', 'throttle', 'yaw']
const NEUTRAL = { forward: 1500, lateral: 1500, throttle: 1500, yaw: 1500 }
const MISSIONS = ['final', 'qualification']
const STALE_S = 2
// [id, label, unit, topik untuk umur data (hanya sensor kontinu)]
const TILES = [['depth', 'Depth', 'm', 'depth'], ['pressure', 'Pressure', 'mbar', 'depth'], ['roll', 'Roll', '°', 'attitude'],
  ['pitch', 'Pitch', '°', 'attitude'], ['yaw', 'Yaw', '°', 'attitude'], ['proximity', 'Proximity', ''], ['mission', 'Mission', '']]
const st = { link: false, manual: false, arm: 'disarm', held: new Set(), lastRx: 0, host: '', camPort: 8081, ws: null }
let nodeKeys = '', camTimer, holdTimer

$('tiles').innerHTML = TILES.map(([id, label]) => `<div class="col"><div class="card tile h-100 shadow-sm"><div class="card-body py-2">
  <div class="small text-secondary">${label}</div><div class="v mono" id="v-${id}">—</div><div class="small mono" id="a-${id}">&nbsp;</div></div></div></div>`).join('')

const log = msg => {
  const d = $('log')
  d.append(Object.assign(document.createElement('div'), { textContent: new Date().toTimeString().slice(0, 8) + ' ' + msg }))
  while (d.childElementCount > 200) d.firstChild.remove()
  d.scrollTop = d.scrollHeight
}
const badge = (id, text, color) => { const e = $(id); e.textContent = text; e.className = 'badge text-bg-' + color }
const send = o => st.ws?.readyState === 1 && st.ws.send(JSON.stringify(o))

function connectWS() {
  const ws = st.ws = new WebSocket(`ws://${location.host}/ws`)
  ws.onmessage = e => onMsg(JSON.parse(e.data))
  ws.onclose = () => { setLink(false); setTimeout(connectWS, 2000) }
}

function onMsg(m) {
  if (m.type === 'hello') { $('host').value = st.host = m.host; $('port').value = m.port; st.camPort = m.camera_port; setLink(m.connected) }
  else if (m.type === 'link') setLink(m.connected)
  else if (m.type === 'ack') log((m.ok ? 'OK: ' : 'ERROR: ') + m.message)
  else if (m.type === 'telemetry') telemetry(m)
}

function setLink(on) {
  if (on === st.link) return
  st.link = on
  badge('linkBadge', on ? 'CONNECTED' : 'DISCONNECTED', on ? 'success' : 'secondary')
  if (!on) { if (st.manual) setManual(false, true); badge('armBadge', 'ARM: —', 'secondary') } else loadCam()
  updateButtons()
  log('TCP ' + (on ? 'CONNECTED' : 'DISCONNECTED'))
}

function updateButtons() {
  $('manual').disabled = !st.link
  $('connect').disabled = st.link   // hubungkan ulang = TCP putus = Jetson DISARM
  $('armBtn').disabled = !(st.link && st.manual)
  $('disarmBtn').disabled = !st.link
  document.querySelectorAll('.node-btn').forEach(b => b.disabled = !st.link)
}

function telemetry(m) {
  st.lastRx = performance.now()
  const { values = {}, updated = {} } = m.sensor || {}
  const val = { depth: values.depth?.depth, pressure: values.depth?.pressure, roll: values.attitude?.roll,
    pitch: values.attitude?.pitch, yaw: values.attitude?.yaw, mission: values.mission,
    proximity: values.proximity && (values.proximity.triggered ? 'TRIGGERED' : 'IDLE') }
  for (const [id, , unit, topic] of TILES) {
    const v = val[id]
    $('v-' + id).textContent = typeof v === 'number' ? `${v.toFixed(2)} ${unit}` : (v || '—')
    if (!topic) continue
    const age = updated[topic] == null ? null : m.timestamp - updated[topic]   // keduanya jam Jetson
    const a = $('a-' + id), stale = age == null || age > STALE_S
    a.textContent = age == null ? 'NO DATA' : `${age.toFixed(1)} s`
    a.className = 'small mono ' + (stale ? 'text-danger fw-semibold' : 'text-secondary')
  }
  if (typeof m.armed === 'boolean') badge('armBadge', m.armed ? 'ARMED' : 'DISARMED', m.armed ? 'danger' : 'success')
  else badge('armBadge', 'ARM: tidak dilaporkan', 'secondary')
  renderNodes(m.processes || {})
}

function renderNodes(p) {
  const keys = Object.keys(p)
  if (keys.join() !== nodeKeys) {   // bangun ulang hanya jika daftar node berubah
    nodeKeys = keys.join()
    const row = k => `<div class="d-flex align-items-center gap-2 mb-2"><span class="flex-grow-1">${k}</span><span class="badge" id="p-${k}"></span>
      <button class="btn btn-sm btn-outline-success node-btn" data-a="start" data-n="${k}">Start</button>
      <button class="btn btn-sm btn-outline-secondary node-btn" data-a="stop" data-n="${k}">Stop</button></div>`
    $('sensors').innerHTML = keys.filter(k => !MISSIONS.includes(k)).map(row).join('')
    $('missions').innerHTML = keys.filter(k => MISSIONS.includes(k)).map(row).join('')
    updateButtons()
  }
  for (const [k, on] of Object.entries(p)) { const b = $('p-' + k); b.textContent = on ? 'RUN' : 'OFF'; b.className = 'badge ' + (on ? 'text-bg-success' : 'text-bg-secondary') }
}

// ---- kamera (MJPEG terpisah di port 8081) ----
function loadCam() {
  clearTimeout(camTimer)
  $('camMsg').classList.remove('d-none'); $('camMsg').textContent = 'Memuat kamera…'
  $('cam').src = `http://${st.host}:${st.camPort}/stream.mjpg?t=${Date.now()}`
}
$('cam').onload = () => $('camMsg').classList.add('d-none')
$('cam').onerror = () => {
  $('camMsg').classList.remove('d-none'); $('camMsg').textContent = 'Kamera tidak tersedia (camera_server.py jalan di Jetson?)'
  camTimer = setTimeout(() => st.link && loadCam(), 4000)
}
$('camReload').onclick = loadCam

// ---- kontrol manual ----
function frame() {
  const f = { ...NEUTRAL }
  for (const a of AXES) {
    const dirs = [...st.held].map(k => KEYS[k]).filter(([ax]) => ax === a).map(([, pwm]) => pwm)
    if (dirs.length === 1) f[a] = dirs[0]   // dua tombol berlawanan = netral
  }
  return f
}
const renderKeys = () => document.querySelectorAll('#keys kbd').forEach(k => k.classList.toggle('on', st.held.has(k.dataset.k)))
const release = () => { st.held.clear(); renderKeys() }

function setManual(on, linkLost = false) {
  st.manual = on; $('manual').checked = on; release()
  if (!on) {
    st.arm = 'disarm'; $('frame').textContent = '—'
    if (!linkLost) { send({ action: 'manual', arm_mode: '', ...NEUTRAL }); send({ action: 'manual_release' }) }
  }
  updateButtons()
  log('Manual ' + (on ? 'AKTIF' : 'NONAKTIF'))
}
function requestArm() {
  if (!st.manual || !st.link) return log('Aktifkan manual dulu sebelum ARM')
  st.arm = 'arm'
  log('ARM diminta; dikirim di tiap frame manual (cek badge ARM untuk status Pixhawk)')
}
function requestDisarm() {
  st.arm = 'disarm'; release()
  send({ action: 'manual', arm_mode: 'disarm', ...NEUTRAL })
  log('DISARM dikirim')
}

setInterval(() => {   // 10 Hz, sama seperti GUI lama; Jetson netral otomatis jika frame berhenti > 0,5 dtk
  if (!st.manual || !st.link) return
  const f = frame()
  send({ action: 'manual', arm_mode: st.arm, ...f })
  $('frame').textContent = AXES.map(a => `${a} ${f[a]}`).join('  ')
}, 100)
setInterval(() => {
  $('age').textContent = st.link && st.lastRx ? `telemetri ${((performance.now() - st.lastRx) / 1000).toFixed(1)} s` : '—'
}, 500)

addEventListener('keydown', e => {
  if (!st.manual || e.target.matches('input:not([type=checkbox]),textarea')) return
  if (e.code === 'Space') { e.preventDefault(); if (!e.repeat) requestDisarm() }
  else if (e.code in KEYS) { e.preventDefault(); st.held.add(e.code); renderKeys() }
})
addEventListener('keyup', e => {
  if (e.code === 'Space' && st.manual) e.preventDefault()
  if (st.held.delete(e.code)) renderKeys()
})
addEventListener('blur', release)   // tab latar belakang melambatkan timer; kosongkan tombol agar tidak "nyangkut"
document.addEventListener('visibilitychange', () => document.hidden && release())

// ---- tombol ----
$('manual').onchange = e => setManual(e.target.checked)
$('disarmBtn').onclick = requestDisarm
$('connect').onclick = () => { st.host = $('host').value.trim(); send({ action: 'connect', host: st.host, port: +$('port').value }) }
const arm = $('armBtn')
arm.onpointerdown = () => { if (arm.disabled) return; arm.classList.add('hold'); holdTimer = setTimeout(() => { arm.classList.remove('hold'); requestArm() }, 1000) }
arm.onpointerup = arm.onpointerleave = arm.onpointercancel = () => { clearTimeout(holdTimer); arm.classList.remove('hold') }
document.addEventListener('click', e => {
  const b = e.target.closest('.node-btn')
  if (!b) return
  const { a, n } = b.dataset
  if (a === 'start' && MISSIONS.includes(n) && st.manual) return log('Nonaktifkan manual sebelum misi otonom')
  send({ action: a, node: n }); b.blur()
})

connectWS()
