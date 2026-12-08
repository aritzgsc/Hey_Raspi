import {glyph} from './design.js';

const roleNames = {admin:'Administrador',member:'Miembro',guest:'Invitado'};

function secretField(name, label, autocomplete, min = 1) {
  const id = `secret-${name}`;
  return `<div class="secret-field"><label for="${id}">${label}</label><div class="secret-entry">
    <input id="${id}" name="${name}" type="password" autocomplete="${autocomplete}" minlength="${min}" maxlength="128" required>
    <button type="button" data-reveal="${id}" aria-label="Mostrar ${label.toLowerCase()}" aria-pressed="false">Ver</button>
  </div></div>`;
}

function bindSecrets(host) {
  for (const toggle of host.querySelectorAll('[data-reveal]')) {
    const input = host.querySelector('#'+toggle.dataset.reveal);
    toggle.onclick = () => {
      const showing = input.type === 'password';
      input.type = showing ? 'text' : 'password';
      toggle.setAttribute('aria-pressed',String(showing));
      toggle.textContent = showing ? 'Ocultar' : 'Ver';
    };
  }
}

function accessScreen({root, setup, api, brand, esc, enter}) {
  document.body.dataset.auth = 'true';
  const token = new URLSearchParams(location.hash.slice(1)).get('setup') || '';
  if (token) history.replaceState(null,'',location.pathname);
  function show(mode, focus = false) {
    const creating = mode !== 'login';
    const control = (value,label) => `<button type="button" data-mode="${value}" aria-pressed="${mode===value}">${label}</button>`;
    root.innerHTML = `<div class="auth-layout account-access"><section class="auth-scene" aria-label="Raspi">
      ${brand()}<div class="door-title"><h2>${setup?'La primera cuenta':creating?'Tu invitación':'¿Primera visita?'}</h2><p>${setup?'Después podrás invitar a las personas que viven contigo.':creating?'Cada código sirve para una persona y dura 24 horas.':'Pide un código a quien administra la casa y elige «Registrarme».'}</p></div>
      <img class="auth-house" src="/static/casa.webp" alt=""></section>
      <main id="main" class="auth" tabindex="-1">
        ${setup?'':`<div class="access-switch" role="group" aria-label="Acceso a la casa">${control('login','Iniciar sesión')}${control('register','Registrarme')}</div>`}
        <h1>${setup?'Prepara tu casa':creating?'Crea tu cuenta':'Entra en Raspi'}</h1>
        <p class="access-desc">${setup?'Crea la primera cuenta para administrar esta casa.':creating?'Usa la invitación de la persona que administra la casa.':'Usa la cuenta que tienes en esta casa.'}</p>
        <form id="auth-form">
          ${creating?'<label>Tu nombre<input name="display_name" autocomplete="name" maxlength="60" placeholder="Cómo quieres que te llame Raspi" required></label>':''}
          <label>Usuario<input name="username" autocomplete="username" autocapitalize="none" spellcheck="false" maxlength="32" pattern="[a-z][a-z0-9_]{2,31}" required ${creating?'aria-describedby="username-help"':''}></label>
          ${creating?'<small class="field-tip" id="username-help">De 3 a 32 caracteres. Empieza con una letra minúscula y usa letras minúsculas, números o guion bajo.</small>':''}
          ${secretField('password','Contraseña',creating?'new-password':'current-password',creating?12:1)}
          ${creating?'<small class="field-tip">Usa al menos 12 caracteres.</small>':''}
          ${setup?`<label>Clave del primer arranque<input name="setup_token" type="password" value="${esc(token)}" autocomplete="off" required></label><small class="field-tip">Está en el archivo de primer arranque de este equipo.</small>`:''}
          ${mode==='register'?'<label>Código de invitación<input name="code" autocomplete="one-time-code" autocapitalize="characters" spellcheck="false" maxlength="64" placeholder="XXXX-XXXX-XXXX-XXXX" required></label>':''}
          <p class="error" role="alert"></p><button class="primary" type="submit">${creating?'Crear mi cuenta':'Entrar'} ${glyph('arrow')}</button>
        </form>
        ${creating?'':'<details class="access-help"><summary>He olvidado mi contraseña</summary><p>Pide a quien administra este equipo que siga «He olvidado la contraseña» en la guía de resolución de problemas de Raspi. Necesitará tu usuario.</p></details>'}
      </main></div>`;
    for (const button of root.querySelectorAll('.access-switch button')) {
      button.onclick = () => {if (button.dataset.mode!==mode) show(button.dataset.mode,true);};
    }
    const form = root.querySelector('#auth-form');
    bindSecrets(form);
    if (focus) form.querySelector('input').focus();
    form.onsubmit = async event => {
      event.preventDefault();
      const data = Object.fromEntries(new FormData(form));
      const submit = form.querySelector('[type="submit"]');
      submit.disabled = true;
      for (const tab of root.querySelectorAll('[data-mode]')) tab.disabled = true;
      form.querySelector('[role="alert"]').textContent = '';
      try {
        if (setup) await api('/setup/admin','POST',data);
        const result = mode==='register' ? await api('/auth/register','POST',data)
          : await api('/auth/login','POST',{username:data.username,password:data.password});
        await enter(result.csrf,setup);
      } catch(error) {
        form.querySelector('[role="alert"]').textContent = error.message;
      } finally {
        submit.disabled = false;
        for (const tab of root.querySelectorAll('.access-switch button')) tab.disabled = false;
      }
    };
  }
  show(setup?'setup':'login');
}

function initials(name) {
  const parts = name.trim().split(/\s+/u);
  return (Array.from(parts[0])[0] + (parts.length>1?Array.from(parts.at(-1))[0]:'')).toLocaleUpperCase('es');
}

function profilePanel(me,esc) {
  return `<section class="settings-block scope-panel account-card">
    <div class="identity-head"><div class="identity-avatar" aria-hidden="true">${esc(initials(me.display_name))}</div>
      <div><h2>Mi perfil</h2><p>@${esc(me.username)} · ${roleNames[me.role]}</p></div></div>
    <form id="identity-form"><label>Nombre visible<input name="display_name" autocomplete="name" value="${esc(me.display_name)}" maxlength="60" required></label>
      <small>Este nombre identifica tu perfil en Raspi.</small>
      <div class="settings-save"><button class="primary">Guardar nombre</button><span role="status"></span></div>
    </form>
    <details class="password-settings"><summary>${glyph('shield')}Cambiar contraseña</summary>
      <form id="password-form">
        ${secretField('current_password','Contraseña actual','current-password')}
        ${secretField('new_password','Nueva contraseña','new-password',12)}
        ${secretField('repeat_password','Repite la nueva contraseña','new-password',12)}
        <small>Usa al menos 12 caracteres. Al guardarla se cerrarán tus otras sesiones.</small>
        <div class="settings-save"><button>Guardar contraseña</button><span role="status"></span></div>
      </form>
    </details></section>`;
}

function bindProfile(host,ctx) {
  const nameForm = host.querySelector('#identity-form');
  const passwordForm = host.querySelector('#password-form');
  bindSecrets(passwordForm);
  async function submit(form, action) {
    const status = form.querySelector('[role="status"]');
    const button = form.querySelector('.settings-save button');
    button.disabled = true;
    status.textContent = '';
    try { await action(status); }
    catch(error) { status.textContent = error.message; }
    finally { button.disabled = false; }
  }
  nameForm.onsubmit = event => {
    event.preventDefault();
    submit(nameForm,async status => {
      const result = await ctx.api('/me','PATCH',{display_name:nameForm.elements.display_name.value});
      ctx.setDisplayName(result.display_name);
      nameForm.elements.display_name.value = result.display_name;
      host.querySelector('.identity-avatar').textContent = initials(result.display_name);
      status.textContent = 'Nombre guardado.';
    });
  };
  passwordForm.onsubmit = event => {
    event.preventDefault();
    submit(passwordForm,async status => {
      const {current_password,new_password,repeat_password} = Object.fromEntries(new FormData(passwordForm));
      if (new_password !== repeat_password) {
        passwordForm.elements.repeat_password.focus();
        throw Error('Las dos contraseñas nuevas deben coincidir.');
      }
      await ctx.api('/me/password','PUT',{current_password,new_password});
      for (const toggle of passwordForm.querySelectorAll('[aria-pressed="true"]')) toggle.click();
      passwordForm.reset();
      status.textContent = 'Contraseña actualizada. Tus otras sesiones se han cerrado.';
    });
  };
}

function invitationPanel() {
  return `<form id="invite-form" class="invite-panel"><h3>Invitar a la casa</h3>
    <p>La otra persona usará el código en «Registrarme» y elegirá su propia contraseña.</p>
    <label>Acceso de la invitación<select name="role"><option value="member">Miembro</option><option value="guest">Invitado</option></select></label>
    <button type="submit">Crear invitación</button><p role="status"></p>
    <div class="invite-result" hidden><label>Código para compartir<input name="issued_code" readonly></label><button type="button" data-copy-code>Copiar código</button></div></form>`;
}

function bindInvitation(host,ctx) {
  const form = host.querySelector('#invite-form');
  const result = form.querySelector('.invite-result');
  const status = form.querySelector('[role="status"]');
  form.onsubmit = async event => {
    event.preventDefault();
    const submit = form.querySelector('[type="submit"]');
    submit.disabled = true;
    try {
      const invite = await ctx.api('/people/invitations','POST',{role:form.elements.role.value});
      form.elements.issued_code.value = invite.code;
      result.hidden = false;
      status.textContent = 'Código de un solo uso. Caduca el '+new Date(invite.expires_at*1000).toLocaleString('es-ES',{dateStyle:'short',timeStyle:'short'})+'.';
    } catch(error) { status.textContent = error.message; }
    finally { submit.disabled = false; }
  };
  form.querySelector('[data-copy-code]').onclick = async () => {
    try { await navigator.clipboard.writeText(form.elements.issued_code.value); status.textContent = 'Código copiado.'; }
    catch { form.elements.issued_code.select(); status.textContent = 'Código seleccionado. Usa la opción Copiar de tu dispositivo.'; }
  };
}

export {accessScreen, initials, profilePanel, bindProfile, invitationPanel, bindInvitation};
