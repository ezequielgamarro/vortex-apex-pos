/**
 * auth.js — Autenticación local contra FastAPI (JWT).
 *
 * Script GLOBAL (no módulo) cargado en `login.html` DESPUÉS de `config.js`.
 * Reemplaza por completo la integración de Supabase Auth (público).
 *
 * No usa tokens de Supabase: se conecta al backend **local** FastAPI y usa
 * el token JWT HS256 que este devuelve.
 *
 * Expone en `window`:
 *   - authAPI = { getToken, setToken, clearSession, login, logout, fetchProfile }
 *   - loginEmail(email, password)  (compatibilidad con <form> de login.html)
 *   - logout()
 */
(function () {
  'use strict';

  var TOKEN_KEY = 'token';
  var USER_KEY = 'user';

  // Única vía al backend: api.js (módulo ES). Este archivo es un script
  // clásico, así que lo carga con import() dinámico (ruta relativa a este .js).
  function pedir(path, opciones) {
    return import('./api.js').then(function (m) { return m.pedirSinEfectos(path, opciones); });
  }
  function getToken() { return localStorage.getItem(TOKEN_KEY); }
  function setToken(t) { localStorage.setItem(TOKEN_KEY, t); }
  function clearSession() {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(USER_KEY);
    localStorage.removeItem('rol');
  }

  /**
   * Consulta el perfil al backend con el token. Guarda y devuelve el perfil.
   * @returns {Promise<object|null>} { id, email, nombre, rol }
   */
  async function fetchProfile() {
    var token = getToken();
    if (!token) return null;
    try {
      var perfil = await pedir('/auth/perfil');
      localStorage.setItem(USER_KEY, JSON.stringify(perfil));
      localStorage.setItem('rol', perfil.rol || 'cajero');
      return perfil;
    } catch (err) {
      if (err.status === 401 || err.status === 403) clearSession();
      else if (!err.status) console.warn('[auth.js] No se pudo obtener el perfil:', err.message);
      return null;
    }
  }

  /**
   * Login local (formato OAuth2 urlencoded).
   * Guarda el access_token y devuelve el perfil.
   * @param {string} email
   * @param {string} password
   * @returns {Promise<object|null>}
   */
  async function login(email, password) {
    var body = new URLSearchParams();
    body.set('username', email);
    body.set('password', password);

    var data = await pedir('/auth/login', {
      method: 'POST',
      auth: false,
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      body: body.toString(),
    });
    if (!data || !data.access_token) {
      throw new Error('El servidor no devolvió un token de acceso');
    }
    setToken(data.access_token);
    return await fetchProfile();
  }

  /**
   * Pantalla de inicio según el rol del usuario.
   * Regla de negocio: la app abre en Reportes para admin; el cajero (sin
   * permiso de reportes) entra directamente al Punto de Venta.
   * @param {string} rol 'admin' | 'cajero' | undefined
   * @returns {string} ruta destino
   */
  function pantallaInicio(rol) {
    return rol === 'admin' ? 'reportes.html' : 'pos.html';
  }

  function logout() {
    clearSession();
    if (window.location.pathname.indexOf('login.html') === -1) {
      window.location.replace('login.html');
    }
  }

  // Compatibilidad con `loginEmail` (login.html)
  async function loginEmail(email, password) {
    return await login(email, password);
  }

  /**
   * Si la instalación está vacía (sin usuarios), el login no sirve: se lleva al
   * asistente de primer arranque. Un fallo de red se ignora (queda el login).
   */
  async function irAlAsistenteSiHaceFalta() {
    try {
      var estado = await pedir('/setup/estado', { auth: false });
      if (estado && estado.necesita_setup) window.location.replace('setup.html');
    } catch (_) { /* sin backend: se queda en el login */ }
  }

  // ---------------- Enlazar formularios ----------------
  function showError(msg) {
    var el = document.getElementById('login-error') || document.getElementById('setup-error');
    if (el) { el.textContent = msg; el.classList.remove('hidden'); }
    // Fallback defensivo: este archivo es un script GLOBAL (no módulo) y NO puede
    // importar ui.js. Si alguna vista cargó el sistema de alertas en window, se
    // usa; si no, se recurre al alert() nativo como último recurso.
    else if (typeof window.mostrarAlerta === 'function') window.mostrarAlerta(msg, 'error');
    else alert(msg);
  }

  function setBusy(btn, busy, texto) {
    if (!btn) return;
    if (busy) {
      btn.dataset.original = btn.textContent;
      btn.disabled = true;
      btn.textContent = texto || 'Procesando...';
    } else {
      btn.disabled = false;
      btn.textContent = btn.dataset.original || texto;
    }
  }

  function enlazarLogin() {
    var form = document.getElementById('login-form');
    if (!form) return;
    form.addEventListener('submit', async function (e) {
      e.preventDefault();
      var btn = form.querySelector('button[type="submit"]');
      var email = (document.getElementById('login-email') || {}).value || '';
      var password = (document.getElementById('login-password') || {}).value || '';

      var errEl = document.getElementById('login-error');
      if (errEl) errEl.classList.add('hidden');
      if (!email || !password) return showError('Ingresa tu correo y contraseña');

      setBusy(btn, true, 'Ingresando...');
      try {
        var perfil = await login(email.trim(), password);
        // Inicio según rol: admin → Reportes; cajero → Punto de Venta.
        window.location.href = pantallaInicio(perfil && perfil.rol);
      } catch (err) {
        showError(err.message || 'No se pudo iniciar sesión');
        setBusy(btn, false, 'Iniciar Sesión');
      }
    });
  }

  // Scripts al final de <body>: DOM listo; enlazar ya (idempotente por elemento).
  function enlazar() {
    enlazarLogin();
    if (document.getElementById('login-form')) irAlAsistenteSiHaceFalta();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', enlazar);
  else enlazar();

  // API global
  window.authAPI = {
    getToken: getToken,
    setToken: setToken,
    clearSession: clearSession,
    fetchProfile: fetchProfile,
    login: login,
    logout: logout,
  };
  window.loginEmail = loginEmail;
  window.logout = logout;
})();
