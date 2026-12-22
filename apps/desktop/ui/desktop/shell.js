// Update packages are selected and verified by Rust. The UI never supplies URLs or paths.
window.DesktopUpdates = {
  phase: 'idle', info: null, download: null, progress: null, error: '', active: null,
  retiredIds: new Set(),
  retire(active) {
    if (!active?.id) return;
    this.retiredIds.add(active.id);
    while (this.retiredIds.size > 32) this.retiredIds.delete(this.retiredIds.values().next().value);
  },
  text(value, limit = 1200) { return Array.from(typeof value === 'string' ? value : '').slice(0, limit).join(''); },
  releaseText(value) {
    // Release Markdown stays inert text; internal comments are not user instructions.
    return this.text((typeof value === 'string' ? value : '')
      .replace(/<!--[\s\S]*?-->/g, '')
      .replace(/^#{1,6}\s+/gm, '')
      .replace(/`([^`]+)`/g, '$1')
      .replace(/\*\*([^*]+)\*\*/g, '$1')
      .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '$1')
      .trim());
  },
  errorText(error) {
    const raw = typeof error === 'string' ? error : error?.message || '';
    try { return this.text(JSON.parse(raw).message, 600) || t('updater.actionFailed'); }
    catch (_) { return this.text(raw, 600) || t('updater.actionFailed'); }
  },
  busy() { return ['checking', 'downloading', 'verifying', 'cancelling', 'installing'].includes(this.phase); },
  show(info) {
    if (this.busy()) return;
    this.retire(this.active);
    this.info = { has_update: info?.has_update === true, current_version: this.text(info?.current_version ?? info?.current, 128),
      latest_version: this.text(info?.latest_version ?? info?.version, 128), message: this.text(info?.message, 600), release_notes: this.releaseText(info?.release_notes) };
    this.phase = this.info.has_update ? 'available' : 'current';
    this.error = ''; this.download = null; this.progress = null; this.active = null;
    this.render(true);
  },
  async check() {
    if (this.busy() || ['ready', 'unsigned-confirmation'].includes(this.phase)) { this.render(true); return; }
    this.phase = 'checking'; this.error = ''; this.render(true);
    try {
      const info = await window.__TAURI__.core.invoke('check_for_updates');
      this.phase = 'idle'; this.show(info);
    } catch (error) { this.phase = 'error'; this.error = t('updater.checkFailed', { reason: this.errorText(error) }); this.render(); }
  },
  async startDownload() {
    if (this.busy() || !this.info?.has_update || !this.info.latest_version) return;
    this.retire(this.active);
    const active = this.active = { version: this.info.latest_version, id: null, cancelRequested: false, cancelSent: false, terminal: false, settled: false };
    this.download = null; this.progress = null; this.error = ''; this.phase = 'downloading'; this.render(true);
    try {
      await this.eventsReady;
      const metadata = await window.__TAURI__.core.invoke('download_update', { version: active.version });
      active.settled = true;
      if (this.active !== active || active.terminal) return;
      if (active.cancelRequested) { this.finishCancelled(active); return; }
      if (!metadata?.downloadId || metadata.version !== active.version || !/^[a-f0-9]{64}$/i.test(metadata.sha256 || '')
          || !['valid', 'unsigned'].includes(metadata.signature) || !['nsis', 'portable'].includes(metadata.format)) {
        throw new Error(t('updater.incompleteVerification'));
      }
      active.id = metadata.downloadId; active.terminal = true; this.retire(active);
      this.download = { downloadId: metadata.downloadId, version: active.version, size: Math.max(0, Number(metadata.size) || 0),
        sha256: metadata.sha256, signature: metadata.signature, format: metadata.format,
        signer: metadata.signature === 'valid' ? this.text(metadata.signer, 256) : '', filename: this.text(metadata.filename, 256).split(/[\\/]/).pop() };
      this.phase = 'ready'; this.render();
    } catch (error) {
      active.settled = true;
      if (this.active !== active || active.terminal) return;
      if (active.cancelRequested) { this.finishCancelled(active); return; }
      active.terminal = true; this.retire(active); this.phase = 'error'; this.error = t('updater.downloadOrVerifyFailed', { reason: this.errorText(error) }); this.render();
    }
  },
  onProgress(payload) {
    const active = this.active;
    if (!active || active.terminal || payload?.version !== active.version || !payload.downloadId
        || this.retiredIds.has(payload.downloadId)
        || (active.id && active.id !== payload.downloadId)) return;
    active.id = payload.downloadId;
    const received = Math.max(0, Number(payload.received) || 0), total = Math.max(0, Number(payload.total) || 0);
    const percent = total > 0 ? Math.min(100, received / total * 100) : Number(payload.percent);
    this.progress = { received, total, percent: Number.isFinite(percent) ? Math.max(0, Math.min(100, percent)) : null };
    if (payload.state === 'cancelled') { active.cancelRequested = true; this.phase = 'cancelling'; this.render(); return; }
    if (active.cancelRequested) { this.cancelNative(active); return; }
    // The command settles after native cleanup and carries the specific failure reason.
    if (payload.state === 'error') return;
    else if (['downloading', 'verifying', 'ready'].includes(payload.state)) this.phase = payload.state === 'downloading' ? 'downloading' : 'verifying';
    this.render();
  },
  cancel() {
    const active = this.active;
    if (!active || active.terminal || active.cancelRequested) return;
    active.cancelRequested = true; this.phase = 'cancelling'; this.render();
    if (active.id) this.cancelNative(active);
  },
  async cancelNative(active) {
    if (this.active !== active || active.cancelSent || !active.id) return;
    active.cancelSent = true;
    try {
      await window.__TAURI__.core.invoke('cancel_update_download', { downloadId: active.id });
      if (this.active !== active) return;
      if (active.settled) this.finishCancelled(active);
    } catch (error) {
      if (this.active !== active) return;
      this.phase = 'error'; this.error = t('updater.cancelFailed', { reason: this.errorText(error) }); this.render();
    }
  },
  finishCancelled(active) {
    if (this.active !== active || active.terminal || !active.settled) return;
    active.terminal = true; this.retire(active); this.phase = 'cancelled'; this.download = null; this.render();
  },
  async install(allowUnsigned = false) {
    if (!this.download || this.download.format !== 'nsis' || !['ready', 'unsigned-confirmation', 'error'].includes(this.phase)) return;
    if (this.download.signature === 'unsigned' && !allowUnsigned) { this.phase = 'unsigned-confirmation'; this.render(true); return; }
    this.phase = 'installing'; this.error = ''; this.render();
    try {
      if (typeof Player !== 'undefined') await Player.close();
      await window.__TAURI__.core.invoke('install_downloaded_update', { downloadId: this.download.downloadId, allowUnsigned });
    } catch (error) { this.phase = 'error'; this.error = t('updater.installStartFailed', { reason: this.errorText(error) }); this.render(); }
  },
  async releasePage() {
    try { await window.__TAURI__.core.invoke('open_release_page'); }
    catch (error) { this.error = t('updater.openReleaseFailed', { reason: this.errorText(error) }); this.phase = 'error'; this.render(); }
  },
  async showDownloadedFile() {
    if (!this.download) return;
    try { await window.__TAURI__.core.invoke('open_downloaded_update', { downloadId: this.download.downloadId }); }
    catch (error) { this.error = t('updater.showFileFailed', { reason: this.errorText(error) }); this.phase = 'error'; this.render(); }
  },
  bytes(value) { return value >= 1048576 ? (value / 1048576).toFixed(1) + ' MB' : Math.round(value / 1024) + ' KB'; },
  render(open = false) {
    let dialog = document.getElementById('desktopUpdateDialog');
    if (!dialog && !open) return;
    if (!dialog) {
      dialog = document.createElement('dialog'); dialog.id = 'desktopUpdateDialog'; dialog.className = 'desktop-update-dialog';
      dialog.addEventListener('close', () => dialog.remove(), { once: true }); document.body.append(dialog); dialog.showModal();
    }
    const locale = window.MovieClawI18n?.getLocale() || '';
    if (dialog.dataset.phase !== this.phase || dialog.dataset.locale !== locale) {
      dialog.dataset.phase = this.phase; dialog.dataset.locale = locale; dialog.replaceChildren();
      const title = document.createElement('h2');
      title.textContent = ({
        checking: t('updater.title.checking'),
        available: t('updater.title.available'),
        downloading: t('updater.title.downloading'),
        verifying: t('updater.title.verifying'),
        ready: t('updater.title.ready'),
        cancelling: t('updater.title.cancelling'),
        cancelled: t('updater.title.cancelled'),
        installing: t('updater.title.installing'),
        'unsigned-confirmation': t('updater.title.unsigned'),
        error: t('updater.title.error'),
      })[this.phase] || t('updater.title.default');
      dialog.append(title);
      const message = document.createElement('p'); message.id = 'desktopUpdateMessage'; message.setAttribute('role', 'status'); dialog.append(message);
      if (this.info?.current_version || this.info?.latest_version) {
        const versions = document.createElement('p'); versions.className = 'update-versions';
        versions.textContent = [this.info.current_version && t('updater.currentVersion', { version: this.info.current_version }), this.info.latest_version && t('updater.latestVersion', { version: this.info.latest_version.replace(/^windows-v/, '') })].filter(Boolean).join(' · '); dialog.append(versions);
      }
      if (this.info?.release_notes && ['available', 'ready', 'current'].includes(this.phase)) {
        const notes = document.createElement('p'); notes.className = 'update-release-notes'; notes.textContent = this.info.release_notes; dialog.append(notes);
      }
      if (['downloading', 'verifying', 'cancelling'].includes(this.phase)) {
        const progress = document.createElement('progress'); progress.id = 'desktopUpdateProgress'; progress.max = 100; dialog.append(progress);
        const detail = document.createElement('p'); detail.id = 'desktopUpdateProgressText'; dialog.append(detail);
      }
      if (this.download && ['ready', 'unsigned-confirmation', 'error'].includes(this.phase)) {
        const metadata = document.createElement('div'); metadata.className = 'update-metadata';
        for (const text of [this.download.filename + ' · ' + this.bytes(this.download.size),
          'SHA-256 ' + this.download.sha256, this.download.signature === 'valid' ? t('updater.signatureValid') + (this.download.signer ? ' · ' + this.download.signer : '') : t('updater.signatureMissing')]) {
          const row = document.createElement('p'); row.textContent = text; metadata.append(row);
        }
        dialog.append(metadata);
      }
      const actions = document.createElement('div'); actions.className = 'settings-actions';
      const button = (id, label, run, primary = false) => {
        const element = document.createElement('button'); element.id = id; element.className = primary ? 'btn-primary' : 'btn-secondary'; element.textContent = label;
        element.addEventListener('click', run); actions.append(element);
      };
      if (['available', 'cancelled'].includes(this.phase) || (this.phase === 'error' && this.info?.has_update)) button('updateDownload', this.download ? t('updater.redownloadAndVerify') : t('updater.downloadAndVerify'), () => this.startDownload(), true);
      if (this.phase === 'downloading' || this.phase === 'verifying') button('updateCancel', t('updater.cancelDownload'), () => this.cancel());
      if (this.download?.format === 'nsis' && ['ready', 'error'].includes(this.phase)) button('updateInstall', t('updater.installUpdate'), () => this.install(), true);
      if (this.download?.format === 'portable' && ['ready', 'error'].includes(this.phase)) button('updateShowFile', t('updater.showDownloadedFile'), () => this.showDownloadedFile(), true);
      if (this.phase === 'unsigned-confirmation') {
        button('updateConfirmUnsigned', t('updater.installUnsignedAnyway'), () => this.install(true), true);
        button('updateReturn', t('common.back'), () => { this.phase = 'ready'; this.render(); });
      }
      if (this.phase === 'error' && !this.download) button('updateRetryCheck', t('updater.retryCheck'), () => this.check());
      if (this.info?.has_update && !['checking', 'downloading', 'verifying', 'cancelling', 'installing', 'unsigned-confirmation'].includes(this.phase)) button('updateRelease', t('updater.openReleasePage'), () => this.releasePage());
      button('updateClose', ['downloading', 'verifying', 'cancelling'].includes(this.phase) ? t('updater.hide') : t('common.close'), () => dialog.close());
      dialog.append(actions);
    }
    const message = dialog.querySelector('#desktopUpdateMessage');
    message.textContent = this.phase === 'error' ? this.error : this.phase === 'unsigned-confirmation'
      ? t('updater.msg.unsignedWarning')
      : this.phase === 'ready' ? this.download?.format === 'portable'
        ? t('updater.msg.portableReady')
        : t('updater.msg.nsisReady')
      : this.phase === 'checking' ? t('updater.msg.checking') : this.phase === 'downloading' ? t('updater.msg.downloading')
      : this.phase === 'verifying' ? t('updater.msg.verifying') : this.phase === 'cancelling' ? t('updater.msg.cancelling')
      : this.phase === 'cancelled' ? t('updater.msg.cancelled') : this.phase === 'installing' ? t('updater.msg.installing')
      : this.info?.message || t('updater.msg.checkDone');
    const progress = dialog.querySelector('#desktopUpdateProgress'), detail = dialog.querySelector('#desktopUpdateProgressText');
    if (progress) {
      if (this.progress?.percent != null) progress.value = this.progress.percent; else progress.removeAttribute('value');
      detail.textContent = this.progress ? this.bytes(this.progress.received) + (this.progress.total ? ' / ' + this.bytes(this.progress.total) : '') : t('updater.waitingResponse');
    }
  },
};

window.MovieClawI18n?.onChange(() => {
  if (document.getElementById('desktopUpdateDialog')) window.DesktopUpdates.render();
});

window.DesktopUpdates.eventsReady = window.__TAURI__?.event?.listen ? Promise.all([
  window.__TAURI__.event.listen('update_available', event => window.DesktopUpdates.show({ ...event.payload, has_update: true })),
  window.__TAURI__.event.listen('update_check_result', event => window.DesktopUpdates.show(event.payload)),
  window.__TAURI__.event.listen('movieclaw:update-progress', event => window.DesktopUpdates.onProgress(event.payload)),
].map(promise => promise.catch(() => null))) : Promise.resolve();
