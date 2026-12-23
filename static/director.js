/* Producciones: the shared desk where a person and an agent build a video stage by stage. */
(() => {
'use strict';
const root = document.getElementById('view-produccion');
if (!root) return;
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const q = (sel, base = root) => base.querySelector(sel);
const STAGES = {idea: 'Idea', guion: 'Guion', mundo: 'Mundo', storyboard: 'Storyboard', tomas: 'Tomas', montaje: 'Montaje'};
const STATE = {open: 'Por hacer', working: 'En curso', review: 'Espera tu revisión', changes: 'Con cambios pedidos', approved: 'Aprobada'};
const KIND = {brief: 'Idea', scene: 'Escena', character: 'Personaje', location: 'Lugar', prop: 'Objeto', shot: 'Plano', audio: 'Audio'};
const HINT = {corto: 'Una escena con principio y final', anime: 'Episodios con personajes fijos', anuncio: 'Gancho, producto y llamada', historia: 'Hechos reales con fuentes', explicador: 'Una idea, bien contada', libre: 'Con tu propia estructura'};
let P = null, formats = {}, tab = '', timer = 0, seen = 0, busy = false, models = {};

async function api(path, body, method) {
  const opt = body === undefined ? {method: method || 'GET'} : body instanceof Blob ? {method: 'POST', body} : {method: method || 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)};
  const r = await fetch('/api/producciones' + path, opt), d = await r.json().catch(() => null);
  if (!r.ok || d === null) throw Error(typeof d?.detail === 'string' ? d.detail : 'No se completó. Comprueba que el motor esté abierto.');
  return d;
}
let msgTimer = 0;
function say(text, ok) {
  const host = document.querySelector('dialog.pd-dlg[open]') || root;
  document.querySelector('.pd-msg')?.remove();
  const n = document.createElement('div'); n.className = 'pd-msg' + (ok ? ' ok' : ''); n.setAttribute('role', 'status'); n.textContent = text; host.append(n);
  clearTimeout(msgTimer); msgTimer = setTimeout(() => n.remove(), ok ? 2600 : 6500);
}
async function guard(button, fn) {
  if (button) button.disabled = true;
  try { return await fn(); } catch (e) { say(e.message); } finally { if (button?.isConnected) button.disabled = false; }
}
const pid = () => location.hash.startsWith('#produccion/') ? location.hash.slice(12) : '';
const media = f => `/media/produccion/${P.id}/${f}`;
const clock = s => `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, '0')}`;
const byId = id => P.items.find(i => i.id === id);
const kinds = (...k) => P.items.filter(i => k.includes(i.kind));
function best(i, ...want) {
  for (const k of want) { const r = i.takes.filter(t => t.kind === k && t.state === 'ready').sort((a, b) => b.chosen - a.chosen || b.created - a.created); if (r[0]) return r[0]; }
  return null;
}
const stageOf = (i, name = tab) => i.kind === 'shot' ? (name === 'tomas' ? 'tomas' : 'storyboard') : {brief: 'idea', scene: 'guion', audio: 'montaje'}[i.kind] || 'mundo';

// ---------- dialogs ----------
function dialog(html, wide) {
  const d = document.createElement('dialog'); d.className = 'pd pd-dlg' + (wide ? ' wide' : ''); d.innerHTML = html;
  document.body.append(d); d.addEventListener('close', () => d.remove());
  d.addEventListener('mousedown', e => { if (e.target === d) d.close(); });
  d.addEventListener('click', e => { if (e.target.closest('[data-close]')) d.close(); });
  d.showModal(); return d;
}
function ask(title, text, action, {input, danger} = {}) {
  return new Promise(done => {
    const d = dialog(`<form method="dialog"><h3>${esc(title)}</h3>${text ? `<p class="sub">${esc(text)}</p>` : ''}${input ? `<textarea aria-label="${esc(input)}" placeholder="${esc(input)}" required></textarea>` : ''}<div class="end"><button type="button" class="ghost" data-close>Cancelar</button><button class="${danger ? 'danger' : 'primary'}">${esc(action)}</button></div></form>`);
    let out = null; q('form', d).addEventListener('submit', () => { out = input ? q('textarea', d).value.trim() : true; });
    d.addEventListener('close', () => done(out));
  });
}
// Each format is drawn as its real frame shape with the way that kind of video is usually composed.
const LOOK = {
  corto: '<path class="s1" d="M0 0h160v90H0z"/><circle class="s3" cx="118" cy="30" r="13"/><path class="b" d="M0 58l18-9 16 6 22-12 20 11 24-8 26 10 34-9v43H0z"/><path class="k" d="M106 66V36l7-8 7 8v30z"/><circle class="halo" cx="113" cy="39" r="13"/><circle class="g" cx="113" cy="39" r="2.600"/><path class="k" d="M0 66h160v24H0z"/><path class="c" d="M96 70h34v1.500H96zM102 75h22v1.500h-22z"/><path class="i" d="M44 68V56a4 4 0 0 1 8 0v12z"/><circle class="i" cx="48" cy="49.500" r="3"/><path class="k" d="M0 0h160v10H0zM0 80h160v10H0z"/>',
  anime: '<path class="s1" d="M0 0h160v90H0z"/><path class="b" d="M0 0h88L68 90H0z"/><path class="l" d="M4 10l26 18M2 26l20 10M60 6L46 24M76 14L56 30"/><path class="i" d="M12 90c1-20 12-27 24-27s22 7 24 27z"/><circle class="i" cx="36" cy="45" r="16"/><path class="k" d="M18 45c-2-18 8-25 20-24 13 0 18 11 15 24-3-8-7-11-12-13-5 5-14 7-23 13z"/><circle class="g" cx="31" cy="48" r="2.300"/><circle class="g" cx="43" cy="48" r="2.300"/><path class="c" d="M94 0h66v41H85z"/><path class="l" d="M122 0l-6 41M136 0l-2 41M150 0l4 41M108 0L98 41"/><path class="i" d="M118 41c0-9 5-13 11-13s11 4 11 13z"/><path class="b" d="M83.500 47H160v43H74z"/><circle class="halo" cx="120" cy="68" r="17"/><path class="g" d="M120 56l3.500 8.500L132 68l-8.500 3.500L120 80l-3.500-8.500L108 68l8.500-3.500z"/>',
  anuncio: '<path class="s1" d="M0 0h90v160H0z"/><path class="i" d="M12 16h50v8H12zM12 29h34v8H12z"/><circle class="halo" cx="45" cy="82" r="31"/><ellipse class="k" cx="45" cy="112" rx="24" ry="4"/><path class="c" d="M33 62h24v48H33z"/><path class="i" d="M38 53h14v9H38z"/><path class="g" d="M33 76h24v18H33z"/><rect class="g" x="12" y="132" width="66" height="15" rx="7.500"/>',
  historia: '<path class="s1" d="M0 0h90v160H0z"/><circle class="s3" cx="64" cy="54" r="12"/><path class="b" d="M0 104l20-24 16 15 24-32 30 38v59H0z"/><path class="k" d="M22 108V76h7v5h6v-5h7v5h6v-5h7v32z"/><path class="g" d="M36 108V97a4 4 0 0 1 8 0v11z"/><path class="i" d="M12 16h42v8H12zM12 29h26v6H12z"/><path class="l" d="M14 136h62"/><circle class="g" cx="18" cy="136" r="4.500"/><circle class="i" cx="45" cy="136" r="4"/><circle class="i" cx="72" cy="136" r="4"/>',
  explicador: '<path class="s1" d="M0 0h160v90H0z"/><path class="i" d="M16 24h48v8H16zM16 40h40v4H16zM16 49h44v4H16zM16 58h30v4H16z"/><circle class="halo" cx="114" cy="45" r="38"/><circle class="c" cx="114" cy="45" r="25"/><path class="g" d="M114 45V20a25 25 0 0 1 21.650 37.500z"/><circle class="s1" cx="114" cy="45" r="11"/>',
  libre: '<path class="s1" d="M0 0h90v160H0z"/><path class="l" d="M30 0v160M60 0v160M0 53h90M0 107h90"/><path class="p" d="M45 68v24M33 80h24"/>'
};
const frame = (k, f) => { const tall = ['9:16', '4:5'].includes(f.aspect) || k === 'libre'; return `<svg class="pd-look ${tall ? 'tall' : ''}" viewBox="0 0 ${tall ? '90 160' : '160 90'}" preserveAspectRatio="xMidYMid slice" aria-hidden="true">${LOOK[k] || LOOK.libre}</svg>`; };
const starters = () => `<div class="pd-start">${Object.entries(formats).map(([k, f]) => `<button data-new="${k}"><span class="pd-look-box">${frame(k, f)}</span><b>${esc(k === 'libre' ? 'En blanco' : f.label)}</b><span>${esc(HINT[k] || '')}</span></button>`).join('')}</div>`;
function newProject(want) {
  const d = dialog(`<form><h3>Nueva producción</h3><div class="pd-fmt" role="radiogroup" aria-label="Formato">${Object.entries(formats).map(([k, f], i) => `<label><input type="radio" name="format" value="${k}" ${(formats[want] ? k === want : !i) ? 'checked' : ''}>${esc(f.label)}<span>${esc(HINT[k])}</span></label>`).join('')}</div>
    <div class="two"><label>Título<input name="title" required maxlength="120" autocomplete="off"></label><label>Proporción<select name="aspect">${['16:9', '9:16', '1:1', '4:5', '21:9'].map(a => `<option>${a}</option>`).join('')}</select></label></div>
    <div id="pd-brief" style="display:grid;gap:12px"></div>
    <label>Estilo visual<textarea name="style" placeholder="Luz, color, textura y cámara. Se repite en cada imagen para que todo se vea igual."></textarea></label>
    <div class="end"><button type="button" class="ghost" data-close>Cancelar</button><button class="primary">Crear producción</button></div></form>`);
  const form = q('form', d);
  const fill = () => { const f = formats[form.format.value]; form.aspect.value = f.aspect; q('#pd-brief', d).innerHTML = f.brief.map(b => `<label>${esc(b)}<textarea data-brief="${esc(b)}" style="min-height:54px"></textarea></label>`).join(''); };
  form.addEventListener('change', e => { if (e.target.name === 'format') fill(); }); fill(); form.title.focus();
  form.addEventListener('submit', e => { e.preventDefault(); guard(e.submitter, async () => {
    const brief = Object.fromEntries([...d.querySelectorAll('[data-brief]')].map(x => [x.dataset.brief, x.value]));
    const r = await api('', {title: form.title.value, format: form.format.value, aspect: form.aspect.value, style: form.style.value, brief});
    d.close(); location.hash = 'produccion/' + r.id;
  }); });
}
function connect() {
  const url = location.origin + '/mcp', name = P ? P.title : 'mi producción';
  const rows = [['Claude Code', `claude mcp add --transport http periodclips ${url}`], ['Codex', `codex mcp add periodclips --url ${url}`], ['Hermes', `hermes mcp add periodclips --url ${url}`], ['Otro programa con MCP', url]];
  const prompt = `Usa las herramientas de periodclips. Llama a studio_guide y abre la producción «${name}»${P ? ` (project_id ${P.id})` : ''}. Trabaja etapa por etapa, muéstrame cada paso y espera mi aprobación en las paradas.`;
  const line = (t, label) => `<div><p class="small" style="margin-bottom:5px">${esc(label)}</p><div class="pd-code"><code>${esc(t)}</code><button type="button" data-copy="${esc(t)}">Copiar</button></div></div>`;
  const d = dialog(`<div class="in"><h3>Conecta tu agente</h3><p class="sub">Ejecuta una vez el comando de tu programa y reinícialo. El agente trabaja en esta pantalla y tú ves cada paso.</p>${rows.map(r => line(r[1], r[0])).join('')}<h3 style="font-size:17px">Después dile esto</h3>${line(prompt, 'Mensaje para el agente')}<div class="end"><button data-close class="primary">Listo</button></div></div>`);
  d.addEventListener('click', e => { const b = e.target.closest('[data-copy]'); if (b) navigator.clipboard.writeText(b.dataset.copy).then(() => { b.textContent = 'Copiado'; setTimeout(() => b.textContent = 'Copiar', 1500); }, () => say('No se pudo copiar. Selecciona el texto a mano.')); });
}
function settings() {
  const d = dialog(`<form><h3>Ajustes de la producción</h3><div class="two"><label>Título<input name="title" value="${esc(P.title)}" required maxlength="120"></label><label>Proporción<select name="aspect">${['16:9', '9:16', '1:1', '4:5', '21:9'].map(a => `<option ${a === P.aspect ? 'selected' : ''}>${a}</option>`).join('')}</select></label></div>
    <label>Estilo visual<textarea name="style">${esc(P.style)}</textarea></label>
    <label>Créditos que el agente puede gastar sin preguntar<input name="budget" type="number" min="0" step="1" value="${P.budget}"><span class="small">Gastados: ${P.spent.toFixed(1)}. Con 0, cada generación espera tu aprobación.</span></label>
    <div><p style="font-weight:650;margin-bottom:8px">Parar y esperar mi aprobación al terminar</p><div class="pd-stops">${Object.entries(STAGES).filter(([k]) => k !== 'montaje').map(([k, v]) => `<label class="check"><input type="checkbox" name="gate" value="${k}" ${P.gates[k] ? 'checked' : ''}>${v}</label>`).join('')}</div></div>
    <div class="end"><button type="button" class="danger left" id="pd-drop">Eliminar producción</button><button type="button" class="ghost" data-close>Cancelar</button><button class="primary">Guardar</button></div></form>`);
  const f = q('form', d);
  f.addEventListener('submit', e => { e.preventDefault(); guard(e.submitter, async () => {
    const gates = Object.fromEntries([...f.querySelectorAll('[name=gate]')].map(x => [x.value, x.checked]));
    take(await api('/' + P.id, {title: f.title.value, aspect: f.aspect.value, style: f.style.value, budget: f.budget.value || 0, gates}, 'PATCH')); d.close();
  }); });
  q('#pd-drop', d).addEventListener('click', async e => { const b = e.currentTarget; if (await ask('¿Eliminar esta producción?', 'Se borran sus textos, imágenes, videos y montajes de este equipo. No se puede deshacer.', 'Eliminar', {danger: true})) guard(b, async () => { await api('/' + P.id, undefined, 'DELETE'); d.close(); location.hash = 'produccion'; }); });
}

// ---------- item editor ----------
const FORM = {
  brief: [['title', 'Pregunta'], ['text', 'Respuesta', 7]],
  scene: [['title', 'Título'], ['place', 'Lugar'], ['time', 'Momento'], ['text', 'Qué pasa', 6], ['dialogue', 'Diálogo', 4], ['sources', 'Fuentes, una por línea', 2]],
  character: [['title', 'Nombre'], ['text', 'Aspecto, ropa y carácter', 5], ['voice', 'Voz'], ['prompt', 'Descripción para generar la imagen', 4]],
  location: [['title', 'Nombre'], ['text', 'Cómo es', 5], ['prompt', 'Descripción para generar la imagen', 4]],
  prop: [['title', 'Nombre'], ['text', 'Cómo es', 4], ['prompt', 'Descripción para generar la imagen', 4]],
  shot: [['title', 'Título'], ['text', 'Qué se ve', 3], ['camera', 'Cámara'], ['duration', 'Segundos'], ['dialogue', 'Diálogo o narración', 2], ['prompt', 'Descripción de la imagen', 4], ['motion', 'Movimiento del video', 3]],
  audio: [['title', 'Título'], ['role', 'Tipo'], ['text', 'Descripción o texto de la voz', 5]]
};
function player(t) {
  if (!t) return '<p>Todavía no hay imagen ni video.<br>Sube un archivo, genera uno o deja que lo haga tu agente.</p>';
  if (t.state !== 'ready') return `<p>${esc(TAKE[t.state] || t.state)}${t.note ? '<br>' + esc(t.note) : ''}</p>`;
  return t.kind === 'image' ? `<img src="${media(t.file)}" alt="">` : t.kind === 'video' ? `<video src="${media(t.file)}" controls loop autoplay muted playsinline></video>` : `<audio src="${media(t.file)}" controls style="width:90%;margin:50px 0"></audio>`;
}
const AI = ['prompt', 'motion'];
const nice = m => { for (const list of Object.values(models)) { const f = Array.isArray(list) && list.find(x => x.job_type === m); if (f) return f.display_name; } return String(m || '').replaceAll('_', ' ').replace(/(\d) (\d)/g, '$1.$2').replace(/^./, c => c.toUpperCase()); };
const TAKE = {waiting: 'Espera tu permiso', sending: 'Enviando…', running: 'Generando…', cutting: 'Montando…', failed: 'Falló', unknown: 'Sin confirmar', check: 'Por verificar', ready: 'Lista'};
function openItem(id, kind) {
  let it = id ? byId(id) : null; const type = it ? it.kind : kind, D = it ? it.data : {}, visual = !['brief', 'scene'].includes(type), stage = it ? stageOf(it) : '';
  const field = ([n, label, rows]) => {
    const v = Array.isArray(D[n]) ? D[n].join('\n') : D[n] ?? '';
    if (n === 'role') return `<label>${label}<select name="role"><option value="music" ${v !== 'voice' ? 'selected' : ''}>Música</option><option value="voice" ${v === 'voice' ? 'selected' : ''}>Voz</option></select></label>`;
    return `<label class="f-${n}">${label}${rows ? `<textarea name="${n}" rows="${rows}">${esc(v)}</textarea>` : `<input name="${n}" ${n === 'duration' ? 'type="number" min="0.5" max="60" step="0.5"' : 'autocomplete="off"'} value="${esc(n === 'duration' ? v || 4 : v)}">`}</label>`;
  };
  const form = `<form style="padding:${visual && it ? 0 : '22px'}"><h3>${it ? esc(D.title || KIND[type]) : 'Añadir ' + KIND[type].toLowerCase()}</h3>${FORM[type].filter(([n]) => !AI.includes(n)).map(field).join('')}${FORM[type].some(([n]) => AI.includes(n)) ? `<details ${AI.some(n => D[n]) ? 'open' : ''}><summary>Instrucciones para la IA</summary>${FORM[type].filter(([n]) => AI.includes(n)).map(field).join('')}</details>` : ''}
    <div class="end foot">${it ? '<button type="button" class="ghost left" data-del>Quitar</button>' : ''}<button type="button" class="ghost" data-close>Cerrar</button><button class="primary">${it ? 'Guardar cambios' : 'Añadir'}</button></div></form>`;
  const d = dialog(visual && it ? `<div class="pd-item"><div data-media></div><div>${form}</div></div>` : form, visual && !!it);
  let shown = null;
  const paint = () => {
    const box = q('[data-media]', d); if (!box) return;
    it = byId(id); if (!it) { d.close(); return; }
    const order = tab === 'storyboard' ? ['image', 'video'] : ['video', 'image', 'audio'], cur = it.takes.find(t => t.id === shown) || it.takes.find(t => t.state === 'waiting') || best(it, ...order) || it.takes[0];
    const st = it.states[stage], sig = JSON.stringify([it.takes, st, cur?.id]); if (box.dataset.sig === sig) return; box.dataset.sig = sig;
    box.innerHTML = `<div class="show">${player(cur?.state === 'waiting' && best(it, 'image') || cur)}</div>
      ${it.takes.length ? `<div class="pd-takes">${it.takes.map((t, n) => `<button type="button" data-take="${t.id}" aria-pressed="${t === cur}" aria-label="Toma ${it.takes.length - n}">${t.state === 'ready' && t.kind === 'image' ? `<img src="${media(t.file)}" alt="">` : t.state === 'ready' && t.kind === 'video' ? `<video src="${media(t.file)}#t=0.1" muted preload="metadata"></video>` : esc(t.state === 'ready' ? 'Audio' : TAKE[t.state])}</button>`).join('')}</div>` : ''}
      ${cur?.state === 'waiting' ? `<div class="pd-pay"><p><b>${esc(nice(cur.model))}</b><br>${esc(cur.prompt.slice(0, 220))}</p><button type="button" class="primary" data-start="${cur.id}" data-credits="${cur.credits}">Generar por ${cur.credits} créditos</button><button type="button" class="ghost" data-discard="${cur.id}">Descartar</button></div>` : ''}
      ${cur?.state === 'check' ? `<button type="button" data-check="${cur.id}">Consultar de nuevo sin pagar</button>` : ''}
      <div class="row">${cur?.state === 'ready' && !cur.chosen ? `<button type="button" class="primary" data-choose="${cur.id}">Usar esta toma</button>` : ''}<button type="button" data-upload>Subir archivo</button><button type="button" data-gen>Generar con IA</button>${cur && ['ready', 'failed', 'unknown'].includes(cur.state) ? `<button type="button" class="ghost" data-discard="${cur.id}">Descartar toma</button>` : ''}<input type="file" hidden accept="${type === 'audio' ? 'audio/*' : 'image/png,image/jpeg,image/webp,video/mp4,video/webm,video/quicktime'}"></div>
      <div class="row">${st === 'approved' ? '<span style="color:var(--green);font-weight:650">Aprobado</span><button type="button" class="ghost" data-v="open">Reabrir</button>' : '<button type="button" data-v="approved">Aprobar</button><button type="button" data-v="changes">Pedir cambios</button>'}</div><div data-genbox></div>`;
  };
  paint(); d.addEventListener('pd-refresh', paint);
  d.addEventListener('submit', e => { if (e.target.matches('[data-genform]')) return; e.preventDefault(); const f = e.target, row = {};
    for (const [n] of FORM[type]) row[n] = n === 'sources' ? f[n].value.split('\n').filter(Boolean) : f.elements[n].value;
    guard(e.submitter, async () => { await api(`/${P.id}/items`, {items: [it ? {id: it.id, ...row} : {kind: type, ...row}]}); d.close(); await load(); say('Guardado', true); }); });
  d.addEventListener('change', e => { const file = e.target.type === 'file' && e.target.files[0]; if (file) guard(q('[data-upload]', d), async () => { say('Preparando archivo…', true); shown = null; await api(`/items/${id}/subir`, file); await load(); }); });
  d.addEventListener('click', e => { const b = e.target.closest('button'); if (!b) return; const s = b.dataset, act = (t, body) => guard(b, async () => { await api('/tomas/' + t, body); if (body.action === 'discard') shown = null; await load(); });
    if (s.take) { shown = s.take; paint(); }
    else if (s.choose) act(s.choose, {action: 'choose'});
    else if (s.start) act(s.start, {action: 'start', credits: +s.credits});
    else if (s.check) act(s.check, {action: 'check'});
    else if (s.discard) act(s.discard, {action: 'discard'});
    else if ('upload' in s) q('input[type=file]', d).click();
    else if ('gen' in s) generate(d, it, type);
    else if (s.v) verdict(b, stage, s.v, id);
    else if ('del' in s) ask(`¿Quitar «${D.title || KIND[type]}»?`, 'También se borran sus tomas.', 'Quitar', {danger: true}).then(y => y && guard(b, async () => { await api('/items/' + id, undefined, 'DELETE'); d.close(); await load(); })); });
}
async function generate(d, it, type) {
  const box = q('[data-genbox]', d); if (box.firstChild) { box.replaceChildren(); return; }
  const want = type === 'audio' ? 'audio' : type === 'shot' && tab === 'tomas' ? 'video' : 'image', D = it.data;
  const base = want === 'video' ? [D.motion, D.text, D.camera && 'Camera: ' + D.camera, D.dialogue && `Dialogue: "${D.dialogue}"`] : [D.prompt || D.text]; if (want !== 'audio' && P.style) base.push(P.style);
  box.innerHTML = '<p class="small">Cargando modelos…</p>';
  try { models[want] ||= await (await fetch('/api/atelier/models?type=' + want)).json(); if (!Array.isArray(models[want])) { const m = models[want]; delete models[want]; throw Error(m.detail || 'Higgsfield no respondió.'); } } catch (e) { box.replaceChildren(); return say(e.message); }
  const refs = P.items.filter(i => i !== it && ['character', 'location', 'prop'].includes(i.kind) && best(i, 'image')), own = want === 'video' && best(it, 'image'), linked = D.refs || [];
  const pref = {image: 'gpt_image_2_6', video: 'seedance_2_5', audio: 'seed_audio'}[want], keep = localStorage['pdModel_' + want] || pref;
  box.innerHTML = `<form data-genform style="padding:0"><label>Modelo<select name="model">${models[want].map(m => `<option value="${esc(m.job_type)}" ${m.job_type === keep ? 'selected' : ''}>${esc(m.display_name)}</option>`).join('')}</select></label><label>Descripción<textarea name="prompt" rows="5" required>${esc(base.filter(Boolean).join('\n'))}</textarea></label>
    ${own ? `<label class="check"><input type="checkbox" name="ref" value="${own.id}" data-role="start_image" checked>Empezar desde el fotograma del storyboard</label>` : ''}${refs.length && want !== 'audio' ? `<div><p class="small" style="margin-bottom:8px">Referencias para mantener el mismo aspecto</p><div class="pd-refs">${refs.map(r => `<label><input type="checkbox" name="ref" value="${best(r, 'image').id}" ${linked.includes(r.id) ? 'checked' : ''}><img src="${media(best(r, 'image').file)}" alt=""><span>${esc(r.data.title)}</span></label>`).join('')}</div></div>` : ''}
    <div class="end"><button class="primary">Calcular precio</button></div></form>`;
  q('form', box).addEventListener('submit', e => { e.preventDefault(); e.stopPropagation(); const f = e.target; localStorage['pdModel_' + want] = f.model.value;
    guard(e.submitter, async () => { say('Consultando precio…', true); await api(`/items/${it.id}/cotizar`, {model: f.model.value, prompt: f.prompt.value, refs: [...f.querySelectorAll('[name=ref]:checked')].map(x => ({take: x.value, ...(x.dataset.role ? {role: x.dataset.role} : {})}))}); await load(); }); });
}
async function verdict(button, stage, v, item) {
  let note = ''; if (v === 'changes') { note = await ask('¿Qué quieres cambiar?', 'El agente recibe tu nota y rehace solo eso.', 'Pedir cambios', {input: 'Por ejemplo: el abrigo debe ser rojo'}); if (!note) return; }
  await guard(button, async () => { await api(`/${P.id}/decidir`, {stage, verdict: v, note, ...(item ? {item} : {})}); if (!item && v === 'approved') tab = ''; await load(); });
}

// ---------- drawing ----------
function home(list) {
  root.innerHTML = `<div class="pd-home"><header><div><h1>Producciones</h1><p>Cortos, anime, anuncios e historia, de la idea al montaje. Tu agente trabaja aquí y tú decides en cada etapa.</p></div>${list.length ? '<button data-connect>Conectar agente</button><button class="primary" data-new>Nueva producción</button>' : ''}</header>
  ${list.length ? `<div class="pd-wall">${list.map(p => `<button class="pd-film" data-open="${p.id}"><span class="still">${p.cover ? `<img loading="lazy" src="/media/produccion/${p.id}/${p.cover}" alt="">` : '<em>Sin fotogramas</em>'}${p.agent_live ? '<span class="pd-livetag"><i class="pd-dot on"></i>Agente trabajando</span>' : ''}</span><h3>${esc(p.title)}</h3><span class="mono">${esc(formats[p.format]?.label)} · ${p.aspect} · ${p.shots} planos · ${clock(p.seconds)}</span><span class="pd-steps">${Object.keys(STAGES).map(k => `<i data-s="${p.stages[k]}"></i>`).join('')}</span><span class="mono ${p.waiting || p.stages[p.stage] === 'review' ? 'warn' : ''}" style="margin-top:7px">${p.waiting ? `${p.waiting} ${p.waiting === 1 ? 'generación espera' : 'generaciones esperan'} tu permiso` : `${STAGES[p.stage]}: ${STATE[p.stages[p.stage]].toLowerCase()}`}</span></button>`).join('')}</div>`
    : `<h2 class="pd-ask">¿Qué quieres crear?</h2>${starters()}<div class="pd-invite"><p><b>Deja que tu agente haga el trabajo</b>Conecta Claude Code, Codex o Hermes. Escribe, dibuja y monta aquí mientras lo ves, y se detiene donde tú digas.</p><button data-connect>Conectar agente</button></div>`}</div>`;
}
const ratio = () => P.aspect.replace(':', '/');
function card(i, n) {
  const visual = tab === 'tomas' ? best(i, 'video', 'image') : best(i, 'image', 'video'), st = i.states[stageOf(i)], live = i.takes.find(t => ['sending', 'running'].includes(t.state)), wait = i.takes.find(t => t.state === 'waiting');
  const tag = wait ? ['gold', `${wait.credits} créditos`] : live ? ['', 'Generando'] : st === 'approved' ? ['green', 'Aprobado'] : st === 'changes' ? ['gold', 'Cambios pedidos'] : tab === 'tomas' && visual?.kind !== 'video' ? ['', 'Sin video'] : null;
  const shape = i.kind === 'shot' ? ratio() : '4/3';
  return `<div class="pd-card" tabindex="0" role="button" data-item="${i.id}" ${i.kind === 'shot' ? 'draggable="true"' : ''} aria-label="${esc(i.data.title || KIND[i.kind])}"><div class="pd-frame ${live ? 'busy' : ''}" style="aspect-ratio:${shape}">${visual ? visual.kind === 'image' ? `<img loading="lazy" src="${media(visual.file)}" alt="">` : `<video src="${media(visual.file)}#t=0.1" muted loop playsinline preload="metadata"></video>` : `<span class="none">${esc(i.data.prompt || i.data.text || 'Sin imagen')}</span>`}${tag ? `<span class="tag ${tag[0]}">${esc(tag[1])}</span>` : ''}${i.kind === 'shot' ? `<span class="secs">${i.data.duration}s</span>` : ''}</div><h4>${n ? `<i>${n}</i>` : ''}${esc(i.data.title || KIND[i.kind])}</h4><p>${esc(i.data.text)}</p></div>`;
}
const add = (k, label) => `<button data-add="${k}">${label}</button>`;
const empty = (t, x) => `<div class="pd-empty"><b>${t}</b>${x}</div>`;
function canvas() {
  const st = P.stages[tab]; let h = '';
  const note = [...P.feed].reverse().find(f => f.kind === 'revisar' && f.text);
  if (st === 'review') h += `<div class="pd-gate"><p>El agente terminó esta etapa y espera por ti<span>${esc(note?.text || '')}</span></p><button data-stage="changes">Pedir cambios</button><button class="primary" data-stage="approved">Aprobar etapa</button></div>`;
  const pay = P.items.flatMap(i => i.takes.filter(t => t.state === 'waiting' && (i.kind !== 'shot' || (t.kind === 'video') === (tab === 'tomas'))).map(t => [i, t])).filter(([i]) => stageOf(i) === tab);
  if (pay.length) h += `<div class="pd-gate"><p>${pay.length} ${pay.length === 1 ? 'generación espera' : 'generaciones esperan'} tu permiso<span>Abre el elemento para leer la descripción antes de gastar créditos de Higgsfield.</span></p><button class="primary" data-payall='${esc(JSON.stringify(pay.map(([, t]) => [t.id, t.credits])))}'>Generar por ${pay.reduce((a, [, t]) => a + t.credits, 0).toFixed(1).replace('.0', '')} créditos</button></div>`;
  const order = Object.keys(STAGES), next = order[order.indexOf(tab) + 1], ready = {idea: kinds('brief').some(i => i.data.text), guion: kinds('scene').length, mundo: kinds('character', 'location', 'prop').length, storyboard: kinds('shot').length, tomas: kinds('shot').some(i => best(i, 'video')), montaje: kinds('cut').length}[tab];
  const tools = {idea: add('brief', 'Añadir nota'), guion: add('scene', 'Añadir escena'), mundo: add('character', 'Personaje') + add('location', 'Lugar') + add('prop', 'Objeto'), storyboard: add('shot', 'Añadir plano'), tomas: '', montaje: add('audio', 'Añadir música o voz')}[tab];
  h += `<div class="pd-head"><h3>${STAGES[tab]}</h3>${tools}${st === 'approved' ? `<button class="ghost" data-stage="open">Reabrir</button>${next ? `<button data-tab="${next}">Seguir a ${STAGES[next]}</button>` : ''}` : st !== 'review' && ready ? `<button data-stage="approved">${next ? 'Aprobar y seguir' : 'Aprobar'}</button>` : ''}</div>`;
  const doc = list => `<div class="pd-doc">${list.map(i => `<article data-item="${i.id}" tabindex="0" role="button"><div><h4>${esc(i.data.title)}</h4><span class="mono">${esc([i.data.place, i.data.time].filter(Boolean).join(' · '))}</span></div><div><p>${esc(i.data.text)}</p>${i.data.dialogue ? `<p class="say">${esc(i.data.dialogue)}</p>` : ''}${i.data.sources?.length ? `<p class="mono" style="margin-top:10px">Fuentes: ${esc(i.data.sources.join(' · '))}</p>` : ''}${i.states[stageOf(i)] === 'changes' ? '<p class="warn" style="margin-top:8px">Cambios pedidos</p>' : ''}</div></article>`).join('')}</div>`;
  const shots = kinds('shot');
  if (tab === 'idea') h += doc(kinds('brief'));
  if (tab === 'guion') h += kinds('scene').length ? doc(kinds('scene')) : empty('Aún no hay escenas', 'Añade la primera o pide a tu agente que escriba el guion a partir de la idea.');
  if (tab === 'mundo') h += kinds('character', 'location', 'prop').length ? [['character', 'Personajes'], ['location', 'Lugares'], ['prop', 'Objetos']].filter(([k]) => kinds(k).length).map(([k, t]) => `<h4 style="margin:22px 0 12px;font-size:15px">${t}</h4><div class="pd-cast">${kinds(k).map(i => card(i)).join('')}</div>`).join('') : empty('Aún no hay personajes ni lugares', 'Define aquí a quién y qué se repite. Sus imágenes sirven de referencia para que cada plano se vea igual.');
  if (tab === 'storyboard' || tab === 'tomas') h += shots.length ? `<div class="pd-board" style="--card:${['9:16', '4:5'].includes(P.aspect) ? 190 : 290}px">${shots.map((i, n) => card(i, n + 1)).join('')}</div>` : empty('Aún no hay planos', 'Divide el guion en planos. Cada uno guarda su imagen, su video, su diálogo y su duración.');
  if (tab === 'montaje') {
    const cut = kinds('cut')[0], now = cut && (cut.takes.find(t => t.state === 'cutting') || best(cut, 'video') || cut.takes[0]);
    h += `<div class="pd-screen">${now?.state === 'ready' ? `<video controls playsinline src="${media(now.file)}"></video>` : `<p>${now?.state === 'cutting' ? 'Montando los planos…' : now?.state === 'failed' ? esc(now.note) : 'Monta cuando quieras, incluso sin videos: los planos usan su imagen y los que no tienen, una cartela con el texto. Es gratis y sirve para juzgar el ritmo.'}</p>`}</div>
      <div class="pd-cuts"><button class="primary" data-cut ${!shots.length || now?.state === 'cutting' ? 'disabled' : ''}>${cut ? 'Montar de nuevo' : 'Montar'}</button><label class="check"><input type="checkbox" id="pd-subs" ${localStorage.pdSubs === '0' ? '' : 'checked'}>Subtítulos</label>${now?.state === 'ready' ? `<button data-panel="${now.id}">Enviar al Panel</button><a class="button" href="${media(now.file)}" download="${esc(P.title)}.mp4">Descargar</a><span class="mono">${clock(now.seconds)} · ${esc(now.note)}</span>` : ''}</div>`;
    const olds = cut?.takes.filter(t => t.state === 'ready' && t !== now) || [];
    if (olds.length) h += `<div class="pd-takes" style="margin-bottom:24px">${olds.map(t => `<button data-usecut="${t.id}" title="Ver esta versión"><video src="${media(t.file)}#t=0.5" muted preload="metadata"></video></button>`).join('')}</div>`;
    h += kinds('audio').length ? `<div class="pd-doc">${kinds('audio').map(i => { const a = best(i, 'audio'); return `<article data-item="${i.id}" tabindex="0" role="button"><h4>${esc(i.data.title)}</h4><div><p>${i.data.role === 'voice' ? 'Voz' : 'Música'}. ${esc(i.data.text)}</p>${a ? `<audio controls preload="none" src="${media(a.file)}" style="margin-top:8px;max-width:100%"></audio>` : '<p class="warn">Falta el archivo de audio</p>'}</div></article>`; }).join('')}</div>` : '';
  }
  return h;
}
function put(sel, html) { const n = q(sel); if (n && n._html !== html) { n.innerHTML = n._html = html; return n; } return null; }
function counts(k) {
  const n = kinds('shot'), w = {idea: kinds('brief').filter(i => i.data.text).length + '/' + kinds('brief').length, guion: kinds('scene').length + ' escenas', mundo: kinds('character', 'location', 'prop').length + ' fichas', storyboard: `${n.filter(i => best(i, 'image')).length}/${n.length} fotogramas`, tomas: `${n.filter(i => best(i, 'video')).length}/${n.length} videos`, montaje: clock(n.reduce((a, i) => a + i.data.duration, 0))};
  return w[k];
}
// Repeated actions become one line, and the time appears only when it changes.
function feedRows() {
  const out = []; let at = '';
  for (const f of P.feed) {
    const last = out[out.length - 1]; if (last && last.text === f.text && last.who === f.who) { last.n++; continue; }
    const now = new Date(f.ts * 1000).toLocaleTimeString('es', {hour: 'numeric', minute: '2-digit'}); out.push({...f, n: 1, at: now === at ? '' : now}); at = now;
  }
  return out;
}
function agentBox(d) {
  put('.pd-now', `<b><i class="pd-dot ${d.agent_live ? 'on' : ''}"></i>${esc(!d.agent || d.agent === 'mcp' ? 'Agente' : d.agent)}</b>${P.paused ? '<p class="warn">En pausa. No puede cambiar nada hasta que lo reanudes.</p>' : d.agent_live ? `<p>${esc(d.doing || 'Conectado')}</p>` : `<p class="off">${d.agent ? 'Sin actividad ahora.' : 'Ningún agente conectado todavía.'}</p>`}`);
}
function draw() {
  if (!q('.pd-work')) root.innerHTML = `<div class="pd-work"><div class="pd-bar"></div><div class="pd-rail" role="tablist" aria-label="Etapas"></div><div class="pd-canvas"></div><aside class="pd-agent" aria-label="Agente"><div class="pd-now" aria-live="polite"></div><div class="pd-log"></div><form class="pd-say"><textarea rows="1" aria-label="Mensaje para el agente" placeholder="Escribe al agente"></textarea><button class="primary">Enviar</button></form></aside><div class="pd-line"></div></div>`;
  tab ||= P.stage; const shots = kinds('shot'), total = shots.reduce((a, i) => a + i.data.duration, 0);
  put('.pd-bar', `<button class="ghost pd-back" data-home aria-label="Volver a Producciones" title="Volver a Producciones"><svg aria-hidden="true"><use href="#i-left"/></svg></button><h2>${esc(P.title)}</h2><span class="mono">${esc(formats[P.format]?.label || '')} · ${P.aspect}</span><span class="push"></span><button class="ghost" data-settings>${P.budget > 0 ? `${Math.max(0, P.budget - P.spent).toFixed(1)} créditos libres` : 'Ajustes'}</button><button data-pause>${P.paused ? 'Reanudar agente' : 'Pausar agente'}</button><button class="${P.agent_live ? 'ghost' : 'primary'}" data-connect>Conectar agente</button>`);
  put('.pd-rail', Object.entries(STAGES).map(([k, v]) => `<button role="tab" data-tab="${k}" data-s="${P.stages[k]}" aria-selected="${k === tab}" ${k === tab ? 'aria-current="step"' : ''}><b>${v}${P.stages[k] === 'approved' ? '<svg aria-hidden="true"><use href="#i-check"/></svg>' : ''}</b><small>${P.stages[k] === 'review' ? 'Revísala' : P.stages[k] === 'changes' ? 'Con cambios' : counts(k)}</small></button>`).join(''));
  const c = q('.pd-canvas'), changed = c._tab !== tab, playing = [...c.querySelectorAll('video,audio')].some(v => !v.paused && v.controls);
  if (changed || !playing) { put('.pd-canvas', canvas()); if (changed) { c.scrollTop = 0; c._tab = tab; } }
  agentBox(P);
  const log = q('.pd-log'), low = log.scrollHeight - log.scrollTop - log.clientHeight < 60;
  const fresh = put('.pd-log', feedRows().map(f => `<div class="${f.who === 'user' ? (['mensaje', 'changes'].includes(f.kind) ? 'user' : 'did') : esc(f.kind)}">${f.at ? `<time>${f.at}</time>` : ''}${esc(f.text)}${f.n > 1 ? ` <i>×${f.n}</i>` : ''}</div>`).join(''));
  put('.pd-line', `<header><span class="mono">${shots.length} planos · ${clock(total)}</span></header><div class="pd-strip">${shots.map((i, n) => { const im = best(i, 'image'), v = best(i, 'video'); return `<button data-item="${i.id}" data-m="${v ? 'video' : im ? 'image' : ''}" style="--d:${i.data.duration}" title="${esc(i.data.title)}" aria-label="Plano ${n + 1}: ${esc(i.data.title)}">${im ? `<img src="${media(im.file)}" alt="">` : ''}<span>${n + 1}</span></button>`; }).join('')}</div>`);
  q('.pd-line').hidden = !shots.length;
  if (fresh && low) log.scrollTop = log.scrollHeight;
  document.querySelectorAll('dialog.pd-dlg[open]').forEach(d => d.dispatchEvent(new Event('pd-refresh')));
}
function take(d) { const before = P && P.id === d.id ? P.stage : null; const follow = !before || tab === before; P = d; seen = d.rev; if (follow && before !== d.stage) tab = d.stage; draw(); }
async function load() { const id = pid(); if (!id) { const d = await api(''); formats = d.formats; if (!pid()) { P = null; home(d.projects); } return; } if (!Object.keys(formats).length) formats = (await api('')).formats; const d = await api('/' + id); if (pid() === id) take(d); }
async function tick() {
  if (busy || document.hidden || root.hidden) return; busy = true;
  try { const id = pid(); if (!id) { if (!document.querySelector('dialog.pd-dlg[open]')) await load(); } else if (P?.id === id) { const d = await api(`/${id}?known=${seen}`); if (pid() !== id) return; if (d.same) agentBox(d); else take(d); } else await load(); } catch (e) { if (!root.firstChild) say(e.message); } finally { busy = false; }
}
function enter() {
  const on = location.hash.split('/')[0] === '#produccion'; clearInterval(timer); if (!on) return;
  if (P?.id !== pid()) { P = null; tab = ''; root.replaceChildren(); }
  load().catch(e => { root.innerHTML = `<div class="pd-home">${empty('No se pudo abrir', esc(e.message))}</div>`; }); timer = setInterval(tick, 1600);
}

// ---------- events ----------
root.addEventListener('click', e => {
  const b = e.target.closest('button,[data-item]'); if (!b || e.target.closest('audio,video[controls],a')) return; const s = b.dataset;
  if ('new' in s) newProject(s.new); else if ('connect' in s) connect(); else if ('home' in s) location.hash = 'produccion'; else if ('settings' in s) settings();
  else if (s.open) location.hash = 'produccion/' + s.open;
  else if (s.tab) { tab = s.tab; draw(); }
  else if (s.item) { if (b.closest('.pd-strip') && !['storyboard', 'tomas'].includes(tab)) { tab = 'storyboard'; draw(); } openItem(s.item); }
  else if (s.add) openItem(null, s.add);
  else if ('pause' in s) guard(b, async () => take(await api('/' + P.id, {paused: !P.paused}, 'PATCH')));
  else if (s.stage) verdict(b, tab, s.stage);
  else if (s.payall) guard(b, async () => { for (const [t, credits] of JSON.parse(s.payall)) await api('/tomas/' + t, {action: 'start', credits}); await load(); });
  else if ('cut' in s) guard(b, async () => { const on = q('#pd-subs').checked; localStorage.pdSubs = on ? '1' : '0'; await api(`/${P.id}/montar`, {captions: on}); await load(); });
  else if (s.panel) guard(b, async () => { await api('/tomas/' + s.panel, {action: 'panel'}); say('Está en el Panel como borrador', true); });
  else if (s.usecut) guard(b, async () => { await api('/tomas/' + s.usecut, {action: 'choose'}); await load(); });
});
root.addEventListener('keydown', e => {
  if (e.target.matches('[data-item]') && ['Enter', ' '].includes(e.key)) { e.preventDefault(); openItem(e.target.dataset.item); }
  if (e.target.closest('.pd-say') && e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); e.target.closest('form').requestSubmit(); }
});
root.addEventListener('submit', e => { e.preventDefault(); const t = q('textarea', e.target), text = t.value.trim(); if (text) guard(e.submitter, async () => { await api(`/${P.id}/mensaje`, {text}); t.value = ''; await load(); q('.pd-log').scrollTop = 1e6; }); });
root.addEventListener('pointerover', e => { const v = e.target.closest('.pd-card')?.querySelector('video'); if (v) v.play().catch(() => {}); });
root.addEventListener('pointerout', e => { const c = e.target.closest('.pd-card'); if (c && !c.contains(e.relatedTarget)) c.querySelector('video')?.pause(); });
let drag = null;
root.addEventListener('dragstart', e => { drag = e.target.closest?.('.pd-card[draggable]')?.dataset.item || null; });
root.addEventListener('dragover', e => { const c = drag && e.target.closest('.pd-card[draggable]'); root.querySelector('.drop')?.classList.remove('drop'); if (c) { e.preventDefault(); c.classList.add('drop'); } });
root.addEventListener('drop', e => { const c = drag && e.target.closest('.pd-card[draggable]'); root.querySelector('.drop')?.classList.remove('drop'); if (!c || c.dataset.item === drag) return; e.preventDefault(); const ids = kinds('shot').map(i => i.id), to = ids.indexOf(c.dataset.item); ids.splice(ids.indexOf(drag), 1); ids.splice(to, 0, drag); drag = null; guard(null, async () => { await api(`/${P.id}/orden`, {ids}); await load(); }); });
addEventListener('hashchange', enter); enter();
})();
