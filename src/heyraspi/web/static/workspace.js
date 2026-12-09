import {equipmentState,timerClocks,memoryControls,sectionPicker,folded} from './panel-controls.js';
import {confirmFixtureRemoval,fixtureConnection,fixtureSource} from './fixture-controls.js';
import {addRealDevice,connectRealDevice} from './device-enrollment.js';
import {markerBadge} from './device-markers.js';
import {activityFeed} from './activity-feed.js';
import {systemPanel} from './system-panel.js';
import {glyph,viewHeader,emptyView} from './design.js';
const names={'shopping.list':'Consultar la lista de la compra','shopping.add':'Apuntar productos','shopping.check':'Tachar productos comprados','lights.set':'Control de luces','sensor.read':'Lectura de sensores','system.greeting':'Saludo local','system.capabilities':'Capacidades de Raspi','memory.remember':'Guardar una preferencia','memory.list':'Consultar memoria','memory.forget':'Borrar una preferencia','timer.set':'Crear temporizador','timer.list':'Consultar temporizadores','timer.cancel':'Cancelar temporizador','web.search':'Buscar en Internet','web.read':'Leer una fuente','news.headlines':'Noticias','weather.current':'Tiempo','stocks.quote':'Cotizaciones','calendar.agenda':'Google Calendar','media.play':'Reproducir música','media.stop':'Detener música'};
const auditEvents={'home.device.linked':'Dispositivo real vinculado','node.retired':'Módulo retirado','home.fixture.removed':'Equipo eliminado','command.state':'Estado de una orden','person.created':'Persona añadida','preferences.updated':'Ajustes guardados','home.plan.updated':'Plano guardado','plugin.installation':'Instalación de un plugin','node.enrolled':'Módulo añadido','setup.completed':'Primer arranque completado','voice.completed':'Petición de voz completada','model.profile.changed':'Perfil del asistente cambiado','tool.noop':'Acción sin cambios'};
const auditStates={CREATED:'Creada',VALIDATED:'Validada',DISPATCHED:'Enviada',ACCEPTED:'Recibida',APPLIED:'Aplicada',AWAITING_CONFIRMATION:'Por confirmar',FAILED:'Fallida',UNKNOWN:'Sin confirmar',DENIED:'Denegada',EXPIRED:'Caducada',CANCELLED:'Cancelada'};
const groupNames={shopping:'Compra',lights:'Casa',sensor:'Casa',system:'Asistente',memory:'Memoria',timer:'Temporizadores',web:'Internet',news:'Internet',weather:'Internet',stocks:'Internet',calendar:'Calendario',media:'Música'};
const kinds={shopping:'basket',lights:'light',sensor:'sensor',system:'system',memory:'memory',timer:'timer',web:'search',news:'activity',weather:'connections',stocks:'activity',calendar:'plan',media:'music'};
const deviceViews=new WeakMap();
export async function renderWorkspace(page,main,c){
 if(!['Dispositivos','Herramientas','Memoria','Actividad','Sistema'].includes(page))return false;
 const {api,esc,me}=c;
 const enrollment={api,esc,dialog:c.dialog,refresh:async()=>{await c.refreshEntities();await c.reload();}};
 const btn=(label,action,primary=false)=>'<button type="button" data-work="'+action+'" class="'+(primary?'primary':'')+'">'+label+'</button>';
 const on=(action,fn)=>main.querySelector('[data-work="'+action+'"]')?.addEventListener('click',()=>Promise.resolve(fn()).catch(c.fail));
 if(page==='Dispositivos'){
  const [plan,simulation,live]=await Promise.all([api('/home/plan'),api('/home/simulation'),api('/entities')]);if(!main.isConnected)return true;
  c.entities=live;
  const fixtures=plan.fixtures||[], pinByEntity=new Map(plan.placements.map(p=>[p.entity_id,p.room_id]));
  const placed=fixtures.map(f=>{
    const source=fixtureSource(f,c.entities);
    const connection=fixtureConnection(f,source,simulation);
    return {...source,entity_id:f.entity_id,name:f.name,fixture_id:f.entity_id,class_:f.kind,linked_id:f.linked_id,panel_url:f.panel_url,
      area:plan.rooms.find(r=>r.id===pinByEntity.get(f.entity_id))?.name||'Sin estancia',
      state:source?.state||simulation[f.entity_id]||{},connection,simulated:connection==='simulation',
      availability:source?.availability||(connection==='simulation'?'online':connection==='panel'?'panel':'offline')};
  });
  const inventory=c.entities.filter(e=>!e.fixture_id&&!fixtures.some(f=>f.linked_id===e.entity_id)).concat(placed);
  const labels={light:'Luz',sensor:'Temperatura',cover:'Persiana',tv:'Televisor',speaker:'Altavoz'};
  function tile(e) {
    const id=esc(e.entity_id), loose=e.fixture_id&&!pinByEntity.has(e.entity_id);
    const controlId=e.linked_id||(!e.fixture_id?e.entity_id:null);
    const toggle=controlId && e.class_==='light' && e.availability==='online' && me.role!=='guest'
      ? '<button data-light="'+esc(controlId)+'" data-on="'+!e.state?.on+'">'+(e.state?.on?'Apagar':'Encender')+'</button>' : '';
    const place=loose&&me.role==='admin'?'<button data-unplaced="'+id+'">Colocar en el plano</button><button class="remove-fixture" data-remove-fixture="'+id+'">Eliminar equipo</button>':'';
    return '<article class="entity-card inventory-item">'+markerBadge(e.class_)+'<div><h3>'+esc(e.name)+'</h3><small><span>'+esc(e.connection==='pending'?'Pendiente de vincular':equipmentState(e))+'</span>'+(e.simulated?' · <span>Simulado</span>':'')+'</small></div><div class="inventory-actions">'+toggle+place+'<button class="detail-link" data-detail="'+id+'" aria-label="Ver detalles de '+esc(e.name)+'">Ver detalles '+glyph('arrow')+'</button></div></article>';
  }
  main.innerHTML=viewHeader('devices','Dispositivos','Dispositivos de tu vivienda, agrupados por estancia.',me.role==='admin'?btn(glyph('add')+'Añadir real','enroll-physical',true)+btn('Añadir simulado','enroll'):'')+
   '<div class="collection-toolbar"><label class="search-field">'+glyph('search')+'<input aria-label="Buscar dispositivo" type="search" placeholder="Busca por nombre o estancia"></label><label><span class="sr-only">Estado del dispositivo</span><select aria-label="Estado del dispositivo"><option value="">Todos los estados</option><option value="online">Disponibles</option><option value="offline">Sin respuesta</option></select></label><label><span class="sr-only">Tipo de equipo</span><select data-device-type><option value="">Todos los tipos</option>'+Object.entries(labels).filter(([key])=>inventory.some(e=>e.class_===key)).map(([key,title])=>'<option value="'+key+'">'+title+'</option>').join('')+'</select></label><span class="collection-count" role="status"></span></div><div class="device-collection"></div><p class="footnote">Las lecturas de los dispositivos simulados son valores de prueba.</p>';
  const search=main.querySelector('input'),filter=main.querySelector('select');
  const view=deviceViews.get(main)||{opened:new Map(),query:'',state:'',type:''};
  deviceViews.set(main,view);
  const opened=view.opened;
  search.value=view.query;filter.value=view.state;
  const byType=main.querySelector('[data-device-type]');
  byType.value=view.type;
  const badges=main.querySelector('[data-hero-content]');
  for(const [key,name] of Object.entries(labels)){
    const count=inventory.filter(e=>e.class_===key).length;
    if(!count)continue;
    const b=document.createElement('button');b.type='button';b.dataset.kind=key;
    b.innerHTML=markerBadge(key)+'<strong>'+count+'</strong><span>'+(count===1?name:({light:'Luces',sensor:'Sensores',cover:'Persianas',tv:'Teles',speaker:'Altavoces'}[key]))+'</span>';
    b.onclick=()=>{byType.value=byType.value===key?'':key;paint();};badges.append(b);
  }
  const paint=()=>{
   Object.assign(view,{query:search.value,state:filter.value,type:byType.value});
   for(const b of badges.children)b.setAttribute('aria-pressed',String(byType.value===b.dataset.kind));
   const query=folded(search.value.trim()),shown=inventory.filter(e=>(!main.querySelector('[data-device-type]').value||e.class_===main.querySelector('[data-device-type]').value)&&(!filter.value||e.availability===filter.value)&&folded(e.name+' '+e.area).includes(query));
   main.querySelector('.collection-count').textContent=shown.length+' de '+inventory.length+' dispositivos';
   const groups=new Map();
   for(const e of shown){const area=e.area||'Sin estancia';if(!groups.has(area))groups.set(area,[]);groups.get(area).push(e);}
   const areas=[...groups.keys()].sort((a,b)=>Number(b==='Sin estancia')-Number(a==='Sin estancia')||a.localeCompare(b,'es'));
   const filtered=Boolean(query||filter.value||byType.value);
   main.querySelector('.device-collection').innerHTML=areas.length?areas.map(area=>{
     const members=groups.get(area),open=filtered||(opened.get(area)??(area==='Sin estancia'));
     return '<details class="room-collection" data-area="'+esc(area)+'" '+(open?'open':'')+'><summary>'+glyph(area==='Sin estancia'?'plan':'home')+'<strong>'+esc(area)+'</strong><small>'+members.length+'</small></summary><div class="inventory-items">'+members.map(tile).join('')+'</div></details>';
   }).join(''):emptyView('devices',inventory.length?'No hay coincidencias':'Tu casa empieza aquí',inventory.length?'Prueba otro nombre o cambia el filtro.':'Añade un dispositivo real o prueba con uno simulado.',me.role==='admin'&&!inventory.length?btn('Añadir simulado','enroll-empty',true):'');
   for(const group of main.querySelectorAll('.room-collection'))group.ontoggle=()=>{if(!filtered&&group.isConnected)opened.set(group.dataset.area,group.open);};
   c.wireEntities();
   for(const b of main.querySelectorAll('[data-remove-fixture]'))b.onclick=()=>{
     const fixture=fixtures.find(f=>f.entity_id===b.dataset.removeFixture);
     if(fixture)confirmFixtureRemoval(fixture,c,async()=>{await c.refreshEntities();await c.reload();});
   };
   for(const b of main.querySelectorAll('[data-unplaced]'))b.onclick=()=>c.goto('Plano','place-'+b.dataset.unplaced);
   main.querySelectorAll('[data-detail]').forEach(b=>b.onclick=()=>{
    const e=inventory.find(e=>e.entity_id===b.dataset.detail),d=c.dialog;
    const canLink=me.role==='admin'&&(e.simulated||(e.fixture_id&&!e.linked_id&&!e.panel_url));
    if(e.fixture_id&&!canLink){c.goto('Plano','fixture-'+e.fixture_id);return;}
    d.innerHTML='<div class="dialog-heading"><div class="dialog-symbol">'+glyph(e.class_==='light'?'light':'sensor')+'</div><button data-close aria-label="Cerrar">'+glyph('close')+'</button></div><h2 id="wizard-title">'+esc(e.name)+'</h2><p>'+esc(e.area)+(e.simulated?' · Simulado':e.linked_id||!e.fixture_id?' · Real':' · Pendiente de vincular')+'</p><dl class="detail-list"><div><dt>Disponibilidad</dt><dd>'+esc(e.availability==='online'?'Disponible':'Sin respuesta')+'</dd></div><div><dt>Último estado</dt><dd>'+esc(e.availability==='online'?(e.class_==='light'?(typeof e.state?.on!=='boolean'?'Sin dato':e.state.on?'Encendida':'Apagada'):(e.state.temperature??'Sin dato')+' °C'):'Sin dato')+'</dd></div><div><dt>Actualizado</dt><dd>'+esc(e.state?.ts?new Date(e.state.ts).toLocaleString('es-ES'):'Sin dato')+'</dd></div><div><dt>Control</dt><dd>'+esc(e.class_==='light'&&(e.risk??0)<3?'Encendido y apagado directos':'Según los permisos del canal')+'</dd></div></dl><p class="setting-note">Raspi comprueba el resultado con el estado que devuelve el módulo.</p>'+btn('Ver en el plano','locate',true)+(canLink?btn('Conectar dispositivo','link-real',true):'')+(me.role==='admin'?btn('Ubicar en el plano','place')+(e.fixture_id?'':btn('Retirar módulo','retire')):'');d.showModal();
    const link=d.querySelector('[data-work="link-real"]');if(link)link.onclick=()=>connectRealDevice(enrollment,e).catch(c.fail);
    const place=d.querySelector('[data-work="place"]');if(place)place.onclick=()=>{d.close();c.goto('Plano','place-'+e.entity_id);};
    const retire=d.querySelector('[data-work="retire"]');
    if(retire)retire.onclick=()=>{
      const related=c.entities.filter(item=>item.device_id===e.device_id);
      d.innerHTML='<div class="dialog-heading"><h2 id="wizard-title">Retirar módulo</h2></div><p>Se darán de baja estos dispositivos y se quitarán sus marcadores y acciones de luz guardadas.</p><ul>'+related.map(item=>'<li>'+esc(item.name)+'</li>').join('')+'</ul><p role="status"></p><div class="dialog-actions">'+btn('Cancelar','cancel')+btn('Confirmar retirada','confirm')+'</div>';
      d.querySelector('[data-work="cancel"]').onclick=()=>d.close();
      const yes=d.querySelector('[data-work="confirm"]');yes.onclick=async()=>{yes.disabled=true;try{await api('/devices/'+encodeURIComponent(e.device_id),'DELETE');d.close();await c.refreshEntities();await c.reload();c.toast('Módulo retirado.');}catch(err){d.querySelector('[role=status]').textContent=err.message;yes.disabled=false;}};
    };d.querySelector('[data-close]').onclick=()=>d.close();d.querySelector('[data-work="locate"]').onclick=()=>{d.close();const room=pinByEntity.get(e.entity_id);c.goto('Plano',room?'room-'+room:'flat');};
   });
   on('enroll-empty',c.startEnrollment);
  };
  main.querySelector('.device-collection').addEventListener('heyraspi:device-state',event=>{
    const {entity_id,state,availability}=event.detail;
    const entity=live.find(e=>e.entity_id===entity_id);
    if(!entity)return;
    const placedDevice=fixtures.find(f=>f.linked_id===entity_id);
    const item=inventory.find(e=>e.entity_id===(placedDevice?.entity_id||entity_id));
    if(item){
      item.state=state;
      if(availability)item.availability=availability;
      paint();
    }
  });
  search.oninput=paint;main.querySelector('[data-device-type]').onchange=filter.onchange=paint;on('enroll',c.startEnrollment);on('enroll-physical',()=>addRealDevice(enrollment));paint();
 }
 if(page==='Herramientas'){
  let [tools,timers]=await Promise.all([api('/tools'),api('/timers')]);
  main.innerHTML=viewHeader('tools','Herramientas y plugins','Abre un compartimento para ver cómo se usa cada herramienta.',btn(glyph('bag')+'Abrir mochila','mochila',true))+
   '<details class="timer-studio"><summary class="timer-intro"><span class="feature-icon">'+glyph('timer')+'</span><div><h2>Tus temporizadores</h2><p></p></div></summary><div class="timer-body">'+(me.role==='guest'?'':'<div class="timer-presets" aria-label="Temporizadores rápidos">'+[1,5,10,15,25,60].map(n=>'<button type="button" data-minutes="'+n+'">'+n+' <small>min</small></button>').join('')+'</div>')+'<div data-timer-list></div></div></details><div class="section-head"><h2>Catálogo disponible</h2><label class="search-field">'+glyph('search')+'<input aria-label="Buscar herramienta" type="search" placeholder="Luces, noticias, memoria…"></label></div><div class="tool-collection"></div>';
  sectionPicker(main.querySelector('.view-hero'),'Mostrar herramientas',{Temporizadores:main.querySelectorAll('.timer-studio'),Catálogo:main.querySelectorAll('.section-head,.tool-collection')},label=>{
    if(label==='Temporizadores')main.querySelector('.timer-studio').open=true;
  });
  const list=main.querySelector('[data-timer-list]');
  const paintTimers=rows=>{
    const pending=rows.filter(t=>t.state==='pending');
    main.querySelector('.timer-intro p').textContent=pending.length?pending.length+' en marcha':'Un recordatorio para lo que estás haciendo.';
    list.innerHTML=pending.length?'<div class="timer-list">'+pending.map(t=>'<article class="timer-item"><span>'+glyph('timer')+'</span><div><strong data-due="'+Number(t.due_at_utc)+'">En marcha</strong><time>'+new Date(t.due_at_utc*1000).toLocaleTimeString('es-ES',{hour:'2-digit',minute:'2-digit'})+'</time></div><button data-timer="'+esc(t.id)+'">Cancelar</button></article>').join('')+'</div>':'<span class="timer-empty">Sin temporizadores</span>';
    timerClocks(list);
  };
  paintTimers(timers);
  on('mochila',()=>c.goto('Inicio','mochila'));
  const collection=main.querySelector('.tool-collection');
  const drawers=new Set();
  const familyOf=t=>t.name.split('.')[0];
  const groupOf=t=>groupNames[familyOf(t)]||'Asistente';
  const card=t=>{const family=familyOf(t);return '<article class="card tool-card"><div class="tool-card-top"><span class="feature-icon">'+glyph(kinds[family]||'tools')+'</span><span class="tag">'+esc(t.installed?(t.enabled?'Disponible':'Desactivado'):'Retirado')+'</span></div><small>'+esc(groupNames[family]||'Asistente')+'</small><h3>'+esc(names[t.name]||t.name)+'</h3><details class="tool-instructions"><summary>Cómo funciona</summary><p>'+esc(t.description)+'</p><p>Versión '+esc(t.version)+' · Nivel de riesgo '+t.risk+'</p></details>'+(t.name==='timer.set'&&me.role==='admin'?'<div class="dialog-actions">'+(t.installed?'<button data-plugin="'+(!t.enabled)+'">'+(t.enabled?'Desactivar':'Activar')+'</button>':'')+'<button data-plugin-install="'+(!t.installed)+'">'+(t.installed?'Retirar':'Instalar')+' TEMPORIZADOR</button></div>':'')+'</article>';};
  const paint=()=>{
    const q=folded(main.querySelector('input').value.trim());
    const items=tools.filter(t=>folded([names[t.name]||t.name,t.description,groupOf(t)].join(' ')).includes(q));
    const groups=new Map();
    for(const tool of items){const group=groupOf(tool);if(!groups.has(group))groups.set(group,[]);groups.get(group).push(tool);}
    collection.innerHTML=items.length?[...groups].map(([name,entries])=>
      '<details class="tool-drawer" data-group="'+esc(name)+'" '+(q||drawers.has(name)?'open':'')+'><summary>'+glyph(kinds[familyOf(entries[0])]||'tools')+'<strong>'+esc(name)+'</strong><small>'+entries.length+'</small></summary><div class="grid">'+entries.map(card).join('')+'</div></details>'
    ).join(''):emptyView('search','Sin coincidencias','Prueba con otra capacidad.');
    if(!q)for(const drawer of collection.querySelectorAll('.tool-drawer'))drawer.ontoggle=()=>{if(!drawer.isConnected)return;if(drawer.open)drawers.add(drawer.dataset.group);else drawers.delete(drawer.dataset.group);};
    for(const b of collection.querySelectorAll('[data-plugin],[data-plugin-install]'))b.onclick=async()=>{
      const install=b.hasAttribute('data-plugin-install');
      b.disabled=true;
      try{
        await api('/tools/temporizador'+(install?'/installation':''),'PUT',install?{installed:b.dataset.pluginInstall==='true'}:{enabled:b.dataset.plugin==='true'});
        tools=await api('/tools');
        if(!collection.isConnected)return;
        paint();
        collection.querySelector(install?'[data-plugin-install]':'[data-plugin]')?.focus();
      }catch(e){c.fail(e);}finally{b.disabled=false;}
    };
  };paint();main.querySelector('input').oninput=paint;
  main.querySelectorAll('[data-minutes]').forEach(b=>b.onclick=async()=>{b.disabled=true;try{const r=await api('/timers','POST',{seconds:Number(b.dataset.minutes)*60});if(r.state!=='APPLIED')throw Error(r.text);c.toast(r.text);const rows=await api('/timers');if(list.isConnected)paintTimers(rows);}catch(e){c.fail(e);}finally{b.disabled=false;}});
  list.onclick=async event=>{
    const b=event.target.closest('[data-timer]');if(!b)return;
    b.disabled=true;
    try{
      await api('/timers/'+b.dataset.timer,'DELETE');
      const rows=await api('/timers');
      if(list.isConnected){paintTimers(rows);main.querySelector('.timer-intro').focus();}
    }catch(e){c.fail(e);b.disabled=false;}
  };
 }
 if(page==='Memoria'){
  const items=await api('/memory');
  main.innerHTML=viewHeader('memory','Tu memoria',items.length===1?'1 recuerdo guardado en tu cuenta.':items.length+' recuerdos guardados en tu cuenta.')+'<div class="privacy-note">'+glyph('shield')+'<p>Estas preferencias pertenecen a tu cuenta. Puedes borrarlas cuando quieras.</p></div>'+(items.length?'<div class="memory-grid">'+items.map(m=>'<article class="memory-note"><div class="note-date">'+glyph('memory')+(m.created_at?'<time datetime="'+esc(m.created_at)+'">'+esc(new Date(m.created_at).toLocaleDateString('es-ES',{day:'numeric',month:'long',year:'numeric'}))+'</time>':'')+'</div><p>'+esc(m.text)+'</p><button data-forget="'+m.id+'">Borrar preferencia</button></article>').join('')+'</div>':emptyView('memory','Todavía no has guardado preferencias','Di o escribe «recuerda que prefiero luz cálida».',btn('Abrir conversación','chat',true)));
  memoryControls(main,c);on('chat',()=>c.goto('Conversación'));main.querySelectorAll('[data-forget]').forEach(b=>b.onclick=async()=>{try{await api('/memory/'+b.dataset.forget,'DELETE');c.toast('Preferencia borrada.');await c.reload();}catch(e){c.fail(e);}});
 }
 if(page==='Actividad'){
  main.innerHTML=viewHeader('activity','Actividad','Qué se pidió, qué se comprobó y cómo terminó.',me.role==='admin'?btn(glyph('shield')+'Verificar integridad','verify'): '');
  if(me.role!=='admin'){main.insertAdjacentHTML('beforeend',emptyView('shield','Actividad reservada','Esta pantalla necesita una cuenta de administrador.'));return true;}
  const entries=await api('/audit');
  activityFeed(main,entries,c,auditEvents,auditStates);
  on('verify',async()=>{const r=await api('/audit/verify');main.querySelector('#integrity-status').innerHTML='<div class="integrity-result">'+glyph('shield')+(r.valid?'La cadena de auditoría es íntegra.':'Se ha detectado un cambio en la auditoría.')+'</div>';});
 }
 if(page==='Sistema')await systemPanel(main,c);
 return true;
}
