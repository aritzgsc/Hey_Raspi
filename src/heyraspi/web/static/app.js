import {closeStudio,scenePortrait} from './house-studio.js';
import {accessScreen,initials} from "./accounts.js";
import {glyph,pageKinds} from "./design.js";
import {renderWorkspace} from "./workspace.js";
import {renderConversation} from "./conversation.js";
import {BrowserWake} from "./browser-wake.js";
import {renderExperience, appearance, experienceEvent, refreshWorldEntities} from "./experience.js";
const root=document.querySelector('#app'),dialog=document.querySelector('#wizard');
let housePortrait='';
let browserPlayback=null, browserAudioGeneration=0, recording=null;
const browserClips=new Map();
let outsideVoice=null, synthesisCount=0;
const clientWake=new BrowserWake({
  activate:stream=>talkFromChat({wake:true,stream}),
  allowed:()=>!!me&&me.role!=='guest'&&!sending&&!recording&&!synthesisCount&&!dialog.open&&(!browserPlayback||browserPlayback.paused||browserPlayback.ended),
  changed:(state,detail)=>{paintWakeButton();if(state==='error')toast(detail);}
});
window.addEventListener('pagehide',()=>{recording?.cancel?.();clientWake.stop();closeOutsideVoice();clearBrowserAudio();});
let me=null,csrf='',page='Inicio',entities=[],metrics={},messages=[],ws=null,sending=false,activeReply=null,activeVoice=false;
const icons=Object.fromEntries(Object.entries(pageKinds).map(([label,kind])=>[label,glyph(kind)]));
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function responseParts(result){return [...(result.messages||[]).filter(m=>m.phase==='tool_result'&&m.out&&m.out!==result.out),result]}
let toastTimer;
function toast(text) {
  const notice = document.querySelector('#toast');
  clearTimeout(toastTimer);
  notice.textContent = text;
  toastTimer = setTimeout(() => { notice.textContent = ''; }, 6000);
}
async function api(url,method='GET',data){const r=await fetch('/api/v1'+url,{method,headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:data===undefined?undefined:JSON.stringify(data)});const body=r.status===204?null:await r.json();if(!r.ok){const error=Error(typeof body?.detail==="string"?body.detail:body?.detail?.[0]?.msg||"No se pudo completar la petición");error.status=r.status;throw error;}return body}
function fail(e){toast(e.message)}
function button(label,action,cls=''){return '<button class="'+cls+'" data-action="'+action+'">'+esc(label)+'</button>'}
function empty(title,text,action=''){return '<div class="empty"><h3>'+esc(title)+'</h3><p>'+esc(text)+'</p>'+action+'</div>'}
function brand(){return '<a class="brand" href="#"><img class="brand-logo" src="/static/logo.svg" width="27" height="27" alt=""><span>Raspi</span></a>'}
async function boot(){
  const setup = await api('/setup');
  if(setup.required){auth(true);return;}
  try { me=await api('/me'); }
  catch(error){if(error.status===401){auth(false);return;}throw error;}
  csrf=me.csrf;
  page=readPage().name;
  await refresh();
  appearance(await api('/me/preferences'));
  draw();
  connect();
}
function auth(setup){
  clientWake.stop();
 housePortrait='';closeStudio();root.onpointerdown=null;delete document.body.dataset.place;
  closeStudio();
  accessScreen({root,setup,api,brand,esc,enter:async(token,first)=>{
    csrf=token;
    await boot();
    if(first){goto('Ajustes');toast('Cuenta creada. Puedes añadir tu primer módulo.');}
  }});
}
function setDisplayName(name){
  me.display_name=name;
  const account=root.querySelector('[data-action="profile"]');
  if(account){
    account.textContent=initials(name);
    account.setAttribute('title',name+' · Mi perfil');
  }
}
async function refresh(){entities=await api('/entities');if(me?.role==='admin')metrics=await api('/system/metrics')}
function readPage() {
  const raw = location.hash.slice(1).split('/');
  try {
    const name = decodeURIComponent(raw[0]);
    return Object.hasOwn(pageKinds, name) ? {name, section:raw[1]} : {name:'Inicio'};
  } catch { return {name:'Inicio'}; }
}
function goto(name, section) {
  const hash = '#' + encodeURIComponent(name) + (section ? '/' + encodeURIComponent(section) : '');
  if (location.hash !== hash) history.pushState(null, '', hash);
  document.body.dataset.entry=page==='Inicio'&&name==='Conversación'?'chat':page==='Inicio'&&name==='Plano'?'plan':'';
  page = name;
  draw();
  document.querySelector('#main')?.focus({preventScroll:true});
  window.scrollTo(0, 0);
}
window.addEventListener('popstate', () => { if(me){page=readPage().name;draw();} });
function availablePages() {
  return Object.keys(icons).filter(name => me.role === 'admin' || !['Actividad','Cámara'].includes(name));
}
const navigationWords = {
  Inicio:'inicio casa panel', Plano:'habitaciones estancias mapa', Conversación:'chat preguntar hablar',
  Dispositivos:'luz sensor módulos', Herramientas:'plugin temporizador', Memoria:'recordar',
  Conexiones:'servicios cuentas internet noticias tiempo agenda spotify', Música:'reproducir canciones listas',
};
function openCommand() {
  if (!me || dialog.open) return;
  const entries = availablePages().map(name => ({name, page:name, icon:pageKinds[name], words:navigationWords[name] || ''}));
  if (me.role === 'admin') entries.push(
    {name:'Añadir módulo', icon:'add', words:'conectar dispositivo luz sensor', run:startEnrollment},
    {name:'Casa e Internet', page:'Ajustes', section:'home', icon:'home', words:'ciudad coordenadas meteo proveedor'},
    {name:'Voz y audio', page:'Ajustes', section:'audio', icon:'mic', words:'micrófono altavoz voces idioma modelo'},
    {name:'Personas y Telegram', page:'Ajustes', section:'people', icon:'user', words:'usuarios cuentas bot'},
  );
  const simplify = value => value.normalize('NFD').replace(/\p{M}+/gu, '').toLocaleLowerCase('es').trim();
  dialog.innerHTML = '<div class="dialog-heading"><h2 id="wizard-title">Ir a una sección</h2><button data-close aria-label="Cerrar">' + glyph('close') +
    '</button></div><label class="search-field">' + glyph('search') +
    '<input type="search" aria-label="Buscar sección" placeholder="Dispositivos, música, servicios…" autocomplete="off"></label><div class="command-list"></div>';
  const list = dialog.querySelector('.command-list'), input = dialog.querySelector('input');
  const paint = () => {
    const query = simplify(input.value);
    list.replaceChildren();
    for (const entry of entries.filter(item => simplify(item.name + ' ' + item.words).includes(query))) {
      const control = document.createElement('button');
      control.type = 'button';
      control.innerHTML = glyph(entry.icon) + '<span>' + esc(entry.name) + '</span>' + glyph('arrow');
      control.onclick = () => { dialog.close(); entry.run ? entry.run() : goto(entry.page, entry.section); };
      list.append(control);
    }
    if (!list.children.length) list.textContent = 'Sin coincidencias. Prueba con otro nombre.';
  };
  input.oninput = paint;
  input.onkeydown = event => {
    if (event.key === 'ArrowDown' || event.key === 'Enter') {
      event.preventDefault();
      if (event.key === 'Enter') list.querySelector('button')?.click();
      else list.querySelector('button')?.focus();
    }
  };
  list.onkeydown = event => {
    if (!['ArrowUp','ArrowDown'].includes(event.key)) return;
    event.preventDefault();
    const next = event.key === 'ArrowUp' ? event.target.previousElementSibling : event.target.nextElementSibling;
    (next || input).focus();
  };
  dialog.querySelector('[data-close]').onclick = () => dialog.close();
  paint();
  dialog.showModal();
  input.focus();
}
function navigationLinks() {
  const groups = [
    ['Mi espacio',['Inicio','Conversación','Plano','Dispositivos']],
    ['Biblioteca',['Música','Memoria','Herramientas','Cámara']],
    ['Administración',['Conexiones','Actividad','Sistema','Ajustes']],
  ];
  return groups.map(([label,items]) => '<span class="nav-group" aria-hidden="true">'+label+'</span>'+ items.filter(n=>availablePages().includes(n)).map(n=>'<a href="#'+encodeURIComponent(n)+'" data-page="'+n+'" class="'+(page===n?'active':'')+'" '+(page===n?'aria-current="page"':'')+'><span class="nav-icon" aria-hidden="true">'+icons[n]+'</span><span>'+n+'</span></a>').join('')).join('');
}
function paintWakeButton(){
  const state=clientWake.state;
  if(recording)document.body.dataset.voice='CAPTURING';
  else if(state==='on')document.body.dataset.voice='WAKE_LISTENING';
  else delete document.body.dataset.voice;
  const control=root.querySelector("[data-client-wake]");if(!control)return;
  control.dataset.state=state;
  control.setAttribute("aria-pressed",String(state==="on"||state==="loading"));
  control.title=state==="on"?"Escucha local activa. Pulsa para silenciar el micrófono de este dispositivo.":state==="loading"?"Preparando escucha local. Pulsa para cancelar.":"Activar «Oye Raspi» en este dispositivo";
  control.innerHTML=glyph(state==="on"?"mic":"mic-off");
  control.setAttribute("aria-busy",String(state==="loading"));
  control.setAttribute('aria-label',state==='on'?'Oye Raspi activo: silenciar el micrófono de este dispositivo':state==='loading'?'Cancelar preparación de escucha':'Activar Oye Raspi en este dispositivo');
}
async function toggleClientWake(){
  if(clientWake.state==="on"||clientWake.state==="loading"){recording?.cancel?.();clientWake.stop();return;}
  try {
    await clientWake.start();
  } catch(error) {fail(error);}
}
function draw(){
 if(page!=='Inicio'&&document.body.dataset.place==='world')housePortrait=scenePortrait();
 closeStudio();
 document.body.dataset.auth="false";
 document.body.dataset.place=page==='Inicio'?'world':'room';
 const home=page==='Inicio';
 root.innerHTML='<div class="shell world-shell"><header class="world-header"><a class="world-home" href="#Inicio" data-page="Inicio" aria-label="Inicio">'+(home?'<img class="world-logo" src="/static/logo.svg" width="26" height="26" alt=""> Raspi':glyph('home')+'<span>Mi casa</span>')+'</a><div class="world-account"><details class="world-atlas"><summary aria-label="Explorar secciones" title="Explorar secciones">'+glyph('plan')+'</summary><div class="atlas-pop"><button data-open-command>'+glyph('search')+' Buscar en Raspi <kbd>Ctrl K</kbd></button><nav aria-label="Principal">'+navigationLinks()+'</nav><footer>'+button('Cambiar tema','theme')+button('Salir','logout')+'</footer></div></details><button class="profile-shortcut" data-action="profile" aria-label="Abrir mi perfil" title="'+esc(me.display_name)+' · Mi perfil">'+esc(initials(me.display_name))+'</button><button class="gear-shortcut" data-open-settings aria-label="Abrir ajustes" title="Ajustes">'+glyph('settings')+'</button></div></header><div class="world-status" hidden><span id="voice-state">'+esc(metrics.voice_label||'Voz del equipo')+'</span><span id="preparation-status"></span></div><main id="main" class="content" data-view="'+esc(page)+'" tabindex="-1"></main></div>';
 if(!home&&housePortrait){
   const backdrop=new Image();backdrop.className='world-backdrop';backdrop.alt='';backdrop.src=housePortrait;
   root.querySelector('.world-shell').prepend(backdrop);
 }
 if(me.role!=="guest"){
   const control=document.createElement("button");control.type="button";control.className="client-wake-toggle";control.dataset.clientWake="";control.innerHTML=glyph("mic-off");
   control.setAttribute("aria-label","Activar o silenciar Oye Raspi en este dispositivo");control.onclick=toggleClientWake;
   root.querySelector(".world-account").prepend(control);paintWakeButton();
 }
 const atlas=root.querySelector('.world-atlas');
 if(!home && (page==='Sistema'||page==='Conversación')){
   const status=root.querySelector('.world-status');status.hidden=false;status.classList.add('context-status');
 }
 atlas.onkeydown=e=>{if(e.key==='Escape'){atlas.open=false;atlas.querySelector('summary').focus();}};
 root.onpointerdown=e=>{if(!atlas.contains(e.target))atlas.open=false;};
 root.querySelectorAll('[data-page]').forEach(a=>a.onclick=e=>{e.preventDefault();goto(a.dataset.page);});
 root.querySelector('[data-open-settings]').onclick=()=>goto('Ajustes');
 root.querySelector('[data-action="profile"]').onclick=()=>goto('Ajustes','profile');
 root.querySelector('[data-open-command]').onclick=openCommand;
 const theme=document.querySelector('[data-action="theme"]');theme.textContent='Cambiar tema';theme.setAttribute('aria-label','Cambiar tema');theme.title='Cambiar tema';theme.onclick=async()=>{try{const saved=await api('/me/preferences');saved.theme=document.body.dataset.theme==='dark'?'light':'dark';appearance(await api('/me/preferences','PUT',saved));}catch(error){fail(error);}};
 document.querySelector('[data-action="logout"]').onclick=async()=>{recording?.cancel?.();clientWake.stop();closeOutsideVoice();await api('/auth/logout','POST',{});clearBrowserAudio();me=null;ws?.close();ws=null;messages=[];entities=[];metrics={};activeReply=null;activeVoice=false;sending=false;latestPreparation=null;clearTimeout(preparationTimer);page='Inicio';history.replaceState(null,'',location.pathname);auth(false);};
 const host=document.querySelector('#main');
 host.innerHTML='<div class="page-pending" role="status"><i aria-hidden="true"></i>Cargando…</div>';
 renderPage().catch(error => {
   if (!host.isConnected) return;
   host.innerHTML = '<div class="page-load-error" role="alert"><p>' + esc(error.message) + '</p><button type="button">Volver a intentar</button></div>';
   host.querySelector('button').onclick = draw;
 });
 paintOutsideVoice();
 paintPreparation();
}
function entityCard(e){const state=e.state||{},light=e.class_==='light',online=e.availability==='online';return '<article class="card entity-card" data-kind="'+(light?'light':'sensor')+'" data-powered="'+(online&&state.on?'on':'off')+'"><div class="entity-heading"><span class="entity-icon">'+glyph(light?'light':'sensor')+'</span><div><h3>'+esc(e.name)+'</h3><small>'+esc(e.area)+'</small></div><span class="tag">'+(e.simulated?'Simulado':'Vinculado')+'</span></div><div class="entity-status"><i class="availability-dot '+(online?'is-online':'')+'"></i>'+esc(online?'Disponible':'Sin respuesta')+'</div><div class="big">'+(!online?'Sin dato':light?(typeof state.on!=="boolean"?'Sin dato':state.on?'Encendida':'Apagada'):(state.temperature==null?'Sin dato':esc(state.temperature)+' <small>°C</small>'))+'</div><div class="row"><small>'+(light?'Estado devuelto por el nodo':(online?esc(state.humidity??'—')+' % de humedad':'Sin lectura reciente'))+'</small>'+(light&&me.role!=='guest'?'<button class="device-switch" data-light="'+esc(e.entity_id)+'" data-on="'+(!state.on)+'" '+(!online?'disabled':'')+'>'+(state.on?'Apagar':'Encender')+'</button>':'')+'</div></article>';}
async function refreshAfterControl(){
  await refresh();
  if(page==='Dispositivos')await renderPage();
  else if(!refreshWorldEntities(entities))draw();
}
function wireEntities(){document.querySelectorAll('[data-light]').forEach(b=>b.onclick=async()=>{b.disabled=true;try{const r=await api('/entities/'+b.dataset.light+'/actions','POST',{text:b.dataset.on==='true'?'on':'off'});if(r.state==='AWAITING_CONFIRMATION'){showConfirmation(r)}else toast(r.text);await refreshAfterControl()}catch(e){fail(e)}finally{b.disabled=false}});document.querySelectorAll('[data-action="enroll"]').forEach(b=>b.onclick=startEnrollment)}
function showConfirmation(result) {
  dialog.innerHTML = '<h2 id="wizard-title">Confirma la acción</h2><p>' + esc(result.text) +
    '</p><p class="error" data-confirm-error role="alert"></p><div class="dialog-actions">' +
    button('Cancelar', 'cancel') + button('Confirmar', 'confirm', 'primary') + '</div>';
  dialog.showModal();
  const controls = [...dialog.querySelectorAll('button')];
  const outside=outsideVoice?.confirmation===result?outsideVoice:null;
  const owner=me;
  for (const control of controls) control.onclick = async () => {
    for (const item of controls) item.disabled = true;
    try {
      const reply = await api('/commands/' + result.cmd_id + '/confirm', 'POST', {
        accept: control.dataset.action === 'confirm',
      });
      const index = messages.indexOf(result);
      if (index >= 0) {
        messages[index] = {...result, cmd_id: null, state: null};
        messages.push(...responseParts(reply).filter(item => !messages.some(message =>
          item.phase === 'tool_result' && message.request_id === item.request_id && message.receipt?.id === item.receipt?.id)));
      } else if(!outside) {
        toast(reply.text);
      }
      dialog.close();
      await refreshAfterControl();
      if(outside&&outsideVoice===outside&&me===owner){
        outside.confirmation=reply.state==='AWAITING_CONFIRMATION'?reply:null;
        synthesisCount++;
        try{await outsideSpeak(reply,owner,outside);}
        catch(error){outside.phase='error';outside.label='No disponible';outside.error=error.message;paintOutsideVoice();}
        finally{synthesisCount--;}
      }
    } catch (error) {
      const feedback = dialog.querySelector('[data-confirm-error]');
      if (feedback) feedback.textContent = error.message;
      else fail(error);
    } finally {
      for (const item of controls) item.disabled = false;
    }
  };
}

async function renderPage(){
 const main=document.querySelector('#main');if(!main)return;main.dataset.page=pageKinds[page];
 const context={api,esc,me,csrf,setDisplayName,entities,metrics,section:readPage().section,dialog,entityCard,wireEntities,startEnrollment,showConfirmation,refreshEntities:refresh,refreshHome:refreshAfterControl,listenFromPanel,toast,fail,send,goto,reload:renderPage};
 try{
  if(await renderExperience(page,main,context))return;
  if(await renderWorkspace(page,main,context))return;
  if(page==='Conversación'&&main.isConnected){renderConversation(main,{messages,entities,esc,send,newChat,confirm:showConfirmation,listen:talkFromChat,guest:me.role==='guest',busy:sending,recording,playAudio:toggleBrowserAudio,voiceLabel:outsideVoice?.label||(clientWake.state==='on'?'Escucha del navegador activa':undefined)});paintBrowserAudio();}
 }finally{if(main.isConnected)paintOutsideVoice();}
}
async function send(text){
  if(sending)return;
  stopBrowserPlayback();
  const owner=me;
  sending=true;
  const fromChat = page === 'Conversación';
  if (!fromChat) history.pushState(null, '', '#'+encodeURIComponent('Conversación'));
  document.body.dataset.entry=fromChat?'':'chat';
  page='Conversación';
  messages.push({user:true,text});
  const request_id=Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('');
  const pending={text:'Estoy pensando…',state:'PENDING',request_id};
  activeReply=pending;
  messages.push(pending);
  if(fromChat) await renderPage(); else draw();
  try{
    const result=await api('/chat','POST',{text,request_id});
    if(me!==owner)return;
    messages.splice(messages.indexOf(pending),1,...responseParts(result).filter(item =>
      item.phase !== 'tool_result' || !messages.some(message => message.request_id === item.request_id && message.receipt?.id === item.receipt?.id)));
    await refresh();
    return result;
  }catch(error){
    if(me===owner)messages.splice(messages.indexOf(pending),1,{text:error.message,state:'FAILED'});
  }finally{
    if(me===owner){sending=false;activeReply=null;if(page==='Conversación')await renderPage();else refreshWorldEntities(entities);}
  }
}
async function newChat(){
  if(sending)return;
  stopBrowserPlayback();
  const owner=me;
  sending=true;
  try{
    await renderPage();
    await api('/assistant/conversation/reset','POST',{});
    if(me!==owner)return;
    closeOutsideVoice();
    clearBrowserAudio();
    messages.length=0;
    activeReply=null;
    const input=document.querySelector('.chat-composer input');
    if(input)input.value='';
    toast('Chat nuevo. La memoria guardada se conserva.');
  }catch(error){if(me===owner)fail(error);}
  finally{
    if(me===owner){
      sending=false;
      if(page==='Conversación')await renderPage();
    }
  }
}

function stopBrowserPlayback(){
  browserAudioGeneration++;
  if(browserPlayback){browserPlayback.pause();browserPlayback=null;}
  paintBrowserAudio();
}
function clearBrowserAudio(){
  stopBrowserPlayback();
  for(const clip of browserClips.values()){clip.audio.pause();URL.revokeObjectURL(clip.url);}
  browserClips.clear();
}
function formatAudioTime(seconds){
  if(!Number.isFinite(seconds))return '0:00';
  const n=Math.max(0,Math.floor(seconds));
  return Math.floor(n/60)+':'+String(n%60).padStart(2,'0');
}
function paintBrowserAudio(){
  document.querySelectorAll('[data-voice-clip]').forEach(node=>{
    const clip=browserClips.get(node.dataset.voiceClip);
    if(!clip)return;
    const audio=clip.audio, playing=!audio.paused&&!audio.ended;
    const control=node.querySelector('[data-clip-play]');
    control.textContent=playing?'Ⅱ':'▶';
    control.setAttribute('aria-label',playing?'Pausar audio':'Reproducir audio');
    node.querySelector('[data-clip-time]').textContent=formatAudioTime(audio.currentTime)+' / '+formatAudioTime(audio.duration);
    const seek=node.querySelector('[data-clip-seek]');
    seek.value=Number.isFinite(audio.duration)&&audio.duration>0?String(1000*audio.currentTime/audio.duration):'0';
    seek.oninput=()=>{if(Number.isFinite(audio.duration))audio.currentTime=Number(seek.value)/1000*audio.duration;};
  });
}
async function toggleBrowserAudio(id){
  const clip=browserClips.get(id);
  if(!clip)return;
  if(!clip.audio.paused){clip.audio.pause();paintBrowserAudio();return;}
  if(browserPlayback&&browserPlayback!==clip.audio)browserPlayback.pause();
  browserPlayback=clip.audio;
  try{await clip.audio.play();}catch{toast('No se pudo reproducir el audio.');}
  paintBrowserAudio();
}
async function browserRecording({stream:sharedStream=null,outside=false,autoEnd=false}={}){
  if(!window.isSecureContext||!navigator.mediaDevices?.getUserMedia||!window.MediaRecorder){
    throw Error('El micrófono de este dispositivo necesita HTTPS de confianza (o localhost) y un navegador compatible.');
  }
  const stream=sharedStream||await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,noiseSuppression:true}});
  let audioContext=null,frame=0;
  try{
    const mime=['audio/webm;codecs=opus','audio/ogg;codecs=opus','audio/mp4','audio/webm']
      .find(type=>MediaRecorder.isTypeSupported(type));
    const recorder=new MediaRecorder(stream,{...(mime?{mimeType:mime}:{}),audioBitsPerSecond:64000});
    const chunks=[];
    return await new Promise((resolve,reject)=>{
      let cancelled=false,timer,settled=false,analyser=null,levels=null,speechSince=0,lastSpeech=0,heard=false;
      const start=performance.now();
      const finish=(error,blob)=>{
        if(settled)return;
        settled=true;clearTimeout(timer);cancelAnimationFrame(frame);
        document.removeEventListener('keydown',key);
        recording=null;
        paintWakeButton();
        if(outside)paintOutsideVoice();
        if(page==='Conversación')renderPage().catch(fail);
        if(error)reject(error);else resolve(blob);
      };
      const stop=()=>{if(recorder.state!=='inactive')recorder.stop();};
      const cancel=()=>{cancelled=true;stop();};
      const key=event=>{if(event.key==='Escape'){event.preventDefault();cancel();}};
      const tick=()=>{
        if(settled)return;
        if(!outside&&page!=='Conversación'){cancel();return;}
        const elapsed=(performance.now()-start)/1000;
        const timerEl=document.querySelector('[data-record-time]');
        if(timerEl)timerEl.textContent=formatAudioTime(elapsed);
        if(analyser){
          analyser.getByteTimeDomainData(levels);
          if(autoEnd){
            const now=performance.now();
            const rms=Math.sqrt(levels.reduce((sum,v)=>sum+((v-128)/128)**2,0)/levels.length);
            if(rms>.025){if(!speechSince)speechSince=now;if(now-speechSince>120){heard=true;lastSpeech=now;}}
            else speechSince=0;
            if(heard&&now-lastSpeech>1450){stop();return;}
            if(!heard&&elapsed>9){cancel();return;}
          }
          const bars=document.querySelectorAll('[data-record-wave] i');
          bars.forEach((bar,i)=>{
            const index=Math.floor(i*levels.length/Math.max(1,bars.length));
            const amplitude=Math.abs(levels[index]-128)/128;
            bar.style.transform='scaleY('+Math.min(1,.12+amplitude*2.8)+')';
          });
        }
        frame=requestAnimationFrame(tick);
      };
      recording={stop,cancel,outside};
      paintWakeButton();
      document.addEventListener('keydown',key);
      recorder.ondataavailable=event=>{if(event.data.size)chunks.push(event.data);};
      recorder.onerror=()=>finish(Error('No se pudo grabar desde este dispositivo.'));
      recorder.onstop=()=>finish(null,cancelled?null:new Blob(chunks,{type:recorder.mimeType||mime}));
      try{
        recorder.start(250);
        // Meter is optional; recording must work even when Web Audio is unavailable.
        try{
          const Context=window.AudioContext||window.webkitAudioContext;
          if(Context){
            audioContext=new Context();
            analyser=audioContext.createAnalyser();
            analyser.fftSize=256;
            audioContext.createMediaStreamSource(stream).connect(analyser);
            levels=new Uint8Array(analyser.fftSize);
            audioContext.resume().catch(()=>{});
          }
        }catch{}
        if(outside)paintOutsideVoice();
        if(page==='Conversación')renderPage().catch(fail);
        frame=requestAnimationFrame(tick);
        timer=setTimeout(stop,60000);
      }catch(error){finish(error);}
    });
  }finally{cancelAnimationFrame(frame);if(!sharedStream)stream.getTracks().forEach(track=>track.stop());if(audioContext)audioContext.close().catch(()=>{});}
}
async function playBrowserResponse(result,owner,generation){
  const text=result.text||result.out;
  if(!text||me!==owner||sending||generation!==browserAudioGeneration)return;
  const response=await fetch('/api/v1/voice/browser/speak',{
    method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},
    body:JSON.stringify({text:text.slice(0,4000)})
  });
  if(!response.ok)throw Error('La respuesta está en el chat, pero no se pudo generar su audio.');
  const blob=await response.blob();
  if(me!==owner||!messages.includes(result))return;
  const id=result.request_id||crypto.randomUUID();
  const url=URL.createObjectURL(blob);
  const audio=new Audio(url);
  browserClips.set(id,{url,audio});
  result.browser_audio_id=id;
  for(const event of ['timeupdate','loadedmetadata','play','pause','ended'])audio.addEventListener(event,paintBrowserAudio);
  if(page==='Conversación')await renderPage();
  if(me===owner&&!sending&&generation===browserAudioGeneration&&page==='Conversación'){
    await toggleBrowserAudio(id);
  }
}

function clearVoiceCapsule(){
  document.querySelector('#client-voice-overlay')?.remove();
  const home=root.querySelector('.world-voice.is-voice-active');
  if(home){home.classList.remove('is-voice-active');home.querySelector('.raspi-voice-capsule')?.remove();home.setAttribute('aria-label','Abrir conversación con Raspi');}
}
function closeOutsideVoice(){
  if(outsideVoice?.phase==='recording')recording?.cancel?.();
  const id=outsideVoice?.clip;
  // A clip attached to the chat belongs to its history, not to the capsule.
  if(id&&browserClips.has(id)&&!messages.some(message=>message.browser_audio_id===id)){
    const clip=browserClips.get(id);
    clip.audio.pause();if(browserPlayback===clip.audio)browserPlayback=null;
    URL.revokeObjectURL(clip.url);browserClips.delete(id);
  }
  outsideVoice=null;
  clearVoiceCapsule();
}
function paintOutsideVoice(){
  const state=outsideVoice;
  if(!state||!me||page==='Conversación'){clearVoiceCapsule();return;}
  const home=page==='Inicio'?root.querySelector('.world-voice'):null;
  if(page==='Inicio'&&!home){clearVoiceCapsule();return;}
  let host;
  if(home){
    document.querySelector('#client-voice-overlay')?.remove();
    host=home;
    home.classList.add('is-voice-active');
  }else{
    host=document.querySelector('#client-voice-overlay');
    if(!host){
      host=document.createElement('button');host.type='button';host.id='client-voice-overlay';host.className='raspi-voice-floating';
      host.onclick=()=>goto('Conversación');
      document.body.append(host);
    }
  }
  const phase=state.phase;
  const label=state.label||'Raspi';
  host.setAttribute('aria-label',label+' · Abrir conversación con Raspi');
  let capsule=host.querySelector('.raspi-voice-capsule');
  if(!capsule){
    capsule=document.createElement('span');capsule.className='raspi-voice-capsule';
    host.append(capsule);
  }
  if(capsule.dataset.phase!==phase){
    capsule.dataset.phase=phase;
    const wave=phase==='recording'
      ?'<span class="record-wave" data-record-wave aria-hidden="true">'+Array.from({length:18},()=>'<i></i>').join('')+'</span><span class="record-time" data-record-time>0:00</span>'
      :phase==='error'?'': '<span class="chat-wave" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></span>';
    capsule.innerHTML='<span class="raspi-voice-orb" aria-hidden="true"><span class="raspi-orb-bars"><i></i><i></i><i></i><i></i><i></i></span></span>'+
      '<span class="raspi-voice-copy"><strong>Raspi</strong><small role="status" data-capsule-label></small></span>'+
      wave+'<span class="raspi-voice-arrow" aria-hidden="true">'+glyph('arrow')+'</span>';
  }
  const status=capsule.querySelector('[data-capsule-label]');
  if(status.textContent!==label)status.textContent=label;
}
async function outsideRequest(text,owner,state){
  const request_id=Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('');
  state.request_id=request_id;state.phase='thinking';state.label='Procesando';
  const pending={text:'Estoy pensando…',state:'PENDING',request_id};
  state.pending=pending;
  messages.push({user:true,text},pending);
  activeReply=pending;
  paintOutsideVoice();
  if(page==='Conversación')await renderPage();
  const result=await api('/chat','POST',{text,request_id});
  if(me!==owner||outsideVoice!==state)return;
  const index=messages.indexOf(pending);
  if(index>=0)messages.splice(index,1,...responseParts(result).filter(item =>
    item.phase!=='tool_result'||!messages.some(message=>message.request_id===item.request_id&&message.receipt?.id===item.receipt?.id)));
  state.pending=null;
  if(activeReply===pending)activeReply=null;
  await refresh().catch(fail);
  if(page==='Dispositivos'||page==='Conversación')await renderPage();
  else refreshWorldEntities(entities);
  state.confirmation=result.state==='AWAITING_CONFIRMATION'?result:null;
  await outsideSpeak(result,owner,state);
}
async function outsideSpeak(result,owner,state){
  if(me!==owner||outsideVoice!==state)return;
  state.phase='synthesizing';state.label='Preparando respuesta';paintOutsideVoice();
  const spoken=result.text||result.out;
  if(!spoken)throw Error('Raspi no ha devuelto una respuesta hablada.');
  const response=await fetch('/api/v1/voice/browser/speak',{
    method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},
    body:JSON.stringify({text:spoken.slice(0,4000)})
  });
  if(!response.ok)throw Error('No se pudo generar el audio de Raspi.');
  const blob=await response.blob();
  if(me!==owner||outsideVoice!==state)return;
  const id='overlay-'+Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join(''),url=URL.createObjectURL(blob),audio=new Audio(url);
  browserClips.set(id,{url,audio});
  result.browser_audio_id=id;
  state.clip=id;state.phase='ready';state.label='Respuesta de voz';
  for(const event of ['timeupdate','loadedmetadata','play','pause','ended'])audio.addEventListener(event,paintBrowserAudio);
  audio.addEventListener('play',()=>{if(outsideVoice===state){state.label='Hablando';paintOutsideVoice();}});
  audio.addEventListener('pause',()=>{if(outsideVoice===state&&!audio.ended){state.label='Respuesta de voz';paintOutsideVoice();}});
  audio.addEventListener('ended',()=>{
    if(outsideVoice!==state)return;
    if(state.confirmation){state.label='Por confirmar';paintOutsideVoice();}
    else closeOutsideVoice();
    if(page==='Conversación')renderPage().catch(fail);
  });
  paintOutsideVoice();
  if(page==='Conversación')await renderPage();
  await toggleBrowserAudio(id);
}
async function talkFromChat(options={}){
  if(sending||recording||!me||me.role==='guest')return;
  const wake=options.wake===true;
  const outside=wake&&page!=='Conversación';
  const owner=me;
  let handedOff=false, synthesizing=false;
  stopBrowserPlayback();
  if(outside){closeOutsideVoice();outsideVoice={phase:'recording',label:'Te escucho'};paintOutsideVoice();}
  const state=outsideVoice;
  sending=true;
  try{
    const audio=await browserRecording({stream:options.stream||(clientWake.state==='on'?clientWake.stream:null),outside,autoEnd:wake});
    if(!audio||me!==owner){if(outside&&outsideVoice===state)closeOutsideVoice();return;}
    if(outside){state.phase='transcribing';state.label='Entendiendo tu voz';paintOutsideVoice();if(page==='Conversación')await renderPage();}
    const response=await fetch('/api/v1/voice/browser/transcribe',{
      method:'POST',headers:{'Content-Type':audio.type,'X-CSRF-Token':csrf},body:audio
    });
    const data=await response.json();
    if(!response.ok)throw Error(data.detail||'No se pudo transcribir la grabación.');
    if(me!==owner)return;
    const transcript=wake?String(data.transcript||'').replace(/^(?:oye|hey)[\s,]+rasp[iíy][\s,.!?:-]*/i,'').trim():data.transcript;
    if(!transcript){if(outside)closeOutsideVoice();else toast('No he entendido una petición.');return;}
    if(outside){await outsideRequest(transcript,owner,state);return;}
    sending=false;
    handedOff=true;
    synthesisCount++;synthesizing=true;
    const generation=browserAudioGeneration+1;
    const result=await send(transcript);
    if(result&&me===owner){
      try{await playBrowserResponse(result,owner,generation);}
      catch(error){fail(error);}
    }
  }catch(error){
    if(me===owner){
      if(outside&&outsideVoice===state){
        const index=messages.indexOf(state.pending);
        if(index>=0)messages.splice(index,1,{text:error.message,state:'FAILED'});
        if(activeReply===state.pending)activeReply=null;
        state.pending=null;state.phase='error';state.label='No disponible';state.error=error.message;paintOutsideVoice();fail(error);
        setTimeout(()=>{if(outsideVoice===state&&state.phase==='error')closeOutsideVoice();},5000);
      }
      else fail(error);
    }
  }finally{
    if(synthesizing)synthesisCount--;
    if(me===owner&&!handedOff){sending=false;if(page==='Conversación')await renderPage();}
  }
}

async function startEnrollment(roomName){
  const layout=await api('/home/plan');
  const rooms=[...new Set([...layout.rooms.map(r=>r.name), ...entities.map(e=>e.area).filter(Boolean)])];
  let enrollment,step=1,name='Escritorio',area=typeof roomName==='string'?roomName:'Estudio';
  const titles=['Conectar','Identificar','Nombrar y ubicar','Permisos','Probar'];function render(){dialog.innerHTML='<p class="eyebrow">Añadir módulo simulado</p><h2 id="wizard-title">'+String(step).padStart(2,'0')+' · '+titles[step-1]+'</h2><div class="step-line" aria-label="Paso '+step+' de 5">'+titles.map((_,i)=>'<span class="'+(i<step?'done':'')+'"></span>').join('')+'</div>'+(step===1?'<p>Prueba el recorrido sin un ESP32 físico. Se creará un nodo con luz y sensor simulados.</p>':step===2?'<p>Raspi ha encontrado un nodo de prueba. La identificación es virtual; no hay una luz física parpadeando.</p>':step===3?'<label>Nombre<input id="node-name" value="'+esc(name)+'" maxlength="60" required></label><label>Habitación<input id="node-area" list="enrollment-rooms" value="'+esc(area)+'" maxlength="60" required></label><datalist id="enrollment-rooms">'+rooms.map(r=>'<option value="'+esc(r)+'"></option>').join('')+'</datalist>':step===4?'<p>Quién puede usarlo y cómo.</p><label>Confirmación<select id="node-risk" aria-label="Confirmación"><option value="1">Control directo de luz · riesgo 1</option><option value="2">Confirmar cambios de brillo · riesgo 2</option></select></label><p class="muted">El invitado solo consulta. La voz y Telegram mantienen sus límites de seguridad.</p>':'<p>Una acción. Un estado.</p><ol class="number-list"><li>Consultar el nodo.</li><li>Recibir su estado.</li><li>Mostrar la entidad en tu panel.</li></ol>')+'<p class="error" id="wizard-error" role="alert"></p><div class="dialog-actions">'+button('Cancelar','close')+button(step===5?'Probar y terminar':step===2?'Identificar módulo':'Continuar','next','primary')+'</div>';dialog.querySelector('[data-action="close"]').onclick=()=>dialog.close();dialog.querySelector('[data-action="next"]').onclick=next}async function next(){const b=dialog.querySelector('[data-action="next"]');b.disabled=true;try{if(step===1)enrollment=await api('/enrollments','POST',{});else if(step===2)await api('/enrollments/'+enrollment.id+'/identify','POST',{});else if(step===3){name=dialog.querySelector('#node-name').value.trim();area=dialog.querySelector('#node-area').value.trim();await api('/enrollments/'+enrollment.id,'PATCH',{name,area})}else if(step===4)await api('/enrollments/'+enrollment.id+'/policy','PUT',{risk:Number(dialog.querySelector('#node-risk').value)});else{await api('/enrollments/'+enrollment.id+'/test','POST',{token:enrollment.token});dialog.close();await refresh();if(typeof roomName==='string'&&['Inicio','Plano'].includes(page)){draw();}else{goto('Dispositivos');}toast('Módulo simulado preparado. Ya puedes pedir una orden.');return}step++;render()}catch(e){dialog.querySelector('#wizard-error').textContent=e.message;b.disabled=false}}render();dialog.showModal()}
async function listenFromPanel(button) {
  const feedback = document.querySelector('#audio-result');
  button.disabled = true;
  feedback.dataset.listening = 'true';
  feedback.textContent = 'Probando el micrófono físico de la Raspberry. Espera a «Te escucho».';
  try {
    const result = await api('/voice/listen', 'POST', {});
    if (result.state === 'APPLIED') await refresh().catch(fail);
    const message = (result.transcript?'He entendido «'+result.transcript+'». ':'')+(result.text || 'Petición procesada.');
    if (feedback.isConnected) feedback.textContent = message;
    else toast(message);
  } catch (error) {
    if (feedback.isConnected) feedback.textContent = error.message;
    else fail(error);
  } finally {
    delete feedback.dataset.listening;
    button.disabled = false;
  }
}

function showVoiceState(state) {
  const labels = {
    MUTED: 'Micrófono de la Raspberry silenciado',
    WAKE_LISTENING: 'Raspberry a la escucha',
    ACTIVATED: 'Raspberry activada',
    IDLE: 'Raspberry preparada',
    LOADING: 'Preparando el micrófono de la Raspberry',
    CAPTURING: 'Raspberry capturando audio',
    LOADING_MODEL: 'Raspberry cargando el modelo de voz',
    TRANSCRIBING: 'Raspberry transcribiendo',
    THINKING: 'Raspberry pensando',
    SPEAKING: 'Raspberry hablando',
    ERROR: 'Error de voz en la Raspberry',
  };
  const label = labels[state] || state;
  const indicator = document.querySelector('#voice-state');
  if (indicator) indicator.textContent = label;
  if (activeVoice) {
    const progressText=document.querySelector('[data-progress-text]');
    if(progressText)progressText.textContent=label;
  }
  const feedback = document.querySelector('#audio-result');
  if (feedback?.dataset.listening === 'true' && !['MUTED', 'IDLE', 'ERROR'].includes(state)) {
    feedback.textContent = state === 'CAPTURING' ? 'Te escucho. Habla ahora.' : label;
  }
}

function connect() {
  ws?.close();
  const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
  ws = new WebSocket(protocol + '//' + location.host + '/api/v1/ws');
  ws.onmessage = event => {
    const message = JSON.parse(event.data);
    experienceEvent(message);
    if (message.type === 'assistant.message' && activeReply?.request_id === message.data.request_id) {
      const data = message.data;
      const pending = activeReply.results ||= [];
      for (const tool of data.tools || []) {
        if (tool.name !== 'agent.enable_tools') pending.push({...tool, state: 'PENDING'});
      }
      if (data.receipt) {
        const action = pending.find(item => item.id === data.receipt.id);
        if (action) action.state = data.receipt.state;
        if (data.out) {
          const position = messages.indexOf(activeReply);
          if (position >= 0) messages.splice(position, 0, data);
        }
      }
      activeReply.status = data.status || activeReply.status || '';
      activeReply.text = data.out || data.status || 'Un momento…';
      if (page === 'Conversación') renderPage().catch(fail);
    }
    if(message.type==='assistant.message'&&outsideVoice?.request_id===message.data.request_id&&outsideVoice.phase==='thinking'){
      const status=String(message.data.status||'');
      outsideVoice.label=/busc/i.test(status)?'Buscando información':/ejecut/i.test(status)?'Ejecutando':/consult/i.test(status)?'Consultando':'Procesando';paintOutsideVoice();
    }
    if (message.type === 'notification') toast(message.data.text);
    if (message.type === 'voice.state') showVoiceState(message.data.state);
    if (message.type === 'voice.result' && !activeVoice && !messages.some(item=>item.request_id&&item.request_id===message.data.request_id)) {
      messages.push(...responseParts(message.data));
      if(page==='Conversación')renderPage().catch(fail);
    }

  };
  const socket = ws;
  ws.onclose = () => { if (me && socket === ws) setTimeout(() => { if(me && socket === ws)connect(); }, 5000); };
}
document.body.dataset.theme='dark';boot().catch(fail);

let preparationTimer=null,preparationLoading=false,latestPreparation=null;
async function paintPreparation(){
 if(!me)return;
 const prior=document.querySelector("#preparation-status");if(prior&&latestPreparation){prior.textContent=latestPreparation.label;prior.dataset.state=latestPreparation.state;}
 if(preparationLoading)return;
 preparationLoading=true;
 clearTimeout(preparationTimer);
 try{const state=await api('/assistant/preparation');latestPreparation=state;const el=document.querySelector('#preparation-status');if(el){el.textContent=state.label;el.dataset.state=state.state;}}catch{const el=document.querySelector('#preparation-status');if(el)el.textContent='Preparación sin comprobar';}
 preparationLoading=false;
 preparationTimer=setTimeout(paintPreparation,4000);
}
document.addEventListener('keydown',event=>{if(me&&(event.ctrlKey||event.metaKey)&&event.key.toLowerCase()==='k'){event.preventDefault();openCommand();}});
