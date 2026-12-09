# Visor de la casa

El navegador carga una copia local de Three.js 0.180.0 y GLTFLoader. La licencia está en [three-LICENSE.txt](three-LICENSE.txt).

Para reproducir el módulo, instala las versiones exactas en un directorio temporal.

```sh
npm install three@0.180.0 esbuild@0.25.12
```

Guarda esta entrada como `entry.js` en ese directorio.

```js
export {Plane, Box3, BoxGeometry, CanvasTexture, CircleGeometry, CylinderGeometry, DirectionalLight, ExtrudeGeometry, Group, HemisphereLight, InstancedMesh, LoadingManager, MathUtils, Mesh, MeshBasicMaterial, MeshStandardMaterial, Object3D, OrthographicCamera, PCFSoftShadowMap, PlaneGeometry, Raycaster, SRGBColorSpace, Scene, ShadowMaterial, Shape, SphereGeometry, Vector2, Vector3, WebGLRenderer} from 'three';
export {GLTFLoader} from 'three/examples/jsm/loaders/GLTFLoader.js';
export {RoundedBoxGeometry} from 'three/examples/jsm/geometries/RoundedBoxGeometry.js';
```

```sh
npx esbuild entry.js --bundle --minify --format=esm --legal-comments=inline --outfile=three-house.js
```

Copia `three-house.js` a este directorio. El asistente funciona con Python y el navegador puede dibujar la casa sin acceder a un CDN.
