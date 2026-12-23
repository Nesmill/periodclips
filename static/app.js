'use strict';
/* PeriodClips: one page with a sidebar, a resizable dock of live
   recordings, and a gallery of clips that preview on hover. Talks only to the
   local engine (/api); nothing is published from here. */

// ---------- small helpers ----------
const $ = id => document.getElementById(id);
const SVGNS = 'http://www.w3.org/2000/svg';
function el(tag, props = {}, ...kids) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === 'class') node.className = value;
    else if (key === 'dataset') Object.assign(node.dataset, value);
    else if (key.startsWith('aria-') || key === 'role' || key === 'for') node.setAttribute(key, value);
    else if (key in node) node[key] = value;
    else node.setAttribute(key, value);
  }
  for (const kid of kids.flat()) if (kid !== null && kid !== undefined && kid !== false && kid !== 0 && kid !== '') node.append(kid.nodeType ? kid : String(kid));
  return node;
}
function icon(name) {
  const svg = document.createElementNS(SVGNS, 'svg'); svg.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS(SVGNS, 'use'); use.setAttribute('href', '#i-' + name); svg.append(use); return svg;
}
const setText = (node, value) => { const v = String(value ?? ''); if (node.textContent !== v) node.textContent = v; };
const norm = s => String(s ?? '').toLowerCase().normalize('NFD').replace(/\p{M}/gu, '');
const ACTIVE = ['connecting', 'recording', 'reconnecting', 'analyzing'];
const STATUS = {connecting: 'Conectando', recording: 'Grabando', reconnecting: 'Reconectando', analyzing: 'Analizando', stopped: 'Detenido', ended: 'Finalizado', error: 'Error de captura'};
const BEATS = {pelea: 'Pelea', risa: 'Risa', revelacion: 'Revelación', pregunta: 'Pregunta', calma: 'Momento tranquilo'};
const FRAMES = {solo: 'Primer plano', duo: 'Dos personas', overlay: 'Juego + cámara', wide: 'Plano general', fit: 'Plano completo'};
const LANGS = {es: 'Español', en: 'English', auto: 'Idioma automático'};
const KINDS = {manual: 'Marca manual', visual: 'Pista visual', story: 'Conversación'};
const VERDICTS = {good: 'Buen momento', context: 'Falta contexto', reject: 'No vale la pena'};
const rtf = new Intl.RelativeTimeFormat('es', {numeric: 'auto'});
const num = new Intl.NumberFormat('es', {maximumFractionDigits: 1});
const compact = new Intl.NumberFormat('es', {notation: 'compact', maximumFractionDigits: 1});

function ago(ts) {
  if (!ts) return '';
  const s = ts - Date.now() / 1000;
  for (const [unit, size] of [['day', 86400], ['hour', 3600], ['minute', 60]]) if (Math.abs(s) >= size) return rtf.format(Math.round(s / size), unit);
  return 'ahora';
}
const clockTime = ts => ts ? new Date(ts * 1000).toLocaleTimeString('es', {hour: '2-digit', minute: '2-digit'}) : '—';
const dateTime = ts => ts ? new Date(ts * 1000).toLocaleString('es', {dateStyle: 'medium', timeStyle: 'short'}) : '—';
function mmss(sec) { sec = Math.max(0, Math.round(sec || 0)); return `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, '0')}`; }
function hms(sec) { sec = Math.max(0, Math.floor(sec)); const h = Math.floor(sec / 3600), m = Math.floor(sec % 3600 / 60), s = sec % 60; return (h ? h + ':' + String(m).padStart(2, '0') : m) + ':' + String(s).padStart(2, '0'); }
function platform(url) { try { const h = new URL(url).hostname; return h.includes('twitch') ? 'Twitch' : h.includes('youtu') ? 'YouTube' : h; } catch { return ''; } }
const media = c => '/media/clip/' + encodeURIComponent(c.id) + '.mp4';

async function request(path, method = 'GET', body, timeout = method === 'GET' ? 8000 : 60000) {
  const opt = {method, cache: 'no-store', signal: AbortSignal.timeout(timeout)};
  if (body !== undefined) { opt.headers = {'Content-Type': 'application/json'}; opt.body = JSON.stringify(body); }
  const r = await fetch(path, opt);
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw Error(typeof d.detail === 'string' ? d.detail : 'No se pudo completar la operación.');
  return d;
}
function toast(message, bad = false) {
  const node = el('div', {class: 'toast' + (bad ? ' bad' : '')}, message);
  $('toasts').append(node);
  setTimeout(() => node.remove(), bad ? 7000 : 4200);
}
function confirmAsk(title, note, ok, tone = 'danger') {
  const dlg = $('confirm'); $('c-ok').className = tone;
  setText($('c-title'), title); setText($('c-note'), note); setText($('c-ok'), ok);
  dlg.returnValue = '';
  dlg.showModal();
  return new Promise(resolve => dlg.addEventListener('close', () => resolve(dlg.returnValue === 'ok'), {once: true}));
}

// ---------- state ----------
const S = {data: null, connected: false, closed: false, view: 'panel', filter: 'all', leadFilter: 'all', leadSel: null, token: 0, vids: [], vid: null, sel: new Set(), social: {}, socialAt: 0};
const clips = () => S.data?.clips || [];
const sessions = () => S.data?.sessions || [];
const clipById = id => clips().find(c => c.id === id);

function clipInfo(c) {
  const e = c.editorial || {};
  const sel = e.editorial_selection?.clips?.[0];
  const kind = e.manual_edit?.kind;
  const vir = e.viral;
  const origin = vir ? 'Viral' : e.batch_draft ? 'Borrador IA' : e.manual_edit?.review_id ? 'Edición manual' : 'Automático';
  const moment = vir ? [vir.signal_label, vir.item?.views ? compact.format(vir.item.views) + ' vistas' : null].filter(Boolean).join(' · ')
    : sel?.trigger_type || BEATS[c.beat] || KINDS[kind] || null;
  const length = Number(c.edit?.duration ?? e.edit?.duration ?? (c.end - c.start));
  let framing = FRAMES[c.framing] || (c.framing === 'stack' ? 'Cámara arriba + juego' : c.framing && c.framing.includes('stack') ? 'Cámara arriba + juego' : null);
  const plan = e.batch_draft?.framing;
  if (plan) { const crop = plan.some(f => f !== 'wide'), wide = plan.includes('wide'); framing = crop && wide ? 'Primer plano + general' : crop ? 'Primer plano' : 'Plano general'; }
  const captions = e.captions_source === 'editor' ? 'Subtítulos revisados' : e.subtitles === false ? 'Sin subtítulos' : 'Subtítulos automáticos';
  const text = (c.text || '').trim();
  const clean = s => s && text.startsWith(s) && text.length > s.length ? s.replace(/[\s,;:]*\S*$/, '').replace(/[.,;:]+$/, '') + '…' : s;  // automatic titles are cut mid-word
  const title = vir?.hook_text || clean(e.manual_edit?.title) || sel?.on_screen_title_hook || (text ? text.slice(0, 80) + (text.length > 80 ? '…' : '') : 'Clip sin título');
  const channel = c.source_channel || c.source_title || platform(c.source_url) || 'Fuente desconocida';
  return {title, origin, moment, length, framing, captions, channel, platform: platform(c.source_url), lang: LANGS[c.language] || null, text, viral: vir || null};
}

// ---------- routing ----------
const VIEWS = ['panel', 'produccion', 'canales', 'estudio', 'descubrir', 'watchlist', 'directos', 'pistas', 'lotes'];
function route() {
  const name = (location.hash || '#panel').slice(1).split('/')[0];
  S.view = VIEWS.includes(name) ? name : 'panel';
  for (const v of VIEWS) $('view-' + v).hidden = v !== S.view;
  for (const a of document.querySelectorAll('.nav a')) {
    if (a.dataset.view === S.view) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
  }
  document.querySelector('.side').classList.toggle('more', !['panel', 'produccion', 'directos', 'pistas'].includes(S.view));
  document.title = (S.view === 'panel' ? '' : $('view-' + S.view).dataset.title + ' · ') + 'PeriodClips';
  if (S.view !== 'pistas') $('lead-video').pause();
  stopAllPreviews();
  render();
}
addEventListener('hashchange', () => { sideSheet(false); route(); $('main').scrollTop = 0; });
// Phones: four main sections in the bar, everything else in a sheet.
function sideSheet(on) { const side = document.querySelector('.side'); side.classList.toggle('open', on); $('nav-more').setAttribute('aria-expanded', String(on)); setText($('nav-more').querySelector('span'), on ? 'Cerrar' : 'Más'); }
$('nav-more').addEventListener('click', e => { e.stopPropagation(); sideSheet(!document.querySelector('.side').classList.contains('open')); });
document.addEventListener('click', e => { if (!e.target.closest('.side') || e.target.closest('.side-foot>button')) sideSheet(false); });
document.addEventListener('keydown', e => { if (e.key === 'Escape') sideSheet(false); });

// ---------- polling ----------
async function refresh() {
  if (S.closed) return;
  const token = ++S.token;
  try {
    const d = await request('/api/status');
    if (token !== S.token || S.closed) return;
    S.data = d; S.connected = true;
    if (d.social_publish === true && Date.now() - S.socialAt > 8000) {
      S.socialAt = Date.now();
      request('/api/social/summary').then(x => { S.social = x || {}; if (S.view === 'panel' || S.view === 'watchlist') render(); }).catch(() => {});
    }
  } catch {
    if (token !== S.token || S.closed) return;
    S.connected = false;
  }
  render();
}
let pollTimer = null;
function schedule() { clearTimeout(pollTimer); pollTimer = setTimeout(async () => { await refresh(); schedule(); }, document.hidden ? 10000 : 2500); }
document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); schedule(); });

function render() {
  $('offline').hidden = S.connected || !S.data;
  const engine = $('engine');
  engine.dataset.state = S.connected ? 'ok' : S.data ? 'off' : 'wait';
  setText($('engine-text'), S.connected ? 'Motor local activo' : S.data ? 'Motor sin conexión' : 'Conectando…');
  if (!S.data) return;
  $('social-open').hidden=S.data.social_publish!==true;
  renderCounts();
  renderDock();
  if (S.view === 'panel') renderPanel();
  if (S.view === 'watchlist') renderWatchlist();
  if (S.view === 'directos') renderLive();
  if (S.view === 'pistas') renderLeads();
  if (S.view === 'lotes') renderBatches();
  if (S.view === 'descubrir' || Date.now() - (D.at || 0) > 20000) loadDiscover();
  if ($('viewer').open) showViewerClip();
}

function badge(id, n) { const b = $(id); b.hidden = !n; setText(b, n); }
function renderCounts() {
  const all = clips();
  badge('n-panel', all.filter(c => !c.kept).length);
  badge('n-watchlist', all.filter(c => c.watchlist).length);
  badge('n-directos', sessions().length);
  badge('n-pistas', (S.data.review_leads || []).filter(l => l.status === 'ready' && !l.verdict).length);
  badge('n-lotes', (S.data.batches || []).filter(b => b.status === 'ready').length);
}

// ---------- live dock ----------
const tiles = new Map();
const MIN_DOCK = 84;
let dockH = Number(localStorage.getItem('cs-dock-h')) || 112;
const dockMax = () => Math.max(160, Math.min(560, Math.round(innerHeight * 0.62)));
// Tiles keep 16:9 and always fit side by side: the dragged height is the wish,
// the width available for every live caps it (so dragging never adds dead space).
function fitHeight() {
  const rail = $('dock-rail'), n = tiles.size;
  if (!n) return dockMax();
  const cs = getComputedStyle(rail);
  const inner = rail.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
    const add = addTile.hidden ? 0 : 132 + 12;  // reserve width only when another source fits
  return Math.max(MIN_DOCK, Math.floor(((inner - add - 12 * (n - 1)) / n) * 9 / 16));
}
function setDockH(h, save) {
  dockH = Math.round(Math.max(MIN_DOCK, Math.min(dockMax(), h)));
  const eff = Math.min(dockH, fitHeight());
  const root = document.documentElement.style;
  root.setProperty('--tile-h', eff + 'px'); root.setProperty('--tile-w', Math.round(eff * 16 / 9) + 'px');
  const handle = $('dock-handle');
  handle.setAttribute('aria-valuenow', eff); handle.setAttribute('aria-valuemax', Math.min(dockMax(), fitHeight()));
  if (save) localStorage.setItem('cs-dock-h', eff);
  root.setProperty('--dock-h', $('dock').offsetHeight + 'px');
}
setDockH(dockH);
addEventListener('resize', () => setDockH(dockH));
(() => {
  const handle = $('dock-handle'); let startY = 0, startH = 0, dragging = false;
  handle.addEventListener('pointerdown', e => { dragging = true; startY = e.clientY; startH = dockH; handle.setPointerCapture(e.pointerId); handle.classList.add('dragging'); e.preventDefault(); });
  handle.addEventListener('pointermove', e => { if (dragging) setDockH(startH + (e.clientY - startY)); });
  const end = () => { if (!dragging) return; dragging = false; handle.classList.remove('dragging'); setDockH(dockH, true); };
  handle.addEventListener('pointerup', end); handle.addEventListener('pointercancel', end);
  handle.addEventListener('dblclick', () => toggleDock());
  handle.addEventListener('keydown', e => {
    const step = {ArrowDown: 40, ArrowUp: -40, PageDown: 120, PageUp: -120}[e.key];
    if (step) { setDockH(dockH + step, true); e.preventDefault(); }
    else if (e.key === 'Home') { setDockH(MIN_DOCK, true); e.preventDefault(); }
    else if (e.key === 'End') { setDockH(dockMax(), true); e.preventDefault(); }
    else if (e.key === 'Enter' || e.key === ' ') { toggleDock(); e.preventDefault(); }
  });
})();
function toggleDock() { const eff = Math.min(dockH, fitHeight()); setDockH(eff < 200 ? dockMax() : 112, true); }

const addTile = el('button', {type: 'button', class: 'tile-add', title: 'Grabar otro directo'}, icon('plus'), el('span', {}, 'Añadir directo'));
$('dock-rail').append(addTile);
addTile.addEventListener('click', openAdd);

function createTile(s) {
  const video = el('video', {muted: true, playsInline: true, autoplay: true});
  const empty = el('div', {class: 'tile-empty'}, 'Conectando…');
  const name = el('strong'), time = el('time'), meta = el('span', {class: 'tile-meta'});
  const sound = el('button', {type: 'button', class: 'icon', dataset: {act: 'sound'}, 'aria-label': 'Activar sonido', title: 'Sonido'}, icon('mute'));
  const range = el('input', {type: 'range', class: 'seek', min: 0, max: 1, step: 0.1, value: 1, 'aria-label': 'Posición en la vista previa del directo'});
  const lag = el('button', {type: 'button', class: 'lag', dataset: {act: 'edge'}, title: 'Volver al vivo'}, 'EN VIVO');
  const play = el('button', {type: 'button', class: 'icon', dataset: {act: 'play'}, 'aria-label': 'Pausar', title: 'Pausar (la grabación sigue)'}, icon('pause'));
  const scrub = el('div', {class: 'scrub'}, range, lag);
  const actions = el('div', {class: 'tile-actions'},
    el('button', {type: 'button', class: 'icon', dataset: {act: 'back'}, 'aria-label': 'Atrás 10 segundos', title: 'Atrás 10 s (←)'}, icon('back')),
    play,
    el('button', {type: 'button', class: 'icon', dataset: {act: 'fwd'}, 'aria-label': 'Adelante 10 segundos', title: 'Adelante 10 s (→)'}, icon('fwd')),
    sound,
    el('button', {type: 'button', class: 'mark', dataset: {act: 'mark'}, title: 'Guardar este momento en Pistas y marcas'}, icon('flag'), 'Marcar'),
    el('button', {type: 'button', class: 'icon', dataset: {act: 'full'}, 'aria-label': 'Pantalla completa', title: 'Pantalla completa'}, icon('expand')),
    el('button', {type: 'button', class: 'icon', dataset: {act: 'open'}, 'aria-label': 'Detalles del directo', title: 'Detalles'}, icon('more')));
  const node = el('article', {class: 'tile', dataset: {sid: s.id}, tabIndex: 0},
    video, empty,
    el('header', {class: 'tile-top'}, el('span', {class: 'rec', 'aria-hidden': 'true'}), name, time),
    el('footer', {class: 'tile-bottom'}, scrub, meta, actions));
  const t = {id: s.id, node, video, empty, name, time, meta, sound, range, lag, play, hls: null, key: null, retryAt: 0, muted: true, s, markBusy: false, dragging: false};
  range.addEventListener('pointerdown', () => { t.dragging = true; });
  range.addEventListener('input', () => { t.dragging = true; showLag(t, Number(range.max) - Number(range.value)); });
  range.addEventListener('change', () => { seekTo(t, Number(range.value)); t.dragging = false; });
  range.addEventListener('pointerup', () => { if (t.dragging) { seekTo(t, Number(range.value)); t.dragging = false; } });
  range.addEventListener('keydown', e => e.stopPropagation());
  video.addEventListener('play', () => syncPlay(t)); video.addEventListener('pause', () => syncPlay(t));
  video.addEventListener('playing', () => { t.empty.hidden = true; });
  tiles.set(s.id, t);
  return t;
}
function destroyTile(id) {
  const t = tiles.get(id); if (!t) return;
  if (t.hls) t.hls.destroy();
  t.video.pause(); t.video.removeAttribute('src'); t.video.load(); t.node.remove(); tiles.delete(id);
}
function attachPreview(t, url) {
  if (t.hls) { t.hls.destroy(); t.hls = null; }
  const v = t.video; v.muted = t.muted;
  t.empty.hidden = false; setText(t.empty, 'Preparando la vista previa…');
  if (window.Hls && Hls.isSupported()) {
    const h = new Hls({liveSyncDurationCount: 2, backBufferLength: 90, maxBufferLength: 20});
    t.hls = h;
    h.on(Hls.Events.MANIFEST_PARSED, () => v.play().catch(() => {}));
    h.on(Hls.Events.ERROR, (_, d) => { if (d.fatal && t.hls === h) { t.retryAt = Date.now() + 4000; t.empty.hidden = false; setText(t.empty, 'Reconectando la vista previa…'); } });
    h.loadSource(url); h.attachMedia(v);
  } else if (v.canPlayType('application/vnd.apple.mpegurl')) { v.src = url; v.play().catch(() => {}); }
  else setText(t.empty, 'Este navegador no puede mostrar la vista previa.');
}
function updateTile(t, s) {
  t.s = s;
  t.node.dataset.status = s.status;
  const label = s.channel || s.title || platform(s.url) || s.url;
  setText(t.name, label); t.node.title = s.title || s.url;
  const batch = (S.data.batches || []).find(b => b.session_id === s.id && b.status === 'collecting');
  t.node.dataset.vod = s.vod ? '1' : '';
  const total = s.analyzed + s.pending;
  setText(t.meta, [platform(s.url), s.vod ? `Video subido · ${s.analyzed} de ${total} min analizados` : `${s.analyzed} min analizados`, s.leads ? `${s.leads} pistas` : null, batch ? `lote ${Math.floor(batch.seconds / 60)}/${Math.round(batch.target_seconds / 60)} min` : null].filter(Boolean).join(' · '));
  const key = s.preview ? `${s.attempt}|${s.preview}` : null;
  if (t.retryAt && Date.now() > t.retryAt) { t.retryAt = 0; t.key = null; }
  if (key !== t.key) {
    t.key = key;
    if (key) attachPreview(t, s.preview);
    else { if (t.hls) { t.hls.destroy(); t.hls = null; } t.empty.hidden = false; }
  }
  if (!key && s.status === 'analyzing') setText(t.empty, `Analizando el video subido · ${s.analyzed} de ${s.analyzed + s.pending} min`);
  else if (!key) setText(t.empty, s.status === 'reconnecting' ? 'Reconectando con la fuente…' : s.status === 'connecting' ? 'Conectando con la fuente…' : 'Esperando video…');
}
function renderDock() {
  const list = sessions(), ids = new Set(list.map(s => s.id));
  for (const id of [...tiles.keys()]) if (!ids.has(id)) destroyTile(id);
  const rail = $('dock-rail');
  for (const s of list) {
    const t = tiles.get(s.id) || createTile(s);
    updateTile(t, s);
    if (t.node.nextSibling !== addTile && !t.node.isConnected) rail.insertBefore(t.node, addTile);
  }
  list.forEach((s, i) => { const node = tiles.get(s.id).node; if (rail.children[i] !== node) rail.insertBefore(node, rail.children[i]); });
  const max = S.data.max_active || 3;
  addTile.hidden = addTile.disabled = list.length >= max;
  addTile.title = addTile.disabled ? `Ya hay ${max} directos grabándose` : 'Grabar otro directo';
  $('dock').classList.toggle('empty', !list.length);
  const lives = list.filter(s => !s.vod).length, ups = list.length - lives;
  setText($('dock-summary'), list.length ? [lives && `${lives} en directo`, ups && `${ups} ${ups === 1 ? 'video' : 'videos'} en análisis`].filter(Boolean).join(' · ') : 'Sin directos');
  setDockH(dockH);
}
setInterval(() => { const now = Date.now() / 1000; for (const t of tiles.values()) setText(t.time, t.s.vod ? `${Math.round(100 * t.s.analyzed / Math.max(1, t.s.analyzed + t.s.pending))} %` : hms(now - t.s.created)); }, 1000);

function liveEdge(t) { const v = t.video, seek = v.seekable; return t.hls?.liveSyncPosition ?? (seek.length ? Math.max(seek.start(seek.length - 1), seek.end(seek.length - 1) - 3) : null); }
// Rewind/fast-forward only moves this preview. The capture keeps recording at the
// live edge on the engine no matter where the viewer is.
function seekWindow(t) { const r = t.video.seekable; return r.length ? [r.start(0), r.end(r.length - 1)] : null; }
function seekTo(t, at) {
  const w = seekWindow(t); if (!w) return;
  const edge = liveEdge(t) ?? w[1];
  t.video.currentTime = Math.max(w[0], Math.min(edge, at));
  t.video.play().catch(() => {});
  updateScrub(t);
}
function showLag(t, behind) {
  const live = behind < 6;
  t.node.classList.toggle('behind', !live);
  setText(t.lag, live ? 'EN VIVO' : `−${mmss(behind)}`);
  t.lag.title = live ? 'Estás viendo el vivo' : 'Vas por detrás del vivo; la grabación sigue en vivo. Pulsa para volver.';
}
function updateScrub(t) {
  const w = seekWindow(t), r = t.range;
  t.node.classList.toggle('seekable', !!w && w[1] - w[0] > 8);
  if (!w || t.dragging) return;
  r.min = w[0].toFixed(1); r.max = w[1].toFixed(1); r.value = t.video.currentTime.toFixed(1);
  r.style.setProperty('--pos', (100 * (t.video.currentTime - w[0]) / Math.max(1, w[1] - w[0])) + '%');
  const edge = liveEdge(t) ?? w[1];
  showLag(t, t.video.paused ? Math.max(edge - t.video.currentTime, 6) : edge - t.video.currentTime);
  r.setAttribute('aria-valuetext', t.node.classList.contains('behind') ? `${mmss(edge - t.video.currentTime)} por detrás del vivo` : 'En vivo');
}
function syncPlay(t) {
  const paused = t.video.paused;
  t.play.replaceChildren(icon(paused ? 'play' : 'pause'));
  t.play.setAttribute('aria-label', paused ? 'Reanudar' : 'Pausar');
  t.play.title = paused ? 'Reanudar' : 'Pausar (la grabación sigue)';
  updateScrub(t);
}
setInterval(() => { for (const t of tiles.values()) updateScrub(t); }, 500);

function displayedFragment(t) {
  const time = t.video.currentTime, fragments = t.hls?.levels?.[t.hls.currentLevel]?.details?.fragments || [];
  const match = fragments.find(f => time >= f.start && time < f.start + f.duration);
  const name = (match?.relurl || '').split('/').at(-1);
  return /^preview_\d{3}_\d{6}\.m4s$/.test(name) ? {attempt: t.s.attempt, fragment: name, within: time - match.start} : null;
}
function muteTiles(except) { for (const t of tiles.values()) if (t !== except) { t.muted = true; t.video.muted = true; t.sound.replaceChildren(icon('mute')); t.sound.setAttribute('aria-label', 'Activar sonido'); } }
$('dock-rail').addEventListener('click', async e => {
  const node = e.target.closest('.tile'); if (!node) return;
  const t = tiles.get(node.dataset.sid); if (!t) return;
  const act = e.target.closest('[data-act]')?.dataset.act;
  if (!act) { if (!e.target.closest('.scrub') && Math.min(dockH, fitHeight()) < 250) setDockH(dockMax(), true); return; }
  if (act === 'sound') {
    const on = t.muted; muteTiles(t); t.muted = !on; t.video.muted = !on;
    t.sound.replaceChildren(icon(on ? 'sound' : 'mute')); t.sound.setAttribute('aria-label', on ? 'Silenciar' : 'Activar sonido');
    if (on) t.video.play().catch(() => {});
  } else if (act === 'edge') { const at = liveEdge(t); if (at !== null) t.video.currentTime = at; t.video.play().catch(() => {}); updateScrub(t); }
  else if (act === 'back') seekTo(t, t.video.currentTime - 10);
  else if (act === 'fwd') seekTo(t, t.video.currentTime + 10);
  else if (act === 'play') { if (t.video.paused) t.video.play().catch(() => {}); else t.video.pause(); }
  else if (act === 'full') { (document.fullscreenElement === node ? document.exitFullscreen() : node.requestFullscreen()).catch(() => toast('No se pudo cambiar a pantalla completa.', true)); }
  else if (act === 'open') { location.hash = '#directos'; requestAnimationFrame(() => flashLive(t.id)); }
  else if (act === 'mark') {
    if (t.markBusy) return;
    const point = displayedFragment(t);
    if (!point) return toast('Ese punto ya salió de la ventana del directo. Avanza un poco o pulsa EN VIVO y vuelve a marcar.', true);
    t.markBusy = true;
    try { await request('/api/mark/' + encodeURIComponent(t.id), 'POST', point); toast('Momento marcado. Aparecerá en Pistas y marcas en unos segundos.'); refresh(); }
    catch (err) { toast(err.message, true); } finally { t.markBusy = false; }
  }
});
$('dock-rail').addEventListener('keydown', e => {
  const node = e.target.closest('.tile'); if (!node || e.target !== node) return;
  const t = tiles.get(node.dataset.sid); if (!t) return;
  if (e.key === 'ArrowLeft') { seekTo(t, t.video.currentTime - 10); e.preventDefault(); }
  else if (e.key === 'ArrowRight') { seekTo(t, t.video.currentTime + 10); e.preventDefault(); }
  else if (e.key === ' ' || e.key === 'k') { if (t.video.paused) t.video.play().catch(() => {}); else t.video.pause(); e.preventDefault(); }
  else if (e.key === 'l' || e.key === 'End') { const at = liveEdge(t); if (at !== null) { t.video.currentTime = at; t.video.play().catch(() => {}); } e.preventDefault(); }
});
function flashLive(id) { const card = document.getElementById('live-' + id); if (!card) return; card.scrollIntoView({block: 'center', behavior: 'smooth'}); card.classList.add('flash'); setTimeout(() => card.classList.remove('flash'), 1600); }

// ---------- add a live ----------
function openAdd() {
  const d = S.data || {};
  $('add-url').value = ''; $('add-lang').value = d.language || 'auto';
  $('add-batch').checked = localStorage.getItem('cs-keep-batch') !== '0';
  setText($('add-error'), '');
  $('add-dialog').showModal(); $('add-url').focus();
}
$('add-cancel').addEventListener('click', () => $('add-dialog').close());
for (const id of ['add-live-2', 'panel-add']) $(id).addEventListener('click', openAdd);
$('add-form').addEventListener('submit', async e => {
  e.preventDefault();
  const go = $('add-go'); if (go.disabled) return;
  localStorage.setItem('cs-keep-batch', $('add-batch').checked ? '1' : '0');
  go.disabled = true; setText($('add-error'), '');
  try {
    await request('/api/start', 'POST', {url: $('add-url').value.trim(), language: $('add-lang').value, review_minutes: $('add-batch').checked ? 60 : 0});
    $('add-dialog').close(); toast('Conectando con el directo…'); await refresh();
  } catch (err) { setText($('add-error'), err.message); }
  finally { go.disabled = false; }
});

// ---------- clip gallery ----------
const galleries = {panel: new Map(), watchlist: new Map()};
function filteredClips() {
  const q = norm($('search').value.trim());
  return clips().filter(c => {
    if (S.filter === 'pending' && c.kept) return false;
    if (S.filter === 'kept' && !c.kept) return false;
    if (S.filter === 'watch' && !c.watchlist) return false;
    if (S.filter === 'published' && !publishInfo(c).published) return false;
    if (S.filter === 'unpublished' && publishInfo(c).published) return false;
    if (!q) return true;
    const i = clipInfo(c);
    return norm(`${i.title} ${i.text} ${i.channel} ${i.moment || ''}`).includes(q);
  });
}
for (const b of document.querySelectorAll('[data-filter]')) b.addEventListener('click', () => {
  S.filter = b.dataset.filter;
  for (const x of document.querySelectorAll('[data-filter]')) x.setAttribute('aria-pressed', String(x === b));
  renderPanel();
});
$('search').addEventListener('input', () => renderPanel());

const PLAT_SHORT = {instagram: 'IG', tiktok: 'TikTok', facebook: 'FB', youtube: 'YT', threads: 'Threads', x: 'X', twitter: 'X'};
function publishInfo(c) {
  // A draft finished by hand in the provider comes back published with a public link.
  const done = r => r.status === 'published' && r.public_url;
  const rows = S.social[c.id] || [], live = rows.filter(r => r.mode !== 'draft' || done(r));
  const names = list => [...new Set(list.map(r => PLAT_SHORT[r.platform] || r.platform))].join(' · ');
  const pub = live.filter(r => r.status === 'published'), bad = live.filter(r => ['failed', 'error'].includes(r.status));
  const wait = live.filter(r => !['published', 'failed', 'error', 'scheduled'].includes(r.status)), sched = live.filter(r => r.status === 'scheduled');
  const drafts = rows.filter(r => r.mode === 'draft' && !done(r));
  const tags = [];
  if (pub.length) tags.push(['pub', 'Publicado · ' + names(pub)]);
  if (wait.length) tags.push(['wait', 'Publicando · ' + names(wait)]);
  if (sched.length) tags.push(['wait', 'Programado · ' + names(sched)]);
  if (bad.length) tags.push(['bad', 'Error · ' + names(bad)]);
  if (drafts.length) tags.push(['', 'Borrador · ' + names(drafts)]);
  return {published: pub.length > 0, tags, urls: pub.map(r => r.public_url).filter(Boolean)};
}
function cardKey(c) { const i = clipInfo(c); return JSON.stringify([i.title, i.origin, i.moment, Math.round(i.length), i.framing, i.captions, i.channel, c.kept, c.watchlist, S.sel.has(c.id), publishInfo(c).tags]); }
function createCard(c) {
  const i = clipInfo(c);
  const chips = el('div', {class: 'chips'}, i.origin !== 'Automático' && el('span', {class: 'chip origin'}, i.origin), i.moment && el('span', {class: 'chip moment'}, i.moment));
  const watch = el('button', {type: 'button', dataset: {act: 'watch'}, 'aria-pressed': String(!!c.watchlist), 'aria-label': c.watchlist ? 'Quitar de Watchlist' : 'Mover a Watchlist', title: c.watchlist ? 'Quitar de Watchlist' : 'Mover a Watchlist'}, icon('star'));
  const picked = S.sel.has(c.id), pi = publishInfo(c);
  const card = el('article', {class: 'card' + (picked ? ' selected' : ''), dataset: {id: c.id}, tabIndex: 0, 'aria-label': i.title},
    el('div', {class: 'card-media', dataset: {act: 'view'}},
      el('button', {type: 'button', class: 'card-select', dataset: {act: 'select'}, 'aria-pressed': String(picked), 'aria-label': picked ? 'Quitar de la selección' : 'Seleccionar para publicar', title: picked ? 'Quitar de la selección' : 'Seleccionar para publicar'}),
      el('img', {src: `/api/clip/${encodeURIComponent(c.id)}/poster.jpg`, alt: '', loading: 'lazy', decoding: 'async'}),
      el('video', {muted: true, playsInline: true, loop: true, preload: 'none'}),
      el('div', {class: 'shade'}), chips,
      el('span', {class: 'dur'}, mmss(i.length)),
      el('div', {class: 'progress'}, el('i')),
      el('div', {class: 'card-actions'},
        el('button', {type: 'button', dataset: {act: 'view'}, 'aria-label': 'Ver clip', title: 'Ver'}, icon('eye')),
        watch,
        el('button', {type: 'button', class: 'del', dataset: {act: 'delete'}, 'aria-label': 'Eliminar clip', title: 'Eliminar'}, icon('trash')))),
    el('div', {class: 'card-body'},
      el('h3', {}, i.title),
      el('p', {}, `${i.channel} · ${ago(c.created)}`),
      el('div', {class: 'tags'},
        ...pi.tags.map(([cls, text]) => el('span', {class: 'tag ' + (cls === 'pub' ? 'ok pub' : cls === 'bad' ? 'bad' : cls === 'wait' ? 'wait' : '')}, text)),
        c.kept && !pi.published ? el('span', {class: 'tag ok'}, 'Aprobado') : null,
        !c.kept && !pi.tags.length ? el('span', {class: 'tag'}, 'Sin revisar') : null,
        c.watchlist ? el('span', {class: 'tag watch'}, 'Watchlist') : null)));
  card.dataset.key = cardKey(c);
  const v = card.querySelector('video');
  v.addEventListener('timeupdate', () => { if (v.duration) card.querySelector('.progress i').style.width = (100 * v.currentTime / v.duration) + '%'; });
  return card;
}
function renderGrid(name, list) {
  const grid = $('grid-' + name), cache = galleries[name], ids = new Set(list.map(c => c.id));
  for (const [id, card] of cache) if (!ids.has(id)) { stopPreview(card); card.remove(); cache.delete(id); }
  list.forEach((c, index) => {
    let card = cache.get(c.id);
    if (card && card.dataset.key !== cardKey(c)) { const fresh = createCard(c); if (card.classList.contains('playing')) stopPreview(card); card.replaceWith(fresh); card = fresh; cache.set(c.id, card); }
    if (!card) { card = createCard(c); cache.set(c.id, card); }
    if (grid.children[index] !== card) grid.insertBefore(card, grid.children[index] || null);
  });
}
function renderPanel() {
  const all = clips(), list = filteredClips();
  const pending = all.filter(c => !c.kept).length, watch = all.filter(c => c.watchlist).length;
  for (const id of [...S.sel]) if (!clipById(id)) S.sel.delete(id);
  const published = all.filter(c => publishInfo(c).published).length;
  setText($('panel-sub'), !all.length ? 'Aquí aparecen los clips de tus directos y videos.' : pending ? `${pending} ${pending === 1 ? 'clip espera' : 'clips esperan'} tu revisión.` : 'Todo revisado.');
  const n = {all: all.length, pending, kept: all.length - pending, published, unpublished: all.length - published, watch};
  for (const b of document.querySelectorAll('[data-filter]')) b.dataset.n = n[b.dataset.filter];
  renderGrid('panel', list);
  renderBulk();
  const empty = $('empty-panel');
  empty.hidden = !!list.length;
  if (!list.length) {
    const key = all.length ? 'filter' : 'none';
    if (empty.dataset.key !== key) {
      empty.dataset.key = key;
      empty.replaceChildren(...(all.length
        ? [el('h2', {}, 'Ningún clip coincide'), el('p', {}, 'Cambia el filtro o la búsqueda.')]
        : [el('h2', {}, 'Aún no hay clips'), el('p', {}, 'Aparecen cuando el sistema encuentra un momento completo, cuando conviertes una pista en clip o cuando la IA termina un lote.'),
           el('div', {class: 'row'}, el('button', {type: 'button', class: 'primary', onclick: openAdd}, icon('plus'), 'Añadir directo'), el('a', {class: 'button', href: '#lotes'}, 'Ver lotes para la IA'))]));
    }
  }
  renderAttention();
}
function toggleSelect(id) {
  if (S.sel.has(id)) S.sel.delete(id); else S.sel.add(id);
  renderPanel();
}
function renderBulk() {
  const n = S.sel.size;
  $('bulk-bar').hidden = !n || S.view !== 'panel';
  document.body.classList.toggle('selecting', n > 0);
  if (!n) return;
  const unapproved = [...S.sel].filter(id => !clipById(id)?.kept).length;
  setText($('bulk-count'), `${n} ${n === 1 ? 'clip seleccionado' : 'clips seleccionados'}` + (unapproved ? ` · ${unapproved} sin aprobar` : ''));
  $('bulk-send').disabled = S.data?.social_publish !== true;
}
$('bulk-clear').addEventListener('click', () => { S.sel.clear(); renderPanel(); });
$('bulk-all').addEventListener('click', () => { for (const c of filteredClips()) S.sel.add(c.id); renderPanel(); });
$('bulk-send').addEventListener('click', () => openSocialSend(clips().filter(c => S.sel.has(c.id)).map(c => c.id)));
function renderAttention() {
  const items = [];
  const broken = sessions().filter(s => s.errors);
  for (const s of broken) items.push(['#directos', s.errors, `minuto(s) con error en ${s.channel || platform(s.url)}`, 'warn']);
  const box = $('attention'), key = JSON.stringify(items);
  box.hidden = !items.length;
  if (box.dataset.key !== key) { box.dataset.key = key; box.replaceChildren(...items.map(([href, n, label, cls]) => el('a', {href, class: cls}, el('b', {}, n), label, ' →'))); }
}
function renderWatchlist() {
  const list = clips().filter(c => c.watchlist);
  renderGrid('watchlist', list);
  const empty = $('empty-watchlist'); empty.hidden = !!list.length;
  if (!list.length && !empty.childElementCount) empty.append(el('h2', {}, 'Tu Watchlist está vacía'), el('p', {}, 'Pasa el cursor por un clip y pulsa la estrella para apartarlo aquí.'));
}

// hover-to-play with a short intent delay so sweeping across the grid stays calm
function startPreview(card) {
  const c = clipById(card.dataset.id); if (!c) return;
  const v = card.querySelector('video');
  if (!v.getAttribute('src')) v.src = media(c);
  v.currentTime = 0;
  v.play().then(() => card.classList.add('playing')).catch(() => {});
}
function stopPreview(card) {
  clearTimeout(card._hover);
  const v = card.querySelector('video'); if (!v) return;
  card.classList.remove('playing'); v.pause();
  if (v.getAttribute('src')) { v.removeAttribute('src'); v.load(); }
}
function stopAllPreviews() { for (const cache of Object.values(galleries)) for (const card of cache.values()) if (card.classList.contains('playing') || card._hover) stopPreview(card); }
for (const name of ['panel', 'watchlist']) {
  const grid = $('grid-' + name);
  grid.addEventListener('pointerover', e => {
    if (e.pointerType !== 'mouse') return;
    const media_ = e.target.closest('.card-media'); if (!media_ || media_.contains(e.relatedTarget)) return;
    const card = media_.closest('.card'); clearTimeout(card._hover); card._hover = setTimeout(() => { card._hover = null; startPreview(card); }, 140);
  });
  grid.addEventListener('pointerout', e => {
    const media_ = e.target.closest('.card-media'); if (!media_ || media_.contains(e.relatedTarget)) return;
    const card = media_.closest('.card'); card._hover = null; stopPreview(card);
  });
  grid.addEventListener('click', e => {
    const card = e.target.closest('.card'); if (!card) return;
    const act = e.target.closest('[data-act]')?.dataset.act; const id = card.dataset.id;
    if (act === 'select') toggleSelect(id);
    else if (act === 'watch') toggleWatch(id);
    else if (act === 'delete') deleteClip(id);
    else if (act === 'view') openViewer(name === 'panel' ? filteredClips() : clips().filter(c => c.watchlist), id);
  });
  grid.addEventListener('keydown', e => {
    const card = e.target.closest('.card'); if (!card || e.target !== card) return;
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openViewer(name === 'panel' ? filteredClips() : clips().filter(c => c.watchlist), card.dataset.id); }
    if (e.key === 'Delete') deleteClip(card.dataset.id);
  });
}

async function toggleWatch(id) {
  const c = clipById(id); if (!c) return;
  const on = !c.watchlist; c.watchlist = on ? 1 : 0; render();
  try { await request('/api/clip/' + encodeURIComponent(id) + '/watchlist', 'POST', {on}); toast(on ? 'Movido a Watchlist.' : 'Quitado de Watchlist.'); }
  catch (err) { c.watchlist = on ? 0 : 1; toast(err.message, true); }
  refresh();
}
async function deleteClip(id) {
  const c = clipById(id); if (!c) return;
  if (!await confirmAsk('¿Eliminar este clip?', `«${clipInfo(c).title}» y sus subtítulos se borran de este equipo. No se puede deshacer.`, 'Eliminar')) return;
  try { await request('/api/clip/' + encodeURIComponent(id), 'DELETE'); toast('Clip eliminado.'); }
  catch (err) { toast(err.message, true); }
  await refresh();
}

// ---------- clip viewer ----------
function openViewer(list, id) {
  stopAllPreviews();
  S.vids = list.map(c => c.id); S.vid = id;
  muteTiles();
  showViewerClip();
  if (!$('viewer').open) $('viewer').showModal();
  $('v-video').play().catch(() => {});
}
function showViewerClip() {
  let c = clipById(S.vid);
  if (!c) { // deleted meanwhile: move on, or close
    const next = S.vids.find(id => clipById(id));
    if (!next) { $('viewer').close(); return; }
    S.vid = next; c = clipById(next);
  }
  const i = clipInfo(c), v = $('v-video'), link = media(c);
  if (v.dataset.src !== link) { v.dataset.src = link; v.src = link; v.poster = `/api/clip/${encodeURIComponent(c.id)}/poster.jpg`; v.play().catch(() => {}); }
  const chipsKey = JSON.stringify([i.origin, i.moment, c.kept, c.watchlist]);
  if ($('v-chips').dataset.key !== chipsKey) {
    $('v-chips').dataset.key = chipsKey;
    $('v-chips').replaceChildren(...[i.origin !== 'Automático' && el('span', {class: 'chip origin'}, i.origin), i.moment && el('span', {class: 'chip moment'}, i.moment), c.kept ? el('span', {class: 'chip origin'}, 'Aprobado') : null, c.watchlist ? el('span', {class: 'chip moment'}, 'Watchlist') : null].filter(Boolean));
  }
  setText($('v-title'), i.title);
  setText($('v-line'), [i.channel, mmss(i.length), i.lang, ago(c.created)].filter(Boolean).join(' · '));
  const sent = (S.social[c.id] || []).filter(r => r.status === 'published' && r.public_url), sentKey = JSON.stringify(sent.map(r => r.public_url));
  $('v-sent').hidden = !sent.length;
  if ($('v-sent').dataset.key !== sentKey) { $('v-sent').dataset.key = sentKey; $('v-sent').replaceChildren('Publicado en', ...sent.map(r => el('a', {href: r.public_url, target: '_blank', rel: 'noopener noreferrer'}, socialPlatform(r)))); }
  const facts = [['Fuente', [i.channel, i.platform].filter(Boolean).join(' · ')], ['Momento', i.moment || 'Sin clasificar'], ['Origen', i.origin],
    ['Encuadre', i.framing || '—'], ['Subtítulos', i.captions], ['Creado', dateTime(c.created)]];
  const factsKey = JSON.stringify(facts);
  if ($('v-facts').dataset.key !== factsKey) { $('v-facts').dataset.key = factsKey; $('v-facts').replaceChildren(...facts.flatMap(([k, val]) => [el('dt', {}, k), el('dd', {}, val)])); }
  setText($('v-text'), i.text || 'No hay transcripción.');
  $('v-download').href = link; $('v-download').download = `periodclips-${c.id.slice(0, 8)}.mp4`;
  $('v-watch').setAttribute('aria-pressed', String(!!c.watchlist));
  setText($('v-watch').querySelector('span'), c.watchlist ? 'En Watchlist' : 'Añadir a Watchlist');
  $('v-social').hidden = S.data?.social_publish !== true;
  setText($('v-social'), sent.length ? 'Publicar en otra red' : c.kept ? 'Publicar' : 'Aprobar y publicar');
  $('v-social').classList.toggle('primary', !sent.length); $('v-keep').hidden = !!c.kept;
  $('v-keep').disabled = !!c.kept; setText($('v-keep').querySelector('span'), c.kept ? 'Aprobado' : 'Aprobar');
  const pos = S.vids.indexOf(S.vid);
  $('v-prev').disabled = pos <= 0; $('v-next').disabled = pos < 0 || pos >= S.vids.length - 1;
  setText($('v-pos'), pos >= 0 ? `${pos + 1} de ${S.vids.length}` : '');
  configureDraft(c.id,!!i.viral && S.data?.draft_editor===true);
  const vb = $('v-viral'); vb.hidden = !i.viral;
  if (i.viral && vb.dataset.id !== c.id) {
    vb.dataset.id = c.id;
    setText($('v-post'), i.viral.post_caption || '');
    $('v-origin').href = i.viral.item?.url || '#';
    $('r-views').value = ''; setText($('r-note'), 'Las vistas que anotes enseñan al sistema qué creadores, categorías y duraciones funcionan con tu audiencia.');
    request('/api/clip/' + encodeURIComponent(c.id) + '/results').then(r => {
      if (vb.dataset.id !== c.id || !r.views && r.views !== 0) return;
      $('r-views').value = r.views; $('r-platform').value = r.platform;
      setText($('r-note'), `Último dato guardado: ${num.format(r.views)} vistas en ${r.platform}. Puedes corregirlo.`);
    }).catch(() => {});
  }
}
const draftPath = id => '/api/clip/' + encodeURIComponent(id) + '/draft';
function configureDraft(id, viral) {
  const box=$('v-draft');
  box.hidden=!viral;
  if (box.dataset.id===id) return;
  box.dataset.id=id; box.open=false; $('draft-form').hidden=true;
  const source=$('draft-source'); source.pause(); source.removeAttribute('src'); source.load();
  setText($('draft-note'),'');
}
function draftTimes() {
  for (const side of ['in','out']) setText($('draft-'+side+'-time'), Number($('draft-'+side).value).toFixed(2)+' s');
}
for (const side of ['in','out']) $('draft-'+side).addEventListener('input', e=>{
  draftTimes(); const v=$('draft-source'); if (v.readyState) v.currentTime=Number(e.target.value);
});
$('v-draft').addEventListener('toggle', async e=>{
  const box=e.currentTarget, form=$('draft-form'), source=$('draft-source');
  if (!box.open) { source.pause(); return; }
  $('v-video').pause();
  if (!form.hidden) return;
  const id=box.dataset.id;
  setText($('draft-note'),'Cargando material original…');
  try {
    const plan=await request(draftPath(id));
    if (id!==box.dataset.id || !box.open) return;
    source.src=draftPath(id)+'/source';
    $('draft-srt').href='/api/clip/'+encodeURIComponent(id)+'/subtitles.srt';
    for (const [side,time] of [['in',plan.start],['out',plan.end]]) {
      const input=$('draft-'+side); input.max=plan.duration; input.value=time;
    }
    draftTimes();
    $('draft-title').value=plan.title||'';
    $('draft-teaser').disabled=!plan.hook; $('draft-teaser').checked=!!plan.teaser; $('draft-clean').checked=!!plan.clean_audio; $('draft-framing').value=plan.framing_mode||'auto';
    $('draft-lines').replaceChildren(...plan.speech.map(line=>el('label',{},
      `${Number(line.start).toFixed(2)} s · Subtítulos`,el('textarea',{maxLength:360,rows:2,value:line.text}))));
    form.hidden=false;
    setText($('draft-note'),'La versión anterior se conserva. Los cortes se ajustan a los límites de palabra cuando hay tiempos disponibles.');
  } catch (err) { if (id===box.dataset.id) setText($('draft-note'),err.message); }
});
$('draft-source').addEventListener('play',()=>$('v-video').pause());
$('v-video').addEventListener('play',()=>$('draft-source').pause());
$('viewer').addEventListener('close',()=>{$('v-draft').open=false; $('draft-source').pause();});
$('draft-form').addEventListener('submit', async e=>{
  e.preventDefault(); const id=$('v-draft').dataset.id, save=$('draft-save');
  const start=$('draft-in').valueAsNumber,end=$('draft-out').valueAsNumber;
  if (end-start<2) { setText($('draft-note'),'Selecciona al menos dos segundos.'); return; }
  save.disabled=true;
  $('draft-source').pause();
  setText($('draft-note'),'Renderizando la nueva versión…');
  try {
    const r=await request(draftPath(id),'POST',{start,end,title:$('draft-title').value,
      teaser:$('draft-teaser').checked,clean_audio:$('draft-clean').checked,framing_mode:$('draft-framing').value,captions:[...$('draft-lines').querySelectorAll('textarea')].map(x=>x.value)},300000);
    await refresh();
    if ($('viewer').open && S.vid===id && clipById(r.id)) {
      S.vid=r.id; S.vids.splice(S.vids.indexOf(id)+1,0,r.id); showViewerClip();
    }
    toast('Nueva versión en el Panel, pendiente de aprobación.');
  } catch (err) { if ($('v-draft').dataset.id===id) setText($('draft-note'),err.message); }
  finally { save.disabled=false; }
});

$('v-copy').addEventListener('click', async () => {
  try { await navigator.clipboard.writeText($('v-post').textContent); toast('Texto copiado.'); } catch { toast('No se pudo copiar.', true); }
});
$('v-results').addEventListener('submit', async e => {
  e.preventDefault();
  try {
    const r = await request('/api/clip/' + encodeURIComponent(S.vid) + '/results', 'PUT', {platform: $('r-platform').value, views: $('r-views').valueAsNumber});
    toast(r.weight > 0.3 ? 'Guardado. Funcionó mejor que tu media: el sistema buscará más como este.' : r.weight < -0.3 ? 'Guardado. Rindió por debajo de tu media: el sistema lo tendrá en cuenta.' : 'Resultado guardado.');
    setText($('r-note'), `Último dato guardado: ${num.format($('r-views').valueAsNumber)} vistas. Puedes corregirlo.`);
    D.at = 0;
  } catch (err) { toast(err.message, true); }
});
function stepViewer(delta) { const pos = S.vids.indexOf(S.vid) + delta; if (pos >= 0 && pos < S.vids.length) { S.vid = S.vids[pos]; showViewerClip(); } }
$('v-prev').addEventListener('click', () => stepViewer(-1));
$('v-next').addEventListener('click', () => stepViewer(1));
$('v-close').addEventListener('click', () => $('viewer').close());
$('viewer').addEventListener('close', () => { const v = $('v-video'); v.pause(); v.removeAttribute('src'); delete v.dataset.src; v.load(); });
$('viewer').addEventListener('click', e => { if (e.target === $('viewer')) $('viewer').close(); });
$('viewer').addEventListener('keydown', e => {
  if (e.target.tagName === 'VIDEO' || e.target.tagName === 'INPUT') return;
  if (e.key === 'ArrowRight') stepViewer(1); if (e.key === 'ArrowLeft') stepViewer(-1);
});
$('v-watch').addEventListener('click', () => toggleWatch(S.vid));
$('v-keep').addEventListener('click', async () => {
  try { await request('/api/clip/' + encodeURIComponent(S.vid) + '/keep', 'POST', {}); toast('Clip aprobado. El sistema tendrá en cuenta este tipo de momento.'); }
  catch (err) { toast(err.message, true); }
  refresh();
});
$('v-delete').addEventListener('click', () => deleteClip(S.vid));

// ---------- directos ----------
const liveCards = new Map();
function createLiveCard(s) {
  const r = {};
  r.badge = el('span', {class: 'badge'}); r.since = el('span', {class: 'small'});
  r.title = el('h2'); r.url = el('a', {target: '_blank', rel: 'noopener'}); r.lang = el('span');
  const stat = label => { const b = el('b'); return [b, el('div', {}, b, el('span', {}, label))]; };
  let box; [r.analyzed, box] = stat('min analizados'); const s1 = box;
  [r.pending, box] = stat('en espera'); const s2 = box;
  [r.leads, box] = stat('pistas'); const s3 = box;
  [r.reconnects, box] = stat('reconexiones'); const s4 = box;
  r.batchText = el('span', {class: 'small'}); r.batchBar = el('i');
  r.batchLine = el('div', {}, r.batchText, el('div', {class: 'bar'}, r.batchBar));
  r.stop = el('button', {type: 'button', class: 'danger'}, 'Detener');
  r.batch = el('button', {type: 'button'});
  r.retry = el('button', {type: 'button'}, 'Reintentar análisis');
  r.events = el('ul', {class: 'events'});
  r.eval = el('div', {class: 'small'});
  r.replaceUrl = el('input', {type: 'url', placeholder: 'Nuevo enlace para esta captura', required: true});
  r.replaceLang = el('select', {}, ...Object.entries({auto: 'Detectar', es: 'Español', en: 'English'}).map(([v, t]) => el('option', {value: v}, t)));
  r.replace = el('form', {class: 'replace'}, r.replaceUrl, r.replaceLang, el('button', {type: 'submit'}, 'Reemplazar'));
  r.trim = el('input', {type: 'number', step: 1, min: -1500, max: 1500, value: 0, 'aria-label': 'Desfase en milisegundos'});
  r.trimApply = el('button', {type: 'button'}, 'Aplicar y reconectar');
  r.node = el('article', {class: 'live-card', id: 'live-' + s.id},
    el('div', {class: 'live-main'},
      el('div', {class: 'row'}, r.badge, r.since),
      r.title, el('p', {class: 'url'}, r.url, ' · ', r.lang),
      el('div', {class: 'stats'}, s1, s2, s3, s4), r.batchLine),
    el('div', {class: 'live-side'}, r.stop, r.batch, r.retry),
    el('div', {class: 'live-extra'},
      el('details', {}, el('summary', {}, 'Actividad'), r.events),
      el('details', {}, el('summary', {}, 'Prueba editorial'), r.eval),
      el('details', {}, el('summary', {}, 'Reemplazar fuente'), el('p', {class: 'small'}, 'Detiene solo esta captura y empieza la nueva en su lugar.'), r.replace),
      el('details', {}, el('summary', {}, 'Sincronía de audio'), el('p', {class: 'small'}, 'Un valor positivo retrasa la voz. Aplicarlo reconecta esta captura.'),
        el('div', {class: 'trim-row'}, r.trim, r.trimApply))));
  r.stop.addEventListener('click', async () => {
    if (!await confirmAsk('¿Detener esta grabación?', 'Se guarda el minuto en curso y se cierra su lote si lo tiene.', 'Detener')) return;
    try { await request('/api/stop/' + encodeURIComponent(r.s.id), 'POST', {}); toast('Guardando el minuto en curso…'); } catch (err) { toast(err.message, true); }
    refresh();
  });
  r.batch.addEventListener('click', async () => {
    const own = (S.data.batches || []).find(b => b.session_id === r.s.id && b.status === 'collecting');
    try {
      if (own) { await request('/api/batch/' + encodeURIComponent(own.id) + '/finish', 'POST', {}); toast('Lote cerrado y listo para la IA.'); }
      else { await request('/api/batch/' + encodeURIComponent(r.s.id), 'POST', {minutes: 60}); toast('Se guardarán los próximos 60 min analizados.'); }
    } catch (err) { toast(err.message, true); }
    refresh();
  });
  r.retry.addEventListener('click', async () => { try { await request('/api/retry/' + encodeURIComponent(r.s.id), 'POST', {}); toast('Análisis en cola.'); } catch (err) { toast(err.message, true); } refresh(); });
  r.replace.addEventListener('submit', async e => {
    e.preventDefault();
    try { await request('/api/switch', 'POST', {url: r.replaceUrl.value.trim(), language: r.replaceLang.value, sid: r.s.id, review_minutes: 60}); toast('Captura reemplazada. Conectando…'); r.replaceUrl.value = ''; }
    catch (err) { toast(err.message, true); }
    refresh();
  });
  r.trim.addEventListener('input', () => { r.trimDirty = true; });
  r.trimApply.addEventListener('click', async () => {
    if (!r.trim.reportValidity()) return;
    try { await request('/api/trim', 'POST', {ms: Number(r.trim.value) || 0, sid: r.s.id}); r.trimDirty = false; toast('Ajuste guardado. Reconectando…'); } catch (err) { toast(err.message, true); }
    refresh();
  });
  liveCards.set(s.id, r);
  return r;
}
function updateLiveCard(r, s) {
  r.s = s;
  r.badge.dataset.tone = s.status === 'recording' && !s.vod ? 'live' : 'warn';
  setText(r.badge, s.vod ? (s.status === 'analyzing' ? 'Video subido · analizando' : 'Video subido · descargando') : STATUS[s.status] || s.status);
  setText(r.since, `desde ${clockTime(s.created)}`);
  setText(r.title, s.title || s.channel || 'Identificando la fuente…');
  r.url.href = s.url; setText(r.url, `${s.channel ? s.channel + ' · ' : ''}${platform(s.url)}`);
  setText(r.lang, LANGS[s.language] || 'Idioma automático');
  setText(r.analyzed, s.analyzed); setText(r.pending, s.pending); setText(r.leads, s.leads); setText(r.reconnects, s.reconnects || 0);
  const own = (S.data.batches || []).find(b => b.session_id === s.id && b.status === 'collecting');
  r.batchLine.hidden = !own;
  if (own) { setText(r.batchText, `Lote para la IA: ${num.format(own.seconds / 60)} de ${Math.round(own.target_seconds / 60)} min guardados`); r.batchBar.style.width = Math.min(100, 100 * own.seconds / own.target_seconds) + '%'; }
  setText(r.batch, own ? 'Cerrar lote ahora' : 'Guardar 60 min para la IA');
  r.retry.hidden = !s.errors;
  const evKey = JSON.stringify(s.events);
  if (r.events.dataset.key !== evKey) {
    r.events.dataset.key = evKey;
    r.events.replaceChildren(...(s.events.length ? s.events.map(e => el('li', {class: e.kind === 'error' ? 'bad' : ''}, el('time', {}, clockTime(e.created)), e.message)) : [el('li', {}, 'Sin actividad registrada.')]));
  }
  const ev = s.eval;
  if (ev) setText(r.eval, `Sugerencias: ${ev.suggested.good} buenas · ${ev.suggested.context} sin contexto · ${ev.suggested.reject} descartadas. Tus marcas: ${ev.marked.good} buenas. Cobertura de tus buenas marcas: ${ev.coverage.found} encontradas · ${ev.coverage.missed} omitidas · ${ev.coverage.unchecked} sin comprobar. ${ev.unrated_ready} fragmentos sin valorar.`);
  if (!r.trimDirty && document.activeElement !== r.trim) r.trim.value = S.data.audio_trim_ms ?? 0;
  if (!r.replaceUrl.value && document.activeElement !== r.replaceLang) r.replaceLang.value = s.language || 'auto';
}
function renderLive() {
  const list = sessions(), box = $('live-list'), ids = new Set(list.map(s => s.id));
  for (const [id, r] of liveCards) if (!ids.has(id)) { r.node.remove(); liveCards.delete(id); }
  setText($('live-sub'), list.length ? `${list.length} de ${S.data.max_active || 3} directos en grabación. Cada uno se graba, se analiza y puede guardar una hora completa para la IA.` : `Hasta ${S.data.max_active || 3} directos a la vez. Cada uno se graba, se analiza y puede guardar una hora completa para la IA.`);
  $('add-live-2').disabled = list.length >= (S.data.max_active || 3);
  if (!list.length) {
    const last = S.data.session;
    const key = 'empty|' + (last?.id || '');
    if (box.dataset.key !== key) {
      box.dataset.key = key;
      box.replaceChildren(el('div', {class: 'empty'}, el('h2', {}, 'No hay directos en grabación'),
        el('p', {}, last ? `Última captura: ${last.source?.title || last.url} · ${STATUS[last.status] || last.status}` : 'Pega el enlace de un directo autorizado de YouTube o Twitch.'),
        el('div', {class: 'row'}, el('button', {type: 'button', class: 'primary', onclick: openAdd}, icon('plus'), 'Añadir directo'))));
    }
    return;
  }
  if (box.dataset.key?.startsWith('empty')) { box.replaceChildren(); }
  box.dataset.key = 'list';
  list.forEach((s, index) => {
    const r = liveCards.get(s.id) || createLiveCard(s);
    updateLiveCard(r, s);
    if (box.children[index] !== r.node) box.insertBefore(r.node, box.children[index] || null);
  });
}

// ---------- pistas y marcas ----------
const leadCards = new Map();
let leadMedia = '', rating = false, exporting = false, editLead = null;
for (const b of document.querySelectorAll('[data-lead-filter]')) b.addEventListener('click', () => {
  S.leadFilter = b.dataset.leadFilter;
  for (const x of document.querySelectorAll('[data-lead-filter]')) x.setAttribute('aria-pressed', String(x === b));
  renderLeads();
});
function leadLabel(l) { return l.kind === 'story' ? (l.reason || '').split(' · ')[0] || KINDS.story : KINDS[l.kind] || 'Pista'; }
function filteredLeads() {
  return (S.data.review_leads || []).filter(l => S.leadFilter === 'all' || (S.leadFilter === 'unrated' ? l.status === 'ready' && !l.verdict : S.leadFilter === 'manual' ? l.kind === 'manual' : l.kind !== 'manual'));
}
function createLeadCard(l) {
  const ready = l.status === 'ready';
  const thumb = el('span', {class: 'thumb'}, ready ? 'Cargando…' : l.status === 'preparing' ? 'Preparando…' : 'Incompleto');
  if (ready) { const img = el('img', {src: `/api/review/${encodeURIComponent(l.id)}/poster.jpg`, alt: '', loading: 'lazy'}); img.addEventListener('error', () => { img.remove(); setText(thumb.firstChild || thumb, 'Sin miniatura'); }); thumb.append(img); }
  thumb.append(el('span', {class: 'chips'}, el('span', {class: 'chip ' + (l.kind === 'manual' ? 'origin' : 'moment')}, leadLabel(l)), l.verdict && el('span', {class: 'chip'}, VERDICTS[l.verdict])));
  const card = el('button', {type: 'button', class: 'lead', dataset: {id: l.id}, 'aria-pressed': 'false'}, thumb,
    el('span', {class: 'lead-meta'}, el('strong', {}, l.source_channel || l.source_title || 'Directo'), el('small', {}, `${clockTime(l.created)}${ready ? ' · ' + Math.round(l.duration) + ' s' : ''}`)));
  card.dataset.key = JSON.stringify([l.status, l.verdict, l.source_channel]);
  return card;
}
function renderLeads() {
  const all = S.data.review_leads || [], list = filteredLeads(), grid = $('lead-grid'), ids = new Set(list.map(l => l.id));
  for (const [id, card] of leadCards) if (!ids.has(id)) { card.remove(); leadCards.delete(id); }
  list.forEach((l, index) => {
    let card = leadCards.get(l.id);
    const key = JSON.stringify([l.status, l.verdict, l.source_channel]);
    if (card && card.dataset.key !== key) { const fresh = createLeadCard(l); card.replaceWith(fresh); card = fresh; leadCards.set(l.id, card); }
    if (!card) { card = createLeadCard(l); leadCards.set(l.id, card); }
    if (grid.children[index] !== card) grid.insertBefore(card, grid.children[index] || null);
  });
  if (!list.some(l => l.id === S.leadSel)) S.leadSel = list[0]?.id ?? null;
  for (const [id, card] of leadCards) card.setAttribute('aria-pressed', String(id === S.leadSel));
  const empty = $('empty-pistas');
  empty.hidden = !!list.length;
  if (!list.length) empty.replaceChildren(el('h2', {}, all.length ? 'Nada con este filtro' : 'Aún no hay pistas ni marcas'),
    el('p', {}, all.length ? 'Cambia el filtro.' : 'Mientras ves un directo arriba, pulsa «Marcar» para guardar ese momento con contexto.'));
  renderLeadDetail();
}
function renderLeadDetail() {
  const l = (S.data.review_leads || []).find(x => x.id === S.leadSel), box = $('lead-detail');
  box.hidden = !l;
  if (!l) { if (leadMedia) { leadMedia = ''; $('lead-video').removeAttribute('src'); $('lead-video').load(); } return; }
  const ready = l.status === 'ready', src = ready ? '/api/review/' + encodeURIComponent(l.id) + '/video' : '';
  if (src !== leadMedia) { leadMedia = src; const v = $('lead-video'); v.pause(); if (src) { v.src = src; v.poster = `/api/review/${encodeURIComponent(l.id)}/poster.jpg`; } else { v.removeAttribute('src'); v.load(); } }
  $('lead-video').hidden = !ready;
  const chipsKey = JSON.stringify([l.kind, l.verdict, l.source_channel]);
  if ($('lead-chips').dataset.key !== chipsKey) { $('lead-chips').dataset.key = chipsKey; $('lead-chips').replaceChildren(...[el('span', {class: 'chip origin'}, leadLabel(l)), l.source_channel && el('span', {class: 'chip'}, l.source_channel), l.verdict && el('span', {class: 'chip moment'}, VERDICTS[l.verdict])].filter(Boolean)); }
  setText($('lead-reason'), l.status === 'preparing' ? 'Preparando el fragmento con contexto antes y después…' : l.reason);
  for (const id of ['lead-jump', 'lead-download']) $(id).hidden = !ready;
  $('lead-download').href = src; $('lead-download').download = `${l.kind}-${l.id.slice(0, 8)}.mp4`;
  $('lead-discard').disabled = l.status === 'preparing';
  for (const b of document.querySelectorAll('[data-verdict]')) { b.disabled = rating || !ready; b.setAttribute('aria-pressed', String(l.verdict === b.dataset.verdict)); }
  $('lead-coverage').hidden = !(l.kind === 'manual' && l.verdict === 'good');
  for (const b of document.querySelectorAll('[data-coverage]')) { b.disabled = rating; b.setAttribute('aria-pressed', String((l.coverage ?? 'unchecked') === b.dataset.coverage)); }
  $('lead-edit').hidden = !ready;
  if (ready && editLead !== l.id) { editLead = l.id; const end = Math.floor(l.duration * 100) / 100; $('lead-in').value = 0; $('lead-out').value = end; $('lead-in').max = end; $('lead-out').max = end; $('lead-title').value = ''; }
}
$('lead-grid').addEventListener('click', e => { const card = e.target.closest('.lead'); if (card) { S.leadSel = card.dataset.id; renderLeads(); } });
async function saveFeedback(body) {
  const id = S.leadSel; if (!id || rating) return;
  rating = true; renderLeadDetail();
  try { await request('/api/review/' + encodeURIComponent(id) + '/feedback', 'PUT', body); toast('Valoración guardada.'); }
  catch (err) { toast(err.message, true); }
  finally { rating = false; await refresh(); }
}
for (const b of document.querySelectorAll('[data-verdict]')) b.addEventListener('click', () => {
  const l = (S.data.review_leads || []).find(x => x.id === S.leadSel);
  saveFeedback({verdict: b.dataset.verdict, coverage: b.dataset.verdict === 'good' ? l?.coverage ?? null : null});
});
for (const b of document.querySelectorAll('[data-coverage]')) b.addEventListener('click', () => saveFeedback({verdict: 'good', coverage: b.dataset.coverage === 'unchecked' ? null : b.dataset.coverage}));
$('lead-jump').addEventListener('click', () => { const l = (S.data.review_leads || []).find(x => x.id === S.leadSel), v = $('lead-video'); if (l && v.readyState) { v.currentTime = Math.min(l.anchor, v.duration); v.play().catch(() => {}); } });
for (const [button, field] of [['lead-set-in', 'lead-in'], ['lead-set-out', 'lead-out']]) $(button).addEventListener('click', () => { const v = $('lead-video'); if (v.readyState) $(field).value = Math.min(Number($(field).max), Math.round(v.currentTime * 100) / 100); });
$('lead-edit').addEventListener('submit', async e => {
  e.preventDefault();
  const id = S.leadSel, start = $('lead-in').valueAsNumber, end = $('lead-out').valueAsNumber;
  if (exporting || !id) return;
  if (!(end - start >= 1.999999)) return toast('Selecciona al menos 2 segundos.', true);
  exporting = true; $('lead-export').disabled = true; setText($('lead-export'), 'Creando clip y subtítulos…');
  try { await request('/api/review/' + encodeURIComponent(id) + '/clip', 'POST', {start, end, title: $('lead-title').value}, 480000); toast('Clip creado. Ya está en el Panel.'); }
  catch (err) { toast(err.message, true); }
  finally { exporting = false; $('lead-export').disabled = false; setText($('lead-export'), 'Crear clip 9:16'); await refresh(); }
});
$('lead-discard').addEventListener('click', async () => {
  const id = S.leadSel; if (!id) return;
  if (!await confirmAsk('¿Descartar este fragmento?', 'Se borra el video de revisión. Tu valoración, si la diste, se conserva para la prueba editorial.', 'Descartar')) return;
  const v = $('lead-video'); v.pause(); leadMedia = ''; v.removeAttribute('src'); v.load();
  try { await request('/api/review/' + encodeURIComponent(id), 'DELETE'); toast('Fragmento descartado.'); } catch (err) { toast(err.message, true); }
  await refresh();
});
$('lead-video').addEventListener('play', () => muteTiles());

// ---------- lotes ----------
const BATCH = {collecting: 'Guardando', ready: 'Listo para la IA'};
function renderBatches() {
  const list = S.data.batches || [], box = $('batch-list');
  const key = JSON.stringify(list.map(b => [b.id, b.status, Math.floor(b.seconds / 30), b.note, b.title]));
  if (box.dataset.key === key) return;
  box.dataset.key = key;
  if (!list.length) { box.replaceChildren(el('div', {class: 'empty'}, el('h2', {}, 'Aún no hay lotes'), el('p', {}, 'Al añadir un directo, deja marcada «Guardar 60 min completos para revisión con IA».'))); return; }
  box.replaceChildren(...list.map(b => {
    const bar = el('i'); bar.style.width = Math.min(100, 100 * b.seconds / b.target_seconds) + '%';
    return el('article', {class: 'batch'},
      el('div', {class: 'row'}, el('span', {class: 'badge', dataset: {tone: b.status === 'ready' ? 'ok' : 'warn'}}, BATCH[b.status] || b.status), el('span', {class: 'small'}, `desde ${dateTime(b.created)}`)),
      el('h2', {}, b.title || b.channel || b.url),
      el('div', {}, el('span', {class: 'small'}, `${num.format(b.seconds / 60)} de ${Math.round(b.target_seconds / 60)} min guardados${b.note ? ' · ' + b.note : ''}`), el('div', {class: 'bar'}, bar)),
      el('code', {}, b.folder),
      el('div', {class: 'row'},
        el('a', {class: 'button', href: '/api/batch/' + encodeURIComponent(b.id) + '/transcript', target: '_blank', rel: 'noopener'}, 'Ver transcripción y marcas'),
        el('button', {type: 'button', class: 'primary', dataset: {copy: b.id}}, 'Copiar petición para la IA'),
        el('button', {type: 'button', class: 'danger', dataset: {delete: b.id}, disabled: b.status === 'collecting'}, 'Eliminar lote')));
  }));
}
$('batch-list').addEventListener('click', async e => {
  const copy = e.target.closest('[data-copy]'), del = e.target.closest('[data-delete]');
  if (copy) {
    const ask = `Revisa el lote ${copy.dataset.copy} de PeriodClips: elige los mejores momentos y déjalos como borradores en el Panel.`;
    try { await navigator.clipboard.writeText(ask); toast('Petición copiada. Pégala en el chat con el asistente.'); } catch { toast(ask); }
  }
  if (del && await confirmAsk('¿Eliminar este lote?', 'Se borran sus minutos guardados. Los clips ya creados se conservan.', 'Eliminar lote')) {
    try { await request('/api/batch/' + encodeURIComponent(del.dataset.delete), 'DELETE'); toast('Lote eliminado.'); } catch (err) { toast(err.message, true); }
    refresh();
  }
});

// ---------- descubrir ----------
const D = {data: null, at: 0, filter: 'new', busy: false, settingsDirty: false};
const DISC_FILTER = {new: ['new'], work: ['queued', 'building'], built: ['built'], failed: ['failed']};
const DISC_STATUS = {new: 'Por montar', queued: 'En cola', building: 'Montando…', built: 'En el Panel', failed: 'Error'};
const KIND_LABEL = {twitch_channel: 'Canal de Twitch', twitch_category: 'Categoría de Twitch', youtube_channel: 'Canal de YouTube', youtube_search: 'Búsqueda en YouTube'};
async function loadDiscover() {
  if (D.busy) return; D.busy = true;
  try { D.data = await request('/api/discover'); D.at = Date.now(); renderDiscover(); }
  catch {} finally { D.busy = false; }
}
function renderDiscover() {
  const d = D.data; if (!d) return;
  badge('n-descubrir', d.items.filter(i => i.status === 'new').length);
  if (S.view !== 'descubrir') return;
  // sources
  const srcKey = JSON.stringify(d.sources.map(s => [s.id, s.last_run, s.last_error]));
  if ($('disc-sources').dataset.key !== srcKey) {
    $('disc-sources').dataset.key = srcKey;
    $('disc-sources').replaceChildren(...(d.sources.length ? d.sources.map(s => el('li', {},
      el('div', {}, el('strong', {}, s.label), el('small', {}, [KIND_LABEL[s.kind], s.language ? s.language.toUpperCase() : null,
        s.last_error ? 'Error: ' + s.last_error : s.last_run ? 'revisado ' + ago(s.last_run) : 'sin revisar'].filter(Boolean).join(' · '))),
      el('button', {type: 'button', class: 'icon', dataset: {remove: s.id}, 'aria-label': 'Quitar ' + s.label, title: 'Quitar'}, icon('x'))))
      : [el('li', {class: 'muted'}, 'Añade un canal (twitch.tv/illojuan), una categoría (twitch.tv/directory/category/grand-theft-auto-vi), un canal de YouTube (@canal) o una búsqueda («gta 6»).')]));
  }
  if (!D.opened) { D.opened = true; $('disc-setup').open = !d.sources.length; }
  setText($('disc-summary'), `${d.sources.length} ${d.sources.length === 1 ? 'fuente' : 'fuentes'} · automático ${d.settings.auto ? 'encendido' : 'apagado'}`);
  // settings
  if (!D.settingsDirty && !document.activeElement?.closest('.disc-settings')) {
    $('disc-auto').checked = d.settings.auto; $('disc-every').value = String(d.settings.every_hours);
    $('disc-per').value = String(d.settings.per_run); $('disc-period').value = d.settings.period;
  }
  setText($('disc-scan-state'), d.scan.running ? d.scan.message : d.scan.message ? 'Última búsqueda: ' + d.scan.message : d.settings.auto ? `Buscará cada ${d.settings.every_hours} h y montará los ${d.settings.per_run} mejores.` : 'El modo automático está apagado.');
  $('disc-scan').disabled = d.scan.running;
  // learning
  const L = d.learning, lKey = JSON.stringify(L);
  if ($('disc-learning').dataset.key !== lKey) {
    $('disc-learning').dataset.key = lKey;
    const row = (r, good) => el('li', {class: good ? 'up' : 'down'}, el('span', {}, r.feature), el('b', {}, (good ? '+' : '−') + Math.round(Math.abs(r.x - 1) * 100) + ' %'));
    $('disc-learning').replaceChildren(...(L.best.length || L.worst.length
      ? [el('ul', {}, ...L.best.map(r => row(r, true)), ...L.worst.map(r => row(r, false))), el('p', {class: 'small'}, `${L.events} valoraciones · ${L.results} resultados de publicación`)]
      : [el('p', {class: 'small'}, 'Aún sin datos. Aprobar, eliminar, la Watchlist y las vistas que anotes después de publicar ajustan qué se monta primero, por creador, categoría, idioma y duración.')]));
  }
  // items
  const want = DISC_FILTER[D.filter], list = d.items.filter(i => want.includes(i.status));
  const grid = $('disc-grid'), key = JSON.stringify(list.map(i => [i.key, i.status, i.score, i.error]));
  if (grid.dataset.key !== key) {
    grid.dataset.key = key;
    grid.replaceChildren(...list.map(discCard));
  }
  const empty = $('empty-disc'); empty.hidden = !!list.length;
  if (!list.length) empty.replaceChildren(el('h2', {}, d.sources.length ? 'Nada en esta lista' : 'Empieza por una fuente'),
    el('p', {}, d.sources.length ? 'Pulsa «Buscar ahora» o cambia el filtro.' : 'Añade un canal, una categoría o una búsqueda arriba y pulsa «Buscar ahora».'));
}
function discCard(i) {
  const img = el('img', {src: i.thumb || '', alt: '', loading: 'lazy', referrerPolicy: 'no-referrer'});
  img.addEventListener('error', () => img.remove());
  const why = i.reasons?.length ? i.reasons.map(r => `${r.feature} ${r.x > 1 ? '+' : '−'}${Math.round(Math.abs(r.x - 1) * 100)} %`).join(' · ') : '';
  const action = i.status === 'new' || i.status === 'failed'
    ? [i.buildable ? el('button', {type: 'button', class: 'primary', dataset: {build: i.key}}, i.status === 'failed' ? 'Reintentar' : 'Crear clip')
                   : el('button', {type: 'button', dataset: {full: i.url}, title: 'Lo descarga y analiza entero, como un video subido'}, 'Analizar completo'),
       el('button', {type: 'button', class: 'quiet', dataset: {dismiss: i.key}}, 'Descartar')]
    : i.status === 'built' ? [el('a', {class: 'button', href: '#panel', dataset: {open: i.clip_id}}, 'Ver en el Panel')]
    : [el('span', {class: 'small'}, DISC_STATUS[i.status])];
  return el('article', {class: 'disc-item', dataset: {status: i.status}},
    el('div', {class: 'disc-thumb'}, img, el('span', {class: 'chip moment'}, i.signal_label), i.duration ? el('span', {class: 'dur'}, mmss(i.duration)) : null),
    el('div', {class: 'disc-body'},
      el('h3', {}, i.title || 'Sin título'),
      el('p', {}, [i.creator_name || i.creator, i.category, i.language ? i.language.toUpperCase() : null].filter(Boolean).join(' · ')),
      el('div', {class: 'disc-stats'},
        el('span', {}, el('b', {}, compact.format(i.views || 0)), ' vistas'),
        el('span', {}, el('b', {}, compact.format(i.velocity || 0)), '/h'),
        i.created_at ? el('span', {}, ago(i.created_at)) : null,
        el('span', {class: 'score', title: 'Puntuación: popularidad × lo aprendido'}, el('b', {}, num.format(i.score)))),
      why && el('p', {class: 'why'}, why),
      i.error ? el('p', {class: 'disc-err'}, i.error) : null,
      !i.buildable && i.status === 'new' ? el('p', {class: 'small'}, 'YouTube aún no muestra «lo más repetido» en este video. Puedes analizarlo completo.') : null,
      el('div', {class: 'row'}, ...action, el('a', {class: 'button quiet', href: i.url, target: '_blank', rel: 'noopener'}, 'Original'))));
}
for (const b of document.querySelectorAll('[data-disc]')) b.addEventListener('click', () => {
  D.filter = b.dataset.disc;
  for (const x of document.querySelectorAll('[data-disc]')) x.setAttribute('aria-pressed', String(x === b));
  renderDiscover();
});
$('disc-grid').addEventListener('click', async e => {
  const build = e.target.closest('[data-build]'), dismiss = e.target.closest('[data-dismiss]'), open = e.target.closest('[data-open]'), full = e.target.closest('[data-full]');
  if (full) {
    full.disabled = true;
    try { await request('/api/start', 'POST', {url: full.dataset.full, language: 'auto', review_minutes: 0}); toast('Analizando el video completo. Lo ves arriba, en la tira de directos.'); refresh(); }
    catch (err) { toast(err.message, true); full.disabled = false; }
    return;
  }
  if (open) { e.preventDefault(); location.hash = '#panel'; await refresh(); const c = clipById(open.dataset.open); if (c) openViewer(filteredClips(), c.id); return; }
  if (!build && !dismiss) return;
  const btn = build || dismiss; btn.disabled = true;
  try {
    if (build) { await request('/api/discover/item/build', 'POST', {key: build.dataset.build}); toast('En cola. El clip aparecerá en el Panel cuando esté listo.'); }
    else { await request('/api/discover/item/dismiss', 'POST', {key: dismiss.dataset.dismiss}); }
  } catch (err) { toast(err.message, true); btn.disabled = false; }
  loadDiscover();
});
$('disc-sources').addEventListener('click', async e => {
  const b = e.target.closest('[data-remove]'); if (!b) return;
  try { await request('/api/discover/sources/' + encodeURIComponent(b.dataset.remove), 'DELETE'); } catch (err) { toast(err.message, true); }
  loadDiscover();
});
$('disc-add').addEventListener('submit', async e => {
  e.preventDefault(); setText($('disc-error'), '');
  try { const r = await request('/api/discover/sources', 'POST', {text: $('disc-text').value, language: $('disc-lang').value}); $('disc-text').value = ''; toast(`Vigilando ${r.label}.`); }
  catch (err) { setText($('disc-error'), err.message); }
  loadDiscover();
});
$('disc-import').addEventListener('submit', async e => {
  e.preventDefault(); setText($('disc-error'), '');
  const btn = e.submitter; btn.disabled = true; setText(btn, 'Leyendo enlace…');
  try { await request('/api/discover/import', 'POST', {url: $('disc-url').value.trim()}); $('disc-url').value = ''; toast('Importado y en cola.'); }
  catch (err) { setText($('disc-error'), err.message); }
  finally { btn.disabled = false; setText(btn, 'Importar enlace'); }
  loadDiscover();
});
$('disc-scan').addEventListener('click', async () => {
  try { await request('/api/discover/scan', 'POST', {}); toast('Buscando en tus fuentes…'); } catch (err) { toast(err.message, true); }
  loadDiscover();
});
for (const id of ['disc-auto', 'disc-every', 'disc-per', 'disc-period']) $(id).addEventListener('change', async () => {
  D.settingsDirty = true;
  try {
    await request('/api/discover/settings', 'PUT', {auto: $('disc-auto').checked, every_hours: Number($('disc-every').value), per_run: Number($('disc-per').value), period: $('disc-period').value});
    if (id === 'disc-auto') toast($('disc-auto').checked ? 'Modo automático encendido. Los clips llegan al Panel sin aprobar.' : 'Modo automático apagado.');
  } catch (err) { toast(err.message, true); }
  D.settingsDirty = false; loadDiscover();
});

// ---------- social connections and explicit posting ----------
const Social = {connections:null, accounts:[], history:[], blocked:new Set(), clip:null, clips:[], request:0, saving:false};
const providerName = p => p==='zernio' ? 'Zernio' : 'Buffer';
const socialPath = id => '/api/clip/'+encodeURIComponent(id)+'/social';
function connectionState() {
  const p=$('social-key-provider').value;
  const connected=!!Social.connections?.[p]?.connected;
  $('social-disconnect').hidden=!connected;
  setText($('social-connection-state'),connected ? providerName(p)+' conectado. Puedes reemplazar la clave.' : providerName(p)+' sin conectar.');
}
async function openSocialSetup() {
  $('social-key').value=''; $('social-disconnect').hidden=true;
  if (!$('social-setup').open) $('social-setup').showModal();
  setText($('social-connection-state'),'Cargando…');
  try {Social.connections=await request('/api/social'); connectionState();}
  catch(err){setText($('social-connection-state'),err.message);}
}
$('social-open').addEventListener('click',openSocialSetup);
$('social-open').hidden=true;
$('social-key-provider').addEventListener('change',()=>{$('social-key').value='';connectionState();});
$('social-close').addEventListener('click',()=>$('social-setup').close());
$('social-setup').addEventListener('close',()=>$('social-key').value='');
$('social-connect').addEventListener('submit',async e=>{
  e.preventDefault(); const p=$('social-key-provider').value,key=$('social-key').value.trim();
  if (!key || Social.saving) return;
  $('social-key').value=''; Social.saving=true;
  for (const id of ['social-save','social-key-provider','social-disconnect']) $(id).disabled=true;
  try {
    const d=await request('/api/social/'+p,'PUT',{key});
    Social.connections={...Social.connections,[p]:{connected:d.connected}};connectionState();
    setText($('social-connection-state'),`${providerName(p)} conectado · ${d.accounts.length} cuentas de video disponibles.`);
  } catch(err){setText($('social-connection-state'),err.message);}
  finally {for (const id of ['social-save','social-key-provider','social-disconnect']) $(id).disabled=false;Social.saving=false;}
});
$('social-disconnect').addEventListener('click', async ()=>{
  const p=$('social-key-provider').value; const b=$('social-disconnect');b.disabled=true;
  try{await request('/api/social/'+p,'DELETE');Social.connections[p]={connected:false};connectionState();}
  catch(err){setText($('social-connection-state'),err.message);}finally{b.disabled=false;}
});
const socialPlatforms={instagram:'Instagram',facebook:'Facebook',tiktok:'TikTok',youtube:'YouTube',threads:'Threads',x:'X',twitter:'X',linkedin:'LinkedIn',pinterest:'Pinterest',bluesky:'Bluesky'};
const socialPlatform = a => socialPlatforms[a.platform] || a.platform;
const socialLabel = a => [socialPlatform(a),a.name,a.organization].filter(Boolean).join(' · ');
const socialDestinations = () => Array.from($('social-destinations').querySelectorAll('input:checked:not(:disabled)'), x=>x.value);
const routeKey = () => {
  const lang=$('social-language').value, p=$('social-provider').value;
  return lang && p ? `pc-social-route-v1:${p}:${lang}` : '';
};
function readSocialRoute() {
  const key=routeKey();
  if (!key) return [];
  try {
    const ids=JSON.parse(localStorage.getItem(key) || '[]');
    return Array.isArray(ids) ? ids.filter(id=>typeof id==='string') : [];
  } catch {return [];}
}
function socialFields(reset=true) {
  if (reset) $('social-confirmed').checked=false;
  const p=$('social-provider').value, ids=new Set(socialDestinations());
  const selected=Social.accounts.filter(a=>ids.has(a.id));
  const tk=selected.some(a=>a.platform==='tiktok'), yt=selected.some(a=>a.platform==='youtube');
  for (const o of $('social-mode').options) o.disabled=false;
  const mode=$('social-mode').value;
  const tkLive=tk && mode!=='draft' && p==='zernio';
  $('social-tiktok').hidden=!tkLive;
  $('tk-privacy').required=tkLive; $('tk-consent').required=tkLive;
  if (tkLive) loadTikTok(selected.find(a=>a.platform==='tiktok'));
  $('social-media-row').hidden=p!=='buffer'; $('social-media').required=p==='buffer';
  for (const b of document.querySelectorAll('[data-mode]')) b.setAttribute('aria-pressed',String(b.dataset.mode===mode));
  $('social-title-row').hidden=!yt || isBulk(); $('social-title').required=yt && !isBulk();
  $('social-time-row').hidden=mode!=='schedule'; $('social-time').required=mode==='schedule';
  $('social-submit').disabled=!selected.length || Social.saving;
  const saved=readSocialRoute().length;
  $('social-save-route').hidden=!Social.accounts.length;
  $('social-save-route').disabled=!routeKey() || !Social.accounts.length || Social.saving || (!saved && !selected.length);
  setText($('social-save-route'),saved && !selected.length ? 'Quitar ruta guardada' : 'Guardar destinos para este idioma');
  const count=selected.length ? ` · ${isBulk()?Social.clips.length+' clips × ':''}${selected.length} ${selected.length===1?'cuenta':'cuentas'}` : '';
  setText($('social-submit'),{draft:'Enviar como borrador',schedule:'Confirmar y programar',now:'Confirmar y publicar ahora'}[mode]+count);
  setText($('social-mode-note'), (tk && mode!=='draft' && p!=='zernio' ? 'Con Buffer, TikTok solo admite borrador.' :
    (mode==='draft' ? 'No se publicará hasta que lo programes o publiques en el proveedor.' : 'Esto autoriza una publicación real en cada cuenta seleccionada.')) +
    (p==='zernio' && selected.some(a=>['x','twitter'].includes(a.platform)) ? ' Publicar en X vía Zernio puede tener un cargo.' : ''));
}
const TK={account:null,info:null};
const tkLabels={PUBLIC_TO_EVERYONE:'Todo el mundo',MUTUAL_FOLLOW_FRIENDS:'Amigos (seguidores mutuos)',FOLLOWER_OF_CREATOR:'Mis seguidores',SELF_ONLY:'Solo yo'};
async function loadTikTok(account) {
  if (!account || TK.account===account.id) return;
  TK.account=account.id; TK.info=null;
  for (const id of ['tk-comment','tk-duet','tk-stitch','tk-consent']) {$(id).checked=false;$(id).disabled=false;}
  $('tk-privacy').replaceChildren(el('option',{value:''},'Cargando…'));
  setText($('tk-note'),'');
  try {
    const d=await request('/api/social/zernio/tiktok/'+encodeURIComponent(account.id));
    if (TK.account!==account.id) return;
    TK.info=d;
    $('tk-privacy').replaceChildren(el('option',{value:''},'Elige la privacidad'),
      ...d.privacy.map(x=>el('option',{value:x.value},tkLabels[x.value]||x.label)));
    for (const [k,id] of [['allow_comment','tk-comment'],['allow_duet','tk-duet'],['allow_stitch','tk-stitch']])
      if (d.interactions[k]===false) {$(id).disabled=true;$(id).checked=false;}
    setText($('tk-note'),(d.can_post===false?'TikTok indica que esta cuenta no puede publicar más ahora. ':'')+
      `Cuenta: ${d.creator||account.name}. Si la conexión de TikTok no está aprobada, puede quedar privado.`);
  } catch(err) {
    TK.account=null;
    $('tk-privacy').replaceChildren(el('option',{value:''},'Elige la privacidad'),
      ...Object.entries(tkLabels).map(([v,l])=>el('option',{value:v},l)));
    setText($('tk-note'),'No se pudo leer la configuración de la cuenta: '+err.message);
  }
}
const tiktokChoice=()=>({privacy_level:$('tk-privacy').value,allow_comment:$('tk-comment').checked,
  allow_duet:$('tk-duet').checked,allow_stitch:$('tk-stitch').checked,consent:$('tk-consent').checked});
const isBulk = () => Social.clips.length > 1;
const sentBefore = (cid, provider, account) => Social.history.some(r => r.clip_id===cid && r.provider===provider && r.account_id===account);
const blockKey = (provider, account, cid) => `${provider}:${account}:${cid}`;
function renderSocialDestinations({useRoute=false,keepSelection=true}={}) {
  const provider=$('social-provider').value, total=Social.clips.length;
  const selected=new Set(useRoute ? readSocialRoute() : keepSelection ? socialDestinations() : []);
  const rows=Social.accounts.map(a=>{
    const done=Social.clips.filter(cid=>sentBefore(cid,provider,a.id) || Social.blocked.has(blockKey(provider,a.id,cid))).length;
    const full=done>=total;
    const input=el('input',{type:'checkbox',value:a.id,disabled:full,checked:!full && selected.has(a.id)});
    const prior=Social.history.find(r=>r.provider===provider && r.account_id===a.id);
    const note=!done ? null : total===1 ? (prior ? `Ya enviado · ${sentStatus(prior.status)}` : 'Envío no confirmado · revisa el resultado')
      : full ? 'Ya enviado en todos' : `Ya enviado en ${done} de ${total} · se saltarán`;
    return el('label',{class:'social-choice'},input,el('span',{},el('b',{},socialLabel(a)),note && el('small',{},note)));
  });
  $('social-destinations').replaceChildren(...rows);
  const route=readSocialRoute(), matched=rows.filter(x=>x.querySelector('input').checked).length;
  const unavailable=route.filter(id=>!rows.some(x=>x.querySelector('input').value===id && !x.querySelector('input').disabled)).length;
  setText($('social-route-note'), !routeKey() ? 'Elige un idioma si quieres recordar destinos.' :
    (route.length ? `Ruta guardada: ${route.length} ${route.length===1?'cuenta':'cuentas'}${unavailable ? ` · ${unavailable} no disponibles` : ''}.` :
      (Social.accounts.length ? 'Marca las cuentas donde quieres publicarlo.' : '')) + (useRoute && matched ? ' Revisa la selección antes de enviar.' : ''));
  socialFields();
}
async function socialAccounts() {
  const token=++Social.request,p=$('social-provider').value,cids=[...Social.clips];
  Social.accounts=[];$('social-key-bad').hidden=true;renderSocialDestinations({keepSelection:false});
  if (!p) return;
  setText($('social-send-state'),'Cargando cuentas…');
  try {
    const [d,...hist]=await Promise.all([request('/api/social/'+p+'/accounts','GET',undefined,45000),...cids.map(id=>request(socialPath(id)))]);
    if(token!==Social.request)return;
    Social.accounts=d.accounts;Social.history=hist.flat();
    setText($('social-send-state'),d.accounts.length ? '' : 'No hay cuentas de video disponibles. Conéctalas en el proveedor.');
    renderSocialDestinations({useRoute:true});
  } catch(err) {if(token===Social.request){setText($('social-send-state'),'');setText($('social-key-why'),err.message);$('social-key-bad').hidden=false;setText($('social-route-note'),'Las cuentas aparecerán cuando la conexión funcione.');}}
}
$('social-rekey').addEventListener('click',async()=>{const p=$('social-provider').value;$('social-send').close();await openSocialSetup();$('social-key-provider').value=p;connectionState();$('social-key').focus();});
for (const b of document.querySelectorAll('[data-mode]')) b.addEventListener('click',()=>{$('social-mode').value=b.dataset.mode;socialFields();});
const SENT={published:'Publicado',scheduled:'Programado',draft:'Borrador',failed:'Falló',error:'Falló',pending:'En proceso',processing:'En proceso',publishing:'Publicando',partial:'Publicado en parte'};
const sentStatus=x=>SENT[x]||x;
async function socialHistory() {
  const cids=[...Social.clips], key=cids.join();
  const rows=(await Promise.all(cids.map(id=>request(socialPath(id))))).flat();
  if (Social.clips.join()!==key)return;
  Social.history=rows;
  const multi=cids.length>1; $('social-past').hidden=!rows.length;
  $('social-history').replaceChildren(...rows.map(r=>el('div',{class:'social-receipt'},
    el('b',{},(multi?`${clipInfo(clipById(r.clip_id)||{}).title||''} · `:'')+`${socialPlatforms[r.platform]||r.platform} · ${r.account_name}`),
    el('span',{},r.verified ? sentStatus(r.status) : 'Sin confirmar · '+sentStatus(r.status)),
    r.public_url && el('a',{href:r.public_url,target:'_blank',rel:'noopener noreferrer'},'Ver publicación'),
    r.remote_id && el('button',{type:'button',dataset:{receipt:r.id}},'Actualizar estado'))));
}
$('social-history').addEventListener('click',async e=>{
  const b=e.target.closest('[data-receipt]'),key=Social.clips.join();if(!b || Social.saving)return;b.disabled=true;
  try { await request('/api/social/post/'+encodeURIComponent(b.dataset.receipt)+'/refresh','POST',{}); if(Social.clips.join()===key && !Social.saving){await socialHistory(); if(Social.clips.join()===key && !Social.saving)renderSocialDestinations();} S.socialAt=0; }
  catch(err) {setText($('social-send-state'),err.message);} finally {b.disabled=false;}
});
const captionFor = c => c.editorial?.post_caption || clipInfo(c).viral?.post_caption || clipInfo(c).title;
async function openSocialSend(ids) {
  if (Social.saving || $('social-send').open) return;
  const list=ids.map(clipById).filter(Boolean); if(!list.length) return;
  try {
    Social.connections=await request('/api/social');
    const ps=Object.keys(Social.connections).filter(p=>Social.connections[p].connected);
    if (!ps.length){await openSocialSetup();return;}
    if ($('social-send').open || Social.saving) return;
    Social.clips=list.map(c=>c.id); Social.clip=list.length===1?list[0].id:null;
    Social.history=[];Social.blocked.clear();
    const bulk=list.length>1, first=clipInfo(list[0]);
    $('social-send-form').reset();$('social-history').replaceChildren();TK.account=null;
    const langs=[...new Set(list.map(c=>c.language))];
    $('social-language').value=langs.length===1 && ['es','en','pt'].includes(langs[0]) ? langs[0] : '';
    $('social-provider').replaceChildren(...ps.map(p=>el('option',{value:p},providerName(p))));
    const unapproved=list.filter(c=>!c.kept).length;
    setText($('social-send-title'), bulk ? `Publicar ${list.length} clips` : 'Publicar clip');
    $('social-provider-row').hidden=ps.length<2; $('social-past').open=false;
    const art=list.slice(0,4); $('social-art').classList.toggle('many',bulk);
    $('social-art').replaceChildren(...art.map(c=>el('img',{src:`/api/clip/${encodeURIComponent(c.id)}/poster.jpg`,alt:''})),...(list.length>4?[el('span',{},`y ${list.length-4} más`)]:[]));
    setText($('social-clip-name'), (bulk ? list.map(c=>clipInfo(c).title).join(' · ') : first.title) +
      (unapproved ? ` · ${unapproved===1?'se aprobará':`se aprobarán ${unapproved}`} al enviar` : ''));
    $('social-title').value=first.title.slice(0,100);
    $('social-caption-row').hidden=bulk; $('social-bulk').hidden=!bulk;
    if (bulk) $('social-bulk-list').replaceChildren(...list.map(c=>el('label',{},clipInfo(c).title,
      el('textarea',{maxLength:5000,rows:3,dataset:{cid:c.id},value:captionFor(c)}))));
    else { $('social-bulk-list').replaceChildren(); $('social-caption').value=captionFor(list[0]); }
    $('v-video').pause();$('draft-source').pause();
    $('social-send').showModal();
    socialAccounts();socialHistory().catch(()=>{});
  } catch(err){toast(err.message,true);}
}
$('v-social').addEventListener('click',async ()=>{
  if(Social.saving)return;
  const c=clipById(S.vid); if(!c)return;
  try {
    if(!c.kept){ await request('/api/clip/'+encodeURIComponent(c.id)+'/keep','POST',{}); c.kept=1;
      $('v-keep').disabled=true; setText($('v-keep').querySelector('span'),'Aprobado'); refresh(); }
  } catch(err){toast(err.message,true);return;}
  openSocialSend([c.id]);
});
$('social-send-close').addEventListener('click',()=>$('social-send').close());
$('social-send').addEventListener('cancel',e=>{if(Social.saving)e.preventDefault();});
$('social-send').addEventListener('close',()=>{++Social.request;Social.clip=null;Social.clips=[];S.socialAt=0;refresh();});
$('social-provider').addEventListener('change',socialAccounts);
$('social-language').addEventListener('change',()=>renderSocialDestinations({useRoute:true}));
$('social-destinations').addEventListener('change',()=>socialFields());
$('social-mode').addEventListener('change',()=>socialFields());
$('social-bulk-list').addEventListener('input',()=>$('social-confirmed').checked=false);
$('social-save-route').addEventListener('click',()=>{
  const key=routeKey(), ids=socialDestinations();
  if (!key || Social.saving) return;
  try {
    if (ids.length) localStorage.setItem(key,JSON.stringify(ids));
    else localStorage.removeItem(key);
    renderSocialDestinations();
    setText($('social-send-state'), ids.length ? 'Destinos guardados para este idioma en este navegador.' : 'Ruta de este idioma eliminada.');
  } catch {setText($('social-send-state'),'Este navegador no permite guardar destinos.');}
});
for (const id of ['social-title','social-caption','social-media','social-time']) $(id).addEventListener('input',()=>$('social-confirmed').checked=false);
$('social-send-form').addEventListener('submit',async e=>{
  e.preventDefault(); if(Social.saving || !$('social-confirmed').checked)return;
  const cids=[...Social.clips],bulk=cids.length>1,mode=$('social-mode').value,when=new Date($('social-time').value);
  const ids=new Set(socialDestinations()), targets=Social.accounts.filter(a=>ids.has(a.id));
  if (!cids.length || !targets.length) return;
  if (mode==='schedule' && !Number.isFinite(when.getTime())) {setText($('social-send-state'),'Elige una fecha y hora válidas.');return;}
  const provider=$('social-provider').value;
  const base={provider,media_url:$('social-media').value.trim(),mode,confirmed:true,scheduled_for:mode==='schedule'?when.toISOString():null};
  const captions=Object.fromEntries(cids.map(cid=>[cid, bulk ? $('social-bulk-list').querySelector(`textarea[data-cid="${cid}"]`).value : $('social-caption').value]));
  Social.saving=true;
  const controls=[...e.currentTarget.querySelectorAll('input,select,textarea,button')];
  const disabled=controls.map(x=>x.disabled); for(const x of controls)x.disabled=true;
  const results=[], total=cids.length*targets.length; let n=0;
  try {
    for (const cid of cids) {
      const c=clipById(cid), name=clipInfo(c||{}).title||cid.slice(0,8);
      if (c && !c.kept) {
        try { await request('/api/clip/'+encodeURIComponent(cid)+'/keep','POST',{}); c.kept=1; }
        catch(err) { results.push([name,'—','No se pudo aprobar: '+err.message]); n+=targets.length; continue; }
      }
      for (const target of targets) {
        n++;
        if (sentBefore(cid,provider,target.id) || Social.blocked.has(blockKey(provider,target.id,cid))) { results.push([name,socialLabel(target),'Ya enviado antes · se saltó']); continue; }
        setText($('social-send-state'),`Enviando ${n} de ${total} · ${bulk?name+' → ':''}${socialLabel(target)}. No cierres PeriodClips.`);
        try {
          const r=await request(socialPath(cid),'POST',{...base,account_id:target.id,caption:captions[cid],
            title:(bulk?name:$('social-title').value).slice(0,100),
            ...(target.platform==='tiktok'&&mode!=='draft'?{tiktok:tiktokChoice()}:{})},300000);
          results.push([name,socialLabel(target),r.verified ? sentStatus(r.status) : 'Sin confirmar · no reenviar']);
        } catch(err) {
          // A timed-out response can still become a remote post. Never resubmit it here.
          Social.blocked.add(blockKey(provider,target.id,cid));
          results.push([name,socialLabel(target),err.message]);
        }
      }
    }
  } finally {
    await socialHistory().catch(()=>{});
    Social.saving=false;controls.forEach((x,i)=>x.disabled=disabled[i]);
    renderSocialDestinations({keepSelection:false});
    $('social-send-state').replaceChildren(el('ul',{class:'social-results'},...results.map(([clip,acc,status])=>el('li',{},`${bulk?clip+' → ':''}${acc}: ${status}`))));
    if (bulk) { S.sel.clear(); }
    S.socialAt=0; refresh();
  }
});

// ---------- app chrome: install, autostart, close ----------
let installPrompt = null;
addEventListener('beforeinstallprompt', e => { e.preventDefault(); installPrompt = e; $('install').hidden = false; });
addEventListener('appinstalled', () => { installPrompt = null; $('install').hidden = true; toast('PeriodClips se instaló como app.'); });
$('install').addEventListener('click', async () => { if (!installPrompt) return; installPrompt.prompt(); await installPrompt.userChoice.catch(() => null); installPrompt = null; $('install').hidden = true; });
if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});

request('/api/autostart').then(d => { $('autostart').checked = !!d.on; }).catch(() => {});
$('autostart').addEventListener('change', async () => {
  const want = $('autostart').checked;
  try { const d = await request('/api/autostart', 'POST', {on: want}); $('autostart').checked = d.on; toast(d.on ? 'El motor se abrirá al iniciar Windows.' : 'El motor ya no se abrirá con Windows.'); }
  catch (err) { $('autostart').checked = !want; toast(err.message, true); }
});
$('quit').addEventListener('click', async () => {
  const live = sessions().length;
  if (!await confirmAsk('¿Cerrar PeriodClips?', live ? `Se detendrán ${live === 1 ? 'el directo' : `los ${live} directos`} en grabación.` : 'El motor local se cerrará.', 'Cerrar app')) return;
  try { await request('/api/shutdown', 'POST', {}); } catch {}
  S.closed = true; clearTimeout(pollTimer);
  for (const id of [...tiles.keys()]) destroyTile(id);
  document.body.replaceChildren(el('main', {class: 'closed'}, el('div', {}, el('h1', {}, 'PeriodClips se cerró'), el('p', {}, 'Ábrelo de nuevo con el acceso directo del escritorio.'))));
});

route();
refresh().then(schedule);

// ---------- video folder ----------
const Storage={info:null,busy:false};
const bytes=n=>n==null?'—':n>=1024**3?(n/1024**3).toFixed(1)+' GB':n>=1024**2?Math.round(n/1024**2)+' MB':Math.round(n/1024)+' KB';
function storageRender(d){
  Storage.info=d;
  $('storage-current').value=d.folder;
  $('storage-parts').replaceChildren(...d.parts.map(p=>el('li',{},el('span',{},p.label),el('b',{},bytes(p.bytes)))));
  setText($('storage-stats'),`Total ${bytes(d.bytes)}`+(d.free!=null?` · ${bytes(d.free)} libres en esta unidad`:'')+
    (d.left_behind.length?` · También se leen ${d.left_behind.length} carpeta(s) anteriores (${bytes(d.left_behind.reduce((a,x)=>a+x.bytes,0))})`:''));
  const all=d.bytes+d.left_behind.reduce((a,x)=>a+x.bytes,0);
  setText($('storage-move-note'),`Se moverán ${bytes(all)}. En otra unidad puede tardar varios minutos.`);
  setText($('storage-restart'),'PeriodClips se reiniciará para mover los archivos'+(d.active?` y las ${d.active} grabación(es) en curso se pausarán y se reanudarán solas.`:'.'));
}
function storageBusy(on,msg){
  Storage.busy=on;
  for(const x of $('storage-form').querySelectorAll('input:not([readonly]),button'))x.disabled=on;
  if(msg!==undefined)setText($('storage-state'),msg);
}
function lastMoveText(m){
  if(!m)return '';
  const t=m.move?`Movidos ${bytes(m.bytes)} a la nueva carpeta.`:'Carpeta cambiada; lo anterior se quedó donde estaba.';
  return t+(m.failed?` ${m.failed} archivo(s) no se pudieron mover: siguen en la carpeta anterior y se pueden usar.`:'');
}
async function openStorage(){
  if(!Storage.busy){$('storage-form').reset();setText($('storage-state'),'');}
  $('storage-setup').showModal();
  try{const d=await request('/api/storage?fresh=1','GET',undefined,60000);storageRender(d);if(!Storage.busy)$('storage-folder').value=d.folder;}
  catch(err){setText($('storage-state'),err.message);}
}
async function waitForMove(target){
  const end=Date.now()+6*3600e3;
  await new Promise(r=>setTimeout(r,3000));
  while(Date.now()<end){
    try{
      const d=await request('/api/storage','GET',undefined,15000);
      if(d.folder.toLowerCase()===target.toLowerCase())return d;
      if(d.last_move && d.last_move.to?.toLowerCase()===target.toLowerCase())return d;
    }catch{}
    await new Promise(r=>setTimeout(r,3000));
  }
  throw new Error('PeriodClips no volvió a arrancar. Ábrelo de nuevo; los archivos no se pierden.');
}
$('storage-open').addEventListener('click',openStorage);
// ---------- automático (1 clip por directo cada 2 h)
const AP_STATE={collecting:'grabando la ventana',processing:'buscando el mejor momento',published:'publicado',partial:'publicado en parte',error:'error',empty:'sin momento · ventana borrada',ready_draft:'listo sin publicar'};
async function loadAutopilot(){
  try{
    const d=await request('/api/autopilot'), on=d.settings.enabled, w=d.windows||[];
    const live=w.filter(x=>x.status==='collecting'), last=w.find(x=>x.status!=='collecting');
    const parts=[on?`Automático: 1 clip cada ${Math.round(d.settings.window_minutes/60)} h`:'Publicación automática en pausa'], more=[], off=d.disconnected||[];
    for(const x of live)more.push(`${x.title||x.channel||'directo'} · ${Math.round((x.seconds||0)/60)}/${Math.round((x.target_seconds||0)/60)} min`);
    if(last)more.push(`Última ventana: ${AP_STATE[last.status]||last.status}`);
    if(off.length)parts.push(`Reconecta ${off.join(', ')} en Zernio`);
    const waiting=(d.retry||[]).filter(r=>r.status==='pending').length;
    if(waiting)parts.push(`${waiting} envío(s) en cola`);
    setText($('autopilot-line'),parts.join(' · '));
    $('auto-chip').title=more.join('\n');$('auto-chip').dataset.on=on?'1':'';$('auto-chip').dataset.warn=off.length?'1':'';
    const b=$('autopilot-toggle');b.hidden=false;setText(b,on?'Pausar':'Activar');b.dataset.on=on?'1':'';
  }catch{setText($('autopilot-line'),'Automático: sin conexión con el motor');}
}
$('autopilot-toggle').addEventListener('click',async e=>{
  const b=e.currentTarget;
  if(!b.dataset.on && !await confirmAsk('¿Activar la publicación automática?','PeriodClips publicará clips de tus directos en tus cuentas sin pedirte revisión. Puedes pausarla cuando quieras.','Activar','primary'))return;
  b.disabled=true;
  try{await request('/api/autopilot','PUT',{enabled:!b.dataset.on});await loadAutopilot();}catch(err){toast(err.message,true);}finally{b.disabled=false;}
});
loadAutopilot();setInterval(loadAutopilot,30000);
$('storage-close').addEventListener('click',()=>{if(!Storage.busy)$('storage-setup').close();});
$('storage-setup').addEventListener('cancel',e=>{if(Storage.busy)e.preventDefault();});
$('storage-reveal').addEventListener('click',()=>request('/api/storage/open','POST',{}).catch(err=>setText($('storage-state'),err.message)));
$('storage-default').addEventListener('click',()=>{if(Storage.info)$('storage-folder').value=Storage.info.default;});
$('storage-pick').addEventListener('click',async()=>{
  storageBusy(true,'Elige la carpeta en la ventana de Windows…');
  try{const d=await request('/api/storage/pick','POST',{},620000);if(d.folder)$('storage-folder').value=d.folder;setText($('storage-state'),d.folder?'':'Selección cancelada.');}
  catch(err){setText($('storage-state'),err.message);}
  finally{storageBusy(false);}
});
$('storage-form').addEventListener('submit',async e=>{
  e.preventDefault();if(Storage.busy)return;
  const move=$('storage-form').querySelector('input[name="storage-move"]:checked').value==='move';
  storageBusy(true,'Preparando…');
  try{
    const r=await request('/api/storage','PUT',{folder:$('storage-folder').value,move},120000);
    setText($('storage-state'),(move?(r.bytes?`Moviendo ${bytes(r.bytes)} a otra unidad…`:'Moviendo los archivos…'):'Cambiando de carpeta…')+' PeriodClips se está reiniciando; no lo cierres. Esta ventana se actualizará sola.');
    const d=await waitForMove(r.to);
    storageRender(d);$('storage-folder').value=d.folder;
    setText($('storage-state'),lastMoveText(d.last_move)||'Carpeta cambiada.');
    refresh();
  }catch(err){setText($('storage-state'),err.message);}
  finally{storageBusy(false);}
});
