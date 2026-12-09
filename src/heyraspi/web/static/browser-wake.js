// Optional offline recognition. Ambient microphone samples never leave this client.
export function wakePhrase(text) {
  const clean=String(text||'').normalize('NFD').replace(/\p{M}/gu,'').toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu,' ').trim();
  return /^(?:oye|hey) (?:raspi|raspy|ras pi|rasp i|rasp y|ras y|raspe|raspberry)(?: |$)/u.test(clean);
}
let libraryPromise;
async function loadLibrary(){
  if(!libraryPromise)libraryPromise=(async()=>{
    const check=await fetch('/static/wake-assets/ready.json');
    if(!check.ok||(await check.json()).layout!==4)throw Error('Actualiza los recursos de voz en la Pi con python scripts/install_browser_wake.py.');
    if(window.Vosk?.Model)return window.Vosk;
    await new Promise((resolve,reject)=>{
      const script=document.createElement('script');
      script.src='/static/wake-assets/vosk.js';
      script.onload=resolve;
      script.onerror=()=>{script.remove();reject(Error('No se pudo cargar el reconocedor local.'));};
      document.head.append(script);
    });
    if(!window.Vosk?.Model)throw Error('El reconocedor local no está disponible.');
    return window.Vosk;
  })().catch(error=>{libraryPromise=null;throw error;});
  return libraryPromise;
}

export class BrowserWake {
  constructor({activate,allowed,changed}){
    this.activate=activate;
    this.allowed=allowed;
    this.changed=changed;
    this.generation=0;
    this.state='off';
  }
  setState(state,detail=''){this.state=state;this.changed(state,detail);}
  async start(){
    if(this.state==='loading'||this.state==='on')return;
    if(!window.isSecureContext||!navigator.mediaDevices?.getUserMedia){
      throw Error('La escucha del navegador necesita HTTPS de confianza (o localhost) y permiso del micrófono.');
    }
    const generation=++this.generation;
    this.setState('loading');
    try{
      const Context=window.AudioContext||window.webkitAudioContext;
      if(!Context)throw Error('Web Audio no está disponible.');
      this.context=new Context();
      await this.context.resume();
      if(generation!==this.generation)return;
      const stream=await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,noiseSuppression:true,channelCount:1}});
      if(generation!==this.generation){stream.getTracks().forEach(t=>t.stop());return;}
      this.stream=stream;
      for(const track of stream.getAudioTracks()){
        track.addEventListener('ended',()=>{
          if(generation!==this.generation)return;
          this.stop();
          this.setState('error','El micrófono se ha desconectado. Vuelve a activar Oye Raspi.');
        },{once:true});
      }
      const Vosk=await loadLibrary();
      if(generation!==this.generation)return;
      const model=new Vosk.Model(new URL('/static/wake-assets/model.tar.gz',location.origin).href,-1);
      this.model=model;
      await new Promise((resolve,reject)=>{
        const timeout=setTimeout(()=>reject(Error('El modelo local no ha terminado de cargar.')),120000);
        model.on('load',event=>{
          clearTimeout(timeout);
          if(event.result)resolve();else reject(Error('No se pudo abrir el modelo español.'));
        });
        model.on('error',event=>{
          clearTimeout(timeout);
          reject(Error('Reconocedor local: '+(event?.error||'error de inicialización (consulta el registro del worker)')));
        });
        model.worker?.addEventListener('error',event=>{
          clearTimeout(timeout);
          reject(Error('No se pudo iniciar el worker de voz: '+(event.message||'error de carga')));
        },{once:true});
        if(model.ready){clearTimeout(timeout);resolve();}
      });
      if(generation!==this.generation){try{model.terminate();}catch{}return;}
      model.setLogLevel(-1);
      this.source=this.context.createMediaStreamSource(stream);
      this.processor=this.context.createScriptProcessor(4096,1,1);
      this.silent=this.context.createGain();
      this.silent.gain.value=0;
      this.source.connect(this.processor);
      this.processor.connect(this.silent);
      this.silent.connect(this.context.destination);
      this.processor.onaudioprocess=event=>{
        if(this.state!=='on')return;
        if(!this.allowed()){
          if(this.recognizer){this.recognizer.remove();this.recognizer=null;}
          return;
        }
        try{
          if(!this.recognizer)this.makeRecognizer();
          this.recognizer.acceptWaveform(event.inputBuffer);
        }catch(error){this.stop();this.setState('error',error.message);}
      };
      this.setState('on');
    }catch(error){
      if(generation===this.generation){this.stop();this.setState('error',error.message);}
    }
  }
  makeRecognizer(){
    const recognizer=new this.model.KaldiRecognizer(this.context.sampleRate);
    this.recognizer=recognizer;
    const detect=message=>{
      if(this.recognizer!==recognizer||this.state!=='on'||!this.allowed())return;
      if(!wakePhrase(message.result?.partial||message.result?.text))return;
      this.recognizer=null;
      recognizer.remove();
      this.activate(this.stream);
    };
    recognizer.on('partialresult',detect);
    recognizer.on('result',detect);
    recognizer.on('error',()=>{if(this.recognizer===recognizer){this.stop();this.setState('error','No se pudo reconocer la frase de activación. Usa el micrófono manual.');}});
  }
  stop(){
    ++this.generation;
    if(this.processor){this.processor.onaudioprocess=null;try{this.processor.disconnect();}catch{}}
    try{this.source?.disconnect();}catch{}
    try{this.silent?.disconnect();}catch{}
    if(this.recognizer){try{this.recognizer.remove();}catch{}}
    if(this.model){
      try{this.model.terminate();}catch{}
      // Version 0.0.8 stores the worker as a normal property. Force teardown if
      // loading or an inference failed, rather than leaving a background worker.
      try{this.model.worker?.terminate?.();}catch{}
    }
    this.stream?.getTracks().forEach(t=>t.stop());
    this.context?.close().catch(()=>{});
    this.context=this.stream=this.model=this.recognizer=this.source=this.processor=this.silent=null;
    this.setState('off');
  }
}
