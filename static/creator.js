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
$('view-canales').innerHTML=`<small>YOUTUBE / BIBLIOTECA</small><h1>Canales</h1><p>Elige qué grabar y analizar. Revisa los cortes en el <a href="#panel">Panel</a> y los candidatos en <a href="#pistas">Pistas</a>. No se publica nada.</p>
<div class="pcrow"><input id="pcName" placeholder="@canal o enlace de YouTube" aria-label="Canal"><button class="go" id="pcOpen">Abrir canal</button></div><p class="pcmsg" role="status"></p>
<div id="pcList" class="pcrow"></div><div id="pcChannel" hidden><article><div class="pcrow"><h2 id="pcTitle"></h2><button id="pcScan">Actualizar</button><button id="pcFull">Cargar catálogo completo</button></div><p id="pcInfo"></p>
<div class="pcrow"><button id="pcWatch"></button><button id="pcPause"></button><button id="pcClear">Vaciar cola</button><a href="#directos">Ver grabaciones</a></div>
<p>Vigilar revisa novedades cada 10 min con el motor abierto. Pausar la cola no detiene grabaciones activas. Procesa solo material autorizado.</p></article>
<div class="pcrow"><input id="pcFilter" placeholder="Filtrar por título" aria-label="Filtrar videos"><button id="pcAll">Procesar todo</button><button id="pcRun" class="go">Procesar selección</button></div>
<div id="pcGrid" class="pcgrid"></div><div class="pcrow"><button id="pcPrev">Anterior</button><span id="pcPage"></span><button id="pcNext">Siguiente</button></div></div>`;
let k=localStorage.pcChannel||'',page=0,channel,version=0;const selected=new Set();
const states={queued:'En cola',starting:'Iniciando',connecting:'Conectando',recording:'Grabando',reconnecting:'Reconectando',analyzing:'Analizando',stopped:'Detenido',ended:'Finalizado',error:'Error · reintentar',started:'Iniciado'};
function count(){$('pcRun').textContent=`Procesar selección (${selected.size})`}
function choose(id){k=localStorage.pcChannel=id;page=0;selected.clear();$('pcFilter').value='';return refresh()}
async function refresh(){
 const n=++version,d=await api('channels');if(n!==version)return;
 channel=d.channels.find(x=>x.k===k)||d.channels[0];$('pcChannel').hidden=!channel;
 if(!channel){$('pcList').innerHTML='<article><h2>Elige cómo empezar</h2><p>Abre un canal para explorar sus videos, Shorts y transmisiones. Selecciona videos concretos o carga el catálogo completo y elige Procesar todo.</p><p>Con Vigilar nuevos videos, PeriodClips revisa el canal cada 10 minutos mientras el motor esté activo.</p></article>';return}
 k=channel.k;const a=channel;
 $('pcList').innerHTML=d.channels.map(c=>`<button data-id="${esc(c.k)}" aria-pressed="${c.k===k}">${esc(c.title)} ${c.watch?' •':''}</button>`).join('');
 $('pcTitle').innerHTML=`<a target="_blank" rel="noreferrer" href="https://www.youtube.com/channel/${esc(k)}">${esc(a.title)} ↗</a>`;
 $('pcInfo').textContent=`${a.total} videos ${a.complete?'indexados':'recientes'} · ${a.queued} en cola · ${a.busy?'Actualizando…':new Date(a.checked*1000).toLocaleTimeString()} ${a.note} ${d.space?'':'Poco espacio: cola en espera.'}`;
 $('pcWatch').textContent=a.watch?'Dejar de vigilar':'Vigilar nuevos videos';$('pcWatch').setAttribute('aria-pressed',String(!!a.watch));$('pcPause').textContent=a.paused?'Reanudar cola':'Pausar cola';$('pcAll').disabled=!a.complete||!!a.busy;
 const rows=await api(`channels/${k}?page=${page}&q=${encodeURIComponent($('pcFilter').value)}`);if(n!==version)return;
 $('pcPage').textContent=`Página ${page+1}`;$('pcPrev').disabled=!page;$('pcNext').disabled=rows.length<37;
 const html=rows.slice(0,36).map(r=>`<div class="pcitem"><label><img loading="lazy" alt="" src="https://i.ytimg.com/vi/${r.v}/mqdefault.jpg"><input type="checkbox" value="${r.v}" ${selected.has(r.v)?'checked':''} ${r.kind==='next'||r.state&&!['stopped','error'].includes(r.state)?'disabled':''}><strong>${esc(r.title)}</strong></label><p>${({live:'EN VIVO',short:'Short',next:'Próximamente',video:'Video'})[r.kind]} ${r.seconds?Math.floor(r.seconds/60)+':'+String(r.seconds%60).padStart(2,'0'):''} · ${states[r.state]||'Disponible'} ${r.cuts?'· '+r.cuts+' cortes':r.state==='ended'?'· Sin corte automático':''}</p><a href="https://youtu.be/${r.v}" target="_blank" rel="noreferrer">Ver original ↗</a> · <button data-ref="${r.v}">Usar en IA</button></div>`).join('')||'<p>Sin coincidencias.</p>';
 if($('pcGrid').dataset.signature!==html){$('pcGrid').innerHTML=html;$('pcGrid').dataset.signature=html}count();
}
async function act(action,data={}){await api('channels/'+k,{action,...data});if(['queue','all'].includes(action))selected.clear();await refresh()}
bind('pcOpen',async()=>{$('view-canales').querySelector('.pcmsg').textContent='Buscando en YouTube…';const d=await api('channels/open',{url:$('pcName').value});$('view-canales').querySelector('.pcmsg').textContent='';await choose(d.id)});
$('pcName').onkeydown=e=>{if(e.key==='Enter')$('pcOpen').click()};bind('pcList',e=>e.target.dataset.id&&choose(e.target.dataset.id));
bind('pcScan',()=>act('refresh'));bind('pcFull',()=>act('catalog'));bind('pcPause',()=>act('paused',{enabled:!channel.paused}));bind('pcWatch',()=>act('watch',{enabled:!channel.watch}));
bind('pcClear',()=>confirm('¿Quitar los pendientes de este canal?')&&act('clear'));
bind('pcAll',()=>confirm(`¿Procesar el catálogo de ${channel.title} (${channel.total} videos indexados), incluso fuera del filtro? Puede ocupar mucho espacio y tiempo.`)&&act('all',{confirmed:true}));
bind('pcRun',()=>{if(!selected.size)throw Error('Selecciona uno o más videos.');return act('queue',{ids:[...selected]})});
bind('pcGrid',e=>{if(e.target.dataset.ref){location.hash='estudio';$('aiURL').value='https://youtu.be/'+e.target.dataset.ref;$('aiURL').focus()}});
$('pcGrid').onchange=e=>{const b=e.target;b.checked?selected.add(b.value):selected.delete(b.value);count()};
bind('pcFilter',()=>{page=0;return refresh()},'input');for(const [id,v] of [['pcNext',1],['pcPrev',-1]])bind(id,()=>{page=Math.max(0,page+v);return refresh()});
$('view-estudio').innerHTML=`<small>HIGGSFIELD / VIDEO</small><h1>Estudio IA</h1><p>Combina referencias con una idea propia. El resultado se guarda en el Panel como borrador vertical.</p><p class="pcmsg" role="status"></p>
<div class="pccols"><article><h2>01 &nbsp; Referencias</h2><div class="pcrow"><select id="aiKind" aria-label="Tipo"><option value="image">Fotos · Openverse</option><option value="video">Videos · YouTube</option></select><input id="aiQ" placeholder="Buscar inspiración" aria-label="Buscar"><button id="aiFind">Buscar</button></div><div id="aiFound" class="pcgrid"></div>
<div class="pcrow"><input id="aiURL" placeholder="YouTube, Instagram o TikTok" aria-label="Enlace"><button id="aiLink">Importar</button></div>
<div class="pcrow"><label>Desde (s)<input id="aiStart" type="number" min="0" max="86400" value="0"></label><label>Duración (s)<input id="aiSec" type="number" min="1" max="15" value="10"></label><label class="pcfile">Subir archivos<input id="aiFile" type="file" multiple accept="image/png,image/jpeg,image/webp,video/mp4,video/webm,video/quicktime"></label></div>
<p>Hasta 150 MB por archivo. Los videos se usan sin audio. Si el enlace requiere inicio de sesión, sube el archivo. Comprueba la licencia de cada fuente.</p><div id="aiRefs" class="pcgrid"></div></article>
<article><h2>02 &nbsp; Dirección creativa</h2><label>Modelo de video<select id="aiModel"><option>Cargando…</option></select></label><div id="aiParams" class="pcfields"></div>
<label>Tu versión<textarea rows="5" id="aiPrompt" placeholder="Describe una historia nueva, el movimiento de cámara y el giro final…"></textarea></label><button id="aiLook">Añadir luz y ritmo de las referencias</button>
<p>Solo guía usa el análisis local, sin enviar el archivo. Las demás referencias se comparten con Higgsfield al cotizar y generar. La salida se recorta al centro a 9:16.</p><button id="aiQuote" class="go">Calcular créditos</button><p id="aiNote" role="status"></p></article></div><article><h2>Generaciones</h2><div id="aiJobs"></div></article>`;
let schema=[],refs=JSON.parse(localStorage.pcRefs||'[]'),found=[],loading=false;
const roles={input_video:'Video de entrada',input_image:'Imagen de entrada',reference_image:'Imagen de referencia',reference_video:'Video de referencia',image_references:'Imagen',video_references:'Video',start_image:'Primer fotograma',end_image:'Último fotograma',image:'Imagen',video:'Video'};
function draw(){
 $('aiRefs').innerHTML=refs.map((r,i)=>{
 const choices=Object.keys(roles).filter(z=>z.includes(r.kind)&&schema.some(p=>p.name===z));
 if(r.role!==''&&!choices.includes(r.role))r.role=choices[0]||'';
 const src='/api/atelier/media/'+encodeURIComponent(r.key);
 return `<div class="pcitem">${r.kind==='image'?`<img src="${src}" alt="Referencia">`:`<video muted controls src="${src}"></video>`}<p>${esc(r.look)}</p><select aria-label="Uso" data-index="${i}">${choices.map(z=>option(z,roles[z],z===r.role)).join('')}${option('','Solo guía',!r.role)}</select><button data-remove="${i}">Quitar</button></div>`}).join('');localStorage.pcRefs=JSON.stringify(refs);
 const mode=$('aiParams').querySelector('[data-field="mode"]');if(mode&&[...mode.options].some(o=>o.value==='omni_reference')&&['t2v','omni_reference'].includes(mode.value))mode.value=refs.some(r=>r.role)?'omni_reference':'t2v';
}
$('aiRefs').onchange=e=>{if(e.target.dataset.index!==undefined){refs[e.target.dataset.index].role=e.target.value;draw()}};
bind('aiRefs',e=>{if(e.target.dataset.remove!==undefined){refs.splice(+e.target.dataset.remove,1);draw()}});
async function attach(file){const start=+$('aiStart').value,seconds=+$('aiSec').value;$('aiNote').textContent='Preparando referencia…';try{const r=file instanceof File?await api(`atelier/upload?start=${start}&seconds=${seconds}`,file):await api('atelier/link',{url:file,start,seconds});refs.push(r);draw()}finally{$('aiNote').textContent=''}}
bind('aiLink',()=>attach($('aiURL').value.trim()));bind('aiFile',async e=>{for(const f of [...e.target.files])await attach(f);e.target.value=''},'change');
bind('aiFind',async()=>{found=await api('atelier/search',{q:$('aiQ').value,kind:$('aiKind').value});$('aiFound').innerHTML=found.map((r,i)=>`<div class="pcitem"><img loading="lazy" alt="" src="${esc(r.thumb)}"><a target="_blank" rel="noreferrer" href="${esc(r.source||r.url)}">${esc(r.name)} ↗</a><button data-add="${i}">Añadir</button></div>`).join('')||'<p>Sin resultados.</p>'});
bind('aiFound',e=>{if(e.target.dataset.add!==undefined)return attach(found[e.target.dataset.add].url)});
$('aiPrompt').value=localStorage.pcPrompt||'';$('aiPrompt').oninput=()=>localStorage.pcPrompt=$('aiPrompt').value;
bind('aiLook',()=>{if(!refs.length)throw Error('Añade una referencia primero.');$('aiPrompt').value+='\nUsa solo esta guía visual: '+refs.map(r=>r.look).join('; ')+'. Crea una escena original, con personajes y composición nuevos, sin copiar logos ni textos.';$('aiPrompt').oninput()});
const labels={duration:'Duración',aspect_ratio:'Formato',mode:'Modo',resolution:'Resolución',generate_audio:'Generar audio',sound:'Sonido',draft:'Borrador',bitrate_mode:'Bitrate',negative_prompt:'Evitar'};
async function configure(){
 const key=$('aiModel').value;localStorage.pcModel=key;$('aiQuote').disabled=true;$('aiParams').replaceChildren();schema=[];
 const data=await api('atelier/models?key='+encodeURIComponent(key));if(key!==$('aiModel').value)return;schema=data;
 $('aiPrompt').disabled=!schema.some(p=>p.name==='prompt');$('aiLook').disabled=$('aiPrompt').disabled;$('aiPrompt').parentElement.hidden=$('aiPrompt').disabled;$('aiParams').innerHTML=data.filter(p=>!['prompt','count','batch_size'].includes(p.name)&&!p.name.endsWith('_id')&&/^(boolean|string|integer|number)/.test(p.type)).map(p=>{
 const opts=p.enum||(p.type==='boolean'?[true,false]:null),d=p.name==='aspect_ratio'&&opts?.includes('9:16')?'9:16':p.default,attr=`data-field="${esc(p.name)}"`;
 return `<label>${esc(labels[p.name]||p.name.replaceAll('_',' '))}${opts?`<select ${attr}>${d==null?option('','Automático'):''}${opts.map(v=>option(v,v===true?'Sí':v===false?'No':v,String(v)===String(d))).join('')}</select>`:`<input ${attr} type="${/integer|number/.test(p.type)?'number':'text'}" value="${esc(d)}">`}</label>`}).join('');draw();$('aiQuote').disabled=false;
}
bind('aiModel',configure,'change');
async function init(){if(loading||schema.length)return;loading=true;try{const list=await api('atelier/models');$('aiModel').innerHTML=list.map(m=>option(m.job_type,m.display_name,m.job_type===(localStorage.pcModel||'seedance_2_5'))).join('');await configure()}finally{loading=false}}
function payload(){const params={};for(const x of $('aiParams').querySelectorAll('[data-field]'))if(x.value!=='')params[x.dataset.field]=x.value;
 if(schema.some(p=>p.name==='prompt'))params.prompt=$('aiPrompt').value.trim();return {model:$('aiModel').value,params,refs:refs.filter(r=>r.role).map(({key,role})=>({key,role}))}}
bind('aiQuote',async()=>{const b=payload();if(!schema.length)throw Error('Selecciona un modelo.');if(schema.some(p=>p.name==='prompt'&&p.required)&&!b.params.prompt)throw Error('Describe tu versión primero.');
 $('aiNote').textContent='Consultando Higgsfield…';try{const q=await api('atelier/quote',b);if(JSON.stringify(payload())!==JSON.stringify(b))throw Error('Cambió la configuración. Vuelve a calcular.');
 if(confirm(`¿Generar con ${$('aiModel').selectedOptions[0].textContent} por ${q.credits} créditos?\n${b.refs.length} referencias · ${b.params.prompt||''}`)){await api('atelier/create',{...q,confirmed:true});await jobs()}}finally{$('aiNote').textContent=''}});
async function jobs(){$('aiJobs').innerHTML=(await api('atelier/jobs')).map(j=>`<p>${esc(j.model)} · ${esc(({running:'Generando',sending:'Enviando',ready:'Listo',failed:'Falló',unknown:'Sin confirmar',check:'Por verificar'})[j.state])} · ${esc(j.prompt.slice(0,90))} ${esc(j.note)} ${j.state==='ready'?'<a href="#panel">Ver Panel</a>':j.state==='check'?`<button data-check="${j.id}">Consultar</button>`:''}</p>`).join('')||'<p>Todavía no hay generaciones.</p>'}
bind('aiJobs',async e=>{if(e.target.dataset.check){await api('atelier/check/'+e.target.dataset.check,{});await jobs()}});
async function enter(first=true){const el=document.querySelector('.pc:not([hidden])');if(!el)return;try{if(location.hash==='#canales')await refresh();if(location.hash==='#estudio'){if(first)await init();await jobs()}}catch(e){el.querySelector('.pcmsg').textContent=e.message}}
addEventListener('hashchange',()=>enter());enter();setInterval(()=>{if(!document.hidden)enter(false)},10000);
})();
