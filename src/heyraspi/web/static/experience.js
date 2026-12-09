import {mapNavigation} from './map-navigation.js';
import {deviceActive,markerSymbol} from './device-markers.js';
import {fixtureCard,fixtureConnection,fixtureSource,bindFixture,confirmFixtureRemoval} from './fixture-controls.js';
import {connectRealDevice} from './device-enrollment.js';
import {stageMarkup,mountStudio,closeStudio,updateStudio,focusStudio} from './house-studio.js';
import {glyph,viewHeader,sectionArt} from "./design.js";
import {profilePanel,bindProfile,invitationPanel,bindInvitation} from "./accounts.js";
import {companionKit} from './companion-kit.js';
import {planFiles} from './plan-files.js';
import {settingControls,sectionPicker} from './panel-controls.js';
import {wirePlanObjects} from './plan-objects.js';
import {objectMenu} from './plan-interaction.js';
import {roomBuilder, footprints} from './room-builder.js';
import {pieces as pieceCatalog,meters,depthMeters,measure,round,roomSize} from './plan-pieces.js';
import {updateActivity} from "./dashboard.js";

let ctx, prefs, plan, editing=false, selected=null;
let viewBox2D=null, selectedObject=null, pinDetail='auto';
let simState={};
let perspective=true, showMapPins=null, activeMapOnly=false, showRoomNames=true;
let savedPlan=null, planHistory=[], snapToGrid=true, suggestedLayout=false;
const clonePlan=value=>structuredClone(value);
function rememberPlan(){planHistory.push(clonePlan(plan));if(planHistory.length>30)planHistory.shift();}
function beginPlanEdit(){selectedObject=null;savedPlan=clonePlan(plan);planHistory=[];editing=true;drawPlan();}
function planCoordinate(value,min,max,metresPerUnit){
  const increment=(snapToGrid ? 0.1 : 0.01)/metresPerUnit;
  return round(Math.max(min,Math.min(max,Math.round(value/increment)*increment)));
}
const colors={mint:"#5CD6A9",amber:"#E3B341",blue:"#8BB9E0",rose:"#E9A5AB"};
const esc=v=>ctx.esc(v);
const $=(s,p=document)=>p.querySelector(s);
const $$=(s,p=document)=>[...p.querySelectorAll(s)];
const button=(label,action,primary=false)=>'<button type="button" data-do="'+action+'" class="'+(primary?'primary':'')+'">'+esc(label)+'</button>';
const bind=(action,fn,p=document)=>$('[data-do="'+action+'"]',p)?.addEventListener('click',()=>Promise.resolve(fn()).catch(ctx.fail));
const option=(v,t,current)=>'<option value="'+esc(v)+'" '+(String(current)===String(v)?'selected':'')+'>'+esc(t)+'</option>';
const select=(name,items,value)=>'<select name="'+name+'">'+items.map(([v,t])=>option(v,t,value)).join('')+'</select>';
const input=(name,value='',type='text',extra='')=>'<input name="'+name+'" type="'+type+'" value="'+esc(value)+'" '+extra+'>';
const field=(label,content)=>'<label><span>'+esc(label)+'</span>'+content.replace(/^<(input|select|textarea)/,'<$1 aria-label="'+esc(label)+'"')+'</label>';
const heading=(title,description)=>viewHeader(title.startsWith('Una mirada')?'camera':'plan',esc(title),esc(description));
const check=(name,label,values=prefs)=>'<label class="check-row"><input name="'+name+'" type="checkbox" '+(values[name]?'checked':'')+'>'+label+'</label>';
export function appearance(p){document.body.dataset.theme=p.theme==='system'?(matchMedia('(prefers-color-scheme:dark)').matches?'dark':'light'):p.theme;document.body.dataset.accent=p.accent;document.body.dataset.motion=p.motion?'on':'off';}

export async function renderExperience(page,main,context){
  closeStudio();
  ctx=context;
  if(!['Inicio','Plano','Ajustes','Conexiones','Música','Cámara'].includes(page))return false;
  if(['Inicio','Plano','Ajustes'].includes(page))prefs=await ctx.api('/preferences');
  if(page==='Inicio'||page==='Plano')await home(main,page==='Plano');
  if(page==='Ajustes')await settings(main);
  if(page==='Conexiones')await connections(main);
  if(page==='Música')await music(main);
  if(page==='Cámara')await camera(main);
  return true;
}
const panelKinds={cover:'Persiana',tv:'Televisor',speaker:'Altavoz'};
function planEntities(){
  const fixtures=(plan.fixtures||[]).map(f=>{
    const src=()=>fixtureSource(f,ctx.entities);
    const pin=plan.placements.find(p=>p.entity_id===f.entity_id);
    const connection=fixtureConnection(f,src(),simState);
    const simulated=connection==='simulation';
    return {...f,get state(){return src()?.state || simState[f.entity_id];},get availability(){return src()?.availability || (simulated?'online':'offline');},class_:f.kind,simulated,planned:connection==='pending',area:plan.rooms.find(r=>r.id===pin?.room_id)?.name||''};
  });
  return ctx.entities.filter(e=>!e.fixture_id&&!fixtures.some(f=>f.linked_id===e.entity_id)).concat(fixtures,(plan.controls||[]).map(control=>{
    const placement=plan.placements.find(p=>p.entity_id===control.entity_id);
    return {...control,class_:control.kind,area:plan.rooms.find(r=>r.id===placement?.room_id)?.name||''};
  }));
}
function planCard(entity){
  if(entity.entity_id.startsWith('fixture.')){
    const source=fixtureSource(entity,ctx.entities);
    return fixtureCard(entity,source,ctx,editing);
  }
  if(!entity.url)return ctx.entityCard(entity);
  return '<article class="linked-panel"><small>'+esc(panelKinds[entity.kind])+'</small><h3>'+esc(entity.name)+'</h3><a href="'+esc(entity.url)+'" target="_blank" rel="noopener noreferrer">Abrir panel del dispositivo ↗</a>'+
    (editing?button('Editar control','change-'+entity.entity_id):'')+'</article>';
}
function wirePlan(){
  ctx.wireEntities();
  for(const b of document.querySelectorAll('[data-fixture-binding]')) b.onclick=()=>{
    const fixture=plan.fixtures.find(item=>item.entity_id===b.dataset.fixtureBinding);
    if(!fixture)return;
    const refresh=async()=>{await ctx.refreshEntities();await ctx.reload();};
    const options=()=>bindFixture(fixture,ctx.entities.filter(e=>
      !plan.fixtures.some(other=>other!==fixture&&other.linked_id===e.entity_id)),ctx,dialog,refresh);
    const entity=planEntities().find(item=>item.entity_id===fixture.entity_id);
    if(entity?.simulated||(!fixture.linked_id&&!fixture.panel_url)){
      connectRealDevice({api:ctx.api,esc:ctx.esc,dialog:ctx.dialog,refresh},entity,options).catch(ctx.fail);
    }else options();
  };
  for(const b of document.querySelectorAll('[data-remove-fixture]'))b.onclick=()=>{
    const f=plan.fixtures.find(item=>item.entity_id===b.dataset.removeFixture);
    if(!f)return;
    confirmFixtureRemoval(f,ctx,async()=>{
      if(ctx.dialog.open)ctx.dialog.close();
      await ctx.refreshEntities();
      if(ctx.section?.startsWith('fixture-'))ctx.goto('Dispositivos');
      else await ctx.reload();
    });
  };
  async function apply(formOrButton,id,action,value){
    const host=formOrButton.closest('[data-fixture-card]');const btn=formOrButton.matches('button')?formOrButton:formOrButton.querySelector('button');btn.disabled=true;
    try{
      const state=await ctx.api('/home/simulation/'+encodeURIComponent(id),'POST',{action,value});
      simState[id]=state;const source=ctx.entities.find(e=>e.fixture_id===id);if(source)source.state=state;
      for(const card of document.querySelectorAll('[data-fixture-card]'))if(card.dataset.fixtureCard===id)card.outerHTML=planCard(planEntities().find(e=>e.entity_id===id));
      wirePlan();paintHouseState();
    }catch(error){ctx.fail(error);}finally{if(host.isConnected)btn.disabled=false;}
  }
  for(const b of document.querySelectorAll('[data-sim]'))b.onclick=()=>apply(b,b.dataset.sim,b.dataset.action,b.hasAttribute('data-value')?Number(b.dataset.value):null);
  for(const f of document.querySelectorAll('[data-sim-form]'))f.onsubmit=e=>{e.preventDefault();apply(f,f.dataset.simForm,f.dataset.action,Number(f.querySelector('input').value));};
}
function starterPieces(name,roomId,{entry=false,connection=false}={}){
  const title=String(name).normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
  let items;
  if(/dorm|cuarto|habitacion|suite/.test(title))items=[['window',55,4],['bed',52,42],['nightstand',20,42],['wardrobe',82,80],['desk',20,80],['taskchair',20,91]];
  else if(/cocin|comedor/.test(title))items=[['window',55,4],['fridge',18,24],['sink',54,24],['island',50,72],['stool',80,72]];
  else if(/bano|aseo/.test(title))items=[['window',55,4],['shower',24,28],['toilet',72,28],['vanity',50,76]];
  else if(/estudio|oficina|despacho|escritorio/.test(title))items=[['window',55,4],['desk',42,35],['taskchair',42,66],['monitor',42,35],['shelf',82,20]];
  else items=[['window',50,4],['sofa',38,35],['rug',38,55],['coffee',38,58],['tv',82,18],['plant',12,82]];
  if(entry)items.push(['door',20,97]);
  if(connection)items.push(['door',3,50,90]);
  return items.filter(([kind])=>pieceCatalog[kind]).map(([kind,x,y,angle=0])=>{
    const [,width,depth,height]=pieceCatalog[kind];
    return {id:roomId+'_'+kind,kind,x,y,width,depth,height,elevation:0,angle};
  });
}
function initialPlan(){
  const detected=[...new Set(ctx.entities.map(e=>e.area).filter(Boolean))].slice(0,12);
  const areas=detected.length?detected:['Salón','Dormitorio'];
  const count=areas.length,small=count<=2,medium=count<=4,columns=medium?2:3;
  const width_m=small?8:medium?12:20,depth_m=small?5.6:medium?8:13;
  const rooms=areas.map((name,i)=>{
    const id='room_'+i;
    const x=count===1?2:small?i*50:5+(i%columns)*(medium?47:30);
    const y=small?0:8+Math.floor(i/columns)*(medium?42:23);
    const width=count===1?96:small?50:medium?44:28;
    const height=small?100:medium?36:21;
    return {id,name,x,y,width,height,color:['mint','amber','blue','rose'][i%4],perimeter:true,ceiling_m:2.6,pieces:medium?starterPieces(name,id,{entry:small&&count===2&&i===0,connection:small&&count===2&&i===1}):[]};
  });
  return {width_m,depth_m,rooms,placements:ctx.entities.filter(e=>detected.includes(e.area)).map(e=>({entity_id:e.entity_id,room_id:'room_'+detected.indexOf(e.area),x:e.class_==='light'?34:72,y:62}))};
}
async function home(main, full) {
  const [layout,states,entities] = await Promise.all([ctx.api('/home/plan'),ctx.api('/home/simulation'),ctx.api('/entities')]);
  viewBox2D=null;pinDetail='auto';
  if (!main.isConnected) return;
  ctx.entities=entities;simState=states;
  selectedObject=null;editing = false;
  planHistory = [];
  suggestedLayout=layout._suggested===true;
  delete layout._suggested;
  plan = suggestedLayout ? {...layout,...initialPlan()} : layout;
  savedPlan = clonePlan(plan);
  if (!plan.rooms.some(room => room.id === selected)) selected = plan.rooms[0]?.id;
  const admin = ctx.me.role === 'admin';
  perspective=ctx.section!=='flat';
  if(full && ctx.section?.startsWith('room-'))selected=plan.rooms.find(r=>r.id===ctx.section.slice(5))?.id||selected;
  const mount=()=>mountStudio(main,{...ctx,entities:planEntities(),entityCard:planCard,wireEntities:wirePlan},{plan,full,dialog,suggested:suggestedLayout,initialRoom:ctx.section?.startsWith("room-")?selected:null,selectRoom:id=>{if(!full){ctx.goto('Plano','room-'+id);return;}inspectRoom(id);}});
  if(full){
    main.innerHTML='<header class="view-hero studio-plan-heading"><h1>'+ (plan.dwelling==='apartment'?'Plano del piso':'Plano de la casa') +'</h1></header>'+
      '<div class="plan-toolbar"><div class="plan-angles" role="group" aria-label="Vista del plano"><button data-angle="volume">Maqueta 3D</button><button data-angle="flat">Planta</button></div><div class="plan-actions">'+(admin?button('Editar plano','edit')+button('Archivos del plano','files')+button('Añadir simulado','enroll'):'')+'</div></div>'+
      '<section class="home-layout plan-workspace spatial-workspace"><div class="plan-surface"><div data-model-panel>'+stageMarkup(true,admin)+'</div><div id="house-canvas"></div><div class="room-tabs" aria-label="Seleccionar estancia"></div></div><div id="room-inspector" class="room-inspector"></div></section>';
    main.querySelector('[data-model-panel]').addEventListener('rebuild-house',mount);
    for(const btn of main.querySelectorAll('[data-angle]'))btn.onclick=()=>{perspective=btn.dataset.angle==='volume';drawPlan();};
    drawPlan();
  }else{
    const online=ctx.entities.filter(e=>e.availability==='online');
    const lit=online.filter(e=>e.class_==='light'&&e.state?.on).length;
    const count=plan.rooms.length;
    main.innerHTML='<section class="world-home-scene">'+stageMarkup(false,admin)+
      '<header class="world-title"><h1>'+esc(prefs.home_name)+'</h1><p class="world-facts">'+(count?count+(count===1?' estancia':' estancias')+'<span>·</span>':'')+
      '<span data-world-lights>'+(online.some(e=>e.class_==='light')?lit+(lit===1?' luz encendida':' luces encendidas'):count?'Plano de casa':'')+'</span></p></header>'+
      '<footer class="world-horizon"><button class="world-activity" data-do="activity" aria-label="Actividad de casa y métricas">'+glyph('activity')+'<span>Actividad</span></button>'+
      '<button class="world-voice conversation-grip" aria-label="Abrir conversación con Raspi"><span class="voice-orb"><i></i><i></i><i></i><i></i><i></i></span><strong>Raspi</strong><small>Desliza para conversar</small></button>'+
      '<button class="world-map-key" data-do="plan">'+glyph('plan')+'<span>Plano</span></button></footer></section>';
    bind('plan',()=>ctx.goto('Plano'),main);
    bind('activity',()=>{
      const d=dialog('Actividad de casa','<section class="activity-shelf"><div class="activity-title"><h3>Mis luces</h3><small>Últimos 7 días</small></div><div data-activity-chart aria-live="polite"></div></section>'+
        (ctx.me.role!=='guest'&&ctx.entities.some(e=>e.class_==='light')?button('Control de luces','mix'):'')+(ctx.me.role!=='guest'?button('Mi agenda','agenda'):'')+button('Mochila de Raspi','kit')+(admin?button('Rendimiento del equipo','system-health'):''));
      updateActivity(d,ctx);bind('system-health',()=>{d.close();ctx.goto('Sistema');},d);bind('mix',lightMixer,d);bind('agenda',openAgenda,d);
      bind('kit',()=>{d.close();companionKit(ctx,dialog,{plan});},d);
    },main);
    const handle=main.querySelector('.conversation-grip');
    let origin=null;
    handle.onpointerdown=e=>{if(!e.isPrimary||e.button!==0)return;origin=e.clientY;handle.setPointerCapture(e.pointerId);};
    handle.onpointermove=e=>{if(origin!==null)handle.style.setProperty('--lift',Math.max(-28,Math.min(0,(e.clientY-origin)*.35))+'px');};
    handle.onpointerup=e=>{const open=origin!==null&&origin-e.clientY>32;origin=null;handle.style.removeProperty('--lift');if(open)ctx.goto('Conversación');};
    handle.onpointercancel=()=>{origin=null;handle.style.removeProperty('--lift');};
    handle.onclick=()=>{if(main.isConnected)ctx.goto('Conversación');};
  }
  bind('batch-lights',lightMixer,main);
  bind('edit',beginPlanEdit,main);
  bind('enroll',ctx.startEnrollment,main);
  bind('files',()=>planFiles({plan,ctx,dialog,replace:async draft=>{await ctx.api('/home/plan','PUT',draft);await ctx.reload();}}),main);
  if(full && ctx.section?.startsWith('place-') && admin){
    const id=ctx.section.slice(6);
    selected=plan.placements.find(p=>p.entity_id===id)?.room_id||selected;
    history.replaceState(history.state,'','#Plano');beginPlanEdit();placeDevice(id);
  }
  if(full&&(editing||!perspective))main.querySelector('[data-model-panel]').dataset.redraw='yes';
  else await mount();
  if(main.isConnected&&!full&&ctx.section==='mochila'){
    history.replaceState(history.state,'','#Inicio');
    companionKit(ctx,dialog,{plan});
  }
  if(main.isConnected&&full&&ctx.section?.startsWith('fixture-')){
    const id=ctx.section.slice(8),e=planEntities().find(v=>v.entity_id===id);
    if(e){selected=plan.placements.find(p=>p.entity_id===id)?.room_id||selected;focusStudio(selected);inspector();openFixture(e);}
  }
  if(main.isConnected&&full&&ctx.section?.startsWith('room-')&&selected)inspectRoom(selected);
}
function openFixture(entity){
  const d=dialog(entity.name,planCard(entity));wirePlan();
  for(const b of d.querySelectorAll('[data-light]')){const action=b.onclick;b.onclick=e=>{d.close();action.call(b,e);};}
}
function inspectRoom(id){
  selected=id;selectedObject=null;focusStudio(id);if(!perspective||editing)drawPlan();else inspector();
  const picker=$('.room-tabs select');if(picker)picker.value=id;
  if(editing||!matchMedia('(max-width:760px)').matches)return;
  const room=plan.rooms.find(r=>r.id===id);
  if(!room)return;
  const items=planEntities().filter(e=>plan.placements.some(p=>p.entity_id===e.entity_id&&p.room_id===id));
  const d=dialog(room.name,'<div class="world-room-sheet">'+(items.length?(items.length>2||plan.placements.length>12?'<div class="room-device-list">'+items.map(e=>button(e.name,'inspect-'+e.entity_id)).join('')+'</div>':items.map(planCard).join('')):'<p>Esta estancia aún no tiene dispositivos colocados.</p>')+'</div>');
  wirePlan();
  for(const item of items)bind('inspect-'+item.entity_id,()=>openFixture(item),d);
  for(const b of d.querySelectorAll('[data-light]')){
    const send=b.onclick;b.onclick=event=>{d.close();send.call(b,event);};
  }
}
function openAgenda(){
  const d=dialog('Mi agenda','<form class="agenda-filters">'+field('Periodo', select('period',[['','Próximas citas'],['today','Hoy'],['tomorrow','Mañana'],['week','Esta semana'],['next_week','Próxima semana'],['date','Una fecha']],''))+'<label hidden data-exact-day>Fecha<input type="date" name="date"></label>'+field('Buscar en mis citas',input('query','','search','maxlength="80" placeholder="Nombre, lugar o asunto"'))+'<button class="primary">Consultar</button></form><div data-agenda-output aria-live="polite"></div>');
  const form=$('form',d), result=$('[data-agenda-output]',d);
  const period=form.elements.period, specific=form.elements.date;
  period.onchange=()=>{specific.parentElement.hidden=period.value!=='date';specific.required=period.value==='date';};
  let version=0;
  form.onsubmit=async event=>{
    event.preventDefault();
    const request=++version, query=form.elements.query.value.trim();
    const args=period.value==='date'?{date:specific.value}:period.value?{period:period.value}:{};
    if(query)args.query=query;
    result.textContent='Consultando tu calendario…';
    try{
      const data=await ctx.api('/me/agenda','POST',args);
      if(request!==version || !result.isConnected || !d.open)return;
      result.replaceChildren();
      if(!data.events?.length || data.state==='PARTIAL'){
        const message=document.createElement('p');message.textContent=data.text;result.append(message);
      }
      for(const item of data.events||[]){
        const row=document.createElement('article');
        const heading=document.createElement('strong');heading.textContent=item.title;
        const detail=document.createElement('p');
        const allDay=!item.start.includes('T');
        const start=new Date(allDay?item.start+'T12:00:00':item.start);
        const date=start.toLocaleDateString('es-ES',{weekday:'short',day:'numeric',month:'short'});
        const clock=value=>new Date(value).toLocaleTimeString('es-ES',{hour:'2-digit',minute:'2-digit'});
        detail.textContent=[date,allDay?'Todo el día':clock(item.start)+(item.end?' – '+clock(item.end):''),item.location].filter(Boolean).join(' · ');
        row.append(heading,detail);result.append(row);
      }
      if(data.state==='NEEDS_INPUT'){
        const link=document.createElement('button');link.textContent='Abrir Conexiones';
        link.onclick=()=>{d.close();ctx.goto('Conexiones');};result.append(link);
      }
    }catch(error){if(request===version)result.textContent=error.message;}
  };
  form.requestSubmit();
}
function lightMixer(){
  const lights=ctx.entities.filter(e=>e.class_==='light');
  const d=dialog('Control de luces','<form class="light-mixer">'+lights.map(e=>field(e.name+' · '+e.area,select(e.entity_id,[['','Conservar estado'],['on','Encender'],['off','Apagar']],''))).join('')+'<p role="status"></p><button class="primary">Aplicar cambios</button></form>');
  const form=$('form',d);
  form.onsubmit=async event=>{
    event.preventDefault();
    const changes=[...new FormData(form)].filter(([,action])=>action).map(([entity_id,action])=>({entity_id,action}));
    if(!changes.length){$('p',form).textContent='Elige al menos una luz.';return;}
    const submit=$('button',form);
    submit.disabled=true;
    try{
      const result=await ctx.api('/lights/batch','POST',{changes});
      d.close();
      if(result.state==='AWAITING_CONFIRMATION')ctx.showConfirmation(result);
      else {ctx.toast(result.text);await ctx.refreshHome();}
    }catch(error){$('p',form).textContent=error.message;}
    finally{submit.disabled=false;}
  };
}
function drawPlan(){
  const host=$('#house-canvas');if(!host)return;
  const yScale=10*depthMeters(plan)/meters(plan);
  if(!plan.rooms.some(r=>r.id===selected))selected=plan.rooms[0]?.id;
  const spatial=$('[data-model-panel]');
  const showing=perspective&&!editing;
  if(spatial)spatial.hidden=!showing;
  host.hidden=showing;
  const source=$('.model-source select');if(source)source.disabled=editing;
  if(showing && spatial && spatial.dataset.redraw==='yes'){
    spatial.dataset.redraw='';spatial.dispatchEvent(new Event('rebuild-house'));
  }
  host.classList.toggle('editing',editing);
  host.closest('.spatial-workspace')?.classList.toggle('many-rooms',plan.rooms.length>8||plan.placements.length>12);
  host.classList.toggle('perspective',perspective && !editing);
  for(const btn of $$('[data-angle]')){
    btn.disabled = editing;
    btn.setAttribute('aria-pressed', String((btn.dataset.angle==='volume') === (perspective && !editing)));
  }
  const entitiesById=new Map(planEntities().map(e=>[e.entity_id,e]));
  const tabs=$('.room-tabs');
  tabs.innerHTML=plan.rooms.map(room=>'<button type="button" data-focus-room="'+esc(room.id)+'" aria-pressed="'+(selected===room.id)+'">'+esc(room.name)+'</button>').join('');
  if(plan.rooms.length>8){
    tabs.innerHTML='<label>Estancia<select aria-label="Explorar estancia">'+plan.rooms.map(r=>option(r.id,r.name,selected)).join('')+'</select></label>';
    tabs.querySelector('select').onchange=e=>inspectRoom(e.target.value);
  }else for(const btn of $$('button',tabs)) btn.onclick=()=>inspectRoom(btn.dataset.focusRoom);

  const count=$('[data-room-count]');if(count)count.textContent=plan.rooms.length;
  const caption=$('.plan-caption span');if(caption)caption.textContent=editing?'Planta principal · borrador sin guardar':'Planta principal';
  const editButton=$('[data-do="edit"]');if(editButton)editButton.hidden=editing;
  host.innerHTML=(editing?'<div class="plan-editbar"><label class="studio-room-select">Estancia<select data-room-select>'+plan.rooms.map(r=>option(r.id,r.name,selected)).join('')+'</select></label><div class="plan-edit-tools">'+button('＋ Añadir','add-menu')+'<div hidden>'+button('Añadir estancia','add-room')+button('Ubicar dispositivo','place')+button('Medidas del terreno','terrain')+'</div>'+button('Construir y amueblar','build')+button('Acciones','object-actions')+button('Deshacer','undo-plan')+'</div><div class="plan-edit-save">'+button('Descartar cambios','discard-plan')+button('Guardar plano','save-plan',true)+'</div></div><div class="plan-edit-hint"><span>Cuadrícula de 1 m · Arrastra lo que quieras mover. Clic derecho o pulsación larga para ver sus acciones.</span><label class="check-row"><input type="checkbox" aria-label="Ajustar a cuadrícula" '+(snapToGrid?'checked':'')+'>Ajustar a cuadrícula</label></div>':'')+
  '<svg class="house-plan" viewBox="0 0 1000 '+(100*yScale)+'" role="group" aria-label="Plano de tu casa"><defs><pattern id="floor-grain" width="'+(10/meters(plan))+'" height="'+(10/meters(plan))+'" patternUnits="userSpaceOnUse"><path d="M0 '+(10/meters(plan))+'V0H'+(10/meters(plan))+'" fill="none" stroke="currentColor" stroke-width=".5"/></pattern></defs><rect class="plan-grid" width="1000" height="'+(100*yScale)+'" fill="url(#floor-grain)"/>'+plan.rooms.map(room=>{
    const x=room.x*10,y=room.y*yScale,w=room.width*10,h=room.height*yScale,placements=plan.placements.filter(p=>p.room_id===room.id);

    return '<g class="map-room '+(selected===room.id?'selected ':'')+'" data-tone="'+esc(room.color)+'" data-room="'+esc(room.id)+'" tabindex="0" role="button" aria-label="'+esc(room.name)+(editing?', mueve con las flechas':'')+'"><rect class="room-shadow" x="'+(x+4)+'" y="'+(y+8)+'" width="'+w+'" height="'+h+'" rx="8"/><rect class="room-floor" x="'+x+'" y="'+y+'" width="'+w+'" height="'+h+'" rx="8"/><rect class="floor-texture" fill="url(#floor-grain)" x="'+x+'" y="'+y+'" width="'+w+'" height="'+h+'" rx="8"/><path class="room-window" stroke="'+colors[room.color]+'" d="M'+(x+w*.25)+','+y+' h'+(w*.4)+'"/><text class="room-title" x="'+(x+18)+'" y="'+(y+30)+'">'+esc(room.name)+'</text><text class="room-count" x="'+(x+18)+'" y="'+(y+51)+'">'+placements.length+' dispositivos</text><g class="plan-footprints" pointer-events="'+(editing?'all':'none')+'" transform="translate('+x+' '+y+') scale('+(10/meters(plan))+')">'+footprints(room,...roomSize(plan,room))+'</g>'+placements.map(p=>{
      const e=entitiesById.get(p.entity_id);if(!e||(!editing&&activeMapOnly&&!deviceActive(e)))return '';const px=x+p.x*w/100,py=y+p.y*h/100;
      return '<g data-kind="'+esc(e.class_)+'" class="map-device '+(deviceActive(e)?'device-on':'')+'" data-map-entity="'+esc(e.entity_id)+'"><title>'+esc(e.name)+'</title><circle cx="'+px+'" cy="'+py+'" r="12"/><path class="pin-bearing" transform="rotate('+(p.angle||0)+' '+px+' '+py+')" d="M'+(px-3)+','+(py-9)+' l3,-5 3,5Z"/><text x="'+px+'" y="'+(py+6)+'" text-anchor="middle">'+markerSymbol(e.class_)+'</text></g>';
    }).join('')+(editing&&selected===room.id?'<rect class="resize-handle" x="'+(x+w-6)+'" y="'+(y+h-6)+'" width="12" height="12" rx="4" aria-hidden="true"/>':'')+'</g>';
  }).join('')+'</svg>'+(plan.rooms.length?'':'<div class="plan-empty"><h3>El plano está vacío</h3><p>'+ (ctx.me.role==='admin' ? (editing ? 'Añade una estancia y colócala en el plano.' : 'Abre Editar plano para dibujar la primera estancia.') : 'Las estancias aparecerán cuando un administrador las añada.') +'</p></div>');
  const drawing=host.querySelector('.house-plan');
  const dense=plan.rooms.length>8;
  const crowded=dense || plan.placements.length>12;
  const showPins=showMapPins??true;
  const legend=document.createElement('div');legend.className='plan-layer-switch';
  for(const [label,value,change] of [['Nombres',showRoomNames,()=>showRoomNames=!showRoomNames],['Dispositivos',showPins,()=>showMapPins=!showPins]]){
    const b=document.createElement('button');b.type='button';b.textContent=label;b.setAttribute('aria-pressed',String(value));b.onclick=()=>{change();drawPlan();};legend.append(b);
  }
  if(!editing){const toggle=document.createElement('button');toggle.type='button';toggle.textContent='Solo activos';toggle.setAttribute('aria-pressed',String(activeMapOnly));toggle.onclick=()=>{activeMapOnly=!activeMapOnly;drawPlan();};legend.append(toggle);}
  const natural=drawing.viewBox.baseVal, extent=[natural.width,natural.height];
  let camera=viewBox2D||[0,0,...extent];
  function frame(x,y,w,h){camera=[Math.min(extent[0]-w*.12,Math.max(-w*.88,x)),Math.min(extent[1]-h*.12,Math.max(-h*.88,y)),w,h];viewBox2D=camera;drawing.setAttribute('viewBox',camera.join(' '));}
  function zoom(k,anchor){
    const w=Math.min(extent[0],Math.max(extent[0]/6,camera[2]*k)),h=w*extent[1]/extent[0];
    const px=anchor?(anchor.x-camera[0])/camera[2]:.5,py=anchor?(anchor.y-camera[1])/camera[3]:.5;
    frame(camera[0]+(camera[2]-w)*px,camera[1]+(camera[3]-h)*py,w,h);
  }
  mapNavigation(drawing,{
    zoom:(factor,e)=>zoom(1/factor,new DOMPoint(e.clientX,e.clientY).matrixTransform(drawing.getScreenCTM().inverse())),
    start:()=>[...camera,drawing.getScreenCTM().a],
    move:([x,y,w,h,scale],dx,dy)=>frame(x-dx/scale,y-dy/scale,w,h)
  });
  host.onkeydown=e=>{
    if(editing&&!e.altKey&&e.key.toLowerCase()==='z'&&!e.shiftKey&&!e.target.matches('input,select,textarea')){
      e.preventDefault();host.querySelector('[data-do="undo-plan"]')?.click();
    }
  };
  if(editing){const room=plan.rooms.find(r=>r.id===selected);if(room){const dimensions=document.createElement('span');dimensions.className='room-size-readout';dimensions.textContent=roomSize(plan,room).map(measure).join(' × ')+' m';host.querySelector('.studio-room-select').append(dimensions);}}
  function reset(){frame(0,0,...extent);}
  for(const [text,title,fn] of [['−','Alejar planta',()=>zoom(1.28)],['+','Acercar planta',()=>zoom(1/1.28)],['⌂','Encuadrar planta',reset]]){
    const b=document.createElement('button');b.type='button';b.textContent=text;b.ariaLabel=title;b.onclick=fn;legend.append(b);
  }
  if(viewBox2D)frame(...camera);
  drawing.tabIndex=0;drawing.setAttribute('aria-label','Planta. Más y menos para acercar. Flechas para desplazar. Inicio para encuadrar.');
  drawing.addEventListener('keydown',e=>{if(e.target!==drawing)return;const moves={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]};
    if(moves[e.key]){const [x,y]=moves[e.key];frame(camera[0]+x*camera[2]*.13,camera[1]+y*camera[3]*.13,camera[2],camera[3]);}
    else if(['+','='].includes(e.key))zoom(1/1.28);else if(e.key==='-')zoom(1.28);else if(e.key==='Home')reset();else return;e.preventDefault();});
  drawing.onpointerdown=e=>{if((editing&&!e.altKey&&e.button!==1)||camera[2]>=extent[0])return;const old=[...camera],scale=drawing.getScreenCTM().a,sx=e.clientX,sy=e.clientY;let dragged=false;
    drawing.onpointermove=ev=>{if(!dragged&&Math.hypot(ev.clientX-sx,ev.clientY-sy)<5)return;dragged=true;drawing.setPointerCapture(ev.pointerId);frame(old[0]-(ev.clientX-sx)/scale,old[1]-(ev.clientY-sy)/scale,old[2],old[3]);};
    drawing.onpointerup=drawing.onpointercancel=()=>{drawing.onpointermove=drawing.onpointerup=drawing.onpointercancel=null;};
    if(editing)e.stopPropagation();};
  if(editing){const snap=host.querySelector('.plan-edit-hint .check-row');if(snap)legend.prepend(snap);}
  drawing.before(legend);
  drawing.classList.toggle('quiet-pins',!showPins);
  if(editing&&showPins&&crowded){
    const local=plan.placements.filter(p=>p.room_id===selected);
    const focus=local.some(p=>p.entity_id===pinDetail)?pinDetail:pinDetail==='all'?'all':'auto';
    if(local.length>4){
      const select=document.createElement('select');select.setAttribute('aria-label','Equipo visible en la estancia');
      select.add(new Option('Vista despejada','auto'));select.add(new Option('Todos los equipos','all'));
      for(const p of local)select.add(new Option(entitiesById.get(p.entity_id)?.name||p.entity_id,p.entity_id));
      select.value=focus;select.onchange=()=>{pinDetail=select.value;selectedObject=pinDetail.includes('.')?{room:selected,id:pinDetail}:null;drawPlan();};
      legend.prepend(select);
    }
    const summaryPins=local.filter(p=>entitiesById.get(p.entity_id)?.class_==='sensor').slice(0,2).map(p=>p.entity_id);
    for(const marker of drawing.querySelectorAll('[data-map-entity]')){
      const id=marker.dataset.mapEntity;
      if(marker.closest('[data-room]').dataset.room!==selected || (local.length>4 && focus!=='all' && id!==selectedObject?.id && (focus==='auto'?!summaryPins.includes(id):focus!==id)))marker.style.display='none';
    }
  }
  for(const g of drawing.querySelectorAll('.map-room')){
    const r=plan.rooms.find(r=>r.id===g.dataset.room),title=g.querySelector('.room-title');
    g.querySelector('.room-count').remove();
    if(dense){
      const compact=r.name.replace(/^Habitación de /,'').replace(/^Terraza de las habitaciones$/,'Terraza').replace(/ de Papá y Mamá$/,' padres').replace(/ de Aritz$/,' Aritz').replace(/ del salón$/,'');
      title.textContent=compact;const w=r.width*10;
      title.setAttribute('x',r.x*10+w/2);title.setAttribute('y',(r.y+r.height*.52)*yScale);
      title.style.fontSize=Math.min(15,Math.max(7,(w-7)/(compact.length*.59)))+'px';
      title.setAttribute('text-anchor','middle');
      g.querySelector('.room-window')?.remove();
    }
    title.classList.add('plan-room-label');title.setAttribute('pointer-events','none');title.style.display=showRoomNames?'':'none';
    g.append(title);
  }
  if(!editing && plan.rooms.length && host.closest('.control-board')){
    const x=Math.min(...plan.rooms.map(r=>r.x))*10, y=Math.min(...plan.rooms.map(r=>r.y))*yScale;
    const right=Math.max(...plan.rooms.map(r=>r.x+r.width))*10, bottom=Math.max(...plan.rooms.map(r=>r.y+r.height))*yScale;
    $('svg',host).setAttribute('viewBox',[x-30,y-30,right-x+60,bottom-y+60].join(' '));
  }
  if(!editing)for(const marker of host.querySelectorAll('[data-map-entity]')){
    const entity=entitiesById.get(marker.dataset.mapEntity);if(!entity)continue;
    marker.setAttribute('role','button');marker.setAttribute('tabindex','0');marker.setAttribute('aria-label',entity.name);
    marker.onclick=e=>{e.stopPropagation();openFixture(entity);};
    marker.onkeydown=e=>{if(['Enter',' '].includes(e.key)){e.preventDefault();e.stopPropagation();marker.dispatchEvent(new Event('click'));}};
  }
  host.querySelectorAll('[data-room]').forEach(g=>{
    g.onclick=()=>{selectedObject=null;if(!editing){inspectRoom(g.dataset.room);return;}selected=g.dataset.room;drawPlan();};
    g.onkeydown=e=>{
      if(['Enter',' '].includes(e.key)){e.preventDefault();if(!editing){inspectRoom(g.dataset.room);return;}selectedObject=null;selected=g.dataset.room;drawPlan();$('[data-room="'+selected+'"]').focus();}
      if(!editing||!e.key.startsWith('Arrow'))return;
      e.preventDefault();rememberPlan();const r=plan.rooms.find(r=>r.id===g.dataset.room),step=e.shiftKey?5:1;selected=r.id;
      if(e.altKey){r.width=Math.max(.5,Math.min(100-r.x,r.width+({ArrowLeft:-step,ArrowRight:step}[e.key]||0)));r.height=Math.max(.5,Math.min(100-r.y,r.height+({ArrowUp:-step,ArrowDown:step}[e.key]||0)));}
      else{r.x=Math.max(0,Math.min(100-r.width,r.x+({ArrowLeft:-step,ArrowRight:step}[e.key]||0)));r.y=Math.max(0,Math.min(100-r.height,r.y+({ArrowUp:-step,ArrowDown:step}[e.key]||0)));}
      drawPlan();$('[data-room="'+r.id+'"]').focus();
    };
  });
  host.onpointerdown=e=>{
    const group=e.target.closest('[data-room]');if(!editing||!group||e.button!==0||!e.isPrimary)return;selectedObject=null;
    e.preventDefault();selected=group.dataset.room;
    const room=plan.rooms.find(r=>r.id===selected),original={...room},resizing=e.target.classList.contains('resize-handle');
    const inverse=$('svg',host).getScreenCTM().inverse(),start=new DOMPoint(e.clientX,e.clientY).matrixTransform(inverse);
    let moved=false;
    const move=event=>{
      if(event.pointerId!==e.pointerId)return;
      const pos=new DOMPoint(event.clientX,event.clientY).matrixTransform(inverse),dx=(pos.x-start.x)/10,dy=(pos.y-start.y)/yScale;
      if(!moved&&Math.hypot(dx,dy)<.4)return;
      if(!moved){rememberPlan();moved=true;}
      if(resizing){room.width=planCoordinate(original.width+dx,.5,100-room.x,meters(plan));room.height=planCoordinate(original.height+dy,.5,100-room.y,depthMeters(plan));}
      else{room.x=planCoordinate(original.x+dx,0,100-room.width,meters(plan));room.y=planCoordinate(original.y+dy,0,100-room.height,depthMeters(plan));}
      drawPlan();
    };
    const finish=event=>{if(event.pointerId!==e.pointerId)return;if(event.type==='pointercancel'&&moved){Object.assign(room,original);planHistory.pop();moved=false;}window.removeEventListener('pointermove',move);window.removeEventListener('pointerup',finish);window.removeEventListener('pointercancel',finish);if(!moved)drawPlan();};
    window.addEventListener('pointermove',move);window.addEventListener('pointerup',finish);window.addEventListener('pointercancel',finish);
  };
  if(editing){
    const roomSelect=host.querySelector('[data-room-select]');
    roomSelect.onchange=()=>{selected=roomSelect.value;selectedObject=null;drawPlan();};
    bind('object-actions',()=>{
      const room=plan.rooms.find(r=>r.id===selected);if(!room)return;
      const part=selectedObject && [...drawing.querySelectorAll('[data-piece],[data-map-entity]')].find(el=>el.closest('[data-room]').dataset.room===room.id&&(el.dataset.piece||el.dataset.mapEntity)===selectedObject.id);
      if(part){part.dispatchEvent(new KeyboardEvent('keydown',{key:'ContextMenu'}));return;}
      objectMenu(host.querySelector('[data-do="object-actions"]'),null,room.name,[
        ['Editar estancia',()=>roomForm(room)],['Equipamiento de la estancia',()=>fixtureEditor(room)],['Vincular panel',()=>controlForm()]
      ]);
    },host);
    const openRoom=(rid,piece,device)=>{selected=rid;openBuilder(undefined,piece,device);};
    wirePlanObjects({svg:drawing,plan,selection:selectedObject,select(rid,id){selected=rid;selectedObject=id?{room:rid,id}:null;},remember:rememberPlan,redraw:drawPlan,edit:openRoom,entities:planEntities(),scaleY:yScale,snap:snapToGrid,notify:ctx.toast});
    for(const g of drawing.querySelectorAll('[data-room]'))g.oncontextmenu=e=>{
      e.preventDefault();selected=g.dataset.room;selectedObject=null;inspector();
      objectMenu(g,e,plan.rooms.find(r=>r.id===selected).name,[['Construir y amueblar',()=>openBuilder()],['Editar estancia',()=>roomForm(plan.rooms.find(r=>r.id===selected))]]);
    };
    bind('add-menu',()=>objectMenu(host.querySelector('[data-do="add-menu"]'),null,'Añadir al plano',[
      ['Añadir estancia',()=>host.querySelector('[data-do="add-room"]').click()],
      plan.rooms.length&&['Mueble o pared',()=>openBuilder(undefined,undefined,undefined,true)],
      plan.rooms.length&&['Dispositivo simulado',()=>fixtureEditor(plan.rooms.find(r=>r.id===selected))],
      plan.rooms.length&&['Ubicar dispositivo',()=>placeDevice()],
      ['Medidas del terreno',()=>host.querySelector('[data-do="terrain"]').click()]
    ]),host);
  }
  bind('add-room',()=>{
    let free={x:5,y:5};
    outer:for(let y=8;y<=62;y+=6){for(let x=5;x<=62;x+=6){if(!plan.rooms.some(r=>x<r.x+r.width&&x+28>r.x&&y<r.y+r.height&&y+30>r.y)){free={x,y};break outer;}}}
    roomForm({id:'room_'+crypto.randomUUID().slice(0,8),name:'',...free,width:28,height:30,color:'mint'});
  },host);
  bind('place',()=>placeDevice(),host);
  bind('build',()=>openBuilder(),host);
  bind('terrain',()=>{
    const d=dialog('Medidas del terreno','<form>'+field('Tipo de vivienda',select('dwelling',[['apartment','Piso'],['house','Casa']],plan.dwelling||'house'))+field('Ancho del terreno (m)',input('width',plan.width_m||20,'number','min="5" max="100" step="any" required'))+field('Fondo del terreno (m)',input('depth',round(depthMeters(plan)*100),'number','min="1" max="100" step="any" required'))+'<p>Al calibrar un plano antiguo cambian las medidas de las estancias. Las piezas conservan sus dimensiones.</p><button class="primary">Aplicar escala</button></form>');
    $('form',d).onsubmit=e=>{e.preventDefault();rememberPlan();plan.dwelling=e.target.elements.dwelling.value;plan.width_m=Number(e.target.elements.width.value);plan.depth_m=Number(e.target.elements.depth.value);d.close();drawPlan();};
  },host);
  bind('undo-plan',()=>{if(planHistory.length){plan=planHistory.pop();if(!plan.rooms.some(r=>r.id===selected))selected=plan.rooms[0]?.id;drawPlan();}},host);
  const undo=$('[data-do="undo-plan"]',host);if(undo)undo.disabled=!planHistory.length;
  const snap=$('[aria-label="Ajustar a cuadrícula"]',host);if(snap)snap.onchange=()=>{snapToGrid=snap.checked;};
  bind('save-plan',async()=>{const result=await ctx.api('/home/plan','PUT',plan);plan=result;[simState,ctx.entities]=await Promise.all([ctx.api('/home/simulation'),ctx.api('/entities')]);suggestedLayout=false;savedPlan=clonePlan(plan);planHistory=[];editing=false;const spatial=$('[data-model-panel]');if(spatial)spatial.dataset.redraw='yes';drawPlan();ctx.toast('Plano guardado.');},host);
  bind('discard-plan',()=>{plan=clonePlan(savedPlan);editing=false;planHistory=[];drawPlan();ctx.toast('Cambios del plano descartados.');},host);
  inspector();
}
function inspector(){
  const host=$('#room-inspector');if(!host)return;const r=plan.rooms.find(r=>r.id===selected);
  if(!r){
    host.innerHTML='<h2>Tu primera estancia</h2><p>Guarda la distribución de tu casa para verla en la maqueta.</p>'+
      (ctx.me.role==='admin'?button('Dibujar una estancia','first-room')+button('Importar plano editable','first-file'):'');
    bind('first-room',()=>{if(!editing)beginPlanEdit();$('[data-do="add-room"]')?.click();},host);
    bind('first-file',()=>$('[data-do="files"]')?.click(),host);
    return;
  }
  $$('[data-room]').forEach(g=>g.classList.toggle('selected',g.dataset.room===selected));
  $$('[data-focus-room]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.focusRoom===selected)));
  const entities=planEntities();
  const items=plan.placements.filter(p=>p.room_id===r.id).map(p=>entities.find(e=>e.entity_id===p.entity_id)).filter(Boolean);
  host.innerHTML='<div class="inspector-heading"><span class="room-dot"></span><h2>'+esc(r.name)+'</h2></div>'+(items.length?(items.length>2||plan.placements.length>12?'<div class="room-device-list">'+items.map(e=>button(e.name,'inspect-'+e.entity_id)).join('')+'</div>':items.map(planCard).join('')):'<p class="muted">Ubica un dispositivo aquí desde Editar plano.</p>')+(editing?'<div class="room-edit-summary"><span>'+roomSize(plan,r).map(measure).join(' × ')+' m</span><small>Flechas: mover · Alt + flechas: tamaño</small></div>'+button('Editar estancia','room-settings')+button('Equipamiento de la estancia','fixtures')+button('Ubicar dispositivo','room-place')+button('Vincular panel','link-control'):'');if(!editing && ctx.me.role==='admin'){
    host.insertAdjacentHTML('beforeend',button('Añadir simulado aquí','room-enroll'));
    bind('room-enroll',()=>ctx.startEnrollment(r.name),host);
  }
  for(const item of items)bind('inspect-'+item.entity_id,()=>openFixture(item),host);
  bind('link-control',()=>controlForm(),host);
  for(const item of items.filter(i=>i.url))bind('change-'+item.entity_id,()=>controlForm(item),host);
  wirePlan();bind('fixtures',()=>fixtureEditor(r),host);bind('room-settings',()=>roomForm(r),host);bind('room-place',()=>placeDevice(),host);
}
function dialog(title,html){
  const d=ctx.dialog;d.innerHTML='<div class="dialog-heading"><h2 id="wizard-title">'+esc(title)+'</h2>'+button('×','close')+'</div>'+html;if(!d.open)d.showModal();bind('close',()=>d.close(),d);return d;
}
function fixtureEditor(room){
  const fixtures=plan.fixtures||=[], local=fixtures.filter(f=>plan.placements.some(p=>p.room_id===room.id&&p.entity_id===f.entity_id));
  const kinds=[['light','Luz'],['cover','Persiana móvil'],['sensor','Temperatura'],['tv','Televisor'],['speaker','Altavoz']];
  const d=dialog('Equipamiento · '+room.name,'<form>'+field('Elemento',select('id',[['','Añadir dispositivo'],...local.map(f=>[f.entity_id,f.name])],''))+field('Nombre',input('name','','text','required maxlength="60"'))+field('Tipo',select('kind',kinds,'light'))+field('Vincular módulo',select('link',[['','Pendiente de vincular']],''))+field('Panel de control (opcional)',input('url','','url','placeholder="https://…"'))+'<button class="primary">Aplicar al plano</button><button type="button" data-retire hidden>Quitar equipamiento</button></form>');
  const form=d.querySelector('form'), fields=form.elements, remove=form.querySelector('[data-retire]');
  const chosen=()=>fixtures.find(f=>f.entity_id===fields.id.value);
  function links(){const curr=chosen();fields.link.replaceChildren(new Option('Simular en el plano',''));for(const e of ctx.entities.filter(e=>!e.fixture_id&&e.class_===fields.kind.value&&!fixtures.some(f=>f!==curr&&f.linked_id===e.entity_id)))fields.link.add(new Option(e.name+' · '+e.area,e.entity_id));fields.link.value=curr?.linked_id||'';}
  fields.kind.onchange=links;fields.id.onchange=()=>{const f=chosen();fields.name.value=f?.name||'';fields.kind.value=f?.kind||'light';fields.url.value=f?.panel_url||'';remove.hidden=!f;links();};links();
  form.onsubmit=e=>{e.preventDefault();const addr=fields.url.value.trim();if(addr&&!/^https?:\/\//i.test(addr)){fields.url.setCustomValidity('Usa una dirección HTTP o HTTPS.');fields.url.reportValidity();return;}rememberPlan();const current=chosen(),f=current||{entity_id:'fixture.'+crypto.randomUUID().replaceAll('-','')};Object.assign(f,{simulate:!fields.link.value&&!addr,kind:fields.kind.value,name:fields.name.value.trim(),linked_id:fields.link.value||null,panel_url:addr||null});if(!current){(plan.fixtures??=[]).push(f);plan.placements.push({entity_id:f.entity_id,room_id:room.id,x:50,y:50});}d.close();drawPlan();};fields.url.oninput=()=>fields.url.setCustomValidity('');
  remove.onclick=()=>{const f=chosen();if(!f)return;rememberPlan();plan.fixtures=fixtures.filter(i=>i!==f);plan.placements=plan.placements.filter(p=>p.entity_id!==f.entity_id);d.close();drawPlan();};
}
function roomForm(r){
  const exists=plan.rooms.some(item=>item.id===r.id);
  const d=dialog(exists?'Editar estancia':'Nueva estancia','<p class="setting-note">Mide la estancia de pared a pared. La planta y la maqueta 3D usan las mismas medidas.</p><div class="room-presets" aria-label="Nombres de estancia">'+['Salón','Dormitorio','Cocina','Baño','Despacho'].map(name=>'<button type="button" data-room-name="'+name+'">'+name+'</button>').join('')+'</div><form>'+field('Nombre de la estancia',input('name',r.name,'text','required maxlength="50" placeholder="Salón"'))+'<div class="form-grid">'+field('Ancho (m)',input('width',roomSize(plan,r)[0],'number','min="0.1" max="'+(plan.width_m||20)+'" step="any" required'))+field('Fondo (m)',input('height',roomSize(plan,r)[1],'number','min="0.1" max="'+round(depthMeters(plan)*100)+'" step="any" required'))+field('Altura de paredes (m)',input('ceiling',r.ceiling_m||2.6,'number','min="0.5" max="10" step="any" required'))+'</div>'+field('Color',select('color',[['mint','Menta'],['amber','Ámbar'],['blue','Azul'],['rose','Rosa']],r.color))+check('perimeter','Paredes de contorno',{perimeter:r.perimeter!==false})+'<button class="primary">Guardar estancia</button>'+(exists?button('Retirar del plano','remove'):'')+'</form>');
  for(const k of ['width','height','ceiling']){
    const el=d.querySelector('input[name="'+k+'"]'),step=k==='ceiling'?.05:.1;
    const pair=document.createElement('span');pair.className='measure-stepper';el.after(pair);
    for(const delta of [-step,step]){const b=document.createElement('button');b.type='button';b.textContent=(delta>0?'+':'−')+Math.round(step*100)+' cm';b.setAttribute('aria-label',(delta>0?'Aumentar ':'Reducir ')+el.getAttribute('aria-label'));b.onclick=()=>{el.value=round(Math.min(Number(el.max),Math.max(Number(el.min),(Number(el.value)||0)+delta)));};pair.append(b);}
  }
  $$('[data-room-name]',d).forEach(control=>control.onclick=()=>{$('input[name="name"]',d).value=control.dataset.roomName;});
  $('form',d).onsubmit=e=>{e.preventDefault();const v=Object.fromEntries(new FormData(e.target));rememberPlan();Object.assign(r,{name:v.name,width:round(Number(v.width)/meters(plan)),height:round(Number(v.height)/depthMeters(plan)),ceiling_m:Number(v.ceiling),perimeter:!!v.perimeter,color:v.color});r.x=Math.min(r.x,100-r.width);r.y=Math.min(r.y,100-r.height);if(!exists)plan.rooms.push(r);selected=r.id;d.close();drawPlan();};
  bind('remove',()=>{rememberPlan();plan.rooms=plan.rooms.filter(item=>item.id!==r.id);const removedPins=new Set(plan.placements.filter(p=>p.room_id===r.id).map(p=>p.entity_id));plan.fixtures=(plan.fixtures||[]).filter(f=>!removedPins.has(f.entity_id));plan.placements=plan.placements.filter(p=>p.room_id!==r.id);plan.controls=(plan.controls||[]).filter(c=>plan.placements.some(p=>p.entity_id===c.entity_id));selected=plan.rooms[0]?.id;d.close();drawPlan();},d);
}
function controlForm(current){
  const d=dialog(current?'Editar control':'Vincular panel','<form>'+field('Nombre',input('name',current?.name||'','text','required maxlength="60"'))+field('Tipo de dispositivo',select('kind',Object.entries(panelKinds),current?.kind||'cover'))+
    field('Dirección del panel',input('url',current?.url||'','url','required placeholder="http://dispositivo.local/" maxlength="2048"'))+
    '<p>Se abrirá el panel del dispositivo en otra pestaña. Usa un enlace sin claves que puedas compartir con los miembros de casa.</p><p role="status"></p><button class="primary">Aplicar al plano</button>'+(current?button('Desvincular panel','unlink'):'')+'</form>');
  const form=$('form',d);
  form.onsubmit=event=>{
    event.preventDefault();
    const values=Object.fromEntries(new FormData(form));
    let url;try{url=new URL(values.url);}catch{}
    if(!url||!['http:','https:'].includes(url.protocol)||url.username||url.password){form.querySelector('[role=status]').textContent='Introduce una dirección HTTP o HTTPS sin credenciales.';return;}
    rememberPlan();
    const entity_id=current?.entity_id||'panel.'+Array.from(crypto.getRandomValues(new Uint8Array(10)),v=>v.toString(16).padStart(2,'0')).join('');
    plan.controls=(plan.controls||[]).filter(c=>c.entity_id!==entity_id);
    plan.controls.push({entity_id,name:values.name,kind:values.kind,url:url.href});
    if(!current)plan.placements.push({entity_id,room_id:selected,x:50,y:50});
    d.close();drawPlan();
  };
  if(current)bind('unlink',()=>{rememberPlan();plan.controls=plan.controls.filter(c=>c.entity_id!==current.entity_id);plan.placements=plan.placements.filter(p=>p.entity_id!==current.entity_id);d.close();drawPlan();},d);
}
function openBuilder(device,initialPiece,selectedDevice,openCatalog=false){
  if(!initialPiece && !device && !selectedDevice && !openCatalog && selectedObject?.room===selected){if(selectedObject.id.includes('.'))selectedDevice=selectedObject.id;else initialPiece=selectedObject.id;}
  const room=plan.rooms.find(r=>r.id===selected);
  if(!room){ctx.toast('Añade una estancia para empezar.');return;}
  roomBuilder({room,plan,entities:planEntities(),dialog,esc,remember:rememberPlan,refresh:drawPlan,initialDevice:device,initialPiece,selectedDevice,openCatalog,createDevice:()=>fixtureEditor(room)});
}
function placeDevice(initial){
  if(!plan.rooms.length){ctx.toast('Crea una estancia primero.');return;}
  const entities=planEntities();
  if(!entities.length){ctx.toast('Añade un módulo o vincula un panel primero.');return;}
  const d=dialog('Ubicar dispositivo','<form>'+field('Dispositivo',select('entity_id',entities.map(e=>[e.entity_id,e.name]),initial||entities[0].entity_id))+field('Estancia',select('room_id',plan.rooms.map(r=>[r.id,r.name]),selected))+'<button class="primary">Elegir punto en la estancia</button></form>');
  $('form',d).onsubmit=e=>{e.preventDefault();selected=e.target.elements.room_id.value;openBuilder(e.target.elements.entity_id.value);};
}

function scopeBadge(scope) {
  return '<span class="scope-badge" data-scope="'+scope+'">'+(scope==='personal'?'Personal':'Para toda la casa')+'</span>';
}

const accentNames={mint:'Menta',amber:'Ámbar',blue:'Azul',rose:'Rosa'};

function personalPanel(personal) {
  const {role,username}=ctx.me;
  return `<form id="personal-form" class="settings-block scope-panel">
    <div class="scope-head"><div><h2>Apariencia y respuestas</h2></div>${scopeBadge('personal')}</div>
    <p>Tus cambios se guardan en la cuenta <strong>${esc(username)}</strong>.</p>
    <div class="form-grid">
      ${field('Apariencia',select('theme',[['dark','Noche'],['light','Día'],['system','Como mi dispositivo']],personal.theme))}
      ${field('Acento',select('accent',Object.entries(accentNames),personal.accent))}
      ${field('Detalle de las respuestas',select('briefing',[['brief','Al grano'],['standard','Equilibrado'],['detailed','Con contexto']],personal.briefing))}
    </div>
    <div class="choice-strip" aria-label="Colores de acento">
      ${Object.entries(accentNames).map(([key,name])=>`<button type="button" class="swatch" data-accent-choice="${key}" aria-label="${name}" aria-pressed="${personal.accent===key}"></button>`).join('')}
    </div>
    ${check('motion','Animaciones de la interfaz',personal)}
    ${role!=='guest'?check('calendar_voice','Permitir que la voz física autorizada lea mi agenda',personal):''}
    ${role!=='guest'?'<p class="setting-note">El altavoz físico puede oírse en la habitación. El chat del navegador usa tu sesión web; no activa el micrófono físico.</p>':''}
    <div class="settings-save"><button class="primary">Guardar mis ajustes</button><span id="personal-status" role="status"></span></div>
  </form>`;
}

function paintMicrophonePrivacy(status){
  if(!status.enabled)return;
  const control=document.querySelector('[data-do="mute"]');
  if(control)control.textContent=status.muted?'Habilitar micrófono de la Raspberry':'Silenciar micrófono de la Raspberry';
  const listen=document.querySelector('[data-do="listen"]');
  if(listen)listen.disabled=status.muted;
  const continuous=document.querySelector('[data-do="continuous"]');
  if(continuous){
    continuous.disabled=status.muted;
    continuous.textContent=status.continuous?'Desactivar escucha continua':'Activar escucha continua';
  }
}

async function settings(main){
  const admin=ctx.me.role==='admin';
  const [personal,audio,catalog,profiles,privacy]=await Promise.all([
    ctx.api('/me/preferences'),
    admin?ctx.api('/voice/devices'):null,
    admin?ctx.api('/voice/catalog'):null,
    admin?ctx.api('/models/profiles'):null,
    ctx.api('/voice/mute'),
  ]);
  const devices=direction=>[['','Usar la selección del sistema']].concat(
    audio.devices.filter(d=>d[direction+'_channels']>0).map(d=>[String(d.index),d.name+' · '+d.index])
  );
  const tabs=[['profile','Mi perfil','Identidad y apariencia']];
  if(admin)tabs.push(['home','Casa e Internet','Ubicación y fuentes'],['audio','Voz y audio','Micrófono y altavoz'],['people','Personas y Telegram','Accesos e invitaciones']);
  main.innerHTML=`<header class="view-hero workshop-heading"><div><h1>Ajustes</h1></div>${button('Mis conexiones','connections')}</header>
    <div class="workshop" data-station="profile">
      <nav class="workshop-bench" aria-label="Secciones de ajustes" data-stations="${tabs.length}">
        ${tabs.map(([id,label,detail],i)=>`<button type="button" data-settings-tab="${id}" aria-label="${label}" aria-controls="settings-${id}" aria-pressed="${i===0}"><span class="bench-label"><i aria-hidden="true"></i><span><strong>${label}</strong><small>${detail}</small></span></span></button>`).join('')}
      </nav>
      <div class="settings-content">
        <div id="settings-profile" data-settings-panel="profile">${profilePanel(ctx.me,esc)}${personalPanel(personal)}</div>
        ${admin?`<form id="preferences-form">
          <fieldset disabled id="settings-home" data-settings-panel="home" class="settings-block scope-panel" hidden>
            <div class="scope-head"><div><p class="eyebrow">Ubicación y fuentes</p><h2>Casa e Internet</h2></div>${scopeBadge('shared')}</div>
            <div class="form-grid">
              ${field('Nombre de tu casa',input('home_name',prefs.home_name,'text','required maxlength="50"'))}
              ${field('Ciudad',input('city',prefs.city,'text','maxlength="70" placeholder="Tu localidad"'))}
              ${field('Latitud',input('latitude',prefs.latitude??'','number','min="-90" max="90" step="any"'))}
              ${field('Longitud',input('longitude',prefs.longitude??'','number','min="-180" max="180" step="any"'))}
              ${field('Proveedor del tiempo',select('weather_provider',[['google','Google Weather'],['open_meteo','Open-Meteo · sin clave']],prefs.weather_provider || 'google'))}
              ${field('Medio de noticias',select('news_source',[['bbc','BBC Mundo'],['elpais','El País']],prefs.news_source))}
            </div>
            <div class="button-row">${button('Usar mi ubicación','location')}<small id="location-status" role="status">Introduce las coordenadas o usa tu ubicación. Open-Meteo funciona sin clave.</small></div>
            ${check('internet_enabled','Permitir consultas a Internet')}
            <div class="settings-save"><button class="primary">Guardar ajustes de la casa</button><span data-shared-status role="status"></span></div>
          </fieldset>
          <fieldset disabled id="settings-audio" data-settings-panel="audio" class="settings-block scope-panel" hidden>
            <div class="scope-head"><div><p class="eyebrow">Asistente y altavoz</p><h2>Voz y audio</h2></div>${scopeBadge('shared')}</div>
            <p>El chat usa el micrófono y el altavoz del dispositivo donde abres el navegador (HTTPS o localhost). Estos ajustes y pruebas controlan los periféricos físicos de la Raspberry; la voz local seleccionada se utiliza también para generar el audio del navegador.</p>
            <div class="form-grid">
              ${field('Idioma de reconocimiento',select('language',[['es','Español'],['en','English']],prefs.language))}
              ${field('Voz',select('voice',catalog.voices.filter(v=>v.installed&&v.language===prefs.language).map(v=>[v.id,v.name]),prefs.voice))}
              ${field('Reconocimiento de voz',select('stt_engine',[['canary','Recomendado · Canary local'],['whisper','Alternativa · Whisper local']],prefs.stt_engine))}
              ${field('Micrófono de la Raspberry',select('input_device',devices('input'),prefs.input_device??''))}
              ${field('Salida de audio de la Raspberry',select('output_device',devices('output'),prefs.output_device??''))}
              ${field('Velocidad de la voz',input('speed',prefs.speed,'range','min=".7" max="1.4" step=".05"'))}
              ${field('Volumen de Raspi',input('volume',prefs.volume,'range','min="0" max="1" step=".05"'))}
            </div>
            <p class="setting-note">Canary es el reconocimiento recomendado en Raspberry Pi. Whisper queda como alternativa. El texto entendido aparece junto a la respuesta.</p>
            ${check('prepare_on_start','Preparar modelos al arrancar para responder antes')}
            <p class="setting-note">La preparación usa RAM, mantiene los modelos cargados y no abre el micrófono ni reproduce sonido.</p>
            ${check('progress_voice','Avisar por voz cuando una petición tarda')}
            <div class="button-row">${button('Preparar ahora','prepare')}${button('Probar voz','preview')}${button('Probar micrófono de Raspberry','listen',true)}${button(privacy.enabled&&privacy.muted?'Quitar silencio':'Silenciar Raspberry','mute')}</div>
            <p id="audio-result" class="voice-feedback" role="status">${esc(catalog.error||'')}</p>
            <div class="voice-gallery" aria-label="Voces naturales">
              ${catalog.voices.filter(v=>v.installed).map(v=>`<button type="button" class="voice-choice" data-voice-card="${v.id}" aria-pressed="${prefs.voice===v.id}">
                <svg viewBox="0 0 80 80" aria-hidden="true" fill="none">
                  <circle cx="40" cy="40" r="36" fill="currentColor" opacity=".1"/>
                  <circle cx="40" cy="29" r="11" stroke="currentColor" stroke-width="1.6"/>
                  <path d="M20 61c1-20 39-20 40 0M24 64h32" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>
                  <path d="M14 23v10m52-10v10M9 26v4m62-4v4" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>
                </svg>
                <strong>${esc(v.name.split(' · ')[0])}</strong><small>${esc(v.name.split(' · ').slice(1).join(' · '))}</small><span>Escuchar ↗</span>
              </button>`).join('')}
            </div>
            <div class="continuous-panel"><div><h3>«Oye Raspi», «Hey Raspi»</h3><p>La escucha local se pausa mientras Raspi responde. Di el nombre y espera a «Te escucho».</p><small>Activación experimental con ruido y distintas voces.</small></div>${privacy.enabled?'':button(catalog.continuous?'Desactivar escucha continua':'Activar escucha continua','continuous',!catalog.continuous)}</div>
            <details class="bluetooth-guide">
              <summary>Emparejar un altavoz Bluetooth con la Raspberry</summary>
              <ol class="bluetooth-guide-steps">
                <li>
                  <h3>Abre Bluetooth en la Pi</h3>
                  <p>Pon el altavoz en modo de emparejamiento. En tu sesión SSH, escribe:</p>
                  <pre><code>bluetoothctl</code></pre>
                </li>
                <li>
                  <h3>Busca el altavoz</h3>
                  <p>Dentro de <code>bluetoothctl</code>, ejecuta una línea cada vez.</p>
                  <pre><code>power on
agent on
default-agent
scan on</code></pre>
                  <p>Espera a que aparezca el nombre del altavoz y copia su dirección, por ejemplo <code>AA:BB:CC:DD:EE:FF</code>. Sustituye <code>MAC_DEL_ALTAVOZ</code> por esa dirección en los comandos siguientes.</p>
                </li>
                <li>
                  <h3>Empareja y comprueba la conexión</h3>
                  <p>Para un altavoz nuevo, ejecuta este comando. Si ya está emparejado, pasa a la comprobación.</p>
                  <pre><code>pair MAC_DEL_ALTAVOZ</code></pre>
                  <p>Consulta el estado de la conexión.</p>
                  <pre><code>info MAC_DEL_ALTAVOZ</code></pre>
                  <ul class="bluetooth-guide-checks">
                    <li>Si aparece <code>Trusted: no</code>, ejecuta <code>trust MAC_DEL_ALTAVOZ</code>.</li>
                    <li>Si aparece <code>Connected: no</code>, ejecuta <code>connect MAC_DEL_ALTAVOZ</code>.</li>
                  </ul>
                  <p>Cuando <code>info</code> muestre <code>Connected: yes</code>, detén la búsqueda y sal.</p>
                  <pre><code>scan off
quit</code></pre>
                </li>
                <li>
                  <h3>Elige la salida de audio</h3>
                  <p>De vuelta en la terminal SSH, busca el altavoz en <strong>Audio → Sinks</strong>.</p>
                  <pre><code>wpctl status</code></pre>
                  <p>Sustituye <code>ID_DE_SALIDA</code> por el número que sale junto al altavoz.</p>
                  <pre><code>wpctl set-default ID_DE_SALIDA</code></pre>
                </li>
                <li>
                  <h3>Prueba el sonido en Raspi</h3>
                  <p>En <strong>Salida de audio de la Raspberry</strong>, elige <strong>Usar la selección del sistema</strong>. Guarda y pulsa <strong>Probar voz</strong>.</p>
                </li>
              </ol>
            </details>
            ${profiles.items.length?`<div class="profile-line">${field('Perfil de rendimiento',select('model-profile',profiles.items.map(p=>[p.id,p.name]),profiles.selected))}${button('Aplicar perfil','apply-profile')}</div><p class="setting-note">Cambia el modelo local y sus ajustes de ejecución. El micrófono y el altavoz se eligen por separado.</p>`:''}
            <div class="settings-save"><button class="primary">Guardar voz y audio</button><span data-shared-status role="status"></span></div>
          </fieldset>
        </form>
        <div id="settings-people" data-settings-panel="people" hidden>
          <section class="settings-block scope-panel">
            <div class="scope-head"><div><p class="eyebrow">Accesos</p><h2>Personas</h2></div>${scopeBadge('shared')}</div>
            <p>Una cuenta por persona: sus playlists, calendario y apariencia se guardan por separado.</p>
            <div class="role-explainer"><article><strong>Miembro</strong><p>Puede conversar, controlar dispositivos permitidos y conectar sus cuentas.</p></article><article><strong>Invitado</strong><p>Acceso limitado para consultar. No puede abrir el micrófono ni gestionar la casa.</p></article></div>
            <p class="setting-note">Tú eres administrador: gestionas las personas, las conexiones compartidas y el audio de Raspi. Comparte el código con quien quieras invitar.</p>
            ${invitationPanel()}
            <details class="manual-account"><summary>Crear una cuenta manualmente</summary>
            <form id="person-form"><div class="form-grid">
              ${field('Usuario',input('username','','text','required pattern="[a-z][a-z0-9_]{2,31}" autocomplete="off" placeholder="Por ejemplo: amaia"'))}
              ${field('Contraseña inicial',input('password','','password','required minlength="12" autocomplete="new-password"'))}
              ${field('Rol',select('role',[['member','Miembro'],['guest','Invitado']],'member'))}
            </div><p class="setting-note">Usuario: de 3 a 32 caracteres, empieza por una letra minúscula; admite números y _. Contraseña: al menos 12 caracteres. Las cuentas nuevas no son administradoras.</p><button>Añadir persona</button><p id="person-status" role="status"></p></form></details>
          </section>
          <section class="settings-block scope-panel">
            <div class="scope-head"><div><p class="eyebrow">Canal opcional</p><h2>Telegram, paso a paso</h2></div>${scopeBadge('shared')} </div>
            <p>Habla con tu bot desde Telegram usando los permisos de tu cuenta de Raspi. Empieza con un chat privado; no hace falta abrir puertos.</p>
            <ol class="setup-steps">
              <li><strong>Crea tu bot.</strong><p>En Telegram abre <a href="https://t.me/BotFather" target="_blank" rel="noreferrer">@BotFather</a>, elige el oficial y envía <code>/newbot</code>. Elige un nombre y un usuario terminado en <code>bot</code>. Copia el token en el campo protegido de abajo.</p></li>
              <li><strong>Identifica quién puede hablarle.</strong><p>Abre tu bot y pulsa Iniciar. Necesitas tu identificador numérico y el del chat; un nombre como @aritz no sirve.</p><details><summary>¿Cómo obtengo los identificadores?</summary><p>Con el sondeo del bot detenido, consulta <code>getUpdates</code> mediante una herramienta HTTP local: <code>https://api.telegram.org/bot&lt;TOKEN&gt;/getUpdates</code>. Sustituye &lt;TOKEN&gt; solo en esa herramienta; no uses una web de terceros ni compartas la dirección.</p><p>Busca <code>message.from.id</code> (tu usuario) y <code>message.chat.id</code> (el chat). En privado suelen coincidir. Si el resultado está vacío, envía un mensaje nuevo a tu bot y vuelve a consultar. Cierra esa consulta antes de activar Raspi: solo puede haber un sondeo por token.</p></details></li>
              <li><strong>Guarda y prueba.</strong><p>Introduce ambos números, guarda y reinicia Raspi. Envía <code>/ayuda</code> y <code>/estado</code> a tu bot. Solo se aceptan los usuarios vinculados y el chat autorizado.</p></li>
            </ol>
            <form id="telegram-form">
              ${field('Token del bot',input('token','','password','required autocomplete="off"'))}
              <div class="form-grid">
                ${field('Tu identificador de Telegram',input('user_id','','text','required inputmode="numeric"'))}
                ${field('Identificador del chat permitido',input('chat_id','','text','required inputmode="numeric"'))}
              </div><p class="setting-note">Este usuario de Telegram quedará vinculado a tu cuenta actual: <strong>${esc(ctx.me.username)}</strong>. Guardar sustituye el chat permitido; no añade una lista de chats.</p><button>Guardar Telegram</button><p id="telegram-status" role="status"></p>
            </form>
            <details class="settings-help"><summary>Usarlo en un grupo</summary><p>En @BotFather envía <code>/setprivacy</code>, elige el bot y activa <code>Enable</code>. Añádelo al grupo como miembro. Envía <code>/estado@NombreDeTuBot</code> y obtén el <code>message.chat.id</code> del grupo por el mismo método. Conserva su signo negativo. Las confirmaciones sensibles se hacen por privado.</p></details>
            <details class="settings-help"><summary>Privacidad y cambio de token</summary><p>Telegram necesita Internet y los chats con bots no tienen cifrado de extremo a extremo. No envíes datos sensibles. Raspi guarda el token cifrado y nunca vuelve a mostrarlo completo. Configúralo desde el propio portátil: esta conexión HTTP no cifra el trayecto por la red.</p><p>Si se filtra, envía <code>/revoke</code> a @BotFather, reemplázalo aquí y reinicia Raspi. Borrar un mensaje con el token no lo revoca.</p></details>
          </section>
        </div>`:''}
      </div>
    </div>`;

  $$('[data-settings-tab]',main).forEach(tab=>tab.onclick=()=>{
    $$('[data-settings-tab]',main).forEach(item=>item.setAttribute('aria-pressed',item===tab));
    $('.workshop',main).dataset.station=tab.dataset.settingsTab;
    history.replaceState(history.state,'','#Ajustes/'+tab.dataset.settingsTab);
    $$('[data-settings-panel]',main).forEach(panel=>{
      panel.hidden=panel.dataset.settingsPanel!==tab.dataset.settingsTab;
      if(panel instanceof HTMLFieldSetElement)panel.disabled=panel.hidden;
    });
  });
  if (['home','audio','people'].includes(ctx.section)) {
    main.querySelector('[data-settings-tab="'+ctx.section+'"]')?.click();
  }
  bind('connections',()=>ctx.goto('Conexiones'),main);

  settingControls(main,ctx);
  bindProfile(main,ctx);
  if(admin)bindInvitation(main,ctx);
  const own=$('#personal-form',main);
  const draft=()=>({
    ...Object.fromEntries(new FormData(own)),
    motion:own.elements.motion.checked,
    calendar_voice:own.elements.calendar_voice?.checked??false,
  });
  const preview=()=>{
    appearance(draft());
    $$('[data-accent-choice]',own).forEach(swatch=>
      swatch.setAttribute('aria-pressed',swatch.dataset.accentChoice===own.elements.accent.value));
  };
  own.onchange=preview;
  $$('[data-accent-choice]',own).forEach(swatch=>swatch.onclick=()=>{
    own.elements.accent.value=swatch.dataset.accentChoice;
    preview();
  });
  own.onsubmit=async event=>{
    event.preventDefault();
    try {
      appearance(await ctx.api('/me/preferences','PUT',draft()));
      own.dispatchEvent(new Event('appearance-saved'));
      $('#personal-status',own).textContent='Ajustes guardados.';
    } catch(error) {ctx.fail(error);}
  };
  if(!admin)return;

  const form=$('#preferences-form',main);
  const save=async()=>{
    const data={...prefs,...Object.fromEntries(new FormData(form))};
    delete data['model-profile'];
    for(const key of ['progress_voice','internet_enabled','prepare_on_start'])if(!form.elements[key].matches(':disabled'))data[key]=form.elements[key].checked;
    for(const key of ['speed','volume'])data[key]=Number(data[key]);
    for(const key of ['latitude','longitude','input_device','output_device'])data[key]=data[key]===''||data[key]==null?null:Number(data[key]);
    prefs=await ctx.api('/preferences','PUT',data);
    $('[data-settings-panel]:not([hidden]) [data-shared-status]',form).textContent='Cambios guardados.';
  };
  for (const field of [form.elements.speed,form.elements.volume]){
    const output=document.createElement('output');output.className='dial-reading';field.parentElement.append(output);
    const change=()=>{output.value=field.name==='volume'?Math.round(field.value*100)+' %':new Intl.NumberFormat('es-ES',{maximumFractionDigits:2}).format(field.value)+' ×';};
    field.oninput=change;change();
  }
  const voiceInput=form.elements.voice;
  const matchVoices=()=>{
    const available=catalog.voices.filter(item=>item.installed&&item.language===form.elements.language.value);
    voiceInput.innerHTML=available.map(item=>option(item.id,item.name,voiceInput.value)).join('');
  };
  form.elements.language.onchange=matchVoices;
  $$('[data-voice-card]',form).forEach(control=>control.onclick=async()=>{
    const controls=$$('[data-voice-card]',form);
    controls.forEach(button=>button.disabled=true);
    try {
      const chosen=catalog.voices.find(voice=>voice.id===control.dataset.voiceCard);
      form.elements.language.value=chosen.language;
      matchVoices();
      form.elements.voice.value=chosen.id;
      await save();
      await ctx.api('/voice/preview','POST',{});
      controls.forEach(button=>button.setAttribute('aria-pressed',button===control));
    } catch(error) {ctx.fail(error);}
    finally {controls.forEach(button=>button.disabled=false);}
  });
  form.onsubmit=event=>{event.preventDefault();save().catch(ctx.fail);};
  bind('prepare',async()=>{await ctx.api('/assistant/preparation','POST',{});ctx.toast('Preparando los modelos sin abrir el micrófono.');},main);
  bind('preview',async()=>{await save();await ctx.api('/voice/preview','POST',{});},main);
  bind('listen',()=>ctx.listenFromPanel($('[data-do="listen"]',main)),main);
  paintMicrophonePrivacy(privacy);
  bind('mute',async()=>{
    const control=$('[data-do="mute"]',main);
    control.disabled=true;
    try{
      const current=await ctx.api('/voice/mute');
      const status=await ctx.api('/voice/mute','POST',{muted:current.enabled?!current.muted:true});
      paintMicrophonePrivacy(status);
      catalog.continuous=Boolean(status.continuous);
      const continuous=$('[data-do="continuous"]',main);
      if(continuous&&!status.enabled)continuous.textContent='Activar escucha continua';
      $('#audio-result',main).textContent=status.muted?'Micrófono de la Raspberry silenciado.':
        status.continuous?'Micrófono de la Raspberry a la escucha.':'Micrófono de la Raspberry habilitado.';
    }finally{
      control.disabled=false;
    }
  },main);
  bind('continuous',async()=>{
    const result=await ctx.api('/voice/continuous','POST',{enabled:!catalog.continuous});
    catalog.continuous=result.enabled;
    $('[data-do="continuous"]',main).textContent=result.enabled?'Desactivar escucha continua':'Activar escucha continua';
  },main);
  bind('location',()=>{
    const status=$('#location-status',main);
    if(!navigator.geolocation){status.textContent='Introduce las coordenadas a mano.';return;}
    status.textContent='Esperando tu permiso de ubicación…';
    navigator.geolocation.getCurrentPosition(position=>{
      form.elements.latitude.value=position.coords.latitude.toFixed(5);
      form.elements.longitude.value=position.coords.longitude.toFixed(5);
      status.textContent='Ubicación recibida. Guarda los ajustes de la casa.';
    },()=>{status.textContent='El navegador no ha compartido la ubicación.';},{timeout:12000,maximumAge:300000});
  },main);
  bind('apply-profile',async()=>{
    await ctx.api('/models/profile','POST',{name:form.elements['model-profile'].value});
    ctx.toast('Perfil guardado. Raspi está preparando el modelo.');
  },main);
  $('#person-form',main).onsubmit=async event=>{
    event.preventDefault();
    try {
      await ctx.api('/people','POST',Object.fromEntries(new FormData(event.target)));
      event.target.reset();
      main.dispatchEvent(new Event('account-added'));
      $('#person-status',main).textContent='Persona añadida. Ya puede entrar con su usuario y contraseña en esta misma dirección.';ctx.toast('Persona añadida.');
    } catch(error) {ctx.fail(error);}
  };
  $('#telegram-form',main).onsubmit=async event=>{
    event.preventDefault();
    const data=Object.fromEntries(new FormData(event.target));
    data.user_id=Number(data.user_id);
    data.chat_id=Number(data.chat_id);
    try {
      await ctx.api('/channels/telegram','PUT',data);
      event.target.reset();
      $('#telegram-status',main).textContent='Guardado. Reinicia Raspi y envía /estado a tu bot para comprobarlo.';ctx.toast('Telegram guardado. Reinicia Raspi para activarlo.');
    } catch(error) {ctx.fail(error);}
  };
}

const spotifyLibrary='https://open.spotify.com/collection/playlists';

function statusBadge(text,ready) {
  return `<span class="availability ${ready?'available':''}"><i aria-hidden="true"></i>${esc(text)}</span>`;
}
function connectionCard(icon,title,description,status,actions,tone='') {
  return `<article class="connection-card link-card" data-tone="${tone}">
    <div class="connection-top"><span class="connection-symbol" aria-hidden="true">${glyph(({"Google Calendar":"plan",Spotify:"music","Búsqueda web":"search",Noticias:"activity","Tiempo":"weather",Cotizaciones:"activity","Spotify Connect":"music","Cámara USB":"camera"})[title]||"connections")}</span>${status}</div>
    <h3>${title}</h3><p>${description}</p><div class="button-row">${actions}</div>
  </article>`;
}

async function connections(main){
  const [status,lists]=await Promise.all([ctx.api('/connections'),ctx.api('/me/spotify/lists')]);
  const admin=ctx.me.role==='admin', personal=ctx.me.role!=='guest';
  const weatherReady = status.weather_ready ?? status.weather;
  const weatherByCity = status.enabled && (status.weather_provider === "open_meteo" || status.weather);
  const weatherName = status.weather_provider === 'open_meteo' ? 'Open-Meteo' : 'Google';
  main.innerHTML=`${viewHeader("connections","Conexiones","Conecta tus cuentas personales y configura los servicios de la casa.")}
        <div class="connections-toolbar">
      <label class="search-field">${glyph('search')}<input type="search" aria-label="Buscar conexión" placeholder="Buscar un servicio"></label>
      <label class="connections-scope"><span class="sr-only">Mostrar conexiones</span><select aria-label="Mostrar conexiones"><option value="all">Todas las conexiones</option><option value="personal">Mis conexiones</option><option value="home">En toda la casa</option></select></label>
      <label><span class="sr-only">Disponibilidad del servicio</span><select aria-label="Disponibilidad del servicio"><option value="">Cualquier estado</option><option value="ready">Disponible</option><option value="setup">Pendiente de configurar</option></select></label><small role="status" data-connection-count></small>
    </div>
    <p class="connection-no-results" hidden>No hay servicios que coincidan. <button type="button" data-clear-connections>Quitar filtros</button></p>
    <section class="connection-group" data-scope="personal">
      <div class="scope-head"><div><p class="eyebrow">${esc(ctx.me.username)}</p><h2>Mis conexiones</h2></div>${scopeBadge('personal')}</div>
      <div class="connections-grid personal-connections">
        ${connectionCard('▦','Google Calendar','Lee tus próximas citas. Cada persona autoriza su calendario desde su sesión.',statusBadge(status.calendar?'Conectado':personal?'Por conectar':'Para miembros',status.calendar),
          status.calendar?button('Consultar mi agenda','calendar')+button('Desconectar','calendar-off'):
          personal&&(status.google_client||admin)?button(status.google_client?'Conectar mi agenda':'Configurar Google Calendar','calendar',true):
          '<small>Un administrador debe preparar el acceso de Google en Raspi.</small>','calendar')}
        ${connectionCard('♫','Spotify','Abre tus listas con tu cuenta de Spotify. Usa Spotify Connect para enviarlas a Raspi.',statusBadge(lists.length?lists.length+' guardadas':'Listas personales',lists.length>0),
          button('Gestionar mis listas','spotify',true),'spotify')}
      </div>
    </section>
    <section class="connection-group" data-scope="home">
      <div class="scope-head"><div><p class="eyebrow">Fuentes y periféricos</p><h2>En toda la casa</h2></div>${scopeBadge('shared')}</div>
      <div class="connections-grid">
        ${connectionCard('⌕','Búsqueda web','Raspi busca y prepara una respuesta con sus fuentes. '+esc(status.search)+'.',statusBadge(status.enabled?'Disponible':'Desactivada',status.enabled),button('Buscar en la web','search')+(admin?button(status.brave?'Cambiar clave de Brave':'Conectar Brave','brave'):''))}
        ${connectionCard('▤','Noticias','Boletín de '+esc(status.news)+' con pasajes y enlaces del medio.',statusBadge(status.enabled?'Disponible':'Desactivadas',status.enabled),button('Ponerme al día','news')+button('Elegir tema','news-topic'))}
        ${connectionCard('☀','Tiempo','Consulta la previsión meteorológica de casa o elige otra ciudad y otro día.', statusBadge(!status.enabled?'Internet desactivado':weatherByCity?'Disponible · '+weatherName:'Por configurar',weatherByCity),
          (weatherByCity ? button('Consultar tiempo','ask-weather') : '') +
          (admin ? button('Elegir proveedor del tiempo','weather-provider') + (status.weather_provider!=='open_meteo' ? button(status.weather?'Cambiar clave de Google':'Configurar tiempo','weather') : '') : (weatherReady?'':'<small>Lo configura un administrador.</small>')))}
        ${connectionCard('↗','Cotizaciones','Precios con fecha de mercado a través de Alpha Vantage.',statusBadge(!status.enabled?'Internet desactivado':status.stocks?'Configuradas':'Por configurar',status.enabled&&status.stocks),admin?button('Configurar cotizaciones','stocks'):'')}
        ${connectionCard('♫','Spotify Connect','Soloist convierte el equipo de Raspi en un altavoz seleccionable en Spotify.',statusBadge(status.soloist_installed?'Instalado en el equipo':'Por instalar',status.soloist_installed),button('Ver cómo conectarlo','soloist'))}
        ${admin?connectionCard('◉','Cámara USB','Abre una imagen puntual desde el equipo de Raspi.',statusBadge('Bajo demanda',false),button('Abrir cámara','camera')):''}
      </div>
    </section>`;
  const search = main.querySelector('[aria-label="Buscar conexión"]');
  const scope = main.querySelector('[aria-label="Mostrar conexiones"]');
  const readiness=main.querySelector('[aria-label="Disponibilidad del servicio"]');
  const normalize = text => text.normalize('NFD').replace(/\p{M}+/gu,'').toLocaleLowerCase('es').trim();
  const filterConnections = () => {
    const query = normalize(search.value);
    let total = 0;
    for (const group of main.querySelectorAll('.connection-group')) {
      const showGroup = scope.value === 'all' || scope.value === group.dataset.scope;
      let visible = 0;
      for (const card of group.querySelectorAll('.connection-card')) {
        const ready = card.querySelector('.availability.available') ? 'ready' : 'setup';
        card.hidden = !showGroup || (readiness.value && readiness.value !== ready) || !normalize(card.textContent).includes(query);
        if (!card.hidden) visible++;
      }
      group.hidden = visible === 0;
      total += visible;
    }
    main.querySelector('[data-connection-count]').textContent = total + (total === 1 ? ' servicio' : ' servicios');
    main.querySelector('.connection-no-results').hidden = total !== 0;
    for(const b of main.querySelectorAll('[data-service-status]'))b.setAttribute('aria-pressed',String(readiness.value===b.dataset.serviceStatus));
  };
  const shortcuts=main.querySelector('[data-hero-content]');
  for(const [key,title] of [['ready','Disponibles'],['setup','Por configurar']]){
    const cards=main.querySelectorAll('.connection-card'),ready=main.querySelectorAll('.connection-card .availability.available').length;
    const b=document.createElement('button');b.type='button';b.dataset.serviceStatus=key;b.innerHTML='<strong>'+ (key==='ready'?ready:cards.length-ready)+'</strong><span>'+title+'</span>';shortcuts.append(b);
    b.onclick=()=>{readiness.value=readiness.value===key?'':key;filterConnections();};
  }
  search.oninput = scope.onchange = readiness.onchange = filterConnections;
  main.querySelector('[data-clear-connections]').onclick = () => {
    search.value = '';
    scope.value = 'all';
    readiness.value = '';
    filterConnections();
    search.focus();
  };
  filterConnections();
  if(admin){const b=document.createElement('button');b.type='button';b.textContent='Ajustes de Internet';b.onclick=()=>ctx.goto('Ajustes','home');main.querySelector('.connections-toolbar').append(b);}
  bind('weather-provider',()=>ctx.goto('Ajustes','home'),main);
  function askSource(title, label, submit, prefix, limit) {
    const d = dialog(title, '<form>'+field(label,input('query','','search','required maxlength="'+limit+'"'))+'<button class="primary">'+esc(submit)+'</button></form>');
    const form = $('form',d);
    form.elements.query.focus();
    form.onsubmit = event => {
      event.preventDefault();
      const query = form.elements.query.value.trim();
      if (!query) return;
      d.close();
      ctx.send(prefix + query);
    };
  }
  if(!status.enabled)for(const action of ['search','news','news-topic'])main.querySelector('[data-do="'+action+'"]').disabled=true;
  bind('search',()=>askSource('Buscar en la web','Tu búsqueda','Buscar con Raspi','Busca en la web: ',560),main);
  bind('news-topic',()=>askSource('Elegir tema','Tema de las noticias','Consultar titulares','Dime las noticias sobre ',75),main);
  bind('news',()=>ctx.send('Cuéntame las noticias de hoy'),main);
  bind('ask-weather', () => {
    const cityInput = input('city', '', 'text', 'maxlength="80" autocomplete="off" ' +
      (weatherReady ? 'placeholder="Casa"' : 'required'));
    const periodSelect = '<select name="period"><option value="ahora">Ahora</option><option value="hoy">Hoy</option><option value="mañana">Mañana</option><option value="pasado mañana">Pasado mañana</option></select>';
    const d = dialog('Consultar tiempo', '<form>' + field(weatherReady ? 'Ciudad (opcional)' : 'Ciudad', cityInput) +
      field('Cuándo', periodSelect) + '<button class="primary">Consultar previsión</button></form>');
    const form = $('form', d);
    form.elements.city.focus();
    form.onsubmit = event => {
      event.preventDefault();
      const city = form.elements.city.value.trim();
      if (!weatherReady && !city) return;
      d.close();
      ctx.send('¿Qué tiempo hace ' + form.elements.period.value + ' en ' + (city || 'casa') + '?');
    };
  }, main);
  bind('spotify',()=>ctx.goto('Música'),main);
  bind('soloist',()=>soloistHelp(status.soloist_installed),main);
  bind('camera',()=>ctx.goto('Cámara'),main);
  bind('calendar-off',async()=>{
    await ctx.api('/connections/calendar','DELETE');
    await connections(main);
    ctx.toast('Tu calendario se ha desvinculado de Raspi.');
  },main);

  const authorize=async d=>{
    const response=await ctx.api('/connections/calendar','POST',{});
    const panel=d??dialog('Conecta tu calendario','<p>Autoriza la lectura de tus próximas citas desde tu cuenta de Google. Usa el navegador del equipo de Raspi.</p><p id="connect-status" role="status"></p>');
    $('#connect-status',panel).innerHTML=`<a class="connect-link" href="${esc(response.url)}">Autorizar en Google</a>`;
  };
  bind('calendar',async()=>{
    if(status.calendar){openAgenda();return;}
    if(status.google_client){await authorize();return;}
    const d=dialog('Prepara Google Calendar',`<p>Activa Calendar API y crea unas credenciales de aplicación de escritorio. Guarda el JSON una vez para toda la casa. Cada persona enlaza luego su propia cuenta.</p>
      <a href="https://console.cloud.google.com/apis/library/calendar-json.googleapis.com" target="_blank" rel="noreferrer">Abrir Google Cloud</a>
      <form>${field('JSON de credenciales de escritorio','<textarea name="value" rows="6" required autocomplete="off"></textarea>')}<button class="primary">Guardar credenciales</button></form>
      <p id="connect-status" role="status"></p>`);
    $('form',d).onsubmit=async event=>{
      event.preventDefault();
      try {
        await ctx.api('/connections/secret','PUT',{service:'google.client',value:new FormData(event.target).get('value')});
        event.target.reset();
        await authorize(d);
      } catch(error) {ctx.fail(error);}
    };
  },main);
  const configure=(name,service,description,url)=>{
    const d=dialog(name,`<p>${description}</p><a href="${url}" target="_blank" rel="noreferrer">Abrir configuración del proveedor</a>
      <form>${field('Clave de API',input('value','','password','required autocomplete="off"'))}<button class="primary">Guardar conexión</button></form>`);
    $('form',d).onsubmit=async event=>{
      event.preventDefault();
      try {
        await ctx.api('/connections/secret','PUT',{service,value:new FormData(event.target).get('value')});
        d.close();
        await connections(main);
      } catch(error) {ctx.fail(error);}
    };
  };
  bind('weather',()=>configure('Tiempo de Google','google.weather','Activa Weather API en Google Cloud, guarda una clave restringida a Weather API y añade las coordenadas en Ajustes. Google aplica sus cuotas y condiciones de facturación.','https://developers.google.com/maps/documentation/weather/get-api-key'),main);
  bind('brave',()=>configure('Búsqueda web con Brave','brave.search','La clave se comparte en la casa. La cuenta y sus cuotas se gestionan en Brave. Raspi envía las consultas al proveedor y resume las fuentes en el equipo.','https://api-dashboard.search.brave.com/'),main);
  bind('stocks',()=>configure('Cotizaciones','alphavantage','Guarda la clave de Alpha Vantage para toda la casa. Raspi indicará la fecha del precio.','https://www.alphavantage.co/support/#api-key'),main);
}

function soloistHelp(installed) {
  dialog('Escuchar con Spotify Connect',`<p>Soloist hace que Raspi aparezca como altavoz en la app de Spotify. Cada persona elige qué reproducir desde su propia cuenta.</p>
    <ol class="setup-steps">
      <li><strong>Prepara Soloist.</strong> ${installed?'Ya está instalado en el equipo de Raspi.':'Descarga la versión oficial y guárdala en la carpeta local de Raspi.'} <a href="https://developer.spotify.com/documentation/soloist/tutorials/getting-started" target="_blank" rel="noreferrer">Guía oficial de Spotify</a></li>
      <li><strong>Inicia el altavoz.</strong> En la carpeta de Raspi, ejecuta <code>make.cmd soloist</code> e introduce tu clave en esa ventana. <a href="https://developer.spotify.com/dashboard/soloist" target="_blank" rel="noreferrer">Crear clave en Spotify</a> requiere Premium.</li>
      <li><strong>Elige Raspi.</strong> Abre Spotify desde la misma red, reproduce algo y elige <em>Raspi · Spotify Connect</em> en «Conectar a un dispositivo».</li>
    </ol><p class="setting-note">Puedes guardar accesos a tus listas en Raspi. Para buscar, reproducir o cambiar de canción en Spotify, usa su app.</p>`);
}

function playlistPanel(lists,installed) {
  return `<section class="scope-panel spotify-panel">
    <div class="scope-head"><span class="connection-symbol" aria-hidden="true">♫</span>${scopeBadge('personal')}</div>
    <p class="eyebrow">Spotify</p><h2>Mis playlists</h2>
    <p>Guarda enlaces desde tu cuenta de Spotify y abre las listas con tu sesión de Spotify.</p>
    <ul class="playlist-list">
      ${lists.map(item=>`<li><a href="${esc(item.url)}" target="_blank" rel="noreferrer">${esc(item.name)} <span aria-hidden="true">↗</span></a>
        <button type="button" data-preview-list="${esc(item.id)}" aria-label="Escuchar ${esc(item.name)} en este panel">Escuchar aquí</button>
        <button type="button" class="quiet-button" data-remove-list="${esc(item.id)}" aria-label="Quitar ${esc(item.name)}">×</button></li>`).join('')}
    </ul>
    ${!lists.length?'<p class="setting-note">Todavía no tienes listas guardadas en Raspi.</p>':''}
    <div class="button-row">${button('Guardar una playlist','add-playlist')}<a class="text-link" href="${spotifyLibrary}" target="_blank" rel="noreferrer">Abrir mi biblioteca en Spotify ↗</a></div>
    <div data-spotify-player></div>
    <div class="spotify-speaker">
      <div><strong>Altavoz Spotify Connect</strong><small>${installed?'Soloist instalado en este equipo':'Soloist necesita preparación'}</small></div>
      ${button('Cómo conectarlo','soloist')}
    </div>
  </section>`;
}

let studioState=null;
function paintPlayback(playing) {
  const studio=$('.music-studio');
  if(!studio||!studioState)return;
  const track=studioState.items.find(item=>item.id===playing);
  studioState.playing=playing;
  studio.dataset.playing=String(Boolean(track));
  $('[data-now-track]',studio).textContent=track?.name||'A punto para escuchar';
  $('[data-now-artist]',studio).textContent=track?.artist||'Salida de audio del equipo de Raspi';
  const stop=$('[data-do="stop-music"]',studio);
  if(stop)stop.disabled=!playing;
  $$('[data-track]',studio).forEach(button=>button.classList.toggle('current-track',button.dataset.track===playing));
}

function drawTracks(studio, tracks, admin) {
  const filter=$('#track-filter',studio).value;
  const query=$('#track-query',studio).value.trim().toLocaleLowerCase('es');
  const visible=tracks.items.filter(item=>(!filter||item.tags.includes(filter))&&
    (!query||[item.name,item.artist,...item.tags].join(' ').toLocaleLowerCase('es').includes(query)));
  const list=$('.track-list',studio);
  list.innerHTML=visible.map((track,index)=>`<li class="track-row">
    <button type="button" data-track="${esc(track.id)}" ${ctx.me.role==='guest'?'disabled':''}>
      <span class="track-number">${String(index+1).padStart(2,'0')}</span>
      <span class="track-details"><strong>${esc(track.name)}</strong><small>${esc([track.artist,...track.tags].filter(Boolean).join(' · ')||'Biblioteca local')}</small></span>
      <span class="play-glyph" aria-hidden="true">▷</span><span class="sr-only">Reproducir</span>
    </button>
    ${admin?`<button type="button" class="quiet-button" data-track-edit="${esc(track.id)}" aria-label="Editar ${esc(track.name)}">✎</button>`:''}
  </li>`).join('');
  const shuffle=studio.querySelector('[data-do="shuffle"]');if(shuffle)shuffle.disabled=!visible.length;
  $('#tracks-empty',studio).hidden=visible.length>0;
  $('#tracks-empty',studio).textContent=tracks.items.length?'Ninguna pista coincide con el filtro.':'Añade una pista para empezar tu biblioteca.';
  $$('[data-track]',list).forEach(control=>control.onclick=async()=>{
    control.disabled=true;
    const status=$('#music-status',studio);
    status.textContent='Preparando la pista…';
    try {
      const result=await ctx.api('/media/play','POST',{id:control.dataset.track});
      if(result.state!=='APPLIED')throw Error(result.text);
      paintPlayback(result.playing);
      status.textContent=result.text;
    } catch(error) {status.textContent=error.message;}
    finally {control.disabled=false;}
  });
  $$('[data-track-edit]',list).forEach(control=>control.onclick=()=>{
    editTrack(tracks.items.find(track=>track.id===control.dataset.track),studio.closest('main'));
  });
  paintPlayback(tracks.playing);
}

function editTrack(track,main) {
  const d=dialog('Editar pista',`<p>Usa etiquetas que dirías a Raspi, como clásica, jazz o tranquila.</p><form>
    ${field('Nombre de la pista',input('name',track.name,'text','required maxlength="120"'))}
    ${field('Artista',input('artist',track.artist,'text','maxlength="80"'))}
    ${field('Etiquetas separadas por comas',input('tags',track.tags.join(', '),'text','maxlength="260"'))}
    <button class="primary">Guardar pista</button></form>`);
  $('form',d).onsubmit=async event=>{
    event.preventDefault();
    const data=Object.fromEntries(new FormData(event.target));
    data.tags=[...new Set(data.tags.split(',').map(tag=>tag.trim()).filter(Boolean))];
    try {
      await ctx.api('/media/tracks/'+encodeURIComponent(track.id),'PUT',data);
      d.close();
      await music(main);
    } catch(error) {ctx.fail(error);}
  };
}

async function music(main){
  const [tracks,lists,status]=await Promise.all([
    ctx.api('/media/tracks'),ctx.api('/me/spotify/lists'),ctx.api('/connections'),
  ]);
  const admin=ctx.me.role==='admin', tags=[...new Set(tracks.items.flatMap(item=>item.tags))].sort();
  studioState=tracks;
  main.innerHTML=`<div class="music-studio">
    <section class="music-hero view-hero" data-scene="music" aria-labelledby="music-title">
      <div class="music-hero-copy">
        <h1 id="music-title">Música en casa</h1>
        <p>Elige algo para escuchar o pide por voz la música de tu biblioteca.</p>
        <div class="music-quote"><span aria-hidden="true">◉</span><span>«Oye Raspi, pon música clásica»</span></div>
      </div>
      <div class="turntable" aria-hidden="true"><i></i></div>
      <div class="music-transport">
        <div class="equalizer" aria-hidden="true"><i></i><i></i><i></i><i></i></div>
        <div class="now-playing"><strong data-now-track></strong><small data-now-artist></small></div>
        ${ctx.me.role==='guest'?'':button('Detener música','stop-music')}
        <p id="music-status" role="status"></p>
      </div>
    </section>
    <div class="music-shelves">
      <section class="scope-panel library-panel">
        <div class="scope-head"><div><p class="eyebrow">Archivos compartidos</p><h2>Tu biblioteca.</h2></div>${scopeBadge('shared')}</div>
        <div class="library-controls">
          ${field('Buscar pista','<input id="track-query" type="search" placeholder="Título o artista">')}
          ${field('Estilo','<select id="track-filter"><option value="">Todos</option>'+tags.map(tag=>option(tag,tag,'')).join('')+'</select>')}
        </div>
        ${ctx.me.role!=='guest'&&tracks.items.length?button('Elegir una pista al azar','shuffle'):''}<ul class="track-list"></ul><p id="tracks-empty" class="setting-note"></p>
        ${admin?'<div class="library-upload"><label class="upload-track">Añadir audio<input id="music-file" type="file" accept=".mp3,.wav,.ogg,.flac,.m4a"></label><small class="muted">Hasta 24 MB y diez minutos por pista.</small></div>':''}
      </section>
      ${playlistPanel(lists,status.soloist_installed)}
      <section class="scope-panel broadcast-panel"><div class="scope-head"><div><p class="eyebrow">Radio Paradise</p><h2>Radio en directo</h2></div>${glyph('music')}</div>
        <p>Escucha gratis desde este navegador, sin cuenta.</p>
        ${field('Emisora','<select id="broadcast-channel"><option value="mp3-128">Main Mix · Ecléctica</option><option value="mellow-128">Mellow Mix · Tranquila</option></select>')}
        <audio controls preload="none" aria-label="Reproductor de radio"></audio><p data-broadcast-status role="status"></p>
      </section>
    </div>
  </div>`;
  const studio=$('.music-studio',main);
  sectionPicker(studio.querySelector('.music-hero'),'Mostrar música',{Biblioteca:studio.querySelectorAll('.library-panel'),Spotify:studio.querySelectorAll('.spotify-panel'),Radio:studio.querySelectorAll('.broadcast-panel')});
  const radio=studio.querySelector('audio');
  const station=$('#broadcast-channel',studio);
  const radioStatus=$('[data-broadcast-status]',studio);
  const player=$('[data-spotify-player]',studio);
  const tune=()=>{radio.src='https://stream.radioparadise.com/'+station.value;radioStatus.textContent='';};
  tune();
  station.onchange=()=>{const playing=!radio.paused;tune();if(playing)radio.play().catch(()=>{radioStatus.textContent='Pulsa reproducir para escuchar esta emisora.';});};
  radio.onerror=()=>{radioStatus.textContent='No se pudo conectar con la emisora. Prueba la otra o vuelve a pulsar reproducir.';};
  radio.onplaying=()=>{radioStatus.textContent=station.selectedOptions[0].text+' · En directo';player.replaceChildren();};
  radio.onpause=()=>{radioStatus.textContent='';};
  for(const control of studio.querySelectorAll('[data-preview-list]'))control.onclick=()=>{
    const list=lists.find(item=>item.id===control.dataset.previewList);
    const id=list?.url.match(/^https:\/\/open\.spotify\.com\/playlist\/([A-Za-z0-9]+)$/)?.[1];
    if(!id)return;
    radio.pause();
    const frame=document.createElement('iframe');
    frame.title='Spotify · '+list.name;
    frame.allow='encrypted-media; fullscreen; autoplay';
    frame.src='https://open.spotify.com/embed/playlist/'+id;
    const close=document.createElement('button');
    close.textContent='Cerrar reproductor';
    close.onclick=()=>{player.replaceChildren();control.focus();};
    player.replaceChildren(frame,close);
    close.focus();
  };
  drawTracks(studio,tracks,admin);
  const checkPlayback=async()=>{
    if(!studio.isConnected)return;
    try {
      const current=await ctx.api('/media/tracks');
      if(studio.isConnected)paintPlayback(current.playing);
    } catch { /* El siguiente evento o sondeo actualizará el estado. */ }
    if(studio.isConnected)setTimeout(checkPlayback,8000);
  };
  setTimeout(checkPlayback,8000);
  bind('shuffle',()=>{const available=[...studio.querySelectorAll('[data-track]:not(:disabled)')];if(available.length)available[Math.floor(Math.random()*available.length)].click();},studio);
  $('#track-query',studio).oninput=()=>drawTracks(studio,tracks,admin);
  $('#track-filter',studio).onchange=()=>drawTracks(studio,tracks,admin);
  bind('stop-music',async()=>{
    const response=await ctx.api('/media/stop','POST',{});
    if(response.state!=='APPLIED')throw Error(response.text);
    paintPlayback(null);
    $('#music-status',studio).textContent=response.text;
  },studio);
  bind('soloist',()=>soloistHelp(status.soloist_installed),studio);
  bind('add-playlist',()=>{
    const d=dialog('Guarda una playlist de Spotify',`<p>En Spotify abre una lista y usa Compartir → Copiar enlace. Tu acceso queda guardado en esta cuenta de Raspi.</p><form>
      ${field('Nombre de la playlist',input('name','','text','required maxlength="80" placeholder="Mi lista para estudiar"'))}
      ${field('Enlace de Spotify',input('url','','text','required maxlength="300" placeholder="https://open.spotify.com/playlist/…"'))}
      <button class="primary">Guardar playlist</button></form>`);
    $('form',d).onsubmit=async event=>{
      event.preventDefault();
      try {
        await ctx.api('/me/spotify/lists','POST',Object.fromEntries(new FormData(event.target)));
        d.close();
        await music(main);
        ctx.toast('Playlist guardada en tu cuenta.');
      } catch(error) {ctx.fail(error);}
    };
  },studio);
  $$('[data-remove-list]',studio).forEach(control=>control.onclick=async()=>{
    try {
      await ctx.api('/me/spotify/lists/'+encodeURIComponent(control.dataset.removeList),'DELETE');
      await music(main);
    } catch(error) {ctx.fail(error);}
  });
  const upload=$('#music-file',studio);
  if(upload)upload.onchange=async()=>{
    const file=upload.files[0];
    if(!file)return;
    try {
      if(file.size>24000000)throw Error('El archivo supera los 24 MB.');
      const response=await fetch('/api/v1/media/upload',{method:'POST',headers:{
        'X-CSRF-Token':ctx.csrf,
        'X-File-Extension':file.name.split('.').pop(),
        'X-File-Name':encodeURIComponent(file.name),
      },body:file});
      const data=await response.json();
      if(!response.ok)throw Error(data.detail);
      await music(main);
      editTrack(studioState.items.find(item=>item.id===data.id),main);
    } catch(error) {ctx.fail(error);}
  };
}
async function camera(main){
  if(ctx.me.role!=='admin'){main.innerHTML=heading('Cámara','La cámara requiere una cuenta de administración.');return;}
  const result=await ctx.api('/camera/devices');
  main.innerHTML=heading('Una mirada, cuando tú quieras.','La vista previa se mantiene en memoria.')+'<section class="camera-panel"><div class="camera-preview" id="camera-frame">'+sectionArt('camera')+'<p>La cámara está cerrada.</p></div><div>'+field('Cámara',select('camera',result.devices.map(n=>[n,n]),result.devices[0]))+button('Ver una imagen','snapshot',true)+'<p class="muted">'+(result.devices.length?'Pulsa de nuevo para actualizar la imagen.':'Conecta una cámara USB y pulsa Buscar cámaras.')+'</p><p id="camera-status" role="status"></p></div></section>';
  const frame=$('#camera-frame',main),status=$('#camera-status',main),take=$('[data-do="snapshot"]',main);
  const reset=document.createElement('button');reset.type='button';reset.textContent='Ocultar imagen';reset.hidden=true;take.after(reset);
  const reload=document.createElement('button');reload.type='button';reload.textContent='Buscar cámaras';reset.after(reload);
  const picker=main.querySelector('[name="camera"]');
  take.disabled=!picker.value;
  reload.onclick=async()=>{reload.disabled=true;try{const current=picker.value,reply=await ctx.api('/camera/devices');picker.replaceChildren(...reply.devices.map(n=>new Option(n,n)));if(reply.devices.includes(current))picker.value=current;take.disabled=!picker.value;main.querySelector('.camera-panel .muted').textContent=picker.value?'Pulsa Ver una imagen para tomar una captura.':'Conecta una cámara USB y pulsa Buscar cámaras.';status.textContent=reply.devices.length?'Cámaras disponibles: '+reply.devices.length:'No se detectan cámaras.';}catch(err){status.textContent=err.message;}finally{reload.disabled=false;}};
  reset.onclick=()=>{frame.replaceChildren();frame.textContent='La cámara está cerrada.';status.textContent='';reset.hidden=true;};
  take.onclick=async()=>{take.disabled=reload.disabled=true;reset.disabled=true;try{
    status.textContent='Abriendo la cámara…';const r=await fetch('/api/v1/camera/snapshot?'+new URLSearchParams({name:picker.value}));
    if(!r.ok)throw Error((await r.json()).detail);
    const url=URL.createObjectURL(await r.blob()),image=new Image();image.alt='Captura de '+picker.value;
    try{image.src=url;await image.decode();if(!frame.isConnected)return;frame.replaceChildren(image);reset.hidden=false;status.textContent='Captura de las '+new Date().toLocaleTimeString('es-ES')+'. La cámara está cerrada.';}finally{URL.revokeObjectURL(url);}
  }catch(err){status.textContent=err.message;}finally{reload.disabled=reset.disabled=false;take.disabled=!picker.value;}};

}
export function refreshWorldEntities(latest){
  if(!ctx || !document.querySelector('.world-home-scene,.spatial-workspace'))return false;
  const next=new Map(latest.map(e=>[e.entity_id,e]));
  if(ctx.entities.length!==latest.length||ctx.entities.some(e=>!next.has(e.entity_id)))return false;
  for(const e of ctx.entities)Object.assign(e,next.get(e.entity_id));
  paintHouseState();
  return true;
}
function paintHouseState(){
  const active=$('[data-world-lights]');
  if(active&&ctx.entities.some(e=>e.class_==='light')){
    const count=ctx.entities.filter(e=>e.availability==='online'&&e.class_==='light'&&e.state?.on).length;
    active.textContent=count+(count===1?' luz encendida':' luces encendidas');
  }
  updateStudio();
  if($('#house-canvas')&&!editing){ if(perspective)inspector(); else drawPlan(); }
}
let activityTimer;
export function experienceEvent(message) {
  if(message.type==='command.state' && ['APPLIED','PARTIAL','UNKNOWN','FAILED','CANCELLED'].includes(message.data.state)){
    const board=document.querySelector('dialog[open] [data-activity-chart]')?.parentElement;
    if(board){clearTimeout(activityTimer);activityTimer=setTimeout(()=>{if(board.isConnected)updateActivity(board,ctx);},200);}
  }
  if (message.type === 'voice.privacy') paintMicrophonePrivacy(message.data);
  if (message.type === 'media.state') paintPlayback(message.data.playing);
  if (message.type === 'assistant.progress') ctx?.toast(message.data.text);
  if (message.type !== 'entity.state' || !ctx) return;
  const item = ctx.entities.find(entity => entity.entity_id === message.data.entity_id);
  if (item) {
    item.state = message.data.state;
    if(message.data.availability)item.availability=message.data.availability;
    document.querySelector('.device-collection')?.dispatchEvent(new CustomEvent('heyraspi:device-state',{detail:message.data}));
  }
  if (Object.hasOwn(simState,message.data.entity_id)) simState[message.data.entity_id]=message.data.state;
  paintHouseState();
}
