'use strict';
const $=id=>document.getElementById(id);
const ACTIVE=['connecting','recording','reconnecting'];
const labels={connecting:'Conectando',recording:'Grabando',reconnecting:'Reconectando',stopped:'Detenida',ended:'Finalizada',error:'Error de captura'};
const beats={pelea:'Pelea',risa:'Risa',revelacion:'Revelación',pregunta:'Pregunta',calma:'Tranquilo'};
const frames={solo:'Primer plano',duo:'Dos personas',overlay:'Juego + cámara',wide:'Escena completa',fit:'Ajuste completo'};
let session=null, clips=[], selected=null, filter='all', connected=false, busy=false, epoch=0, poll=0, closed=false;
let dirty={url:false,lang:false,trim:false}, hls=null, feedKey=null, retryAt=0, listKey=null, mediaKey=null, deleting=null, reviewBusy=false;
let focus=null, streams=[], batches=[], maxActive=3, streamsKey='', batchesKey='';
const live=$('live'), clipVideo=$('clip-video');
const text=(id,value)=>{const el=$(id);if(el.textContent!==String(value??''))el.textContent=value??''};
const active=()=>ACTIVE.includes(session?.status);
const dateLabel=ts=>ts?new Date(ts*1000).toLocaleTimeString('es',{hour:'2-digit',minute:'2-digit'}):'—';
const title=c=>c.editorial?.manual_edit?.title || c.editorial?.editorial_selection?.clips?.[0]?.on_screen_title_hook || (c.text||'').trim().slice(0,68).trimEnd()+((c.text||'').trim().length>68?'…':'') || 'Clip sin título';
const matchText=s=>String(s??'').toLowerCase().normalize('NFD').replace(/\p{M}/gu,'');
const media=c=>'/media/clip/'+encodeURIComponent(c.id)+'.mp4';
async function request(path,method='GET',body,timeout=method==='GET'?8000:45000){const opt={method,cache:'no-store',signal:AbortSignal.timeout(timeout)};if(body!==undefined){opt.headers={'Content-Type':'application/json'};opt.body=JSON.stringify(body)}const r=await fetch(path,opt);const d=await r.json().catch(()=>({}));if(!r.ok)throw Error(typeof d.detail==='string'?d.detail:'No se pudo completar la operación.');return d}
function notice(id,value,error=false){text(id,value);$(id).classList.toggle('error',error)}
function sourceKey(url){try{const u=new URL(url.trim());const host=u.hostname.replace(/^(www|m)\./,'');if(host==='youtu.be')return 'youtube:'+u.pathname.replace(/\//g,'');if(host==='youtube.com')return 'youtube:'+(u.searchParams.get('v')||u.pathname);return host+':'+u.pathname.replace(/^\/+|\/+$/g,'').toLowerCase()}catch{return url.trim()}}
function controls(){const on=active(), url=$('url').value.trim(), changed=url&&(url!==session?.url||$('lang').value!==(session?.language||'auto'));
 const recordingIt=url&&streams.some(s=>sourceKey(s.url)===sourceKey(url));
 $('start').hidden=on;$('start').disabled=busy||!connected;$('stop').hidden=!on;$('switch').hidden=!(on&&changed);
 $('parallel').hidden=!(on&&url&&!recordingIt&&streams.length<maxActive);
 for(const id of ['stop','switch','parallel','retry','trim-apply','quit','batch-start','batch-finish'])$(id).disabled=busy||!connected;$('url').readOnly=busy;$('lang').disabled=busy;}
function signal(heading,note){text('signal-title',heading);text('signal-note',note);$('player-empty').hidden=false;}
function edge(){const seek=live.seekable;return hls?.liveSyncPosition ?? (seek.length?Math.max(seek.start(seek.length-1),seek.end(seek.length-1)-3):null)}
function jump(){const t=edge();if(t!==null){try{live.currentTime=t}catch{}}live.play().catch(()=>{$('play-live').hidden=false});}
function updateFeed(){const position=edge();$('go-live').hidden=!session?.preview||position===null||(!live.paused&&position-live.currentTime<4);text('feed-state',!session?.preview?'Vista previa inactiva':live.paused?'Vista previa en pausa':position!==null&&position-live.currentTime>=4?'Vista previa retrasada':'Vista previa de la captura');}
function updatePlayer(s){const url=s?.preview,key=url?`${s.id}|${s.attempt}|${url}`:`idle|${s?.status||''}`;if(key===feedKey&&(!retryAt||Date.now()<retryAt))return;feedKey=key;retryAt=0;if(hls){hls.destroy();hls=null}live.pause();live.removeAttribute('src');live.load();live.hidden=!url;$('play-live').hidden=true;$('expand').hidden=!url||!$('player').requestFullscreen;updateFeed();
 if(!url){if(document.fullscreenElement===$('player'))document.exitFullscreen().catch(()=>{});signal(active()?'Esperando señal…':'Sin señal en directo',active()?'La vista previa aparecerá al recibir video.':'La vista previa usa la misma captura que se está grabando.');return}
 signal('Preparando la vista previa…','Las grabaciones y los controles de revisión siguen disponibles.');
 const play=()=>live.play().catch(()=>{$('play-live').hidden=false});
 if(window.Hls&&Hls.isSupported()){const instance=hls=new Hls({liveSyncDurationCount:2,liveMaxLatencyDurationCount:6,backBufferLength:10,maxBufferLength:15});instance.on(Hls.Events.MANIFEST_PARSED,play);instance.on(Hls.Events.ERROR,(_,d)=>{if(hls!==instance||!d.fatal)return;signal('Vista previa interrumpida','Volviendo a conectar el reproductor…');retryAt=Date.now()+4000});instance.loadSource(url);instance.attachMedia(live)}
 else if(live.canPlayType('application/vnd.apple.mpegurl')){live.src=url;play()}else signal('Vista previa no compatible','Puedes seguir grabando y revisar los clips exportados.');
}
live.onplaying=()=>{$('player-empty').hidden=true;$('play-live').hidden=true;updateFeed()};live.onpause=updateFeed;live.ontimeupdate=updateFeed;live.onerror=()=>{if(session?.preview&&!hls){signal('No se pudo abrir la vista previa','Volviendo a conectar el reproductor…');retryAt=Date.now()+4000}};
$('play-live').onclick=()=>live.play().catch(()=>{});$('go-live').onclick=jump;$('expand').onclick=()=>$('player').requestFullscreen().catch(()=>notice('message','No se pudo ampliar la vista previa.',true));
live.addEventListener('play',()=>clipVideo.pause());clipVideo.addEventListener('play',()=>live.pause());
function drawCapture(d){session=d.session;const s=session, state=$('state');state.dataset.tone=s?.status==='recording'?'live':s?.status==='error'?'error':active()?'warn':'';text('state',labels[s?.status]||'Lista para grabar');
 if(!dirty.url&&document.activeElement!==$('url'))$('url').value=(active()?s?.url:d.last_url||s?.url)||'';
 if(!dirty.lang&&document.activeElement!==$('lang'))$('lang').value=(active()?s?.language:d.language||s?.language)||'auto';
 if(!dirty.trim&&document.activeElement!==$('trim'))$('trim').value=d.audio_trim_ms??0;
 const source=s?.source; text('source-identity',source?.title||source?.channel||(s?.url?(active()?'Identificando la fuente…':'Última captura'):'Sin fuente activa'));text('note',[source?.title?source.channel:null,s?.note].filter(Boolean).join(' · ')||'Pega un enlace de un directo autorizado.');$('uptime').hidden=!s?.created;text('uptime','Desde '+dateLabel(s?.created));
 $('source-profile').hidden=!s?.profile;text('source-profile',s?.profile?`${s.profile.label} · ${s.profile.focus}`:'');
 const counts=s?.counts||{};text('analyzed',(counts.done||0)+(counts.deleted||0));text('waiting',(counts.pending||0)+(counts.processing||0));text('reconnects',s?.reconnects||0);$('analysis-alert').hidden=!s?.analysis_errors;text('analysis-state',s?.analysis_errors?`${s.analysis_errors} segmento(s) con error. La fuente se conserva.`:'');
 const events=s?.events||[], target=$('events'), key=JSON.stringify(events);if(key!==target.dataset.key){target.dataset.key=key;target.replaceChildren(...events.map(e=>{const li=document.createElement('li'),time=document.createElement('time'),msg=document.createElement('span');if(e.kind==='error')li.className='bad';time.textContent=dateLabel(e.created);msg.textContent=e.message;li.append(time,msg);return li}));if(!events.length){const li=document.createElement('li');li.textContent='Sin actividad registrada.';target.append(li)}}
 updatePlayer(s);controls();}
function duration(c){const n=Number(c.edit?.duration??(c.end-c.start));return Number.isFinite(n)&&n>0?`${Math.round(n)} s`:'Duración desconocida'}
function drawReview(){const q=matchText($('search').value.trim()), saved=clips.filter(c=>c.kept).length,pending=clips.length-saved;for(const [id,v] of Object.entries({'all-count':clips.length,'pending-count':pending,'saved-count':saved,'clip-count':`${clips.length} ${clips.length===1?'clip':'clips'}`,'nav-count':pending}))text(id,v);$('nav-count').hidden=!pending;
 const visible=clips.filter(c=>(filter==='all'||(filter==='saved'?!!c.kept:!c.kept))&&(!q||matchText(title(c)+' '+c.text).includes(q)));if(!visible.some(c=>c.id===selected))selected=visible[0]?.id??null;
 $('empty').hidden=!!visible.length;$('review-grid').hidden=!visible.length;
 if(!visible.length){text('empty-title',clips.length?'No hay clips para este filtro':'Aún no hay clips');text('empty-note',clips.length?'Cambia el filtro o prueba otra búsqueda.':active()?'Los cortes aparecerán aquí cuando un momento reúna los criterios de selección.':'Empieza una captura para buscar momentos que se puedan entender por sí solos.');}
 const list=$('clips'),key=JSON.stringify(visible.map(c=>[c.id,title(c),duration(c),!!c.kept]));if(listKey!==key){listKey=key;const focus=list.contains(document.activeElement)?document.activeElement.dataset.id:null, scroll=list.scrollTop;list.replaceChildren(...visible.map(c=>{const li=document.createElement('li'),b=document.createElement('button'),t=document.createElement('span'),small=document.createElement('small');b.type='button';b.dataset.id=c.id;t.textContent=title(c);small.textContent=`${duration(c)} · ${c.kept?'Guardado':'Pendiente'}`;b.append(t,small);li.append(b);return li}));list.scrollTop=scroll;if(focus)[...list.querySelectorAll('button')].find(b=>b.dataset.id===(visible.some(c=>c.id===focus)?focus:selected))?.focus({preventScroll:true});}
 for(const b of list.querySelectorAll('button')){if(b.dataset.id===selected)b.setAttribute('aria-current','true');else b.removeAttribute('aria-current')}
 const c=visible.find(c=>c.id===selected);if(!c){if(mediaKey){mediaKey=null;clipVideo.pause();clipVideo.removeAttribute('src');clipVideo.load()}return}
 const link=media(c);if(mediaKey!==link){mediaKey=link;clipVideo.src=link;$('transcript-details').open=false}text('clip-status',c.kept?'Guardado':'Pendiente de revisión');$('clip-status').dataset.tone=c.kept?'saved':'warn';text('clip-title',title(c));text('clip-meta',[duration(c),frames[c.framing]||(c.framing?'Encuadre mixto':null),c.editorial?.editorial_selection?.clips?.[0]?.trigger_type||beats[c.beat],c.editorial?.source_channel].filter(Boolean).join(' · '));text('clip-transcript',c.text||'No hay transcripción.');$('download').href=link;$('keep').disabled=reviewBusy||!!c.kept;text('keep',c.kept?'Guardado':'Guardar');$('delete').disabled=reviewBusy;}
$('clips').onclick=e=>{const b=e.target.closest('button[data-id]');if(b){selected=b.dataset.id;notice('review-message','');drawReview()}};
for(const b of document.querySelectorAll('[data-filter]'))b.onclick=()=>{filter=b.dataset.filter;for(const x of document.querySelectorAll('[data-filter]'))x.setAttribute('aria-pressed',String(b===x));drawReview()};$('search').oninput=drawReview;
let fetching=false;
async function refresh(force=false){if(closed||(!force&&(busy||fetching)))return;const token=++poll, version=epoch;fetching=true;try{const d=await request('/api/status'+(focus?'?sid='+encodeURIComponent(focus):''));if(closed||token!==poll||version!==epoch)return;const recovered=!connected;connected=true;streams=d.sessions||[];batches=d.batches||[];maxActive=d.max_active||3;focus=d.session?.id??null;drawCapture(d);drawStreams();drawBatches();clips=d.clips||[];reviewEditor=d.review_editor===true;feedbackAvailable=Object.hasOwn(d,'editorial_eval');drawReview();drawLeads(d.review_leads);drawEditorialEval(d.editorial_eval);if(recovered&&$('message').dataset.offline){delete $('message').dataset.offline;notice('message','')}}catch(e){if(closed||token!==poll||version!==epoch)return;connected=false;$('state').dataset.tone='error';text('state','Panel sin conexión');$('message').dataset.offline='1';notice('message','No se pudo consultar Clip Studio. Se volverá a intentar.',true);controls()}finally{if(token===poll)fetching=false}}
async function captureAction(run){if(busy||!connected)return;busy=true;epoch++;controls();try{await run()}catch(e){notice('message',e.message,true)}finally{busy=false;epoch++;if(!closed){controls();await refresh(true)}}}
for(const id of ['url','lang','trim'])$(id).addEventListener(id==='lang'?'change':'input',()=>{dirty[id]=true;controls()});
const reviewMinutes=()=>$('keep-batch').checked?60:0;
$('keep-batch').checked=localStorage.getItem('clip-keep-batch')!=='0';
$('keep-batch').onchange=()=>localStorage.setItem('clip-keep-batch',$('keep-batch').checked?'1':'0');
// While recording, pressing Enter must not silently replace a capture: replacing
// and adding a parallel stream are explicit buttons.
$('source-form').onsubmit=e=>{e.preventDefault();const isSwitch=active();if(isSwitch&&(e.submitter?.id!=='switch'||$('switch').hidden))return;const url=$('url').value.trim(),language=$('lang').value,sid=session?.id;if(!url)return;
 captureAction(async()=>{const r=await request(isSwitch?'/api/switch':'/api/start','POST',{url,language,sid:isSwitch?sid:null,review_minutes:reviewMinutes()});focus=r.id;dirty.url=dirty.lang=false;notice('message',isSwitch?'Captura reemplazada. Conectando…':'Conectando a la fuente…')})};
$('parallel').onclick=()=>{const url=$('url').value.trim(),language=$('lang').value;if(!url)return;
 captureAction(async()=>{const r=await request('/api/start','POST',{url,language,review_minutes:reviewMinutes()});focus=r.id;dirty.url=dirty.lang=false;notice('message','Nuevo directo añadido. Conectando…')})};
function streamLabel(s){return s.title||s.channel||s.url.replace(/^https?:\/\/(www\.)?/,'')}
function drawStreams(){const box=$('streams');box.hidden=streams.length<2&&!(streams.length===1&&streams[0].id!==session?.id);
 const key=JSON.stringify([focus,streams.map(s=>[s.id,s.status,s.title,s.channel])]);if(key===streamsKey)return;streamsKey=key;
 box.replaceChildren(...streams.map(s=>{const b=document.createElement('button'),dot=document.createElement('i'),name=document.createElement('span');
  b.type='button';b.role='tab';b.dataset.sid=s.id;b.setAttribute('aria-selected',String(s.id===focus));b.title=s.url;
  dot.className='dot'+(s.status==='recording'?' on':'');name.textContent=`${streamLabel(s)} · ${labels[s.status]||s.status}`;b.append(dot,name);return b;}));
 text('capture-title',streams.length>1?`Monitor de señal · ${streams.length} directos`:'Monitor de señal');}
$('streams').onclick=e=>{const b=e.target.closest('button[data-sid]');if(!b||b.dataset.sid===focus)return;focus=b.dataset.sid;dirty.url=dirty.lang=false;$('url').value='';epoch++;refresh(true)};
const batchLabels={collecting:'Guardando',ready:'Listo para revisar'};
function minutes(sec){return new Intl.NumberFormat('es',{maximumFractionDigits:1}).format((sec||0)/60)}
function drawBatchControl(){const own=batches.find(b=>b.session_id===session?.id&&b.status==='collecting');$('batch-control').hidden=!active();
 $('batch-start').hidden=!!own;$('batch-finish').hidden=!own;text('batch-progress',own?`Lote para IA: ${minutes(own.seconds)} / ${minutes(own.target_seconds)} min analizados y guardados`:'');}
function drawBatches(){drawBatchControl();text('batches-count',batches.length);
 const key=JSON.stringify(batches.map(b=>[b.id,b.status,Math.floor(b.seconds/60),b.note]));if(key===batchesKey)return;batchesKey=key;
 const list=$('batches-list');
 if(!batches.length){list.replaceChildren(Object.assign(document.createElement('li'),{textContent:'Aún no hay lotes. Activa «Guardar 60 min completos» al grabar.'}));return}
 list.replaceChildren(...batches.map(b=>{const li=document.createElement('li'),h=document.createElement('strong'),meta=document.createElement('span'),path=document.createElement('code'),acts=document.createElement('div');
  h.textContent=b.title||b.channel||b.url;meta.textContent=`${batchLabels[b.status]||b.status} · ${minutes(b.seconds)} de ${minutes(b.target_seconds)} min · desde ${dateLabel(b.created)}`+(b.note?` · ${b.note}`:'');
  path.textContent=b.folder;acts.className='actions';
  const doc=Object.assign(document.createElement('a'),{className:'button',href:'/api/batch/'+encodeURIComponent(b.id)+'/transcript',target:'_blank',rel:'noopener',textContent:'Ver transcripción y marcas'});
  const copy=Object.assign(document.createElement('button'),{type:'button',textContent:'Copiar petición para la IA'});copy.dataset.copy=b.id;
  const del=Object.assign(document.createElement('button'),{type:'button',className:'danger',textContent:'Eliminar lote'});del.dataset.delete=b.id;del.disabled=b.status==='collecting';
  acts.append(doc,copy,del);li.append(h,meta,path,acts);return li;}));}
$('batches-list').onclick=async e=>{const copy=e.target.closest('[data-copy]'),del=e.target.closest('[data-delete]');
 if(copy){const ask=`Revisa el lote ${copy.dataset.copy} de Clip Studio: elige los mejores momentos y déjalos como borradores en Revisión.`;
  try{await navigator.clipboard.writeText(ask);text('batches-message','Petición copiada. Pégala en el chat con el asistente.')}catch{text('batches-message',ask)}}
 if(del&&window.confirm('¿Eliminar este lote y sus minutos guardados? Los clips ya creados se conservan.')){try{await request('/api/batch/'+encodeURIComponent(del.dataset.delete),'DELETE');text('batches-message','Lote eliminado.')}catch(err){text('batches-message',err.message)}finally{await refresh(true)}}};
$('batch-start').onclick=()=>{const id=session?.id;if(id)captureAction(async()=>{await request('/api/batch/'+encodeURIComponent(id),'POST',{minutes:60});notice('message','Se guardarán los próximos 60 min analizados.')})};
$('batch-finish').onclick=()=>{const own=batches.find(b=>b.session_id===session?.id&&b.status==='collecting');if(own)captureAction(async()=>{await request('/api/batch/'+encodeURIComponent(own.id)+'/finish','POST',{});notice('message','Lote cerrado y listo para revisar.')})};
$('stop').onclick=()=>{const id=session?.id;if(id)captureAction(async()=>{await request('/api/stop/'+encodeURIComponent(id),'POST',{});notice('message','Guardando el segmento actual…')})};
$('retry').onclick=()=>{const id=session?.id;if(id)captureAction(async()=>{await request('/api/retry/'+encodeURIComponent(id),'POST',{});notice('message','Análisis en cola.')})};
function stepTrim(n){$('trim').value=Math.max(-1500,Math.min(1500,(Number($('trim').value)||0)+n));dirty.trim=true}
$('trim-up').onclick=()=>stepTrim(100);$('trim-down').onclick=()=>stepTrim(-100);$('trim-apply').onclick=()=>{if(!$('trim').reportValidity())return;const ms=Number($('trim').value)||0, on=active();captureAction(async()=>{await request('/api/trim','POST',{ms,sid:session?.id??null});dirty.trim=false;notice('message',`Ajuste de ${ms} ms guardado.`+(on?' Reconectando…':''))})};
async function reviewAction(work,success){if(reviewBusy)return;reviewBusy=true;drawReview();epoch++;try{await work();notice('review-message',success)}catch(e){notice('review-message',e.message,true)}finally{reviewBusy=false;epoch++;drawReview();await refresh(true)}}
$('keep').onclick=()=>{const id=selected;if(id)reviewAction(()=>request('/api/clip/'+encodeURIComponent(id)+'/keep','POST',{}),'Clip guardado.')};
$('delete').onclick=()=>{if(!selected||reviewBusy)return;deleting=selected;$('confirm').returnValue='';$('confirm').showModal()};
$('confirm').onclose=()=>{const id=deleting;deleting=null;if(id&&$('confirm').returnValue==='delete')reviewAction(()=>request('/api/clip/'+encodeURIComponent(id),'DELETE'),'Clip eliminado.')};
$('quit').onclick=()=>{if(!window.confirm('¿Cerrar Clip Studio? Si se está grabando, se detendrá la captura.'))return;captureAction(async()=>{await request('/api/shutdown','POST',{});closed=true;clearInterval(timer);window.location.hash='';document.body.replaceChildren(Object.assign(document.createElement('main'),{textContent:'Clip Studio se cerró. Puedes abrirlo de nuevo desde el acceso directo.'}))})};
let leadData=[],leadSelection=null,leadKey='',leadMedia='',markBusy=false,reviewAvailable=false;
let editLead=null, exporting=false, reviewEditor=false;
let feedbackAvailable=false, rating=false, evalKey='';
const verdictButtons=[...document.querySelectorAll('[data-verdict]')];
const coverageButtons=[...document.querySelectorAll('[data-coverage]')], feedbackButtons=[...verdictButtons,...coverageButtons];
function drawEditorialEval(data){
 $('editorial-eval').hidden=!data;
 const key=JSON.stringify(data);if(key===evalKey)return;evalKey=key;
 if(!data)return;
 const first=data.seconds_to_first_good_rating;
 const minutes=new Intl.NumberFormat('es',{maximumFractionDigits:1});
 const timing=first===null?'Sin una valoración positiva todavía':`Primera valoración positiva a los ${minutes.format(first/60)} min desde el inicio`;
 text('eval-progress',`${minutes.format(data.analyzed_seconds/60)} / 60 min analizados · ${data.unrated_ready} fragmentos listos sin valorar · ${timing}`);
 const coverage=data.coverage;
 const rows=[['Sugerencias',data.suggested],['Tus marcas',data.marked]].map(([label,x])=>`${label}: ${x.good} buenos · ${x.context} sin contexto suficiente · ${x.reject} descartados por calidad`);
 if(coverage)rows.push(`Cobertura de buenas marcas: ${coverage.found} encontradas · ${coverage.missed} omitidas · ${coverage.unchecked} sin comprobar`);
 $('eval-counts').replaceChildren(...rows.map(value=>Object.assign(document.createElement('li'),{textContent:value})));
}
const leadFrames=new Map(), leadPending=new Set();
let leadFrameWorkers=0;
function grabLeadFrame(item){
 return new Promise(resolve=>{
  const v=document.createElement('video');v.muted=true;v.preload='auto';v.playsInline=true;
  let settled=false;
  const finish=frame=>{if(settled)return;settled=true;clearTimeout(timeout);v.onloadeddata=v.onseeked=v.onerror=null;v.removeAttribute('src');v.load();resolve(frame);};
  function capture(){
   try{const canvas=document.createElement('canvas');canvas.width=320;canvas.height=Math.max(1,Math.round(320*v.videoHeight/v.videoWidth));
   canvas.getContext('2d').drawImage(v,0,0,canvas.width,canvas.height);finish(canvas.toDataURL('image/jpeg',.78));}catch{finish(null)}
  }
  const timeout=setTimeout(()=>finish(null),6500);
  v.onerror=()=>finish(null);v.onseeked=capture;
  v.onloadeddata=()=>{const at=Math.max(0,Math.min(Number.isFinite(item.anchor)?item.anchor:1, v.duration-.25));if(at<.08)capture();else v.currentTime=at;};
  v.src='/api/review/'+encodeURIComponent(item.id)+'/video';
 });
}
function applyLeadFrame(card,id){
 const img=card.querySelector('img'), frame=leadFrames.get(id);
 if(!img||!frame)return;
 if(img.getAttribute('src')!==frame)img.src=frame;
 img.hidden=false;card.querySelector('.lead-placeholder').hidden=true;
}
function loadLeadFrames(){
 const ids=new Set(leadData.map(x=>x.id));
 for(const id of leadFrames.keys())if(!ids.has(id))leadFrames.delete(id);
 while(leadFrameWorkers<2){
  const next=leadData.find(x=>x.status==='ready'&&!leadFrames.has(x.id)&&!leadPending.has(x.id));
  if(!next)return;
  leadPending.add(next.id);leadFrameWorkers++;
  grabLeadFrame(next).then(frame=>{
   if(!leadData.some(x=>x.id===next.id))return;
   leadFrames.set(next.id,frame);
   const card=[...$('leads-list').children].find(b=>b.dataset.id===next.id);
   if(card){if(frame)applyLeadFrame(card,next.id);else card.querySelector('.lead-placeholder').textContent='Sin miniatura';}
  }).finally(()=>{leadPending.delete(next.id);leadFrameWorkers--;loadLeadFrames();});
 }
}
const leadVideo=$('lead-video'),markButton=document.createElement('button');
markButton.type='button';markButton.className='primary';markButton.textContent='Marcar momento';markButton.hidden=true;$('expand').before(markButton);
function displayedFragment(){
 const t=live.currentTime, fragments=hls?.levels?.[hls.currentLevel]?.details?.fragments||[];
 const match=fragments.find(f=>t>=f.start&&t<f.start+f.duration);
 const name=(match?.relurl||'').split('/').at(-1);
 return /^preview_\d{3}_\d{6}\.m4s$/.test(name)?{attempt:session.attempt,fragment:name,within:t-match.start}:null;
}
function updateMark(){markButton.hidden=!reviewAvailable||!session?.preview;markButton.disabled=markBusy||!connected||!hls||live.readyState<2;}
live.addEventListener('timeupdate',updateMark);live.addEventListener('loadeddata',updateMark);
markButton.onclick=async()=>{const point=displayedFragment();if(!point)return notice('message','Este punto no está en la ventana actual. Vuelve al vivo e inténtalo de nuevo.',true);markBusy=true;updateMark();try{const result=await request('/api/mark/'+session.id,'POST',point);leadSelection=result.id;notice('message','Marca guardada. El fragmento aparecerá en Pistas y marcas.');await refresh(true)}catch(e){notice('message',e.message,true)}finally{markBusy=false;updateMark()}};
function drawLeads(entries){reviewAvailable=Array.isArray(entries);leadData=entries||[];updateMark();text('leads-count',leadData.length);const list=$('leads-list');
 if(!leadData.some(x=>x.id===leadSelection))leadSelection=leadData[0]?.id??null;
 const key=JSON.stringify([reviewAvailable,leadData.map(x=>[x.id,x.status])]);
 if(key!==leadKey){leadKey=key;const focus=list.contains(document.activeElement)?document.activeElement.dataset.id:null, scroll=list.scrollTop;
 list.replaceChildren(...leadData.map(x=>{
  const b=document.createElement('button'), preview=document.createElement('span'), img=document.createElement('img'), placeholder=document.createElement('span'), meta=document.createElement('span'), title=document.createElement('strong'), time=document.createElement('small');
  b.type='button';b.className='lead-card';b.dataset.id=x.id;
  preview.className='lead-thumb';img.alt='';img.hidden=true;img.decoding='async';
  placeholder.className='lead-placeholder';placeholder.textContent=x.status==='preparing'?'Preparando…':x.status==='error'?'Incompleto':leadFrames.has(x.id)?'Sin miniatura':'Cargando imagen…';
  preview.append(img,placeholder);meta.className='lead-meta';title.textContent=x.kind==='manual'?'Marca manual':x.kind==='story'?x.reason.split(' · ')[0]:'Pista visual';
  time.textContent=x.status==='ready'?`${dateLabel(x.created)} · ${Math.round(x.duration)} s`:dateLabel(x.created);
  meta.append(title,time);b.append(preview,meta);applyLeadFrame(b,x.id);return b;
 }));
 if(!leadData.length)list.textContent=reviewAvailable?'Aún no hay pistas ni marcas. Puedes marcar un momento mientras ves el directo.':'Las pistas y marcas estarán disponibles al volver a abrir Clip Studio.';
 list.scrollTop=scroll;
 if(focus)[...list.children].find(x=>x.dataset.id===focus)?.focus({preventScroll:true});}
 for(const card of list.children)card.setAttribute('aria-pressed',String(card.dataset.id===leadSelection));
 loadLeadFrames();
 const item=leadData.find(x=>x.id===leadSelection), ready=item?.status==='ready';$('lead-detail').hidden=!item;leadVideo.hidden=!ready;$('lead-jump').hidden=!ready;$('lead-download').hidden=!ready;
 $('lead-editor').hidden=!ready||!reviewEditor;
 $('lead-feedback').hidden=!ready||!feedbackAvailable;
 $('lead-coverage').hidden=item?.kind!=='manual'||item?.verdict!=='good';
 for(const button of verdictButtons){button.disabled=rating;button.setAttribute('aria-pressed',String(item?.verdict===button.dataset.verdict));}
 for(const button of coverageButtons){button.disabled=rating;button.setAttribute('aria-pressed',String((item?.coverage??'unchecked')===button.dataset.coverage));}
 if(ready&&editLead!==item.id){editLead=item.id;const end=Math.floor(item.duration*100)/100;$('lead-in').value=0;$('lead-out').value=end;$('lead-in').max=end;$('lead-out').max=end;$('lead-title').value='';text('lead-export-status','');}
 const src=ready?'/api/review/'+encodeURIComponent(item.id)+'/video':'';
 if(src!==leadMedia){leadMedia=src;leadVideo.pause();if(src){leadVideo.src=src;$('lead-download').href=src;$('lead-download').download=`${item.kind}-${item.id.slice(0,8)}.mp4`}else{leadVideo.removeAttribute('src');leadVideo.load()}}
 if(item){text('lead-reason',item.reason);$('lead-discard').disabled=item.status==='preparing';}
}
$('leads-list').onclick=e=>{const card=e.target.closest('button[data-id]');if(card){leadSelection=card.dataset.id;text('lead-message','');text('lead-feedback-status','');drawLeads(leadData)}};
async function saveFeedback(body){
 const id=leadSelection;if(!id||rating||!feedbackAvailable)return;
 rating=true;for(const b of feedbackButtons)b.disabled=true;
 text('lead-feedback-status','Guardando valoración…');
 try{await request('/api/review/'+encodeURIComponent(id)+'/feedback','PUT',body);await refresh(true);
  if(id===leadSelection)text('lead-feedback-status','Valoración guardada. No se creó ningún clip.');
 }catch(error){if(id===leadSelection)text('lead-feedback-status',error.message);}
 finally{rating=false;for(const b of feedbackButtons)b.disabled=false;}
}
for(const button of verdictButtons)button.onclick=()=>{
 const item=leadData.find(x=>x.id===leadSelection),verdict=button.dataset.verdict;
 return saveFeedback({verdict,coverage:verdict==='good'?item?.coverage??null:null});
};
for(const button of coverageButtons)button.onclick=()=>saveFeedback({verdict:'good',coverage:button.dataset.coverage==='unchecked'?null:button.dataset.coverage});
$('lead-jump').onclick=()=>{const item=leadData.find(x=>x.id===leadSelection);if(item&&leadVideo.readyState)leadVideo.currentTime=Math.min(item.anchor,leadVideo.duration)};
for(const [button,field] of [['lead-set-in','lead-in'],['lead-set-out','lead-out']])$(button).onclick=()=>{if(leadVideo.readyState){$(field).value=Math.min(Number($(field).max),Math.round(leadVideo.currentTime*100)/100);}};
$('lead-edit-form').onsubmit=async e=>{
 e.preventDefault();const id=leadSelection,start=$('lead-in').valueAsNumber,end=$('lead-out').valueAsNumber,title=$('lead-title').value;
 if(exporting||!id||!reviewEditor)return;
 if(!Number.isFinite(start)||!Number.isFinite(end)||end-start<1.999999){text('lead-export-status','Selecciona al menos 2 segundos.');return;}
 exporting=true;$('lead-export').disabled=true;text('lead-export-status','Creando clip y subtítulos…');
 try{const result=await request('/api/review/'+encodeURIComponent(id)+'/clip','POST',{start,end,title},480000);
  $('search').value='';document.querySelector('[data-filter=all]').click();selected=result.id;await refresh(true);
  if(leadSelection===id)text('lead-export-status','Clip creado en Revisión.');
  notice('review-message','Clip creado. Revísalo antes de descargar.');$('review').scrollIntoView();
 }catch(error){text(leadSelection===id?'lead-export-status':'lead-message',error.message);}finally{exporting=false;$('lead-export').disabled=false;}
};
$('lead-discard').onclick=async()=>{const id=leadSelection;if(!id||!window.confirm('¿Descartar este fragmento de revisión?'))return;leadVideo.pause();if(leadMedia){leadMedia='';leadVideo.removeAttribute('src');leadVideo.load()}try{await request('/api/review/'+encodeURIComponent(id),'DELETE');text('lead-message','Fragmento descartado.')}catch(e){text('lead-message',e.message)}finally{await refresh(true)}};
leadVideo.addEventListener('play',()=>{live.pause();clipVideo.pause()});
for(const player of [live,clipVideo])player.addEventListener('play',()=>leadVideo.pause());
const timer=setInterval(()=>refresh(),2500);refresh();
