function renderDialog(dialog, html) {
  dialog.innerHTML = html;
  dialog.querySelector('[data-close]').onclick = () => dialog.close();
  if (!dialog.open) dialog.showModal();
}

async function linkRealDevice(ctx, source, target) {
  await ctx.api('/devices/' + encodeURIComponent(source.entity_id) + '/link-real', 'POST', {target});
  ctx.dialog.close();
  await ctx.refresh();
}

export async function connectRealDevice(ctx, source, advanced) {
  const {dialog, esc} = ctx;
  const [inventory, plan] = await Promise.all([ctx.api('/entities'), ctx.api('/home/plan')]);
  const assigned = new Set(plan.fixtures.map(fixture => fixture.linked_id));
  const options = inventory.filter(entity =>
    entity.simulated === false && !entity.fixture_id &&
    entity.class_ === source.class_ && !assigned.has(entity.entity_id)
  );
  const canRegister = ['light', 'sensor'].includes(source.class_);
  const choice = options.length
    ? '<label>Dispositivo real<select required name="target"><option value="">Selecciona un equipo</option>' +
      options.map(entity => '<option value="' + esc(entity.entity_id) + '">' +
        esc(entity.name) + (entity.area ? ' · ' + esc(entity.area) : '') +
        (entity.availability === 'offline' ? ' · Sin respuesta' : '') + '</option>').join('') +
      '</select></label>'
    : '<p>Aún no hay equipos reales de este tipo disponibles para enlazar.</p>';
  renderDialog(dialog, '<h2>Conectar ' + esc(source.name) + '</h2>' +
    '<p>Se conserva su posición en el plano. El equipo real ocupará el lugar de la simulación.</p>' +
    '<form>' + choice + '<p class="error" role="alert"></p><div class="dialog-actions">' +
    '<button type="button" data-close>Cancelar</button>' +
    (advanced ? '<button type="button" data-advanced>Opciones de conexión</button>' : '') +
    (canRegister ? '<button type="button" data-new>Registrar equipo real</button>' : '') +
    (options.length ? '<button type="submit" class="primary">Vincular</button>' : '') + '</div></form>');
  if (advanced) dialog.querySelector('[data-advanced]').onclick = () => {
    dialog.close();
    advanced();
  };
  if (canRegister) dialog.querySelector('[data-new]').onclick = () => addRealDevice(ctx, source);
  const form = dialog.querySelector('form');
  if (options.length) form.onsubmit = async event => {
    event.preventDefault();
    const button = form.querySelector('[type="submit"]');
    button.disabled = true;
    try {
      await linkRealDevice(ctx, source, form.elements.target.value);
    } catch (error) {
      form.querySelector('[role="alert"]').textContent = error.message;
      button.disabled = false;
    }
  };
}

export function addRealDevice(ctx, source = null) {
  const {dialog} = ctx;
  renderDialog(dialog, '<h2>Añadir real</h2><form>' +
    '<label>Tipo de conexión<select name="transport" required>' +
    '<option value="">Selecciona un tipo</option><option value="mqtt">MQTT (Wi-Fi)</option>' +
    '<option disabled>Zigbee · pendiente de integración</option></select></label>' +
    '<p>Para un ESP32 u otro equipo compatible con el contrato MQTT de Raspi, usa MQTT.</p>' +
    '<div class="dialog-actions"><button type="button" data-close>Cancelar</button>' +
    '<button class="primary" type="submit">Continuar</button></div></form>');
  dialog.querySelector('form').onsubmit = event => {
    event.preventDefault();
    if (event.currentTarget.elements.transport.value === 'mqtt') enrollMqtt(ctx, source);
  };
}

function enrollMqtt(ctx, source) {
  const {dialog, esc} = ctx;
  renderDialog(dialog, '<h2>Añadir dispositivo MQTT</h2><form>' +
    '<label>ID MQTT del equipo<input name="node_id" required maxlength="40" pattern="[a-z0-9_]+" autocomplete="off"></label>' +
    '<label>Nombre en el panel<input name="name" required maxlength="60"></label>' +
    '<label>Habitación<input name="area" required maxlength="60"></label>' +
    '<fieldset><legend>Capacidades</legend><label><input type="checkbox" name="light"> Luz de encendido y apagado</label>' +
    '<label><input type="checkbox" name="sensor"> Temperatura y humedad</label></fieldset>' +
    '<p role="alert" class="error"></p><div class="dialog-actions"><button type="button" data-close>Cancelar</button>' +
    '<button type="submit" class="primary">Registrar y mostrar credenciales</button></div></form>');
  const form = dialog.querySelector('form');
  if (source) {
    const required = form.elements[source.class_];
    if (required) required.checked = required.disabled = true;
    form.elements.name.value = source.name.slice(0, 51) + ' (equipo)';
    form.elements.area.value = source.area || '';
  }
  form.onsubmit = async event => {
    event.preventDefault();
    const data = form.elements, submit = form.querySelector('[type="submit"]');
    submit.disabled = true;
    try {
      const mqtt = await ctx.api('/devices/physical', 'POST', {
        node_id: data.node_id.value, name: data.name.value, area: data.area.value,
        light: data.light.checked, sensor: data.sensor.checked
      });
      if (!dialog.open || !form.isConnected) return;
      renderDialog(dialog, '<h2>Configura MQTT en el equipo</h2>' +
        '<p>Guarda estos datos en el equipo. Aparecerá disponible al conectarse al broker.</p>' +
        '<dl><dt>Servidor</dt><dd>' + esc(mqtt.host) + '</dd><dt>Puerto</dt><dd>' + esc(mqtt.port) + '</dd>' +
        '<dt>Usuario</dt><dd>' + esc(mqtt.username) + '</dd><dt>Contraseña MQTT</dt><dd><code>' +
        esc(mqtt.password) + '</code></dd></dl><p role="alert" class="error"></p><div class="dialog-actions">' +
        '<button type="button" data-close>Cerrar</button>' +
        (source ? '<button type="button" data-link class="primary">Vincular al simulado</button>' : '') + '</div>');
      const credentials = dialog.firstElementChild;
      dialog.addEventListener('close', () => {
        if (credentials.isConnected) dialog.replaceChildren();
      }, {once: true});
      if (source) dialog.querySelector('[data-link]').onclick = async event => {
        const button = event.currentTarget;
        button.disabled = true;
        try {
          await linkRealDevice(ctx, source, source.class_ + '.' + mqtt.node_id);
        } catch (error) {
          if (button.isConnected) {
            dialog.querySelector('[role="alert"]').textContent = error.message;
            button.disabled = false;
          }
        }
      };
      await ctx.refresh();
    } catch (error) {
      if (form.isConnected) {
        form.querySelector('[role="alert"]').textContent = error.message;
        submit.disabled = false;
      }
    }
  };
}
