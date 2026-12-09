import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
const source=await readFile(new URL('../src/heyraspi/web/static/browser-wake.js',import.meta.url),'utf8');
const {wakePhrase,BrowserWake}=await import('data:text/javascript;base64,'+Buffer.from(source).toString('base64'));
for(const text of ['Oye, Raspi.','oye raspí','hey raspi','oye raspi enciende la luz','oye rasp y','oye ras pi'])assert.equal(wakePhrase(text),true,text);
for(const text of ['patata','raspi','oye','oye ra','oye radio','dije oye raspi','enciende la luz'])assert.equal(wakePhrase(text),false,text);
console.log('Wake phrase: 13 casos correctos.');

let activations=0, permitted=true, removed=0, stopped=0;
const callbacks={};
class Recognizer {
  on(event,callback){callbacks[event]=callback;}
  remove(){removed++;}
}
const wake=new BrowserWake({activate:()=>activations++,allowed:()=>permitted,changed:()=>{}});
wake.model={KaldiRecognizer:Recognizer,terminate(){}};
wake.context={sampleRate:16000,close:()=>Promise.resolve()};
wake.stream={getTracks:()=>[{stop(){stopped++;}}]};
wake.state='on';
wake.makeRecognizer();
permitted=false;
callbacks.partialresult({result:{partial:'oye raspi'}});
assert.equal(activations,0);
permitted=true;
const stale=callbacks.partialresult;
stale({result:{partial:'oye raspi'}});
stale({result:{partial:'oye raspi'}});
assert.equal(activations,1,'no duplicate activation');
assert.equal(removed,1);
wake.makeRecognizer();
wake.stop();
callbacks.partialresult({result:{partial:'oye raspi'}});
assert.equal(activations,1,'no activation after stop');
assert.equal(stopped,1);
assert.equal(wake.state,'off');
console.log('Wake gating, duplicate prevention and teardown: OK');
