import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInThisContext} from 'node:vm';
import {gzipSync} from 'node:zlib';

const source = readFileSync(new URL('../scripts/browser_model_loader.js', import.meta.url), 'utf8');
const load = runInThisContext(source + '\nheyRaspiLoadModel;');
const prefix = 'vosk-model-small-es-0.42/';
const required = ['am/final.mdl', 'conf/model.conf', 'conf/mfcc.conf', 'graph/HCLr.fst', 'graph/Gr.fst'];
function tar(names) {
  const blocks = [];
  for (const name of names) {
    const h = Buffer.alloc(512);
    const data = Buffer.from('contents:' + name);
    h.write(prefix + name, 0);
    h.write(data.length.toString(8).padStart(11, '0') + '\0', 124);
    h.fill(32, 148, 156);
    h[156] = 48;
    h.write(h.reduce((a,b) => a+b, 0).toString(8).padStart(6,'0') + '\0 ', 148);
    blocks.push(h, data, Buffer.alloc((512 - data.length % 512) % 512));
  }
  return Buffer.concat([...blocks, Buffer.alloc(1024)]);
}
function fakeFs() {
  const files = new Map(), dirs = new Set();
  return {files, mkdirTree(path) {dirs.add(path);}, writeFile(path,data) {
    assert(dirs.has(path.slice(0,path.lastIndexOf('/'))));
    files.set(path,Buffer.from(data));
  }, stat(path) {return {mode:0o100644,size:files.get(path).length};}, isFile(mode) {return mode === 0o100644;}};
}
async function withArchive(raw, names, error) {
  const zipped = gzipSync(raw);
  globalThis.fetch = async () => new Response(new ReadableStream({start(c) {
    for(let i=0;i<zipped.length;i+=7)c.enqueue(zipped.subarray(i,i+7));
    c.close();
  }}));
  const FS = fakeFs();
  const task = load({FS}, 'https://grupo05.local:8765/static/wake-assets/model.tar.gz', '/vosk/model');
  if(error) await assert.rejects(task,error);
  else {
    await task;
    for(const name of names) assert.equal(FS.files.get('/vosk/model/'+name).toString(),'contents:'+name);
  }
}
await withArchive(tar(required), required);
await withArchive(tar(required.slice(1)), [], /Falta el archivo/);
await withArchive(tar([...required, '../bad']), [], /Ruta del modelo/);
await withArchive(tar([...required,required[0]]), [], /Ruta del modelo/);
await withArchive(tar(required).subarray(0,700), [], /incompleto/);
const damaged=tar(required); damaged[1]^=1;
await withArchive(damaged, [], /Cabecera tar dañada/);
console.log('6 model loader tests passed');
