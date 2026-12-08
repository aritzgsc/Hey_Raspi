export function updateActivity(main,ctx) {
  const chart=main.querySelector('[data-activity-chart]');
  if(!chart)return;
  const revision=String(Number(chart.dataset.revision||0)+1);
  chart.dataset.revision=revision;
  ctx.api('/home/activity').then(({days})=>{
    if (!chart.isConnected || chart.dataset.revision!==revision) return;
    const total=days.reduce((n,d)=>n+d.total,0);
    const verified=days.reduce((n,d)=>n+d.verified,0);
    const peak=Math.max(1,...days.map(d=>d.total));
    const dayLabel=new Intl.DateTimeFormat('es-ES',{weekday:'short'});
    chart.innerHTML='<p><strong>'+verified+'</strong> de '+total+(total===1?' orden verificada':' órdenes verificadas')+'</p><div class="activity-bars">'+days.map(d=>{
      const label=dayLabel.format(new Date(d.day+'T12:00:00')).replace('.','');
      const detail=d.day+' · '+d.verified+' verificadas de '+d.total;
      return '<button type="button" data-day="'+d.day+'" title="'+detail+'" aria-label="'+detail+'" aria-pressed="false"><svg viewBox="0 0 38 48" aria-hidden="true"><rect class="bar-rail" x="4" y="0" width="30" height="48" rx="5"/><rect class="bar-total" x="4" y="'+(48-48*d.total/peak)+'" width="30" height="'+(48*d.total/peak)+'" rx="3"/><rect class="bar-done" x="4" y="'+(48-48*d.verified/peak)+'" width="30" height="'+(48*d.verified/peak)+'" rx="3"/></svg><small>'+label+'</small></button>';
    }).join('')+'</div><p class="day-detail" aria-live="polite"></p>';
    const detail=chart.querySelector('.day-detail');
    const buttons=chart.querySelectorAll('[data-day]');
    const select=active=>{
      chart.dataset.day=active?.dataset.day||'';
      for(const button of buttons)button.setAttribute('aria-pressed',String(button===active));
      detail.textContent=active?.title||'';
    };
    for(const button of buttons)button.onclick=()=>select(chart.dataset.day===button.dataset.day?null:button);
    select([...buttons].find(button=>button.dataset.day===chart.dataset.day));
  }).catch(()=>{if(chart.dataset.revision===revision)chart.textContent='No se pudo cargar la actividad.';});
}
