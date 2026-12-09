// Inlined into the dedicated Vosk worker by install_browser_wake.py.
// Read our installer-generated tar.gz directly into Emscripten MEMFS.
async function heyRaspiLoadModel(Vosk, url, root) {
  const prefix = 'vosk-model-small-es-0.42/';
  const maxBytes = 250_000_000;
  const required = ['am/final.mdl', 'conf/model.conf', 'conf/mfcc.conf', 'graph/HCLr.fst', 'graph/Gr.fst'];
  if (typeof DecompressionStream !== 'function') throw Error('Este navegador no admite descompresión gzip local.');
  const response = await fetch(url);
  if (!response.ok || !response.body) throw Error('Descarga del modelo: HTTP ' + response.status);
  const reader = response.body.pipeThrough(new DecompressionStream('gzip')).getReader();
  let chunk = new Uint8Array(0), offset = 0, total = 0;
  async function take(size) {
    const result = new Uint8Array(size);
    let written = 0;
    while (written < size) {
      if (offset === chunk.length) {
        const next = await reader.read();
        if (next.done) throw Error('Archivo del modelo incompleto.');
        chunk = next.value;
        offset = 0;
        total += chunk.length;
        if (total > maxBytes + 1_000_000) throw Error('Archivo del modelo demasiado grande.');
      }
      const count = Math.min(size - written, chunk.length - offset);
      result.set(chunk.subarray(offset, offset + count), written);
      offset += count;
      written += count;
    }
    return result;
  }
  const ascii = bytes => new TextDecoder().decode(bytes).replace(/\0.*$/s, '');
  function octal(bytes) {
    const value = ascii(bytes).trim();
    if (!/^[0-7]+$/.test(value)) throw Error('Cabecera tar inválida.');
    return Number.parseInt(value, 8);
  }
  const files = new Set();
  const fs = Vosk.FS;
  try {
    fs.mkdirTree(root);
    while (true) {
      const header = await take(512);
      if (header.every(byte => byte === 0)) {
        if (!(await take(512)).every(byte => byte === 0)) throw Error('Fin del archivo tar inválido.');
        if (chunk.subarray(offset).some(byte => byte !== 0)) throw Error('Datos inesperados al final del tar.');
        while (true) {
          const next = await reader.read();
          if (next.done) break;
          total += next.value.length;
          if (total > maxBytes + 1_000_000 || next.value.some(byte => byte !== 0)) throw Error('Fin del modelo inválido.');
        }
        break;
      }
      const sum = header.reduce((n, byte, i) => n + (i >= 148 && i < 156 ? 32 : byte), 0);
      if (sum !== octal(header.subarray(148, 156))) throw Error('Cabecera tar dañada.');
      const name = ascii(header.subarray(0, 100));
      const size = octal(header.subarray(124, 136));
      const path = name.slice(prefix.length);
      if (!name.startsWith(prefix) || !path || path.split('/').some(part => !/^[A-Za-z0-9_.-]+$/.test(part) || part === '.' || part === '..') || files.has(path)) {
        throw Error('Ruta del modelo no válida: ' + name);
      }
      if (![0, 48].includes(header[156]) || size <= 0 || size > 100_000_000) throw Error('Entrada tar inválida: ' + name);
      const target = root + '/' + path;
      fs.mkdirTree(target.slice(0, target.lastIndexOf('/')));
      fs.writeFile(target, await take(size));
      const stat = fs.stat(target);
      if (!fs.isFile(stat.mode) || stat.size !== size) throw Error('Archivo del modelo no escrito: ' + path);
      files.add(path);
      const padding = (512 - size % 512) % 512;
      if (padding) await take(padding);
    }
    for (const path of required) {
      if (!files.has(path)) throw Error('Falta el archivo del modelo: ' + path);
    }
    console.info('HEY RASPI: modelo español preparado en MEMFS (' + files.size + ' archivos).');
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
