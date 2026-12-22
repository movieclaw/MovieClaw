// Server-enforced opt-in presence. This module runs inside the existing player.
window.DesktopFriends = (() => {
  const base = '/plugins/watch-presence';
  const identity = () => JSON.stringify([API.baseUrl, App.session?.username || '', API.contextEpoch]);
  const storageKey = () => 'mc_friends:' + JSON.stringify([API.baseUrl, App.session?.username || '']);
  const enabled = () => localStorage.getItem(storageKey()) === 'true';
  const html = value => escapeHtml(value ?? '');
  const time = ms => Player.formatTime(Math.floor(Math.max(0, Number(ms) || 0) / 1000));
  let drawer, controller, timer, epoch = 0, owner, selectedMember, pendingPlay = false, loadSequence = 0;
  const alive = token => token === epoch && owner === identity() && drawer && !drawer.hidden;
  const unwrap = result => result?.data ?? result;
  const label = row => row.media.title + (row.media.kind === 'tv' ? t('friends.episodeSuffix', { season: row.media.season_number, episode: row.media.episode_number }) : '');
  function message(error) {
    return [404, 405].includes(error.status) ? t('friends.pluginMissingOrUnshared') : error.message || t('friends.connectionFailed');
  }
  function refreshButton() {
    const button = document.getElementById('btnPlayerFriends');
    if (button) button.hidden = !enabled();
    const browse = document.getElementById('btnBrowseFriends');
    if (browse) browse.hidden = !enabled();
    if (!enabled()) close();
  }
  function close() {
    epoch++; clearTimeout(timer); timer = null; controller?.abort(); controller = null;
    if (drawer) {
      const previous = drawer; drawer = null;
      previous.hidden = true; previous.querySelector('.friends-content')?.replaceChildren();
      if (previous.tagName === 'DIALOG') { previous.close(); previous.remove(); }
    }
    document.getElementById('btnPlayerFriends')?.setAttribute('aria-expanded', 'false');
    Player.syncEmbeddedPlayerRect(); Player.autoHideControls();
  }
  function dispose() { close(); owner = null; selectedMember = null; }
  function rowCard(row) {
    const duration = Number(row.duration_ms), position = Number(row.position_ms);
    const percent = duration > 0 && Number.isFinite(position) ? Math.min(100, Math.max(0, position / duration * 100)) : 0;
    const watchedTime = row.kind === 'history'
      ? MovieClawI18n.formatDateTime(row.watched_at)
      : row.paused ? t('friends.paused') : t('friends.playingNow');
    return `<article class="friends-watch"><strong>${html(label(row))}</strong><small>${html([row.device || row.client || t('friends.unknownDevice'), watchedTime].join(' · '))}</small><progress max="100" value="${percent}" aria-label="${html(t('friends.progressAria'))}"></progress><small>${row.position_ms == null ? html(t('friends.progressUnknown')) : time(row.position_ms)} / ${duration > 0 ? time(duration) : html(t('friends.durationUnknown'))}</small><div class="friends-watch-actions"><button class="btn-secondary" data-friend-play="start">${html(t('friends.watchFromStart'))}</button><button class="btn-primary" data-friend-play="follow" ${row.position_ms == null ? 'disabled' : ''}>${html(row.kind === 'live' ? t('friends.followLive') : t('friends.resumeAtPosition'))}</button></div></article>`;
  }
  function bindRows(host, rows, member, token) {
    host.querySelectorAll('.friends-watch').forEach((card, index) => card.querySelectorAll('[data-friend-play]').forEach(button => {
      button.onclick = () => confirmPlay(rows[index], member, button.dataset.friendPlay, token);
    }));
  }
  async function play(row, member, mode, token) {
    if (!alive(token) || pendingPlay) return;
    pendingPlay = true;
    try {
      const fresh = unwrap(await API.request(`${base}/members/${member.member_id}/play?${new URLSearchParams({kind:row.kind, entry_id:row.entry_id})}`, {signal:controller.signal}));
      if (!alive(token)) return;
      const media = fresh.media;
      let startMs = mode === 'start' ? 0 : Number(fresh.position_ms);
      if (!Number.isFinite(startMs) || startMs < 0) throw new Error(t('friends.positionUnavailable'));
      // This is a one-time join, not synchronized remote playback control.
      if (mode === 'follow' && fresh.kind === 'live' && !fresh.paused) {
        const elapsed = Math.max(0, Math.min(8000, Date.now() - Date.parse(fresh.sampled_at)));
        if (Number.isFinite(elapsed)) startMs += elapsed;
      }
      if (fresh.duration_ms > 0) startMs = Math.min(startMs, Math.max(0, fresh.duration_ms - 1000));
      close();
      await App.startPlayback({media_item_id:media.media_item_id, library_id:media.library_id,
        title:media.title, kind:media.kind, seasonNumber:media.season_number,
        episodeNumber:media.episode_number, startMs:Math.floor(startMs)});
    } catch(error) {
      if (alive(token) && error.name !== 'AbortError') {
        drawer.querySelector('.friends-content').innerHTML = `<p role="alert">${html(message(error))}</p><button class="btn-secondary" id="friendsRetry">${html(t('friends.refreshList'))}</button>`;
        drawer.querySelector('#friendsRetry').onclick = () => load(token);
      }
    } finally { pendingPlay = false; }
  }
  function confirmPlay(row, member, mode, token) {
    if (!alive(token)) return;
    if (!Player.activeEngine) { play(row, member, mode, token); return; }
    const card = document.createElement('div'); card.className = 'player-dialog';
    const title = document.createElement('h2'); title.textContent = t('friends.switchTitleHeading');
    const descKey = mode === 'start' ? 'friends.switchDescStart' : member.is_self ? 'friends.switchDescSelf' : 'friends.switchDescFriend';
    const description = document.createElement('p'); description.textContent = t(descKey, { title: label(row) });
    const actions = document.createElement('div'); actions.className = 'player-dialog-actions';
    const confirm = () => { Player.hidePlayerDialog(); play(row, member, mode, token); };
    actions.append(Player._dialogButton(t('common.cancel'), false, () => Player.hidePlayerDialog()));
    actions.append(Player._dialogButton(t('friends.startPlaying'), true, confirm));
    card.append(title, description, actions);
    Player.hidePlayerDialog();
    Player._mountDialog(card, confirm, () => Player.hidePlayerDialog());
  }
  async function load(token) {
    if (!alive(token)) return;
    const sequence = ++loadSequence;
    const current = () => alive(token) && sequence === loadSequence;
    clearTimeout(timer);
    const host = drawer.querySelector('.friends-content');
    try {
      const result = unwrap(await API.request(base + '/members', {signal:controller.signal}));
      if (!current()) return;
      const members = result.members || [];
      const selected = members.find(member => member.member_id === selectedMember);
      if (selectedMember != null && !selected) selectedMember = null;
      if (selectedMember != null) {
        const history = unwrap(await API.request(`${base}/members/${selectedMember}/history`, {signal:controller.signal}));
        if (!current()) return;
        const rows = history.items || [];
        const heading = selected.is_self ? html(t('friends.myRecentWatches')) : html(t('friends.memberRecentWatches', { name: selected.name }));
        const scopeText = html(selected.is_self ? t('friends.recentSelfScope') : t('friends.recentMemberScope'));
        host.innerHTML = `<button class="text-button" id="friendsBack">${html(t('friends.backToMembers'))}</button><h3>${heading}</h3><p class="friends-muted">${scopeText}</p>${rows.length ? rows.map(row => rowCard(row, selected)).join('') : `<p class="friends-muted">${html(t('friends.noSharedHistory'))}</p>`}`;
        host.querySelector('#friendsBack').onclick = () => {selectedMember = null; load(token);};
        bindRows(host, rows, selected, token);
      } else {
        host.innerHTML = `<p class="friends-muted friends-guide">${html(t('friends.guideNote'))}</p>` + (members.length ? members.map(member => `<section class="friends-member"><header><span class="friends-avatar" aria-hidden="true">${html(Array.from(member.name || '?')[0])}</span><strong>${member.is_self ? html(t('friends.myDevices')) : html(member.name)}</strong><button class="text-button" data-friend-history="${member.member_id}">${html(t('friends.recentBtn'))}</button></header>${member.is_self ? `<p class="friends-muted">${html(t('friends.sameAccountDevices', { name: member.name }))}</p>` : ''}${member.sessions.length ? member.sessions.map(row => rowCard(row, member)).join('') : `<p class="friends-muted">${html(t('friends.idleCheckRecent'))}</p>`}</section>`).join('') : `<p class="friends-muted">${html(t('friends.emptyMembers'))}</p>`);
        host.querySelectorAll('.friends-member').forEach((section, index) => {
          const member = members[index]; bindRows(section, member.sessions, member, token);
          section.querySelector('[data-friend-history]').onclick = () => {selectedMember = member.member_id; load(token);};
        });
      }
    } catch(error) {
      if (!current() || error.name === 'AbortError') return;
      // Do not keep potentially revoked private data on a failed refresh.
      host.innerHTML = `<p role="alert">${html(message(error))}</p><button class="btn-secondary" id="friendsRetry">${html(t('common.retry'))}</button>`;
      host.querySelector('#friendsRetry').onclick = () => load(token);
    }
    if (current()) timer = setTimeout(() => {
      if (document.hidden) { close(); return; }
      load(token);
    }, 8000);
  }
  function open() {
    if (!enabled() || !Player.activeEngine) return;
    if (drawer && !drawer.hidden) { close(); return; }
    Player.closeAnyPanel(); close(); owner = identity(); selectedMember = null;
    controller = new AbortController(); drawer = document.getElementById('playerFriendsPanel'); drawer.hidden = false;
    drawer.querySelector('.friends-content').innerHTML = `<p role="status">${html(t('friends.loadingActivity'))}</p>`;
    document.getElementById('btnPlayerFriends').setAttribute('aria-expanded', 'true');
    Player.showControls(); Player.syncEmbeddedPlayerRect(); load(epoch);
  }
  function openHome() {
    if (!enabled()) return;
    if (Player.activeEngine) { open(); return; }
    close(); owner = identity(); selectedMember = null;
    controller = new AbortController();
    drawer = document.createElement('dialog'); drawer.className = 'friends-home-dialog';
    drawer.id = 'homeFriendsDialog'; drawer.setAttribute('aria-labelledby', 'homeFriendsTitle');
    drawer.innerHTML = `<header><div><h2 id="homeFriendsTitle">${html(t('nav.watchingNow'))}</h2><p class="friends-muted">${html(t('friends.drawerSubtitle'))}</p></div><button class="friends-close" aria-label="${html(t('friends.closeDrawerAria'))}">×</button></header><div class="friends-content"><p role="status">${html(t('friends.loadingActivity'))}</p></div>`;
    drawer.querySelector('.friends-close').onclick = close;
    drawer.addEventListener('cancel', event => {event.preventDefault(); close();});
    document.body.append(drawer); drawer.showModal(); load(epoch);
  }
  function init() {
    document.getElementById('btnPlayerFriends').onclick = open;
    document.getElementById('btnBrowseFriends').onclick = openHome;
    document.getElementById('friendsClose').onclick = close;
    document.addEventListener('visibilitychange', () => {if (document.hidden) close();});
    refreshButton();
  }
  function settings(host) {
    const card = document.createElement('div'); card.className = 'settings-card friends-settings';
    card.innerHTML = `<h3>${html(t('friends.settings.heading'))}</h3><p class="friends-muted">${html(t('friends.settings.intro'))}</p><div class="settings-row"><span>${html(t('friends.settings.showEntry'))}<small class="friends-muted">${html(t('friends.settings.showEntryHint'))}</small></span><label class="settings-toggle"><input id="setFriendsVisible" aria-label="${html(t('friends.settings.showEntry'))}" type="checkbox" ${enabled() ? 'checked' : ''}><span class="toggle-slider"></span></label></div><div class="settings-row"><span>${html(t('friends.settings.allowShare'))}<small class="friends-muted">${html(t('friends.settings.allowShareHint'))}</small></span><label class="settings-toggle"><input id="setFriendsShare" aria-label="${html(t('friends.settings.allowShare'))}" type="checkbox" disabled><span class="toggle-slider"></span></label></div><fieldset class="friends-libraries"><legend>${html(t('friends.settings.allowedLibraries'))}</legend><p class="friends-muted">${html(t('friends.settings.librariesPrivateNote'))}</p><div id="friendsLibraries"></div></fieldset><button class="btn-secondary" id="saveFriendsPrivacy" disabled>${html(t('friends.settings.saveBtn'))}</button><p id="friendsPrivacyState" class="friends-muted" role="status">${html(t('friends.settings.loadingPrivacy'))}</p>`;
    host.querySelector('.settings-body')?.insertBefore(card, host.querySelector('.settings-about'));
    const help = document.createElement('details'); help.className = 'friends-help';
    const summary = document.createElement('summary'); summary.textContent = t('friends.settings.helpSummary');
    const explanation = document.createElement('p'); explanation.className = 'friends-muted';
    explanation.textContent = t('friends.settings.helpBody');
    const address = document.createElement('code'); address.textContent = API.baseUrl + '/api/v1/plugins/watch-presence/settings';
    help.append(summary, explanation, address); card.append(help);
    const controller = new AbortController(), owner = identity();
    const valid = () => card.isConnected && owner === identity() && !controller.signal.aborted;
    App._pageController?.signal.addEventListener('abort', () => controller.abort(), {once:true});
    const toggle = card.querySelector('#setFriendsVisible');
    toggle.onchange = () => {localStorage.setItem(storageKey(), String(toggle.checked)); refreshButton();};
    const share = card.querySelector('#setFriendsShare'), save = card.querySelector('#saveFriendsPrivacy'), status = card.querySelector('#friendsPrivacyState');
    let libraries = [], persisted;
    const render = prefs => {
      persisted = prefs; share.checked = prefs.share_enabled === true;
      card.querySelector('#friendsLibraries').innerHTML = libraries.map(lib => `<label class="friends-library"><input type="checkbox" value="${Number(lib.id)}" ${prefs.library_ids.includes(lib.id) ? 'checked' : ''} ${!lib.shareable ? 'disabled' : ''}><span>${html(lib.name)}${lib.reason ? `<small class="friends-muted">${html(lib.reason)}</small>` : ''}</span></label>`).join('');
      share.disabled = save.disabled = false;
      card.querySelector('fieldset').disabled = false;
    };
    async function write(prefs, immediate = false) {
      if (!valid()) return;
      share.disabled = save.disabled = true;
      card.querySelector('fieldset').disabled = true;
      status.textContent = immediate ? t('friends.settings.closingShare') : t('friends.settings.saving');
      try {
        const result = unwrap(await API.request(base + '/preferences', {method:'PUT', body:prefs, signal:controller.signal}));
        if (!valid()) return;
        render(result); status.textContent = result.share_enabled ? t('friends.settings.savedEnabled') : t('friends.settings.savedDisabled');
      } catch(error) {
        if (!valid() || error.name === 'AbortError') return;
        share.checked = persisted.share_enabled; status.textContent = t('friends.settings.unsavedError', { reason: message(error) }); share.disabled = save.disabled = false; card.querySelector('fieldset').disabled = false;
      }
    }
    const selected = () => [...card.querySelectorAll('#friendsLibraries input:checked:not(:disabled)')].map(input => Number(input.value));
    // Opt-out takes effect immediately. Opt-in requires explicit Save with its library list.
    share.onchange = () => {
      if (!share.checked && persisted.share_enabled) write({share_enabled:false, library_ids:selected()}, true);
      else status.textContent = t('friends.settings.clickSaveToApply');
    };
    save.onclick = () => write({share_enabled:share.checked, library_ids:selected()});
    API.request(base + '/preferences', {signal:controller.signal}).then(unwrap).then(prefs => {
      if (!valid()) return; libraries = prefs.libraries || []; render(prefs);
      status.textContent = prefs.share_enabled ? t('friends.settings.currentlyEnabled') : t('friends.settings.currentlyDisabled');
    }).catch(error => {if (valid() && error.name !== 'AbortError') status.textContent = message(error);});
  }
  window.MovieClawI18n?.onChange(() => {
    if (drawer && !drawer.hidden) {
      const titleEl = drawer.querySelector('#homeFriendsTitle');
      if (titleEl) titleEl.textContent = t('nav.watchingNow');
      const subEl = drawer.querySelector('header .friends-muted');
      if (subEl) subEl.textContent = t('friends.drawerSubtitle');
      const closeBtn = drawer.querySelector('.friends-close');
      if (closeBtn && drawer.id === 'homeFriendsDialog') closeBtn.setAttribute('aria-label', t('friends.closeDrawerAria'));
      load(epoch);
    }
  });
  document.addEventListener('DOMContentLoaded', init, {once:true});
  return {init, enabled, settings, refreshButton, open, openHome, close, dispose, label};
})();
