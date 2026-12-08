function voiceMeter() {
  const levels = [1,2,3,4,3,2,4,5,4,2,3,5,6,5,3,4,6,4,2,3,4,3,2,1];
  return '<div class="voice-meter" aria-hidden="true">' +
    levels.map(level => '<i class="level-' + level + '"></i>').join('') + '</div>';
}

const labels = {
  lights: "Luces", sensor: "Sensores", web: "Búsqueda web", news: "Noticias",
  weather: "Tiempo", stocks: "Cotizaciones", calendar: "Calendario",
  media: "Música", timer: "Temporizador", memory: "Memoria", shopping: "Compra",
  knowledge: "Conocimiento local", math: "Cálculo", device: "Dispositivos",
  simulation: "Simulación", agent: "Herramientas",
};

const states = {
  APPLIED: "Verificado", PARTIAL: "Aplicación parcial", UNKNOWN: "Sin confirmar",
  FAILED: "No se completó", DENIED: "Sin permiso", NEEDS_INPUT: "Faltan datos",
  UNAVAILABLE: "No disponible", CANCELLED: "Cancelado", AWAITING_CONFIRMATION: "Por confirmar",
  INVALID_ARGUMENTS: "Argumentos no válidos", BLOCKED: "Sin enviar", BUSY: "Ocupado",
  PENDING: "En curso", NO_SPEECH: "Sin voz detectada", MUTED: "Micrófono silenciado",
};

function icon(name) {
  const shapes = {
    mic: '<rect x="9" y="3" width="6" height="12" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3m-3 0h6"/>',
    send: '<path d="M12 19V5M6 11l6-6 6 6"/>',
    light: '<path d="M9 18h6m-5 3h4M8 14a6 6 0 1 1 8 0c-.7.6-1 1.1-1 2H9c0-.9-.3-1.4-1-2Z"/>',
    source: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c4 5 4 13 0 18M12 3c-4 5-4 13 0 18"/>',
    step: '<path d="M4 12h4l3-7 3 14 3-7h3"/>',
    lock: '<rect x="5" y="10" width="14" height="11" rx="3"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/>',
    device: '<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 2v4m6-4v4M9 18v4m6-4v4M2 9h4m-4 6h4m12-6h4m-4 6h4M10 10h4v4h-4z"/>',
    sensor: '<path d="M4 18a8 8 0 1 1 16 0M12 14l4-5M6 18h12"/><circle cx="12" cy="14" r="1"/>',
    calculator: '<rect x="5" y="2.5" width="14" height="19" rx="2"/><path d="M8 6h8v4H8zM8 14h2m4 0h2M8 18h2m4 0h2"/>',
    book: '<path d="M3 5.5A2.5 2.5 0 0 1 5.5 3H12v17H5.5A2.5 2.5 0 0 0 3 22zM21 5.5A2.5 2.5 0 0 0 18.5 3H12v17h6.5a2.5 2.5 0 0 1 2.5 2z"/>',
    globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c4 4 4 14 0 18M12 3c-4 4-4 14 0 18"/>',
    file: '<path d="M6 2h8l5 5v15H6zM14 2v6h5M9 13h7m-7 4h7"/>',
    newspaper: '<path d="M4 4h15v16H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2zM7 8h4v4H7zm7 0h3m-3 4h3M7 16h10"/>',
    weather: '<circle cx="17" cy="7" r="3"/><path d="M17 1v2m0 8v2m6-6h-2m-8 0h-2M5 19h13a4 4 0 0 0 .4-8A6 6 0 0 0 7 13a3 3 0 0 0-2 6z"/>',
    chart: '<path d="M3 3v18h18M6 15l4-5 4 3 6-8M16 5h4v4"/>',
    calendar: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 2v6m10-6v6M3 10h18m-13 4h2m4 0h2m-8 4h2"/>',
    music: '<path d="M9 18V5l12-2v13M9 8l12-2"/><ellipse cx="6" cy="18" rx="3" ry="2"/><ellipse cx="18" cy="16" rx="3" ry="2"/>',
    stop: '<circle cx="12" cy="12" r="9"/><rect x="8" y="8" width="8" height="8" rx="1"/>',
    timer: '<circle cx="12" cy="13" r="8"/><path d="M12 9v4l3 2M9 2h6m-3 0v3m7 1 2-2"/>',
    timerList: '<circle cx="16" cy="14" r="6"/><path d="M16 11v3l2 1M3 6h7M3 11h5M3 16h4M13 2h6"/>',
    timerOff: '<circle cx="12" cy="13" r="8"/><path d="M12 9v4m0 0 2 1M9 2h6M3 3l18 18"/>',
    brain: '<path d="M12 4a3 3 0 0 0-5.8 1.2A3.5 3.5 0 0 0 5 12a3 3 0 0 0 2 5.6A3 3 0 0 0 12 20zm0 0a3 3 0 0 1 5.8 1.2A3.5 3.5 0 0 1 19 12a3 3 0 0 1-2 5.6A3 3 0 0 1 12 20M12 4v16m-4-9 4 2m4-2-4 2"/>',
    brainPlus: '<path d="M12 5a3 3 0 0 0-5.8 1.2A3.5 3.5 0 0 0 5 13a3 3 0 0 0 2 5.6A3 3 0 0 0 12 21zm0 0a3 3 0 0 1 5.8-1.2A3.5 3.5 0 0 1 19 13a3 3 0 0 1-2 5.6A3 3 0 0 1 12 21M12 5v16M20 3v6m-3-3h6"/>',
    brainMinus: '<path d="M12 5a3 3 0 0 0-5.8 1.2A3.5 3.5 0 0 0 5 13a3 3 0 0 0 2 5.6A3 3 0 0 0 12 21zm0 0a3 3 0 0 1 5.8-1.2A3.5 3.5 0 0 1 19 13a3 3 0 0 1-2 5.6A3 3 0 0 1 12 21M12 5v16M17 4l5 5m0-5-5 5"/>',
    cart: '<path d="M3 4h2l2.2 11.2a2 2 0 0 0 2 1.6h8.6a2 2 0 0 0 2-1.6L21 8H6"/><circle cx="10" cy="20" r="1.3"/><circle cx="18" cy="20" r="1.3"/>',
    cartPlus: '<path d="M3 4h2l2.2 11.2a2 2 0 0 0 2 1.6h8.6a2 2 0 0 0 2-1.6L21 8H6"/><circle cx="10" cy="20" r="1.3"/><circle cx="18" cy="20" r="1.3"/><path d="M17 2v5m-2.5-2.5h5"/>',
    clipboard: '<rect x="5" y="4" width="14" height="18" rx="2"/><path d="M9 4V2h6v2M8 11h8m-8 4h5m-5 4 2 2 4-4"/>',
    house: '<path d="m3 11 9-8 9 8v10H3zM9 21v-7h6v7"/>',
    toolbox: '<rect x="3" y="8" width="18" height="12" rx="2"/><path d="M8 8V5h8v3M3 13h18m-11 0v3h4v-3"/>',
    bot: '<rect x="4" y="7" width="16" height="13" rx="4"/><path d="M12 3v4m-3 6h.01M15 13h.01M8 17h8m-12-6H2m20 0h-2"/>',
    tool: '<path d="M14 6a5 5 0 0 0-6 6L3 17l4 4 5-5a5 5 0 0 0 6-6l-3 3-4-4z"/>',
  };
  const shape = shapes[name] || shapes.tool;
  return '<svg class="chat-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + shape + '</svg>';
}

const toolVisuals = {
  "lights.set": {label:"Luces", icon:"light", tone:"lights"},
  "device.set_state": {label:"Dispositivo", icon:"device", tone:"device"},
  "sensor.read": {label:"Sensor", icon:"sensor", tone:"sensor"},
  "math.calculate": {label:"Cálculo", icon:"calculator", tone:"math"},
  "knowledge.search": {label:"Conocimiento local", icon:"book", tone:"knowledge"},
  "web.search": {label:"Búsqueda web", icon:"globe", tone:"web"},
  "web.read": {label:"Lectura web", icon:"file", tone:"web-read"},
  "news.headlines": {label:"Noticias", icon:"newspaper", tone:"news"},
  "weather.current": {label:"Meteorología", icon:"weather", tone:"weather"},
  "stocks.quote": {label:"Cotizaciones", icon:"chart", tone:"stocks"},
  "calendar.agenda": {label:"Calendario", icon:"calendar", tone:"calendar"},
  "media.play": {label:"Reproducir música", icon:"music", tone:"media"},
  "media.stop": {label:"Detener música", icon:"stop", tone:"media-stop"},
  "timer.set": {label:"Crear temporizador", icon:"timer", tone:"timer"},
  "timer.list": {label:"Consultar temporizadores", icon:"timerList", tone:"timer-list"},
  "timer.cancel": {label:"Cancelar temporizador", icon:"timerOff", tone:"timer-off"},
  "memory.remember": {label:"Guardar memoria", icon:"brainPlus", tone:"memory-save"},
  "memory.list": {label:"Consultar memoria", icon:"brain", tone:"memory"},
  "memory.forget": {label:"Borrar memoria", icon:"brainMinus", tone:"memory-delete"},
  "shopping.add": {label:"Añadir a la compra", icon:"cartPlus", tone:"shopping-add"},
  "shopping.list": {label:"Lista de la compra", icon:"cart", tone:"shopping"},
  "shopping.check": {label:"Marcar compra", icon:"clipboard", tone:"shopping-check"},
  "simulation.set": {label:"Simulación", icon:"house", tone:"simulation"},
  "agent.enable_tools": {label:"Preparar herramientas", icon:"toolbox", tone:"agent"},
  "agent.respond": {label:"Respuesta", icon:"bot", tone:"agent-response"},
};

function toolVisual(name) {
  const key = String(name || "").replaceAll("__", ".");
  return toolVisuals[key] || {
    label: labels[key.split(".")[0]] || "Herramienta",
    icon: "tool",
    tone: "other",
  };
}

function toolIcon(name, className) {
  const visual = toolVisual(name);
  return '<span class="' + className + '" data-tool="' + visual.tone + '" title="' +
    visual.label + '">' + icon(visual.icon) + '</span>';
}

function toolName(name) {
  return toolVisual(name).label;
}

function safeLink(url) {
  try {
    const parsed = new URL(url);
    return ['https:', 'http:'].includes(parsed.protocol) && !parsed.username && !parsed.password;
  } catch {
    return false;
  }
}

function agentTrace(message, esc) {
  if (!message.protocol) return '';
  const trace = {
    protocol: message.protocol, request_id: message.request_id, out: message.out,
    tools: message.tools, steps: message.steps, results: message.results,
    route: message.route, selector: message.selector, model_turns: message.model_turns, elapsed_ms: message.elapsed_ms,
  };
  const routes = {decision:'Decisión local', research:'Consulta de fuentes', reasoning:'Razonamiento'};
  const route = routes[message.route];
  const elapsed = Number.isFinite(message.elapsed_ms) ? (message.elapsed_ms/1000).toLocaleString('es-ES',{maximumFractionDigits:2}) + ' s' : '';
  const summary = route ? '<p class="trace-info">' + [route, message.selector === 'Laya' ? 'Laya' : '', elapsed].filter(Boolean).join(' · ') + '</p>' : '';
  return '<details class="agent-trace"><summary>Ver herramientas y resultados</summary>' + summary + '<pre>' +
    esc(JSON.stringify(trace, null, 2)) + '</pre></details>';
}

function sourceLinks(sources, esc) {
  return sources.filter(source => safeLink(source.url)).map(source => {
    const title = esc(source.title || source.url);
    const published = source.date ? new Date(source.date) : null;
    const date = published && Number.isFinite(+published) ? published.toLocaleDateString('es-ES') : '';
    const credit = [source.publisher,date].filter(Boolean).join(' · ');
    const publisher = credit ? '<small>' + esc(credit) + '</small>' : '';
    return '<a class="chat-source" target="_blank" rel="noopener noreferrer" href="' +
      esc(source.url) + '">' + icon('source') + '<span>' + publisher + '<strong>' + title +
      '</strong></span><span aria-hidden="true">↗</span></a>';
  }).join('');
}

function card(message, esc) {
  const {state, cmd_id: command, text, phase} = message;
  if (message.user) {
    return '<article class="chat-bubble chat-user"><small>Tú</small><p>' + esc(text) + '</p><button class="reuse-message" type="button" data-reuse>Volver a editar</button></article>';
  }
  if (state === 'PENDING') {
    return '<article class="chat-bubble chat-progress" data-progress>' +
      '<span class="chat-wave" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></span>' +
      '<p role="status" data-progress-text>' + esc(text) + '</p></article>';
  }
  if (phase === 'tool_result') {
    const tool = message.receipt?.name || message.name;
    return '<article class="chat-receipt">' + toolIcon(tool, 'chat-receipt-icon') +
      '<div><small>' + esc(toolName(tool)) + '</small><p>' +
      esc(text || message.out) + '</p></div></article>';
  }
  const status = states[state] ? '<span class="chat-state" data-state="' + esc(state) + '">' +
    esc(states[state]) + '</span>' : '';
  const confirm = command && state === 'AWAITING_CONFIRMATION'
    ? '<button class="chat-confirm" type="button" data-confirm="' + esc(command) + '">' +
      icon('lock') + 'Revisar y confirmar</button>' : '';
  const sources = sourceLinks(message.sources || [], esc);
  const lookup=(message.results||[]).find(receipt=>receipt.evidence?.retrieved_at||receipt.retrieved_at);
  const retrieved=lookup?.evidence?.retrieved_at||lookup?.retrieved_at;
  const provenance=retrieved?'<p class="lookup-provenance">'+icon('source')+'Consultado en esta petición · '+esc(new Date(retrieved).toLocaleString('es-ES'))+'</p>':'';
  const suggestion=lookup?.query_resolution?.suggested;
  const clarify=state==='NEEDS_INPUT'&&/^[A-Z]{3,8}$/.test(suggestion||'')?'<button type="button" data-resolve-org="'+esc(suggestion)+'">Sí, me refiero a '+esc(suggestion)+'</button>':'';
  const audio = message.browser_audio_id ? '<div class="chat-voice-clip" data-voice-clip="'+esc(message.browser_audio_id)+'"><button type="button" data-clip-play aria-label="Reproducir audio">▶</button><div class="clip-track"><input type="range" min="0" max="1000" value="0" data-clip-seek aria-label="Posición del audio"><small data-clip-time>0:00</small></div></div>' : '';
  const transcript = message.transcript ? '<details class="chat-transcript"><summary>He entendido tu voz</summary><p>'+esc(message.transcript)+'</p><button type="button" data-correct-voice="'+esc(message.transcript)+'">Corregir texto</button></details>' : '';
  return '<article class="chat-bubble chat-reply"><div class="chat-reply-head"><span class="chat-mark" aria-hidden="true"></span>' +
    '<strong>Raspi</strong>' + status + '</div><p>' + esc(text || message.out) + '</p>' + audio + confirm + transcript + clarify + provenance +
    (sources ? '<details class="chat-inline-sources" open><summary>Fuentes consultadas</summary>' + sources + '</details>' : '') +
    agentTrace(message, esc) + '</article>';
}

function toolActivity(result, esc) {
  const receipts = (result?.results || []).filter(item => item.name !== 'agent.enable_tools');
  if (!receipts.length) return '<p class="chat-quiet">Las acciones y consultas de Raspi aparecerán aquí.</p>';
  return '<ol class="chat-steps">' + receipts.map(item => {
    const status = states[item.state] || "Procesado";
    return '<li>' + toolIcon(item.name, 'chat-step-icon') +
      '<span><strong>' + esc(toolName(item.name)) + '</strong><small>' + esc(status) + '</small></span></li>';
  }).join('') + '</ol>';
}

function suggestions(entities) {
  const light = entities.find(entity => entity.class_ === 'light');
  const options = [{title: 'Conoce a Raspi', prompt: '¿Qué puedes hacer con lo que hay conectado?'}];
  if (light) {
    const target = light.name.toLowerCase();
    options.push({
      title: light.state?.on ? 'Apaga una luz' : 'Enciende una luz',
      prompt: (light.state?.on ? 'Apaga la ' : 'Enciende la ') + target.replace(/^la /, '') + '.',
    });
  }
  options.push({title: 'Pide un resumen', prompt: 'Busca las noticias de hoy y cuéntame dos titulares.'});
  return options;
}

export function renderConversation(main, options) {
  const {messages, entities, esc, send, newChat, confirm, listen, guest, busy, recording, playAudio} = options;
  const recent = [...messages].reverse().find(item => item.state === 'PENDING' || (item.protocol && !item.phase));
  const shortcuts = suggestions(entities);
  const previous = main.querySelector('.chat-log');
  const follow = !previous || previous.scrollHeight - previous.scrollTop - previous.clientHeight < 100;
  const oldScroll = previous?.scrollTop || 0;
  const draft = main.querySelector('.chat-composer input');
  const preserveFocus = draft && document.activeElement === draft;
  const value = draft?.value || '';
  const selection = [draft?.selectionStart || 0, draft?.selectionEnd || 0];

  const searching = recent?.state === 'PENDING' && (recent.results || []).some(item =>
    item.state === 'PENDING' && /^(web|news)\./.test(item.name || ''));
  const activity = searching ? 'searching' : busy ? 'working' : 'idle';
  const phase = recent?.status || (searching ? 'Buscando en internet…' : busy ? 'Un momento…' : options.voiceLabel || 'Conversación por texto o voz');
  main.innerHTML = '<section class="chat-stage" aria-labelledby="chat-title" data-activity="' + activity + '">' +
    '<header class="chat-banner signal-banner"><div><span class="chat-kicker"><i></i> Asistente local</span>' +
    '<h1 id="chat-title">Habla con Raspi</h1>' +
    '<p class="chat-stage-line">' + esc(phase) + '</p></div>' + voiceMeter() + '</header>' +
    '<div class="chat-layout"><div class="chat-thread"><div class="chat-thread-top"><strong>Conversación</strong>' +
    '<small id="chat-voice-state">' + esc(options.voiceLabel || "Voz preparada") + '</small>' +
    '<button type="button" class="chat-new" data-new-chat' + (busy || !newChat ? ' disabled' : '') + '>＋ Nuevo chat</button></div>' +
    '<div class="chat-log" role="log" aria-label="Conversación con Raspi" aria-live="polite">' +
    (messages.length ? messages.map(message => card(message, esc)).join('') :
      '<div class="chat-welcome"><span class="chat-mark" aria-hidden="true"></span>' +
      '<h2>¿Qué necesitas?</h2><p>Puedes encender una luz, consultar tu agenda o buscar algo en la web.</p></div>') +
    '</div><form class="chat-composer'+(recording?' is-recording':'')+'">'+(recording?'<button type="button" data-record-cancel aria-label="Cancelar grabación">×</button><div class="record-wave" data-record-wave aria-hidden="true">'+Array.from({length:42},()=>'<i></i>').join('')+'</div><span class="record-time" data-record-time>0:00</span><button type="button" class="chat-send" data-record-send aria-label="Enviar grabación">'+icon('send')+'</button>':'<label><span class="sr-only">Tu mensaje</span>' +
    '<input name="text" placeholder="Escribe a Raspi…" maxlength="4000" required autocomplete="off"></label>' +
    (guest ? '' : '<button type="button" data-talk class="chat-mic" aria-label="Hablar desde este dispositivo" title="Usar el micrófono de este dispositivo"' + (busy ? ' disabled' : '') + '>' +
      icon('mic') + '</button>') +
    '<button class="chat-send" aria-label="Enviar" title="Enviar"' + (busy ? ' disabled' : '') + '>' +
    icon('send') + '</button>')+'</form></div>' +
    '<div class="chat-side"><section><h2>En esta petición</h2>' + toolActivity(recent, esc) +
    '</section><section><h2>Puedes probar</h2><div class="chat-shortcuts">' +
    shortcuts.map((item, index) => '<button type="button" data-suggest="' + index + '"' +
      (busy ? ' disabled' : '') + '>' + esc(item.title) + '<span aria-hidden="true">↗</span></button>').join('') +
    '</div></section></div></div></section>';

  const input = main.querySelector('.chat-composer input');
  if(input)input.value = value;
  if (input && preserveFocus) {
    input.focus({preventScroll: true});
    input.setSelectionRange(...selection);
  }
  main.querySelector('form').onsubmit = event => {
    event.preventDefault();
    if(!input)return;
    const text = input.value.trim();
    if (text && !busy) {
      input.value = '';
      send(text);
    }
  };
  main.querySelector('[data-new-chat]')?.addEventListener('click', newChat);
  main.querySelector('[data-talk]')?.addEventListener('click', listen);
  main.querySelector('[data-record-cancel]')?.addEventListener('click',()=>recording?.cancel());
  main.querySelector('[data-record-send]')?.addEventListener('click',()=>recording?.stop());
  main.querySelectorAll('[data-voice-clip]').forEach(node=>node.querySelector('[data-clip-play]').onclick=()=>playAudio?.(node.dataset.voiceClip));
  main.querySelectorAll('[data-suggest]').forEach(button => {
    button.onclick = () => send(shortcuts[Number(button.dataset.suggest)].prompt);
  });
  main.querySelectorAll('[data-confirm]').forEach(button => {
    button.onclick = () => confirm(messages.find(message => message.cmd_id === button.dataset.confirm));
  });
  main.querySelectorAll('[data-resolve-org]').forEach(button=>{button.onclick=()=>send("¿Quién es el director de "+button.dataset.resolveOrg+"?");});
  main.querySelectorAll('[data-correct-voice]').forEach(button=>{
    button.onclick=()=>{if(input){input.value=button.dataset.correctVoice;input.focus();}};
  });
  for(const b of main.querySelectorAll('[data-reuse]'))b.onclick=()=>{if(input){input.value=b.closest('article').querySelector('p').textContent;input.focus();input.setSelectionRange(input.value.length,input.value.length);}};
  const log = main.querySelector('.chat-log');
  log.scrollTop = follow ? log.scrollHeight : oldScroll;
}
