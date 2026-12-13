let lastStatus = null;

async function callTauri(cmd, args) {
  if (window.__TAURI__?.core?.invoke) return window.__TAURI__.core.invoke(cmd, args);
  if (window.__TAURI_INTERNALS__?.invoke) return window.__TAURI_INTERNALS__.invoke(cmd, args);
  throw new Error(t('connect.tauriUnavailable'));
}

function setStatus(msg, cls) {
  lastStatus = { raw: msg, cls };
  const el = document.getElementById('status');
  el.textContent = msg;
  el.className = 'status ' + cls;
}

function setStatusKey(key, cls, params = {}) {
  lastStatus = { key, params, cls };
  const el = document.getElementById('status');
  el.textContent = t(key, params);
  el.className = 'status ' + cls;
}

function renderLangOptions() {
  const select = document.getElementById('connect-lang');
  if (!select || typeof MovieClawI18n === 'undefined') return;
  const current = MovieClawI18n.getPreference();
  select.replaceChildren();
  for (const [value, label] of MovieClawI18n.getLanguageOptions()) {
    const opt = document.createElement('option');
    opt.value = value;
    opt.textContent = label;
    if (value === current) opt.selected = true;
    select.appendChild(opt);
  }
}

async function loadSaved() {
  try {
    const saved = await callTauri('load_server_url');
    if (saved) document.getElementById('server-url').value = saved;
  } catch {}
}

async function doProbe() {
  const url = document.getElementById('server-url').value.trim();
  if (!url) { setStatusKey('connect.enterUrl', 'err'); return; }
  setStatusKey('connect.probing', 'loading');
  try {
    const r = await callTauri('probe_server', { url });
    setStatus(r.message, r.ok ? 'ok' : 'err');
  } catch (e) {
    setStatusKey('connect.probeFailed', 'err', { error: e?.message || e });
  }
}

async function doConnect() {
  const url = document.getElementById('server-url').value.trim();
  if (!url) { setStatusKey('connect.enterUrl', 'err'); return; }
  setStatusKey('connect.connecting', 'loading');
  try {
    await callTauri('save_server_url', { url });
    const r = await callTauri('probe_server', { url });
    if (r.ok) {
      setStatusKey('connect.connectOkRedirect', 'ok');
      window.location.href = 'desktop/index.html';
    } else {
      setStatus(r.message, 'err');
    }
  } catch (e) {
    setStatusKey('connect.connectFailed', 'err', { error: e?.message || e });
  }
}

async function doDiscover() {
  setStatusKey('connect.discovering', 'loading');
  document.getElementById('discovered-list').style.display = 'none';
  try {
    const servers = await callTauri('discover_servers');
    if (servers && servers.length > 0) {
      setStatusKey('connect.discoveredCount', 'ok', { count: servers.length });
      const list = document.getElementById('discovered-list');
      list.style.display = 'block';
      list.replaceChildren();
      servers.forEach(server => {
        const row = document.createElement('button');
        row.className = 'btn btn-secondary';
        row.style.textAlign = 'left';
        row.textContent = `${server.name || 'MovieClaw'} · ${server.url} · ${server.version || '?'}`;
        row.addEventListener('click', () => selectServer(server.url));
        list.appendChild(row);
      });
    } else {
      setStatusKey('connect.discoverEmpty', 'err');
    }
  } catch (e) {
    setStatusKey('connect.discoverFailed', 'err', { error: e?.message || e });
  }
}

function selectServer(url) {
  document.getElementById('server-url').value = url;
  doConnect();
}

renderLangOptions();
document.getElementById('connect-lang')?.addEventListener('change', e => {
  MovieClawI18n.setPreference(e.target.value);
});
MovieClawI18n?.onChange(() => {
  renderLangOptions();
  if (lastStatus?.key) {
    setStatusKey(lastStatus.key, lastStatus.cls, lastStatus.params);
  }
});

document.getElementById('server-url').addEventListener('keydown', e => {
  if (e.key === 'Enter') doConnect();
});

document.getElementById('btn-connect').addEventListener('click', doConnect);
document.getElementById('btn-probe').addEventListener('click', doProbe);
document.getElementById('btn-discover').addEventListener('click', doDiscover);
MovieClawI18n?.syncToNative();
loadSaved().then(() => callTauri('native_ready')).catch(() => {});
