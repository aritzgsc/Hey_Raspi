// Sistema vectorial de HEY RASPI. Sin fuentes ni recursos externos.
const paths = {
 basket:'<path d="m3 9 2 11h14l2-11ZM7 9l5-7 5 7M9 13v4m6-4v4"/>',
 bag:'<rect x="4" y="6" width="16" height="15" rx="4"/><path d="M9 6V4a3 3 0 0 1 6 0v2M7 12h10v6H7zm5 0v2"/>',
 mic:'<rect x="9" y="2" width="6" height="13" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v4m-4 0h8"/>',
 'mic-off':'<path d="M9 9v3a3 3 0 0 0 5.1 2.1M9 4.5a3 3 0 0 1 6 .5v4m4 2v1a7 7 0 0 1-.7 3M5 11v1a7 7 0 0 0 11.7 5.2M12 19v3m-4 0h8M3 3l18 18"/>',
 calendar:'<rect x="3" y="5" width="18" height="16" rx="3"/><path d="M7 2v6m10-6v6M3 11h18m-14 4h3m3 0h3"/>',
 weather:'<path d="M5 19a4 4 0 0 1-.6-7.9 5.5 5.5 0 0 1 10.5 1.1 3.6 3.6 0 1 1 1.5 6.8Z"/><path d="M14 7a4 4 0 0 1 6 4m-4-9v2m5 1-1.4 1.4M22 9h1"/>',
 home:'<path d="m3 11 9-8 9 8M5 10v11h5v-7h4v7h5V10"/>',
 plan:'<path d="M3 3h18v18H3zM3 11h10V3m0 8v10m0-6h8M8 11v5"/>',
 chat:'<path d="M21 11.5a8.5 8.5 0 0 1-8.5 8.5H4l-2 2v-9.5A8.5 8.5 0 0 1 10.5 4H13"/><path d="M16 3v6m-3-3h6M7 11h6m-6 4h10"/>',
 devices:'<rect x="5" y="4" width="14" height="16" rx="4"/><path d="M9 1v3m6-3v3M9 20v3m6-3v3M1 9h4m14 0h4M1 15h4m14 0h4"/><circle cx="12" cy="12" r="3"/>',
 tools:'<path d="m8 3 4 3 4-3 5 8-4 2v5l-5 3-5-3v-5l-4-2Z"/><path d="m7 8 5 3 5-3m-5 3v7"/>',
 memory:'<path d="M8 5a4 4 0 0 0-6 4 4 4 0 0 0 1 7 4 4 0 0 0 7 4V4a3 3 0 0 0-5-1M16 5a4 4 0 0 1 6 4 4 4 0 0 1-1 7 4 4 0 0 1-7 4V4a3 3 0 0 1 5-1M5 11h5m-4 5h4m4-5h5m-5 5h4"/>',
 activity:'<path d="M5 3v18M10 6h11M10 12h7m-7 6h9"/><circle cx="5" cy="6" r="2"/><circle cx="5" cy="12" r="2"/><circle cx="5" cy="18" r="2"/>',
 connections:'<circle cx="12" cy="12" r="4"/><circle cx="4" cy="4" r="2"/><circle cx="20" cy="4" r="2"/><circle cx="4" cy="20" r="2"/><circle cx="20" cy="20" r="2"/><path d="m6 6 3 3m6 6 3 3M6 18l3-3m6-6 3-3"/>',
 music:'<path d="M9 17V5l11-2v12M9 9l11-2"/><ellipse cx="6" cy="18" rx="3" ry="3"/><ellipse cx="17" cy="16" rx="3" ry="3"/>',
 camera:'<path d="m3 7 5-1 2-3h4l2 3 5 1v14H3Z"/><circle cx="12" cy="13" r="5"/><path d="M12 10a3 3 0 0 1 3 3"/>',
 system:'<path d="M8 3h8l2 3h3v12h-3l-2 3H8l-2-3H3V6h3Z"/><path d="M8 8h8v8H8zM1 10h2m18 0h2M1 14h2m18 0h2"/>',
 settings:'<path d="M10 2h4l.7 3 2 .9 2.7-1.6 2 3.5-2.2 2.1.1 2.2 2.1 2.1-2 3.5-2.7-1.5-2 .9-.7 3h-4l-.7-3-2-.9-2.7 1.5-2-3.5 2.2-2.1-.1-2.2-2.1-2.1 2-3.5 2.7 1.6 2-.9z" transform="translate(0 1)"/><circle cx="12" cy="12" r="3.2"/>',
 search:'<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/>',
 light:'<path d="M9 18h6m-5 3h4M8 14a6 6 0 1 1 8 0l-1 3H9Z"/><path d="M12 1v2M3 5l2 2m14-2-2 2"/>',
 sensor:'<path d="M9 5a3 3 0 0 1 6 0v9a5 5 0 1 1-6 0Z"/><path d="M12 7v11m6-12h3m-3 4h2"/>',
 shield:'<path d="m12 2 9 4v6c0 5-5 9-9 11-4-2-9-6-9-11V6Z"/><path d="m7 12 3 3 6-6"/>',
 timer:'<circle cx="12" cy="13" r="8"/><path d="M9 1h6m-3 0v4m6 1 2-2M12 9v5l3 2"/>',
 add:'<path d="M12 4v16M4 12h16"/>',
 arrow:'<path d="M4 12h16m-6-6 6 6-6 6"/>',
 close:'<path d="m5 5 14 14M19 5 5 19"/>',
 user:'<circle cx="12" cy="8" r="4"/><path d="M4 22v-3a8 8 0 0 1 16 0v3"/>',
};
export const pageKinds={'Inicio':'home','Plano':'plan','Conversación':'chat','Dispositivos':'devices','Herramientas':'tools','Memoria':'memory','Actividad':'activity','Conexiones':'connections','Música':'music','Cámara':'camera','Sistema':'system','Ajustes':'settings'};
export function glyph(name,cls='ui-icon') {return '<svg class="'+cls+'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">'+(paths[name]||paths.chat)+'</svg>';}
export function sectionArt(kind='devices') {
 const shapes={
  plan:'<path d="m80 130 100-58 100 58-100 58Z"/><path d="m80 130 0 56 100 58 100-58v-56M180 188v56m-48-85v56m0-56 47-27 52 30m-52-30V78"/>',
  devices:'<rect x="129" y="72" width="102" height="132" rx="28"/><circle cx="180" cy="123" r="22"/><path d="M169 155h22m-20 9h18M180 86v11m-35 15 10 5m60-5-10 5m-59 44H81v-51h24m126 51h48v-50h-27"/><circle cx="81" cy="91" r="12"/><circle cx="279" cy="91" r="12"/>',
  tools:'<path d="m180 65 67 39v78l-67 39-67-39v-78Z"/><path d="m113 104 67 39 67-39m-67 39v78"/><circle cx="113" cy="104" r="9"/><circle cx="247" cy="104" r="9"/><circle cx="180" cy="221" r="9"/><path d="M75 195h40m-20-20v40m165-25 15 15 24-30"/>',
  memory:'<rect x="91" y="85" width="138" height="130" rx="17" transform="rotate(-9 91 85)"/><rect x="127" y="64" width="138" height="130" rx="17" transform="rotate(8 127 64)"/><path d="m157 107 69 9m-72 9 69 9m-72 9 45 6"/><circle cx="230" cy="211" r="22"/><path d="M220 211h20m-10-10v20"/>',
  activity:'<path d="M102 61v159M138 80h107m-107 68h76m-76 67h91"/><circle cx="102" cy="80" r="12"/><circle cx="102" cy="148" r="12"/><circle cx="102" cy="215" r="12"/><path d="m240 141 10 10 22-26"/>',
  connections:'<circle cx="180" cy="140" r="38"/><path d="m153 113-38-30m92 30 38-30m-92 84-38 30m92-30 38 30"/><circle cx="98" cy="70" r="22"/><circle cx="262" cy="70" r="22"/><circle cx="98" cy="210" r="22"/><circle cx="262" cy="210" r="22"/><path d="M164 140h32m-16-16v32"/>',
  camera:'<rect x="87" y="91" width="188" height="126" rx="24"/><path d="m124 91 16-26h77l17 26"/><circle cx="180" cy="150" r="42"/><circle cx="180" cy="150" r="25"/><path d="M169 126a27 27 0 0 1 30 32"/><circle cx="250" cy="111" r="5"/>',
  system:'<rect x="115" y="75" width="130" height="130" rx="24"/><rect x="147" y="107" width="66" height="66" rx="10"/><path d="M97 105h18m-18 34h18m-18 34h18m130-68h18m-18 34h18m-18 34h18M145 57v18m34-18v18m34-18v18M145 205v18m34-18v18m34-18v18"/><path d="m157 146 14-24 15 35 15-22"/>',
  settings:'<circle cx="180" cy="140" r="74"/><circle cx="180" cy="140" r="47"/><path d="M180 55v23m0 124v23M95 140h23m124 0h23m-144-59 17 17m84 84 17 17m0-118-17 17m-84 84-17 17"/><path d="M163 118v44m34-44v44"/><circle cx="163" cy="132" r="8"/><circle cx="197" cy="151" r="8"/>',
 };
 return '<svg class="section-art" viewBox="0 0 360 280" fill="none" aria-hidden="true" focusable="false"><g class="art-grid" stroke="currentColor" opacity=".12"><ellipse cx="180" cy="145" rx="154" ry="91" transform="rotate(-19 180 145)"/><path d="M45 48h24m-12-12v24M296 229h22m-11-11v22"/><circle cx="290" cy="55" r="4"/><circle cx="69" cy="216" r="3"/></g><g class="art-object" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round">'+(shapes[kind]||shapes.devices)+'</g><circle class="art-spark" cx="283" cy="161" r="5" fill="currentColor"/></svg>';
}
export function viewHeader(kind,title,description,actions='') {
 if(['devices','connections'].includes(kind))return '<header class="view-hero atlas-header" data-scene="'+kind+'"><div class="view-intro"><h1>'+title+'</h1><p>'+description+'</p>'+(actions?'<div class="view-actions">'+actions+'</div>':'')+'</div><div class="hero-controls" data-hero-content></div></header>';
 const studio = kind==='settings';
 const art = studio ? '<img class="studio-picture" src="/static/studio-'+kind+'.webp" alt="">' : sectionArt(kind);
 return '<header class="view-hero" data-scene="'+kind+'"><div class="view-intro"><span class="view-symbol">'+glyph(kind)+'</span><h1>'+title+'</h1><p>'+description+'</p>'+(actions?'<div class="view-actions">'+actions+'</div>':'')+'</div>'+art+'</header>';}
export function emptyView(kind,title,text,action='') {return '<div class="empty-state"><div class="empty-symbol">'+glyph(kind)+'</div><h3>'+title+'</h3><p>'+text+'</p>'+action+'</div>';}
