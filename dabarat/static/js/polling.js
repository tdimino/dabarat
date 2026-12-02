/* ── Polling ──────────────────────────────────────────── */
const POLL_ACTIVE_MS = 500;
const POLL_TABS_MS = 2000;
const POLL_HIDDEN_MS = 5000;   /* background tab: a slow heartbeat, not silence */
let lastTabsCheck = 0;
let _editProbeFailures = 0;
const _sidecarErrorShown = {};  /* tabId → true once the unreadable-sidecar banner is up */
/* One poll chain only: every setTimeout(poll) goes through _schedulePoll so
   visibilitychange can cancel the pending tick and fire immediately, and
   _pollInFlight stops that immediate call from forking a second chain */
let _pollTimer = null;
let _pollInFlight = false;

function _schedulePoll(ms) {
  clearTimeout(_pollTimer);
  _pollTimer = setTimeout(poll, ms);
}

/* Conditional content fetch: the server answers {unchanged:true} when the
   changeKey we hold is still current, so an idle document costs bytes,
   not the whole body, twice a second */
function _contentUrl(id) {
  const key = tabs[id] && tabs[id].changeKey;
  return '/api/content?tab=' + id + (key ? '&since=' + encodeURIComponent(key) : '');
}

document.addEventListener('visibilitychange', () => {
  if (!document.hidden) {
    _editProbeFailures = 0;
    lastTabsCheck = 0;  /* check /api/tabs right away on focus (Finder / --add) */
    _hideServerUnreachableBanner();
    /* Catch up at once rather than waiting out the hidden interval */
    if (!_pollInFlight) { clearTimeout(_pollTimer); poll(); }
  }
});

/* Pick the most recently activated tab from /api/tabs via monotonic activateSeq.
   Advances _lastActivateSeq so each activation fires once per window without
   mutating server state. */
function _pickActivatedTab(tabList) {
  let bestId = null;
  let bestSeq = _lastActivateSeq;
  tabList.forEach(t => {
    if (typeof t.activateSeq === 'number' && t.activateSeq > bestSeq) {
      bestSeq = t.activateSeq;
      bestId = t.id;
    }
  });
  if (bestId !== null) _lastActivateSeq = bestSeq;
  return bestId;
}

async function poll() {
  if (_pollInFlight) return;
  _pollInFlight = true;
  try {
    await _pollOnce();
  } finally {
    _pollInFlight = false;
  }
}

async function _pollOnce() {
  /* Full polling pauses during diff/edit mode, but edit mode keeps a
     lightweight stat-only watch so external changes surface immediately,
     and both modes watch /api/tabs so Finder/--add/--review stay responsive */
  if (diffState.active || editState.active) {
    if (editState.active && activeTabId && tabs[activeTabId] && !document.hidden) {
      try {
        const res = await fetch('/api/mtime?tab=' + activeTabId);
        const data = await res.json();
        _editProbeFailures = 0;
        _hideServerUnreachableBanner();
        if (!data.error) {
          /* Every successful probe re-syncs ghost state, so a recreated
             file clears its strikethrough during edit mode too */
          _setTabGhost(activeTabId, !!data.fileMissing);
          _setTabFileError(activeTabId, data.statError || null);
        }
        if (!data.fileMissing && data.changeKey && data.changeKey !== tabs[activeTabId].changeKey) {
          _showExternalChangeBanner();
        }
      } catch(e) {
        /* ~3s of consecutive failures → warn; single hiccups stay quiet */
        _editProbeFailures++;
        if (_editProbeFailures >= 6) _showServerUnreachableBanner();
      }
    }
    /* Detect tabs added or activated externally even during edit/diff mode */
    const now = Date.now();
    if (!document.hidden && now - lastTabsCheck >= POLL_TABS_MS) {
      lastTabsCheck = now;
      try {
        const res = await fetch('/api/tabs');
        const tabList = await res.json();
        let changed = false;
        const activateId = _pickActivatedTab(tabList);
        const willSwitch = !!(activateId && activateId !== activeTabId
          && (diffState.active || !editState.dirty));
        tabList.forEach(t => {
          if (!tabs[t.id] && !_closePending.has(t.id)) {
            tabs[t.id] = { filepath: t.filepath, filename: t.filename, content: '', mtime: 0, scrollY: 0 };
            changed = true;
            if (!(willSwitch && t.id === activateId)) fetchTabContent(t.id);
          }
        });
        if (changed) renderTabBar();
        if (activateId && tabs[activateId] && activateId !== activeTabId) {
          if (willSwitch && typeof switchTab === 'function') {
            switchTab(activateId);
          } else if (editState.active && editState.dirty) {
            _showStatusBanner('tab-activated-banner',
              'Opened ' + tabs[activateId].filename + ' in a tab — save or discard edits to switch.',
              'info', { timeout: 6000 });
          }
        }
      } catch(e) {}
    }
    _schedulePoll(document.hidden ? POLL_HIDDEN_MS : POLL_ACTIVE_MS);
    return;
  }

  /* On home screen, merge new tabs and honor external activation */
  if (homeScreenActive) {
    try {
      const res = await fetch('/api/tabs');
      const tabList = await res.json();
      const hadZero = Object.keys(tabs).length === 0;
      let changed = false;
      const activateId = _pickActivatedTab(tabList);
      const targetId = (activateId && tabList.some(t => t.id === activateId))
        ? activateId
        : (hadZero && tabList.length > 0 ? tabList[0].id : null);
      tabList.forEach(t => {
        if (!tabs[t.id] && !_closePending.has(t.id)) {
          tabs[t.id] = { filepath: t.filepath, filename: t.filename, content: '', mtime: 0, scrollY: 0 };
          changed = true;
          if (t.id !== targetId) fetchTabContent(t.id);
        }
      });
      if (targetId && tabs[targetId] && typeof switchTab === 'function') {
        switchTab(targetId);
      } else if (changed) {
        renderTabBar();
      }
    } catch(e) {}
    _schedulePoll(document.hidden ? POLL_HIDDEN_MS : POLL_ACTIVE_MS);
    return;
  }

  /* Background window: no fetch, just a slow reschedule — the
     visibilitychange listener polls immediately when the user returns */
  if (document.hidden) {
    _schedulePoll(POLL_HIDDEN_MS);
    return;
  }
  const now = Date.now();

  /* Always poll active tab content (fast) */
  if (activeTabId && tabs[activeTabId]) {
    try {
      const id = activeTabId;
      const res = await fetch(_contentUrl(id));
      const data = await res.json();
      _editProbeFailures = 0;
      _hideServerUnreachableBanner();
      /* A switch or close during the fetch: this response belongs to a
         tab that is no longer active — never write it into the new one */
      if (id === activeTabId && tabs[id]) {
      if (!data.error) {
        _setTabGhost(activeTabId, !!data.fileMissing);
        _setTabFileError(activeTabId, data.fileError || null);
        /* The server reports this once per failure — "every change is
           revertible" just stopped being true for this file */
        if (data.snapshotFailed) {
          _showStatusBanner('snapshot-failed-banner',
            'An external change to ' + tabs[activeTabId].filename +
            ' could not be saved to version history — check the terminal for the cause.',
            'warn');
        }
      }
      if (!data.error && !data.unchanged && data.changeKey !== tabs[activeTabId].changeKey) {
        tabs[activeTabId].content = data.content;
        tabs[activeTabId].body = data.body;
        tabs[activeTabId].mtime = data.mtime;
        tabs[activeTabId].changeKey = data.changeKey;
        tabs[activeTabId].loaded = true;
        currentFrontmatter = data.frontmatter || null;
        tabs[activeTabId].frontmatter = currentFrontmatter;
        render(tabBody(tabs[activeTabId]));
        /* The server snapshotted this external change — flag it unseen,
           and refresh an open panel rather than dotting the toggle the
           user is already looking past */
        historySeen.markUnseen(tabs[activeTabId].filepath);
        if (typeof gutterMode !== 'undefined' && gutterMode === 'versions') {
          loadVersionHistory();
        }
      }
      }  /* end: response still belongs to the active tab */
    } catch (e) {
      /* Read mode has no save at risk, but live reload going dark for
         ~3s straight deserves the same banner edit mode gets */
      _editProbeFailures++;
      if (_editProbeFailures >= 6) {
        _showServerUnreachableBanner(
          'Server unreachable — live reload and external-change detection are paused.');
      }
    }
  }
  /* Keep the toggle's unseen dot in sync with the active tab */
  _updateHistoryDot();

  /* Check for new/removed tabs and poll inactive tab mtimes less frequently */
  if (now - lastTabsCheck >= POLL_TABS_MS) {
    lastTabsCheck = now;

    /* Poll inactive tabs */
    const inactiveIds = Object.keys(tabs).filter(id => id !== activeTabId);
    if (inactiveIds.length > 0) {
      await Promise.all(
        inactiveIds.map(id =>
          fetch(_contentUrl(id))
            .then(r => r.json())
            .then(data => {
              if (!tabs[id]) return;   /* closed while the fetch was in flight */
              if (!data.error) _setTabGhost(id, !!data.fileMissing);
              if (!data.error && !data.unchanged && data.changeKey !== tabs[id].changeKey) {
                tabs[id].content = data.content;
                tabs[id].body = data.body;
                tabs[id].mtime = data.mtime;
                tabs[id].changeKey = data.changeKey;
                tabs[id].frontmatter = data.frontmatter || null;
                historySeen.markUnseen(tabs[id].filepath);
                /* The global feed spans files — keep an open one live */
                if (typeof gutterMode !== 'undefined' && gutterMode === 'versions'
                    && versionPanelMode === 'global') {
                  loadGlobalActivity();
                }
              }
            })
            .catch(() => {})
        )
      );
    }

    /* Check for tabs added/removed externally */
    try {
      const res = await fetch('/api/tabs');
      const tabList = await res.json();
      let changed = false;
      const activateId = _pickActivatedTab(tabList);
      tabList.forEach(t => {
        /* _closePending guards a poll fetch that was already in flight
           when a close deleted the tab locally — the stale response must
           not resurrect it (tabs.js owns the set) */
        if (!tabs[t.id] && !_closePending.has(t.id)) {
          tabs[t.id] = { filepath: t.filepath, filename: t.filename, content: '', mtime: 0, scrollY: 0 };
          changed = true;
          /* Fetch content unless switchTab(activateId) is about to do it */
          if (t.id !== activateId) fetchTabContent(t.id);
        }
      });
      const serverIds = new Set(tabList.map(t => t.id));
      for (const id of Object.keys(tabs)) {
        if (!serverIds.has(id)) {
          delete tabs[id];
          delete annotationsCache[id];
          delete lastAnnotationMtimes[id];
          delete lastAnnotationChangeKeys[id];
          delete tagsCache[id];
          delete _sidecarErrorShown[id];
          changed = true;
          if (id === activeTabId) {
            activeTabId = Object.keys(tabs)[0] || null;
            lastRenderedMd = '';
            lastRenderedAnnotationsKey = '';
            if (activeTabId) {
              const t = tabs[activeTabId];
              if (_tabLoaded(t)) {
                currentFrontmatter = t.frontmatter || null;
                render(tabBody(t));
                document.getElementById('status-filepath').textContent = t.filepath;
              } else {
                fetchTabContent(activeTabId);   /* lazy successor */
              }
              renderAnnotations();
            }
          }
        }
      }
      if (changed) renderTabBar();
      if (activateId && tabs[activateId] && activateId !== activeTabId && typeof switchTab === 'function') {
        switchTab(activateId);
      }
    } catch(e) {}
  }

  /* Poll annotations for active tab (conditional on sidecar changeKey) */
  if (activeTabId) {
    try {
      const id = activeTabId;
      const annSince = annotationsCache[id] ? lastAnnotationChangeKeys[id] : null;
      const annUrl = '/api/annotations?tab=' + id + (annSince ? '&since=' + encodeURIComponent(annSince) : '');
      const res = await fetch(annUrl);
      const data = await res.json();
      if (id !== activeTabId) {
        _schedulePoll(POLL_ACTIVE_MS);
        return;
      }
      if (data.error && data.sidecar) {
        /* Unreadable sidecar (EACCES, EIO): the server answers a JSON 500
           on every tick — say it once per tab, keep the last good render */
        if (!_sidecarErrorShown[id]) {
          _sidecarErrorShown[id] = true;
          const t = tabs[id];
          _showStatusBanner('annotations-error-banner',
            'Annotations for ' + (t ? t.filename : 'this file') +
            ' cannot be read: ' + data.error, 'error');
        }
        _schedulePoll(POLL_ACTIVE_MS);
        return;
      }
      delete _sidecarErrorShown[id];
      if (data.unchanged) {
        if (data.changeKey) lastAnnotationChangeKeys[id] = data.changeKey;
        /* Cheap no-op when already rendered; repaints gutter after a tab switch */
        renderAnnotations();
        _schedulePoll(POLL_ACTIVE_MS);
        return;
      }
      if (data.corruptBackup === 'unquarantined') {
        _showStatusBanner('annotations-corrupt-banner',
          'The annotation sidecar for this file did not parse and could not be set aside — ' +
          'it is being served as empty; fix or remove the file.', 'error');
      } else if (data.corruptBackup) {
        _showStatusBanner('annotations-corrupt-banner',
          'The annotation sidecar for this file did not parse and was set aside as ' +
          data.corruptBackup.split('/').pop() + ' — starting a fresh one.', 'error');
      }
      if (data.changeKey) lastAnnotationChangeKeys[id] = data.changeKey;
      else delete lastAnnotationChangeKeys[id];
      lastAnnotationMtimes[id] = data.mtime || 0;
      annotationsCache[id] = data.annotations || [];
      renderAnnotations();
    } catch(e) {}
  }

  _schedulePoll(POLL_ACTIVE_MS);
}
