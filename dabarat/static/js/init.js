/* ── Init ─────────────────────────────────────────────── */
async function init() {
  const res = await fetch('/api/tabs');
  const tabList = await res.json();

  let maxSeq = 0;
  let seqTabId = null;
  tabList.forEach(t => {
    tabs[t.id] = { filepath: t.filepath, filename: t.filename, content: '', mtime: 0, scrollY: 0 };
    if (typeof t.activateSeq === 'number' && t.activateSeq > maxSeq) {
      maxSeq = t.activateSeq;
      seqTabId = t.id;
    }
  });
  _lastActivateSeq = maxSeq;

  /* Restore active tab: URL param (PDF export) > server activation > localStorage > first */
  const urlTab = new URLSearchParams(window.location.search).get('tab');
  const stored = localStorage.getItem('dabarat-active-tab');
  if (urlTab && tabs[urlTab]) {
    activeTabId = urlTab;
  } else if (seqTabId && tabs[seqTabId]) {
    activeTabId = seqTabId;
  } else if (stored && tabs[stored]) {
    activeTabId = stored;
  } else if (tabList.length > 0) {
    activeTabId = tabList[0].id;
  }

  renderTabBar();

  /* Active tab gets its content now; inactive tabs only learn their
     changeKey (a stat-only probe) so their 2 s poll can answer with
     {unchanged} instead of shipping every document at startup —
     switchTab lazy-loads content on first activation */
  await Promise.all(
    Object.keys(tabs).map(id =>
      (id === activeTabId
        ? fetch('/api/content?tab=' + id).then(r => r.json()).then(data => {
            if (data.error) return;
            tabs[id].content = data.content;
            tabs[id].body = data.body;
            tabs[id].mtime = data.mtime;
            tabs[id].changeKey = data.changeKey;
            tabs[id].frontmatter = data.frontmatter || null;
            tabs[id].loaded = true;
            currentFrontmatter = tabs[id].frontmatter;
          })
        : fetch('/api/mtime?tab=' + id).then(r => r.json()).then(data => {
            if (!data.error && data.changeKey) tabs[id].changeKey = data.changeKey;
          })
      ).catch(() => {})
    )
  );

  /* ?home=1 forces the home screen regardless of open tabs — used by the
     screenshot matrix (shots.py) and verify scripts to capture home mode */
  const forceHome = new URLSearchParams(window.location.search).get('home') === '1';
  if (Object.keys(tabs).length === 0 || forceHome) {
    showHomeScreen();
  } else if (activeTabId && tabs[activeTabId]) {
    render(tabBody(tabs[activeTabId]));
    document.getElementById('status-filepath').textContent = tabs[activeTabId].filepath;
  }

  /* Fetch tags for all tabs */
  await Promise.all(Object.keys(tabs).map(id => fetchTags(id)));
  renderTagPills();

  initEditor();

  /* Signal render-complete for headless PDF export */
  if (document.documentElement.dataset.export === '1') {
    const qp = new URLSearchParams(window.location.search);
    const paper = (qp.get('paper') || 'letter').toLowerCase();
    const hasFooter = qp.get('footer') === '1';
    const breakParam = (qp.get('break') || '').toLowerCase().split(',').map(s => s.trim());
    if (breakParam.includes('h1')) document.documentElement.dataset.pdfBreakH1 = '1';
    if (breakParam.includes('h2')) document.documentElement.dataset.pdfBreakH2 = '1';

    /* @page cannot be scoped by html[data-*], so inject the page rule for A4 or footer margin */
    if (paper === 'a4' || hasFooter) {
      const pageStyle = document.createElement('style');
      pageStyle.id = 'dabarat-pdf-page';
      const cssPaper = paper === 'a4' ? 'A4' : 'letter';
      const cssMargin = hasFooter ? '0.5in 0 0.8in 0' : '0.5in 0';
      pageStyle.textContent = `@page { size: ${cssPaper}; margin: ${cssMargin}; }`;
      document.head.appendChild(pageStyle);
    }

    /* Render open annotations as numbered inline markers + endnotes section (4f).
       Run BEFORE .pdf-date insertion so date-like quotes ("2026") never anchor
       onto the injected date stamp. */
    if (qp.get('endnotes') === '1' && activeTabId) {
      try {
        const annRes = await fetch('/api/annotations?tab=' + encodeURIComponent(activeTabId));
        const annData = await annRes.json();
        const openNotes = (annData.annotations || []).filter(a => a && !a.resolved);
        const contentEl = document.getElementById('content');
        if (openNotes.length > 0 && contentEl) {
          const textIdx = typeof buildTextIndex === 'function' ? buildTextIndex(contentEl) : null;
          const placed = [];
          const unplaced = [];
          openNotes.forEach(ann => {
            const q = ann.anchor && ann.anchor.text;
            const range = (q && textIdx && typeof findTextRange === 'function')
              ? findTextRange(contentEl, q, textIdx)
              : null;
            if (range) placed.push({ ann, range });
            else unplaced.push({ ann, unplaced: true });
          });
          /* Order placed notes in document order */
          placed.sort((a, b) => a.range.compareBoundaryPoints(Range.START_TO_START, b.range));
          /* Insert markers back-to-front so earlier ranges stay intact;
             if an insertion fails, demote the note to unplaced so inline
             marker numbers always stay 1:1 with the endnotes list. */
          const inserted = [];
          for (let i = placed.length - 1; i >= 0; i--) {
            const entry = placed[i];
            try {
              const sup = document.createElement('sup');
              sup.className = 'pdf-note-ref';
              const endRange = entry.range.cloneRange();
              endRange.collapse(false);
              endRange.insertNode(sup);
              entry.sup = sup;
              inserted.push(entry);
            } catch (e) {
              unplaced.push({ ann: entry.ann, unplaced: true });
            }
          }
          inserted.reverse();
          inserted.forEach((entry, i) => {
            entry.num = i + 1;
            if (entry.sup) entry.sup.textContent = '[' + entry.num + ']';
          });
          const ordered = [...inserted, ...unplaced];
          const sec = document.createElement('section');
          sec.className = 'pdf-endnotes';
          const heading = document.createElement('h2');
          heading.textContent = 'Notes';
          sec.appendChild(heading);
          const ol = document.createElement('ol');
          ordered.forEach((entry) => {
            const ann = entry.ann;
            const li = document.createElement('li');
            const meta = document.createElement('div');
            meta.className = 'pdf-endnote-meta';
            const ntype = (ann.type || 'comment');
            const author = (ann.author && ann.author.name) ? ann.author.name : 'Unknown';
            meta.textContent = ntype.charAt(0).toUpperCase() + ntype.slice(1)
              + ' · ' + author + (entry.unplaced ? ' · (unplaced)' : '');
            li.appendChild(meta);
            if (ann.anchor && ann.anchor.text) {
              const bq = document.createElement('div');
              bq.className = 'pdf-endnote-quote';
              bq.textContent = ann.anchor.text;
              li.appendChild(bq);
            }
            if (ann.body) {
              const bodyEl = document.createElement('div');
              bodyEl.className = 'pdf-endnote-body';
              bodyEl.textContent = ann.body;
              li.appendChild(bodyEl);
            }
            (ann.replies || []).forEach(rep => {
              const repEl = document.createElement('div');
              repEl.className = 'pdf-endnote-reply';
              const rAuthor = (rep.author && rep.author.name) ? rep.author.name : 'Unknown';
              repEl.textContent = '↳ ' + rAuthor + ': ' + (rep.body || '');
              li.appendChild(repEl);
            });
            ol.appendChild(li);
          });
          sec.appendChild(ol);
          contentEl.appendChild(sec);
        }
      } catch (e) {}
    }

    const pdfDate = document.documentElement.dataset.date;
    if (pdfDate) {
      const el = document.createElement('div');
      el.className = 'pdf-date';
      el.textContent = pdfDate;
      const content = document.getElementById('content');
      content.insertBefore(el, content.firstChild);
    }
    // Wait for all content images + fonts to finish loading before signaling ready
    const images = document.querySelectorAll('#content img');
    const imgPromises = Array.from(images).map(img => {
      if (img.complete) return Promise.resolve();
      return new Promise(resolve => {
        img.addEventListener('load', resolve, { once: true });
        img.addEventListener('error', resolve, { once: true });
      });
    });
    /* Hebrew fonts are injected on demand by render(); a just-added
       stylesheet has not started its font fetches when fonts.ready is
       first consulted, so ask for the faces explicitly. Google splits
       each family into unicode-range faces — the default sample text
       (a space) would only fetch the latin subset, so pass a Hebrew
       letter to force the face the document actually needs */
    const hebrewLink = document.getElementById('dabarat-hebrew-fonts');
    const hebrewReady = hebrewLink
      ? new Promise(resolve => {
          const go = () => Promise.all([
            document.fonts.load('400 16px "Noto Serif Hebrew"', '\u05d0'),
            document.fonts.load('400 16px "Noto Sans Hebrew"', '\u05d0'),
          ]).then(resolve, resolve);
          if (hebrewLink.sheet) go();
          else {
            hebrewLink.addEventListener('load', go, { once: true });
            hebrewLink.addEventListener('error', resolve, { once: true });
          }
          setTimeout(resolve, 6000);   /* never wedge an export on a CDN */
        })
      : Promise.resolve();
    /* The Kaphtor and Plasma pairs add their faces the same way (theme.js
       ensureFamilyFonts), so they need the same explicit request, or the
       page prints in the fallback faces */
    const familyLink = document.getElementById('dabarat-family-fonts');
    const familyReady = familyLink
      ? new Promise(resolve => {
          const mono = currentTheme.startsWith('plasma') ? 'Geist Mono' : 'IBM Plex Mono';
          const go = () => Promise.all([
            document.fonts.load('400 16px "Inter Tight"'),
            document.fonts.load('500 16px "Inter Tight"'),
            document.fonts.load('italic 400 16px "Inter Tight"'),
            document.fonts.load(`400 16px "${mono}"`),
            document.fonts.load(`500 16px "${mono}"`),
          ]).then(resolve, resolve);
          if (familyLink.sheet) go();
          else {
            familyLink.addEventListener('load', go, { once: true });
            familyLink.addEventListener('error', resolve, { once: true });
          }
          setTimeout(resolve, 6000);
        })
      : Promise.resolve();
    await Promise.all([...imgPromises, hebrewReady, familyReady]);
    /* Re-read fonts.ready AFTER the explicit loads: a promise captured
       alongside them could already be resolved from before the link */
    await document.fonts.ready;
    const sentinel = document.createElement('div');
    sentinel.id = 'dabarat-render-complete';
    document.body.appendChild(sentinel);
  } else {
    poll();
  }
}

init();
