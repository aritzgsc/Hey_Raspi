// Ilustración vectorial del asistente, compartida por Inicio y Conversación.
export function signalScene(id) {
  return `<svg class="signal-scene" viewBox="0 0 640 360" fill="none" aria-hidden="true" focusable="false">
    <defs>
      <radialGradient id="${id}-halo">
        <stop offset="0" stop-color="#2cfadc" stop-opacity=".22"/>
        <stop offset=".62" stop-color="#a99aff" stop-opacity=".14"/>
        <stop offset="1" stop-color="#8778ff" stop-opacity="0"/>
      </radialGradient>
      <radialGradient id="${id}-glass" cx="0.36" cy="0.27" r=".78">
        <stop offset="0" stop-color="#4bdec5"/>
        <stop offset=".32" stop-color="#174c58"/>
        <stop offset=".73" stop-color="#132941"/>
        <stop offset="1" stop-color="#361e67"/>
      </radialGradient>
      <linearGradient id="${id}-neon" x1="226" y1="102" x2="416" y2="263" gradientUnits="userSpaceOnUse">
        <stop stop-color="#c6fff2"/><stop offset=".38" stop-color="#66f1d4"/>
        <stop offset=".77" stop-color="#baa6ff"/><stop offset="1" stop-color="#f4aaea"/>
      </linearGradient>
      <linearGradient id="${id}-sweep" x1="160" y1="77" x2="497" y2="281" gradientUnits="userSpaceOnUse">
        <stop stop-color="#a89afa" stop-opacity="0"/><stop offset=".52" stop-color="#a89afa" stop-opacity=".6"/>
        <stop offset="1" stop-color="#7dfbe0" stop-opacity=".1"/>
      </linearGradient>
      <pattern id="${id}-dots" width="22" height="22" patternUnits="userSpaceOnUse">
        <circle cx="2" cy="2" r=".8" fill="#7be9d3" opacity=".23"/>
      </pattern>
    </defs>
    <ellipse cx="332" cy="180" rx="260" ry="179" fill="url(#${id}-halo)"/>
    <path d="M102 73H543V298H102z" fill="url(#${id}-dots)"/>
    <g stroke="#9eabdd" stroke-opacity=".18">
      <path d="M126 71h30m-30 0v23m407 186v23m0 0h-30M178 181h304m-152-127v248"/>
      <ellipse cx="330" cy="181" rx="216" ry="95" transform="rotate(-14 330 181)"/>
      <ellipse cx="330" cy="181" rx="204" ry="81" transform="rotate(23 330 181)" stroke-dasharray="3 7"/>
      <circle cx="330" cy="181" r="122" stroke-dasharray="1 6"/>
    </g>
    <path class="scene-sweep" d="M116 224c8-42 101-110 213-142 100-29 205-28 215 6 14 46-101 117-213 150-104 30-206 26-215-14Z"
      stroke="url(#${id}-sweep)" stroke-width="2.5" stroke-dasharray="62 13 5 12"/>
    <g class="scene-tracer">
      <circle cx="330" cy="56" r="5" fill="#71ffe0"/>
      <circle cx="330" cy="56" r="11" fill="#71ffe0" opacity=".15"/>
      <circle cx="331" cy="306" r="3" fill="#b9a0ff"/>
    </g>
    <circle class="scene-pulse" cx="330" cy="181" r="103" stroke="#7effe5" stroke-width="1.4" opacity=".38"/>
    <circle cx="330" cy="181" r="96" fill="url(#${id}-glass)" stroke="url(#${id}-neon)" stroke-width="1.8"/>
    <circle cx="330" cy="181" r="82" stroke="#beebee" stroke-opacity=".33"/>
    <circle cx="330" cy="181" r="67" stroke="#91f8dc" stroke-opacity=".3" stroke-dasharray="3 7"/>
    <path d="M261 133c22-31 63-40 94-28" stroke="#c0fff0" stroke-width="2" stroke-linecap="round" opacity=".55"/>
    <g class="scene-wave" stroke="url(#${id}-neon)" stroke-width="7" stroke-linecap="round">
      <path d="M292 173v16"/><path d="M311 163v36"/><path d="M330 152v58"/>
      <path d="M349 164v34"/><path d="M368 173v16"/>
    </g>
    <g class="scene-node scene-node-a" transform="translate(151 121)">
      <circle r="27" fill="#142542" stroke="#a79bff" stroke-opacity=".65"/>
      <circle r="20" fill="#9482ff" fill-opacity=".12"/>
      <path d="M-9 0h18M0-9v18m-7-16 14 14m0-14-14 14" stroke="#d5c8ff" stroke-width="1.5" stroke-linecap="round"/>
    </g>
    <g class="scene-node scene-node-b" transform="translate(500 112)">
      <circle r="26" fill="#352a3d" stroke="#ffbd82" stroke-opacity=".72"/>
      <circle r="19" fill="#ffad7f" fill-opacity=".14"/>
      <path d="M-7 4V-9l13-2V3m-13 1c0 4-8 5-8 1 0-3 6-5 8-3m13 1c0 4-8 5-8 1 0-3 6-5 8-3" transform="translate(4 1) scale(.76)"
        stroke="#ffd0a0" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
    </g>
    <g class="scene-node scene-node-c" transform="translate(490 263)">
      <circle r="28" fill="#152f3d" stroke="#65e9da" stroke-opacity=".69"/>
      <circle r="20" fill="#65e9da" fill-opacity=".12"/>
      <circle r="11" stroke="#9dfce9" stroke-width="1.5"/>
      <ellipse rx="5" ry="11" stroke="#9dfce9" stroke-width="1.5"/>
      <path d="M-11 0h22" stroke="#9dfce9" stroke-width="1.5"/>
    </g>
    <g class="scene-stars" fill="#e4f5ff">
      <circle cx="196" cy="245" r="2"/><circle cx="218" cy="97" r="2.5"/>
      <circle cx="403" cy="63" r="2"/><circle cx="469" cy="194" r="2"/>
      <circle cx="420" cy="286" r="2"/><circle cx="553" cy="179" r="1.5"/>
      <path d="M232 258v14m-7-7h14M552 214v11m-5.5-5.5h11" stroke="#d4bcff" stroke-linecap="round"/>
    </g>
  </svg>`;
}
