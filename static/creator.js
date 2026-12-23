(() => {
'use strict';
const $=id=>document.getElementById(id), esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const option=(v,text,sel=false)=>`<option value="${esc(v)}" ${sel?'selected':''}>${esc(text)}</option>`;
async function api(path,body){
 const r=await fetch('/api/'+path,body===undefined?{}:body instanceof File?{method:'POST',body}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
 const d=await r.json().catch(()=>null);if(!r.ok||d===null)throw Error(typeof d?.detail==='string'?d.detail:'No se completó la operación. Comprueba la conexión.');return d;
}
function bind(id,fn,event='click'){$(id).addEventListener(event,async e=>{const b=$(id),msg=b.closest('.pc').querySelector('.pcmsg');msg.textContent='';if(b.tagName==='BUTTON')b.disabled=true;
 try{await fn(e)}catch(err){msg.textContent=err.message}finally{if(b.tagName==='BUTTON')b.disabled=false}})}
$('view-canales').innerHTML=`<header class="view-head"><div><h1>Canales</h1><p class="sub">Abre un canal de YouTube y elige qué videos convertir en clips.</p></div>
<form class="tools" id="pcForm"><input class="search" id="pcName" placeholder="@canal o enlace de YouTube" aria-label="Canal de YouTube"><button type="button" class="primary" id="pcOpen">Abrir canal</button></form></header><p class="pcmsg" role="status"></p>
<div id="pcList" class="pcrow"></div><div class="empty" id="pcEmpty" hidden><h2>Abre tu primer canal</h2><p>Verás sus videos, Shorts y transmisiones. Elige los que quieras y PeriodClips busca los mejores momentos. También puede vigilar el canal y procesar lo nuevo.</p></div>
<div id="pcChannel" hidden><div class="pcbox pchead"><div><h2 id="pcTitle"></h2><p id="pcInfo"></p></div><div class="pcrow"><button id="pcWatch" title="Revisa el canal cada 10 minutos mientras PeriodClips esté abierto"></button><button id="pcPause" title="No detiene lo que ya se está procesando"></button><button id="pcClear" class="quiet">Vaciar cola</button><button id="pcScan" class="quiet">Actualizar</button><button id="pcFull" class="quiet">Cargar catálogo completo</button></div></div>
<div class="pcrow"><input id="pcFilter" type="search" placeholder="Filtrar por título" aria-label="Filtrar videos"><button id="pcAll">Procesar todo</button><button id="pcRun" class="primary">Procesar selección</button></div>
<div id="pcGrid"></div><div class="pcrow"><button id="pcPrev">Anterior</button><span id="pcPage" class="small"></span><button id="pcNext">Siguiente</button></div></div>`;
$('pcForm').onsubmit=e=>e.preventDefault();
let k=localStorage.pcChannel||'',page=0,channel,version=0;const selected=new Set();
const states={queued:'En cola',starting:'Iniciando',connecting:'Conectando',recording:'Grabando',reconnecting:'Reconectando',analyzing:'Analizando',stopped:'Detenido',ended:'Finalizado',error:'Error · reintentar',started:'Iniciado'};
function count(){$('pcRun').textContent=selected.size?`Crear clips de ${selected.size} ${selected.size===1?'video':'videos'}`:'Elige videos';$('pcRun').disabled=!selected.size}
function choose(id){k=localStorage.pcChannel=id;page=0;selected.clear();$('pcFilter').value='';return refresh()}
async function refresh(){
 const n=++version,d=await api('channels');if(n!==version)return;
 channel=d.channels.find(x=>x.k===k)||d.channels[0];$('pcChannel').hidden=!channel;
 $('pcEmpty').hidden=!!channel;if(!channel){$('pcList').innerHTML='';return}
 k=channel.k;const a=channel;
 $('pcList').innerHTML=d.channels.map(c=>`<button data-id="${esc(c.k)}" aria-pressed="${c.k===k}">${c.watch?'<i title="Vigilado"></i>':''}${esc(c.title)}</button>`).join('');
 $('pcList').hidden=d.channels.length<2;
 $('pcTitle').innerHTML=`<a target="_blank" rel="noreferrer" href="https://www.youtube.com/channel/${esc(k)}">${esc(a.title)}</a>`;
 $('pcInfo').textContent=[`${a.total} videos${a.complete?'':' recientes'}`,a.queued&&`${a.queued} en cola`,a.busy?'actualizando…':'revisado a las '+new Date(a.checked*1000).toLocaleTimeString('es',{hour:'2-digit',minute:'2-digit'}),a.note,!d.space&&'poco espacio: cola en espera'].filter(Boolean).join(' · ');
 $('pcWatch').textContent=a.watch?'Vigilando lo nuevo':'Vigilar lo nuevo';$('pcWatch').setAttribute('aria-pressed',String(!!a.watch));$('pcPause').textContent=a.paused?'Reanudar cola':'Pausar cola';$('pcAll').disabled=!a.complete||!!a.busy;
 const rows=await api(`channels/${k}?page=${page}&q=${encodeURIComponent($('pcFilter').value)}`);if(n!==version)return;
 $('pcPage').textContent=`Página ${page+1}`;$('pcPrev').disabled=!page;$('pcNext').disabled=rows.length<37;
 const html=rows.slice(0,36).map(r=>{const kind=({live:'En vivo',short:'Short',next:'Próximamente',video:'Video'})[r.kind],note=[kind,states[r.state],r.cuts?r.cuts+(r.cuts===1?' clip':' clips'):r.state==='ended'?'sin clip automático':''].filter(Boolean).join(' · ');
  return `<div class="pcitem"><label><span class="pcthumb"><img loading="lazy" alt="" src="https://i.ytimg.com/vi/${r.v}/mqdefault.jpg">${r.seconds?`<span class="dur">${hms(r.seconds)}</span>`:''}</span><input type="checkbox" value="${r.v}" ${selected.has(r.v)?'checked':''} ${r.kind==='next'||r.state&&!['stopped','error'].includes(r.state)?'disabled':''}><strong>${esc(r.title)}</strong></label><small>${esc(note)}</small><div class="row"><button class="quiet" data-ref="${r.v}">Usar en Estudio IA</button><a class="button quiet" href="https://youtu.be/${r.v}" target="_blank" rel="noreferrer">Original</a></div></div>`}).join('')||'<p class="sub">Ningún video coincide.</p>';
 if($('pcGrid').dataset.signature!==html){$('pcGrid').innerHTML=html;$('pcGrid').dataset.signature=html}count();
}
async function act(action,data={}){await api('channels/'+k,{action,...data});if(['queue','all'].includes(action))selected.clear();await refresh()}
bind('pcOpen',async()=>{$('view-canales').querySelector('.pcmsg').textContent='Buscando en YouTube…';const d=await api('channels/open',{url:$('pcName').value});$('view-canales').querySelector('.pcmsg').textContent='';await choose(d.id)});
$('pcName').onkeydown=e=>{if(e.key==='Enter')$('pcOpen').click()};bind('pcList',e=>e.target.dataset.id&&choose(e.target.dataset.id));
bind('pcScan',()=>act('refresh'));bind('pcFull',()=>act('catalog'));bind('pcPause',()=>act('paused',{enabled:!channel.paused}));bind('pcWatch',()=>act('watch',{enabled:!channel.watch}));
bind('pcClear',async()=>await confirmAsk('¿Vaciar la cola?','Se quitan los videos pendientes de este canal. Los clips ya creados se conservan.','Vaciar cola')&&act('clear'));
bind('pcAll',async()=>await confirmAsk(`¿Procesar ${channel.total} videos?`,`Es todo el catálogo de ${channel.title}, también lo que no muestra el filtro. Puede ocupar mucho espacio y tiempo.`,'Procesar todo','primary')&&act('all',{confirmed:true}));
bind('pcRun',()=>{if(!selected.size)throw Error('Selecciona uno o más videos.');return act('queue',{ids:[...selected]})});
bind('pcGrid',e=>{if(e.target.dataset.ref){location.hash='estudio';source('link');$('aiURL').value='https://youtu.be/'+e.target.dataset.ref;$('aiURL').focus()}});
$('pcGrid').onchange=e=>{const b=e.target;b.checked?selected.add(b.value):selected.delete(b.value);count()};
bind('pcFilter',()=>{page=0;return refresh()},'input');for(const [id,v] of [['pcNext',1],['pcPrev',-1]])bind(id,()=>{page=Math.max(0,page+v);return refresh()});
$('view-estudio').innerHTML=`<header class="view-head"><div><h1>Estudio IA</h1><p class="sub">Describe un video vertical, añade referencias si quieres y genera con el modelo que prefieras.</p></div></header><p class="pcmsg" role="status"></p>
<div class="aidesk"><section class="pcbox aiwrite" aria-label="Tu idea"><label><textarea id="aiPrompt" aria-label="Describe el video" placeholder="Qué pasa, quién aparece, cómo se mueve la cámara y cómo termina…"></textarea></label><div id="aiRefs"></div>
<div class="aiadd"><div class="pcrow"><div class="seg" role="group" aria-label="Añadir referencias"><button type="button" data-src="file" aria-pressed="true">Subir</button><button type="button" data-src="link" aria-pressed="false">Pegar enlace</button><button type="button" data-src="find" aria-pressed="false">Buscar</button></div><button id="aiLook" class="quiet">Copiar luz y ritmo de las referencias</button></div>
<div data-pane="file"><label class="aidrop">Suelta imágenes o videos, o pulsa para elegirlos<span>Hasta 150 MB por archivo. Los videos se usan sin sonido.</span><input id="aiFile" type="file" multiple accept="image/png,image/jpeg,image/webp,video/mp4,video/webm,video/quicktime"></label></div>
<div data-pane="link" hidden><div class="pcrow"><input id="aiURL" type="url" placeholder="Enlace de YouTube, Instagram o TikTok" aria-label="Enlace"><button id="aiLink">Añadir</button></div></div>
<div data-pane="find" hidden><div class="pcrow"><select id="aiKind" aria-label="Qué buscar"><option value="image">Fotos libres</option><option value="video">Videos de YouTube</option></select><input id="aiQ" type="search" placeholder="Buscar inspiración" aria-label="Buscar"><button id="aiFind">Buscar</button></div></div>
<div id="aiFound"></div>
<div class="pcrow small" id="aiSpan">De los videos, usar desde el segundo <input id="aiStart" type="number" min="0" max="86400" value="0" aria-label="Segundo inicial" style="flex:0 0 84px"> durante <input id="aiSec" type="number" min="1" max="15" value="10" aria-label="Duración en segundos" style="flex:0 0 72px"> s</div></div></section>
<section class="pcbox aitune" aria-label="Ajustes"><label>Modelo<select id="aiModel"><option>Cargando…</option></select></label><div id="aiParams" class="pcfields"></div><details id="aiMore" hidden><summary>Más ajustes</summary><div id="aiExtra" class="pcfields"></div></details>
<button id="aiQuote" class="primary big">Ver precio</button><p id="aiNote" class="small" role="status">Verás el precio en créditos antes de gastar nada.</p></section></div>
<section class="aiout"><h2>Tus generaciones</h2><div id="aiJobs"></div></section>`;
const NOTE='Verás el precio en créditos antes de gastar nada.';
function source(name){for(const b of $('view-estudio').querySelectorAll('[data-src]'))b.setAttribute('aria-pressed',String(b.dataset.src===name));for(const p of $('view-estudio').querySelectorAll('[data-pane]'))p.hidden=p.dataset.pane!==name;$('aiFound').hidden=name!=='find'}
for(const b of $('view-estudio').querySelectorAll('[data-src]'))b.onclick=()=>source(b.dataset.src);
for(const [ev,on] of [['dragover',1],['dragleave',0],['drop',0]])$('view-estudio').querySelector('.aidrop').addEventListener(ev,e=>e.currentTarget.classList.toggle('over',!!on));
let schema=[],refs=JSON.parse(localStorage.pcRefs||'[]'),found=[],loading=false;
const roles={input_video:'Video de entrada',input_image:'Imagen de entrada',reference_image:'Imagen de referencia',reference_video:'Video de referencia',image_references:'Imagen',video_references:'Video',start_image:'Primer fotograma',end_image:'Último fotograma',image:'Imagen',video:'Video'};
function draw(){
 $('aiRefs').innerHTML=refs.map((r,i)=>{
 const choices=Object.keys(roles).filter(z=>z.includes(r.kind)&&schema.some(p=>p.name===z));
 if(r.role!==''&&!choices.includes(r.role))r.role=choices[0]||'';
 const src='/api/atelier/media/'+encodeURIComponent(r.key);
 return `<div class="airef" title="${esc(r.look)}">${r.kind==='image'?`<img src="${src}" alt="Referencia">`:`<video muted loop autoplay playsinline src="${src}"></video>`}<select aria-label="Uso de la referencia" data-index="${i}">${choices.map(z=>option(z,roles[z],z===r.role)).join('')}${option('','Solo guía de estilo',!r.role)}</select><button data-remove="${i}" aria-label="Quitar referencia" title="Quitar">×</button></div>`}).join('');$('aiLook').hidden=!refs.length;localStorage.pcRefs=JSON.stringify(refs);
 const mode=$('view-estudio').querySelector('[data-field="mode"]');if(mode&&[...mode.options].some(o=>o.value==='omni_reference')&&['t2v','omni_reference'].includes(mode.value))mode.value=refs.some(r=>r.role)?'omni_reference':'t2v';
}
$('aiRefs').onchange=e=>{if(e.target.dataset.index!==undefined){refs[e.target.dataset.index].role=e.target.value;draw()}};
bind('aiRefs',e=>{if(e.target.dataset.remove!==undefined){refs.splice(+e.target.dataset.remove,1);draw()}});
async function attach(file){const start=+$('aiStart').value,seconds=+$('aiSec').value;$('aiNote').textContent='Preparando referencia…';try{const r=file instanceof File?await api(`atelier/upload?start=${start}&seconds=${seconds}`,file):await api('atelier/link',{url:file,start,seconds});refs.push(r);draw()}finally{$('aiNote').textContent=NOTE}}
bind('aiLink',()=>attach($('aiURL').value.trim()));bind('aiFile',async e=>{for(const f of [...e.target.files])await attach(f);e.target.value=''},'change');
bind('aiFind',async()=>{found=await api('atelier/search',{q:$('aiQ').value,kind:$('aiKind').value});$('aiFound').innerHTML=found.map((r,i)=>`<div class="hit"><img loading="lazy" alt="" src="${esc(r.thumb)}"><a target="_blank" rel="noreferrer" href="${esc(r.source||r.url)}">${esc(r.name)}</a><button data-add="${i}">Añadir</button></div>`).join('')||'<p class="small">Sin resultados.</p>'});
bind('aiFound',e=>{if(e.target.dataset.add!==undefined)return attach(found[e.target.dataset.add].url)});
$('aiPrompt').value=localStorage.pcPrompt||'';$('aiPrompt').oninput=()=>localStorage.pcPrompt=$('aiPrompt').value;
bind('aiLook',()=>{if(!refs.length)throw Error('Añade una referencia primero.');$('aiPrompt').value+='\nUsa solo esta guía visual: '+refs.map(r=>r.look).join('; ')+'. Crea una escena original, con personajes y composición nuevos, sin copiar logos ni textos.';$('aiPrompt').oninput()});
const labels={duration:'Duración',aspect_ratio:'Formato',mode:'Modo',resolution:'Resolución',generate_audio:'Generar audio',sound:'Sonido',draft:'Prueba rápida',bitrate_mode:'Calidad del archivo',negative_prompt:'Evitar',extension_mode:'Extensión',seed:'Semilla',fps:'Fotogramas por segundo',camera_fixed:'Cámara fija',quality:'Calidad',style:'Estilo'};
const values={t2v:'Solo texto',i2v:'Desde imagen',omni_reference:'Con referencias',std:'Estándar',standard:'Estándar',pro:'Pro',high:'Alta',medium:'Media',low:'Baja',auto:'Automático',fast:'Rápido',on:'Sí',off:'No'};
const MAIN=['aspect_ratio','duration','resolution','generate_audio','sound'];
async function configure(){
 const key=$('aiModel').value;localStorage.pcModel=key;$('aiQuote').disabled=true;$('aiParams').replaceChildren();$('aiExtra').replaceChildren();schema=[];
 const data=await api('atelier/models?key='+encodeURIComponent(key));if(key!==$('aiModel').value)return;schema=data;
 $('aiPrompt').disabled=!schema.some(p=>p.name==='prompt');$('aiLook').disabled=$('aiPrompt').disabled;$('aiPrompt').parentElement.hidden=$('aiPrompt').disabled;const field=p=>{
 const opts=p.enum||(p.type==='boolean'?[true,false]:null),d=p.name==='aspect_ratio'&&opts?.includes('9:16')?'9:16':p.default,attr=`data-field="${esc(p.name)}"`;
 return `<label>${esc(labels[p.name]||p.name.replaceAll('_',' '))}${opts?`<select ${attr}>${d==null?option('','Automático'):''}${opts.map(v=>option(v,v===true?'Sí':v===false?'No':values[v]||v,String(v)===String(d))).join('')}</select>`:`<input ${attr} type="${/integer|number/.test(p.type)?'number':'text'}" value="${esc(d)}">`}</label>`};
 const list=data.filter(p=>!['prompt','count','batch_size'].includes(p.name)&&!p.name.endsWith('_id')&&/^(boolean|string|integer|number)/.test(p.type)),extra=list.filter(p=>!MAIN.includes(p.name));
 $('aiParams').innerHTML=MAIN.flatMap(n=>list.filter(p=>p.name===n)).map(field).join('');$('aiExtra').innerHTML=extra.map(field).join('');$('aiMore').hidden=!extra.length;draw();$('aiQuote').disabled=false;
}
bind('aiModel',configure,'change');
async function init(){if(loading||schema.length)return;loading=true;try{const list=await api('atelier/models');$('aiModel').innerHTML=list.map(m=>option(m.job_type,m.display_name,m.job_type===(localStorage.pcModel||'seedance_2_5'))).join('');await configure()}finally{loading=false}}
function payload(){const params={};for(const x of $('view-estudio').querySelectorAll('[data-field]'))if(x.value!=='')params[x.dataset.field]=x.value;
 if(schema.some(p=>p.name==='prompt'))params.prompt=$('aiPrompt').value.trim();return {model:$('aiModel').value,params,refs:refs.filter(r=>r.role).map(({key,role})=>({key,role}))}}
bind('aiQuote',async()=>{const b=payload();if(!schema.length)throw Error('Selecciona un modelo.');if(schema.some(p=>p.name==='prompt'&&p.required)&&!b.params.prompt)throw Error('Describe el video primero.');
 $('aiNote').textContent='Consultando Higgsfield…';try{const q=await api('atelier/quote',b);if(JSON.stringify(payload())!==JSON.stringify(b))throw Error('Cambió la configuración. Vuelve a calcular.');
 if(await confirmAsk(`¿Generar por ${q.credits} créditos?`,`${$('aiModel').selectedOptions[0].textContent}${b.refs.length?` · ${b.refs.length} ${b.refs.length===1?'referencia se envía':'referencias se envían'} a Higgsfield`:''}. ${(b.params.prompt||'').slice(0,240)}`,`Generar por ${q.credits} créditos`,'primary')){await api('atelier/create',{...q,confirmed:true});await jobs()}}finally{$('aiNote').textContent=NOTE}});
const jobState={running:'Generando…',sending:'Enviando…',ready:'Listo',failed:'Falló',unknown:'Sin confirmar',check:'Por verificar'};
async function jobs(){const list=await api('atelier/jobs'),html=list.map(j=>{const busy=['running','sending'].includes(j.state);
 return `<div class="aijob">${j.state==='ready'?`<a class="shot" href="#panel" data-clip="${esc(j.id)}" aria-label="Ver el video"><img loading="lazy" alt="" src="/api/clip/${encodeURIComponent(j.id)}/poster.jpg"></a>`:`<div class="shot ${busy?'busy':''}">${jobState[j.state]||esc(j.state)}</div>`}<strong>${esc(j.prompt||'Sin descripción')}</strong><small>${esc(j.model.replaceAll('_',' '))}${j.note?' · '+esc(j.note):''}</small>${j.state==='check'?`<button data-check="${j.id}">Consultar sin pagar</button>`:''}</div>`}).join('')||'<p class="sub">Tus videos aparecerán aquí y en el Panel.</p>';
 if($('aiJobs').dataset.html!==html){$('aiJobs').innerHTML=html;$('aiJobs').dataset.html=html}}
$('aiJobs').addEventListener('click',e=>{const a=e.target.closest('[data-clip]');if(!a)return;e.preventDefault();location.hash='#panel';if(clipById(a.dataset.clip))openViewer(clips(),a.dataset.clip)});
bind('aiJobs',async e=>{if(e.target.dataset.check){await api('atelier/check/'+e.target.dataset.check,{});await jobs()}});
async function enter(first=true){const el=document.querySelector('.pc:not([hidden])');if(!el)return;try{if(location.hash==='#canales')await refresh();if(location.hash==='#estudio'){if(first)await init();await jobs()}}catch(e){el.querySelector('.pcmsg').textContent=e.message}}
addEventListener('hashchange',()=>enter());enter();setInterval(()=>{if(!document.hidden)enter(false)},10000);
})();
