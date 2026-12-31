/* TubeGrab Music — metadata & cover editor (single song or whole album) */
'use strict';

(function () {
  const { $, api, toast, escapeHtml, formatBytes } = window.TG;

  // Fields shared by every song of the album.
  const COMMON_FIELDS = {
    artist: '#meta-artist',
    album: '#meta-album',
    albumartist: '#meta-albumartist',
    year: '#meta-year',
    genre: '#meta-genre',
    disc: '#meta-disc',
    composer: '#meta-composer',
    comment: '#meta-comment',
  };

  const COVER_FALLBACK = `
    <span class="cover-fallback">
      <svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M9 18V6.5l9-2v11" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/><circle cx="6.8" cy="18" r="2.3" stroke="currentColor" stroke-width="1.7"/><circle cx="15.8" cy="15.5" r="2.3" stroke="currentColor" stroke-width="1.7"/></svg>
    </span>`;

  // state.files: [{ upload, metadata, title, collab, track, lyrics }] — one entry per song.
  const state = {
    files: [],
    cover: null,
    savedCover: null,
    coverChanged: false,
    commonLyrics: '',
    pending: null, // online result waiting for before/after confirmation
    busy: false,
  };

  /* ------------------------------------------------- background activity UI */
  function showActivity(label) {
    state.busy = true;
    document.body.classList.add('is-busy');
    $('#activity-label').textContent = label;
    $('#activity').hidden = false;
    $('#activity-bar').hidden = false;
  }

  function setActivityLabel(label) {
    $('#activity-label').textContent = label;
  }

  function hideActivity() {
    state.busy = false;
    document.body.classList.remove('is-busy');
    $('#activity').hidden = true;
    $('#activity-bar').hidden = true;
  }

  /* ------------------------------------------------------------ collab utils */
  function splitCollab(text) {
    const value = String(text || '').trim();
    const match = value.match(/^(.*?)\s+(?:feat\.?|ft\.?|featuring)\s+(.+)$/i);
    if (!match) return { base: value, collab: '' };
    return { base: match[1].trim(), collab: match[2].trim() };
  }

  function cleanCollab(text) {
    return String(text || '')
      .trim()
      .replace(/^(?:feat\.?|ft\.?|featuring)\s+/i, '')
      .trim();
  }

  function songTitle(entry) {
    const meta = entry.metadata || {};
    if (meta.title) return meta.title;
    return (entry.upload.filename || 'Sans titre').replace(/\.[^.]+$/, '');
  }

  function initialCollab(entry) {
    return cleanCollab(
      splitCollab(entry.metadata.artist).collab || splitCollab(songTitle(entry)).collab,
    );
  }

  function initialTrack(entry, index, total) {
    const raw = String((entry.metadata || {}).track || '').trim();
    if (raw) return raw;
    return total > 1 ? `${index + 1}/${total}` : '';
  }

  function firstCommonValue(key) {
    for (const entry of state.files) {
      const value = (entry.metadata || {})[key];
      if (value) return value;
    }
    return '';
  }

  /* ------------------------------------------------------------- lyrics utils */
  function cleanLyrics(value) {
    return String(value || '').replace(/\r\n?/g, '\n').trim();
  }

  function looksSynced(text) {
    return /\[\d{1,3}:\d{2}(?:[.:]\d{1,3})?\]/.test(String(text || ''));
  }

  function lyricsSummary(entry) {
    const text = cleanLyrics(entry.lyrics || '');
    if (!text) return 'aucune';
    const lines = text.split('\n').length;
    return `${lines} ligne${lines > 1 ? 's' : ''}${looksSynced(text) ? ' · LRC' : ''}`;
  }

  function updateLyricsSummary(index) {
    const entry = state.files[index];
    if (!entry) return;
    const summary = document.querySelector(
      `#batch-list .batch-lyrics-state[data-index="${index}"]`,
    );
    if (summary) summary.textContent = lyricsSummary(entry);
  }

  function setLyricsStatus(message, type = '') {
    const el = $('#lyrics-status');
    if (!el) return;
    if (!message) {
      el.hidden = true;
      el.className = 'lyrics-status';
      el.textContent = '';
      return;
    }
    el.hidden = false;
    el.className = `lyrics-status${type ? ` ${type}` : ''}`;
    if (type === 'loading') {
      el.innerHTML = '<span class="spinner" aria-hidden="true"></span><span></span>';
      el.lastElementChild.textContent = message;
    } else {
      el.textContent = message;
    }
  }

  function setEntryLyrics(index, value) {
    const entry = state.files[index];
    if (!entry) return;
    const text = String(value ?? '');
    entry.lyrics = text;
    const rowInput = document.querySelector(
      `#batch-list textarea[data-field="lyrics"][data-index="${index}"]`,
    );
    if (rowInput && rowInput.value !== text) rowInput.value = text;
    updateLyricsSummary(index);
    if (state.files.length === 1) {
      state.commonLyrics = text;
      const common = $('#meta-lyrics');
      if (common && common.value !== text) common.value = text;
    }
  }

  function updateLyricsUi() {
    const batch = state.files.length > 1;
    $('#lyrics-mode').textContent = batch ? '(communes à l\'album)' : '';
    $('#lyrics-apply-all').hidden = !batch;
    $('#lyrics-hint').textContent = batch
      ? 'Champ commun : saisissez, collez ou importez des paroles, puis cliquez sur « Appliquer à toutes ». Chaque chanson peut aussi avoir ses propres paroles ci-dessous (bouton « Chercher les paroles » par piste).'
      : 'Saisissez, collez ou importez les paroles (.txt ou .lrc). « Chercher les paroles » interroge LRCLIB et propose un aperçu avant application.';
    $('#lyrics-search').title = batch
      ? 'Rechercher les paroles de la 1re chanson'
      : 'Rechercher les paroles en ligne (LRCLIB / Lyrics.ovh)';
  }

  /* -------------------------------------------------------------------- init */
  function init() {
    const dropzone = $('#dropzone');
    const input = $('#meta-file');

    dropzone.addEventListener('click', () => input.click());
    dropzone.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        input.click();
      }
    });
    input.addEventListener('change', () => {
      if (input.files.length) uploadFiles(Array.from(input.files));
      input.value = '';
    });

    ['dragenter', 'dragover'].forEach((name) => {
      dropzone.addEventListener(name, (event) => {
        event.preventDefault();
        dropzone.classList.add('over');
      });
    });
    ['dragleave', 'drop'].forEach((name) => {
      dropzone.addEventListener(name, (event) => {
        event.preventDefault();
        dropzone.classList.remove('over');
      });
    });
    dropzone.addEventListener('drop', (event) => {
      const files = event.dataTransfer.files ? Array.from(event.dataTransfer.files) : [];
      if (files.length) uploadFiles(files);
    });

    $('#cover-pick').addEventListener('click', () => $('#cover-file').click());
    $('#cover-file').addEventListener('change', () => {
      const file = $('#cover-file').files[0];
      $('#cover-file').value = '';
      if (!file) return;
      const reader = new FileReader();
      reader.onload = () => {
        const dataUrl = String(reader.result || '');
        const comma = dataUrl.indexOf(',');
        const semicolon = dataUrl.indexOf(';');
        if (comma < 0) return;
        state.cover = {
          mime: dataUrl.slice(5, semicolon > 0 ? semicolon : comma),
          base64: dataUrl.slice(comma + 1),
        };
        state.coverChanged = true;
        renderCover();
      };
      reader.readAsDataURL(file);
    });
    $('#cover-remove').addEventListener('click', () => {
      state.cover = null;
      state.coverChanged = true;
      renderCover();
    });
    $('#cover-search').addEventListener('click', searchCoverOnline);
    $('#cover-extract').addEventListener('click', extractCover);
    $('#meta-search-info').addEventListener('click', searchInfoOnline);
    $('#enrich-apply').addEventListener('click', applyPreview);
    $('#enrich-cancel').addEventListener('click', cancelPreview);
    $('#enrich-use-synced').addEventListener('change', onSyncedToggle);

    // Lyrics controls: manual entry, file import, online lookup, batch apply.
    $('#lyrics-import').addEventListener('click', () => $('#lyrics-file').click());
    $('#lyrics-file').addEventListener('change', importLyricsFile);
    $('#lyrics-search').addEventListener('click', () => searchLyricsOnline(0, $('#lyrics-search')));
    $('#lyrics-clear').addEventListener('click', clearLyrics);
    $('#lyrics-apply-all').addEventListener('click', applyCommonLyricsToAll);
    $('#meta-lyrics').addEventListener('input', (event) => {
      const value = event.target.value;
      state.commonLyrics = value;
      if (state.files.length === 1) setEntryLyrics(0, value);
    });
    $('#meta-reset').addEventListener('click', resetEdits);

    // Per-song inputs (title / collaboration / track / lyrics) update the model live.
    $('#batch-list').addEventListener('input', (event) => {
      const inputEl = event.target.closest('input[data-field], textarea[data-field]');
      if (!inputEl) return;
      const index = Number(inputEl.dataset.index);
      const field = inputEl.dataset.field;
      const entry = state.files[index];
      if (!entry) return;
      if (field === 'lyrics') {
        entry.lyrics = inputEl.value;
        updateLyricsSummary(index);
        if (state.files.length === 1) {
          state.commonLyrics = inputEl.value;
          const common = $('#meta-lyrics');
          if (common && common.value !== inputEl.value) common.value = inputEl.value;
        }
        return;
      }
      entry[field] = inputEl.value;
    });

    $('#batch-list').addEventListener('click', (event) => {
      const button = event.target.closest('button[data-action]');
      if (!button) return;
      const index = Number(button.dataset.index);
      const action = button.dataset.action;
      if (action === 'search-lyrics') {
        searchLyricsOnline(index, button);
      } else if (action === 'use-common-lyrics') {
        setEntryLyrics(index, $('#meta-lyrics').value);
        flash(button.closest('.batch-lyrics')?.querySelector('textarea'));
        toast('Paroles communes copiées dans cette chanson.', 'ok', 3000);
      }
    });

    $('#meta-save').addEventListener('click', save);
  }

  /* ------------------------------------------------------------------ upload */
  async function uploadOne(file) {
    const response = await fetch('/api/upload', {
      method: 'POST',
      headers: { 'X-Filename': encodeURIComponent(file.name) },
      body: file,
    });
    let data = null;
    try {
      data = await response.json();
    } catch {
      data = null;
    }
    if (!response.ok || !data || data.ok === false) {
      throw new Error((data && data.error) || `Erreur serveur (${response.status})`);
    }

    const { metadata } = await api('/api/metadata/read', {
      method: 'POST',
      body: JSON.stringify({ id: data.upload.id }),
    });
    return { upload: data.upload, metadata };
  }

  async function uploadFiles(files) {
    if (state.busy) return;
    // Replace the previous batch.
    for (const entry of state.files) {
      api('/api/upload/remove', {
        method: 'POST',
        body: JSON.stringify({ id: entry.upload.id }),
      }).catch(() => { /* best effort */ });
    }
    state.files = [];

    const loaded = [];
    let error = null;
    showActivity(`Import de ${files.length} fichier(s)…`);
    for (let index = 0; index < files.length; index += 1) {
      const file = files[index];
      setActivityLabel(
        `Import ${index + 1}/${files.length} : ${file.name} `
        + '(envoi, puis conversion automatique si c\'est un WebM déguisé)…',
      );
      try {
        loaded.push(await uploadOne(file));
      } catch (err) {
        error = err;
        break;
      }
    }
    hideActivity();

    if (!loaded.length) {
      if (error) toast(error.message, 'err', 7000);
      return;
    }

    const total = loaded.length;
    state.files = loaded.map((item, index) => ({
      ...item,
      title: splitCollab(songTitle(item)).base || songTitle(item),
      collab: initialCollab(item),
      track: initialTrack(item, index, total),
      lyrics: cleanLyrics(item.metadata.lyrics),
    }));
    state.cover = (state.files.find((entry) => entry.metadata.cover) || {}).metadata?.cover || null;
    state.savedCover = state.cover ? { ...state.cover } : null;
    state.coverChanged = false;

    fillForm();
    const convertedCount = loaded.filter((item) => item.upload.converted_from).length;
    const convertedNote = convertedCount
      ? ` ${convertedCount} fichier(s) WebM déguisé(s) en MP3 ont été convertis en vrai MP3.`
      : '';
    if (error) {
      toast(`Chargement interrompu : ${error.message}`, 'err', 7000);
    } else if (total > 1) {
      toast(`${total} chansons chargées — une seule pochette et les mêmes métadonnées d'album pour toutes.${convertedNote}`, 'ok', 5000);
    } else {
      toast(`« ${state.files[0].metadata.filename} » chargé.${convertedNote}`, 'ok', 4000);
    }
  }

  function fillForm() {
    // Common fields: first non-empty value wins; the user edits them once.
    const mainArtist = splitCollab(firstCommonValue('artist')).base;
    Object.entries(COMMON_FIELDS).forEach(([key, selector]) => {
      $(selector).value = key === 'artist' ? mainArtist : firstCommonValue(key);
    });
    state.commonLyrics = firstCommonValue('lyrics');
    $('#meta-lyrics').value = state.commonLyrics;

    renderCover();
    renderRows();
    updateLyricsUi();
    setLyricsStatus('');

    const count = state.files.length;
    const totalSize = state.files.reduce((sum, entry) => sum + (entry.metadata.size || 0), 0);
    $('#meta-file-info').textContent =
      `${count} fichier${count > 1 ? 's' : ''} · ${formatBytes(totalSize)}`;
    $('#meta-actions-name').textContent = count > 1
      ? `${count} chansons de l'album`
      : (state.files[0].metadata.filename || '');
    $('#batch-count').textContent = String(count);

    const single = count === 1 ? state.files[0] : null;
    $('#meta-download').hidden = !single;
    if (single) {
      $('#meta-download').href = `/api/upload/file?id=${encodeURIComponent(single.upload.id)}`;
    }
    $('#meta-download-all').hidden = count < 2;
    if (count > 1) {
      const ids = state.files.map((entry) => `id=${encodeURIComponent(entry.upload.id)}`).join('&');
      $('#meta-download-all').href = `/api/uploads/zip?${ids}`;
    }
    $('#meta-save').textContent = count > 1
      ? `Enregistrer pour ${count} chansons`
      : 'Enregistrer les métadonnées';

    $('#meta-editor').hidden = false;
    $('#batch-songs').hidden = false;
    $('#meta-actions').hidden = false;
    hidePreview();
  }

  function renderRows() {
    const list = $('#batch-list');
    const batch = state.files.length > 1;
    list.innerHTML = state.files.map((entry, index) => `
      <div class="batch-item" data-index="${index}">
        <div class="batch-row" data-index="${index}">
          <div class="batch-name" title="${escapeHtml(entry.upload.filename || '')}">
            <span class="batch-index">${index + 1}</span>
            <span>${escapeHtml(entry.upload.filename || entry.metadata.filename || '')}</span>
          </div>
          <label class="batch-field"><span>Titre</span>
            <input type="text" data-index="${index}" data-field="title"
                   value="${escapeHtml(entry.title)}" placeholder="Titre de la chanson" autocomplete="off">
          </label>
          <label class="batch-field"><span>Collaboration (feat.)</span>
            <input type="text" data-index="${index}" data-field="collab"
                   value="${escapeHtml(entry.collab)}" placeholder="Ex. Artiste invité" autocomplete="off">
          </label>
          <label class="batch-field"><span>Piste</span>
            <input type="text" data-index="${index}" data-field="track"
                   value="${escapeHtml(entry.track)}" placeholder="${index + 1}/${state.files.length}" autocomplete="off">
          </label>
        </div>
        ${batch ? `
        <details class="batch-lyrics" data-index="${index}">
          <summary>Paroles <span class="batch-lyrics-state" data-index="${index}">${escapeHtml(lyricsSummary(entry))}</span></summary>
          <div class="batch-lyrics-body">
            <textarea data-index="${index}" data-field="lyrics" rows="4"
                      placeholder="Paroles propres à cette chanson (texte simple ou LRC)…"
                      spellcheck="false">${escapeHtml(entry.lyrics)}</textarea>
            <div class="batch-lyrics-actions">
              <button class="ghost-btn" type="button" data-action="search-lyrics" data-index="${index}">Chercher les paroles</button>
              <button class="ghost-btn" type="button" data-action="use-common-lyrics" data-index="${index}">Utiliser les paroles communes</button>
            </div>
          </div>
        </details>` : ''}
      </div>`).join('');
  }

  function renderCover() {
    const frame = $('#cover-frame');
    if (state.cover) {
      frame.innerHTML = `<img src="data:${state.cover.mime};base64,${state.cover.base64}" alt="Pochette">`;
    } else {
      frame.innerHTML = COVER_FALLBACK;
    }
    $('#cover-extract').disabled = !state.cover;
  }

  /* -------------------------------------------------------- online lookups */
  function searchTerms() {
    const first = state.files[0] || {};
    return {
      artist: $('#meta-artist').value.trim() || $('#meta-albumartist').value.trim(),
      title: (first.title || '').trim(),
      album: $('#meta-album').value.trim(),
    };
  }

  function flash(el) {
    if (!el) return;
    el.classList.add('changed');
    setTimeout(() => el.classList.remove('changed'), 2000);
  }

  function setInput(selector, value) {
    const el = $(selector);
    if (el && value) {
      el.value = value;
      return el;
    }
    return null;
  }

  function setRowField(index, field, value) {
    const entry = state.files[index];
    if (!entry || value === undefined || value === null || value === '') return null;
    entry[field] = value;
    const input = document.querySelector(
      `input[data-field="${field}"][data-index="${index}"]`,
    );
    if (input) input.value = value;
    return input;
  }

  /* ------------------------------------------------------- before / after */
  function currentValues() {
    const first = state.files[0] || {};
    return {
      artist: $('#meta-artist').value.trim(),
      albumartist: $('#meta-albumartist').value.trim(),
      album: $('#meta-album').value.trim(),
      year: $('#meta-year').value.trim(),
      genre: $('#meta-genre').value.trim(),
      disc: $('#meta-disc').value.trim(),
      title: (first.title || '').trim(),
      collab: cleanCollab(first.collab),
      track: (first.track || '').trim(),
      lyrics: cleanLyrics(first.lyrics || ''),
    };
  }

  function infoDiff(before, info) {
    const parts = info.artist ? splitCollab(info.artist) : { base: '', collab: '' };
    const proposed = {
      artist: parts.base || before.artist,
      albumartist: info.albumartist || before.albumartist,
      album: info.album || before.album,
      year: info.year || before.year,
      genre: info.genre || before.genre,
      disc: info.disc || before.disc,
      title: info.title || before.title,
      collab: parts.collab ? cleanCollab(parts.collab) : before.collab,
      track: info.track || before.track,
      lyrics: info.lyrics !== undefined ? cleanLyrics(info.lyrics) : before.lyrics,
    };
    const labels = {
      artist: 'Artiste principal',
      albumartist: 'Artiste de l\'album',
      album: 'Album',
      year: 'Année',
      genre: 'Genre',
      disc: 'Disque',
      title: 'Titre (1re chanson)',
      collab: 'Collaboration (1re chanson)',
      track: 'Piste (1re chanson)',
      lyrics: 'Paroles (1re chanson)',
    };
    const rows = Object.keys(labels)
      .filter((key) => String(proposed[key] || '') !== String(before[key] || ''))
      .map((key) => ({
        key,
        label: labels[key],
        before: before[key] || '',
        after: proposed[key] || '',
        lyrics: key === 'lyrics',
      }));
    return { rows, proposed };
  }

  function rowsHtml(rows) {
    const cell = (value) => (value
      ? escapeHtml(value)
      : '<span class="empty">— vide —</span>');
    const header = `
      <div class="enrich-row header">
        <span>Champ</span><span>Avant</span><span>Après (en ligne)</span>
      </div>`;
    return header + rows.map((row) => `
      <div class="enrich-row${row.lyrics ? ' lyrics-row' : ''}">
        <span>${escapeHtml(row.label)}</span>
        <span class="before">${cell(row.before)}</span>
        <span class="after">${cell(row.after)}</span>
      </div>`).join('');
  }

  function showPreview({ subtitle, rows, cover = null, lyricsSynced = null }) {
    $('#enrich-subtitle').textContent = subtitle;
    $('#enrich-rows').innerHTML = rowsHtml(rows);

    const syncedBox = $('#enrich-lyrics-option');
    const syncedInput = $('#enrich-use-synced');
    if (syncedBox && syncedInput) {
      if (lyricsSynced && lyricsSynced.available) {
        syncedBox.hidden = false;
        syncedInput.checked = Boolean(lyricsSynced.checked);
      } else {
        syncedBox.hidden = true;
        syncedInput.checked = false;
      }
    }

    const diff = $('#enrich-cover-diff');
    if (cover) {
      diff.hidden = false;
      const beforeImg = $('#enrich-before-img');
      const beforeNone = $('#enrich-before-none');
      if (cover.before) {
        beforeImg.hidden = false;
        beforeNone.hidden = true;
        beforeImg.src = `data:${cover.before.mime};base64,${cover.before.base64}`;
      } else {
        beforeImg.hidden = true;
        beforeImg.removeAttribute('src');
        beforeNone.hidden = false;
      }
      $('#enrich-after-img').src =
        `data:${cover.after.mime};base64,${cover.after.base64}`;
    } else {
      diff.hidden = true;
    }

    const panel = $('#enrich-preview');
    panel.hidden = false;
    panel.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }

  function hidePreview() {
    const panel = $('#enrich-preview');
    if (panel) panel.hidden = true;
    const syncedBox = $('#enrich-lyrics-option');
    if (syncedBox) syncedBox.hidden = true;
    state.pending = null;
  }

  function cancelPreview() {
    hidePreview();
    toast('Recherche annulée : rien n\'a été modifié.', 'info', 3000);
  }

  function applyPreview() {
    const pending = state.pending;
    if (!pending) return;

    if (pending.kind === 'info') {
      const { before, proposed } = pending;
      const changed = [];
      const common = {
        artist: '#meta-artist',
        albumartist: '#meta-albumartist',
        album: '#meta-album',
        year: '#meta-year',
        genre: '#meta-genre',
        disc: '#meta-disc',
      };
      Object.entries(common).forEach(([key, selector]) => {
        if (proposed[key] && proposed[key] !== before[key]) {
          changed.push(setInput(selector, proposed[key]));
        }
      });
      ['title', 'collab', 'track'].forEach((field) => {
        if (proposed[field] && proposed[field] !== before[field]) {
          changed.push(setRowField(0, field, proposed[field]));
        }
      });
      if (proposed.lyrics && proposed.lyrics !== before.lyrics) {
        setEntryLyrics(0, proposed.lyrics);
        const details = document.querySelector('#batch-list .batch-lyrics[data-index="0"]');
        if (details) details.open = true;
        const lyricsTarget = state.files.length === 1
          ? $('#meta-lyrics')
          : document.querySelector('#batch-list textarea[data-field="lyrics"][data-index="0"]');
        changed.push(lyricsTarget);
        setLyricsStatus('Paroles appliquées. Cliquez sur Enregistrer pour les écrire dans le fichier.', 'ok');
      }
      changed.filter(Boolean).forEach(flash);
      hidePreview();
      toast('Infos appliquées. Cliquez sur Enregistrer pour les écrire dans le(s) fichier(s).', 'ok', 4000);
      return;
    }

    if (pending.kind === 'lyrics') {
      const text = pending.useSynced && pending.synced
        ? pending.synced
        : (pending.plain || pending.synced || '');
      const index = pending.index;
      setEntryLyrics(index, text);
      const details = document.querySelector(`#batch-list .batch-lyrics[data-index="${index}"]`);
      if (details) details.open = true;
      const target = state.files.length === 1
        ? $('#meta-lyrics')
        : document.querySelector(`#batch-list textarea[data-field="lyrics"][data-index="${index}"]`);
      flash(target);
      const source = pending.source || 'en ligne';
      hidePreview();
      setLyricsStatus(`Paroles appliquées (source : ${source}). Cliquez sur Enregistrer pour les écrire dans le fichier.`, 'ok');
      toast(`Paroles appliquées (source : ${source}). Cliquez sur Enregistrer pour les écrire dans le fichier.`, 'ok', 4500);
      return;
    }

    state.cover = pending.cover;
    state.coverChanged = true;
    renderCover();
    flash($('#cover-frame'));
    hidePreview();
    toast('Pochette appliquée. Cliquez sur Enregistrer pour l\'écrire dans le(s) fichier(s).', 'ok', 4000);
  }

  function onSyncedToggle() {
    const pending = state.pending;
    if (!pending || pending.kind !== 'lyrics') return;
    pending.useSynced = $('#enrich-use-synced').checked;
    const entry = state.files[pending.index] || {};
    renderLyricsPreview(entry.lyrics || '');
  }

  async function fetchLyricsRemote(terms) {
    const { lyrics } = await api('/api/metadata/search-lyrics', {
      method: 'POST',
      body: JSON.stringify(terms),
    });
    return lyrics || null;
  }

  function lyricsTerms(index = 0) {
    const entry = state.files[index] || {};
    const meta = entry.metadata || {};
    const artist = ($('#meta-artist').value.trim()
      || $('#meta-albumartist').value.trim()
      || splitCollab(meta.artist).base
      || '').trim();
    return {
      artist,
      title: String(entry.title || meta.title || '').trim(),
      album: ($('#meta-album').value.trim() || meta.album || '').trim(),
      duration: Number(meta.duration) || undefined,
    };
  }

  function renderLyricsPreview(before) {
    const pending = state.pending;
    if (!pending || pending.kind !== 'lyrics') return;
    const useSynced = Boolean(pending.useSynced && pending.synced);
    const chosen = useSynced ? pending.synced : (pending.plain || pending.synced);
    const detailParts = [];
    if (pending.source) detailParts.push(`source : ${pending.source}`);
    if (pending.lyricsTitle || pending.lyricsArtist) {
      detailParts.push([pending.lyricsTitle, pending.lyricsArtist].filter(Boolean).join(' · '));
    }
    showPreview({
      subtitle: `Paroles trouvées en ligne (${detailParts.join(' — ')}). Rien n'est encore modifié : comparez l'avant et l'après, puis cliquez sur « Appliquer ».`,
      rows: [{
        label: useSynced ? 'Paroles (LRC)' : 'Paroles',
        before,
        after: chosen,
        lyrics: true,
      }],
      lyricsSynced: {
        available: Boolean(pending.plain && pending.synced),
        checked: pending.useSynced,
      },
    });
  }

  async function searchLyricsOnline(index = 0, trigger = null) {
    if (!state.files.length || state.busy) return;
    const entry = state.files[index];
    if (!entry) return;
    const terms = lyricsTerms(index);
    if (!terms.title && !terms.artist) {
      setLyricsStatus('Renseignez au moins un titre ou un artiste, puis relancez la recherche.', 'err');
      toast('Renseignez au moins un titre ou un artiste, puis lancez la recherche.', 'err', 5000);
      return;
    }
    const button = trigger || $('#lyrics-search');
    const label = button.textContent;
    button.disabled = true;
    button.textContent = 'Recherche…';
    setLyricsStatus(
      `Recherche des paroles en ligne pour « ${terms.title || terms.artist} »…`,
      'loading',
    );
    showActivity('Recherche des paroles en ligne…');
    try {
      const found = await fetchLyricsRemote(terms);
      if (!found) {
        setLyricsStatus('Aucune parole trouvée en ligne pour cette chanson. La saisie manuelle reste disponible.', 'err');
        toast('Aucune parole trouvée en ligne pour cette chanson.', 'err', 6000);
        return;
      }
      if (found.instrumental) {
        setLyricsStatus('Titre instrumental : aucune parole à récupérer. La saisie manuelle reste disponible.', 'ok');
        toast('Titre instrumental : aucune parole à récupérer (la saisie manuelle reste possible).', 'info', 6000);
        return;
      }
      const plain = cleanLyrics(found.lyrics || '');
      const synced = cleanLyrics(found.synced_lyrics || '');
      if (!plain && !synced) {
        setLyricsStatus('Aucune parole trouvée en ligne pour cette chanson. La saisie manuelle reste disponible.', 'err');
        toast('Aucune parole trouvée en ligne pour cette chanson.', 'err', 6000);
        return;
      }
      const before = entry.lyrics || '';
      if (before === (plain || synced) && !synced) {
        setLyricsStatus(`Paroles déjà à jour (source : ${found.source || 'en ligne'}).`, 'ok');
        toast('Les paroles en ligne sont déjà celles de la chanson.', 'info', 4000);
        return;
      }
      state.pending = {
        kind: 'lyrics',
        index,
        source: found.source || 'en ligne',
        lyricsTitle: found.title || terms.title,
        lyricsArtist: found.artist || terms.artist,
        plain,
        synced,
        useSynced: false,
      };
      renderLyricsPreview(before);
      setLyricsStatus(
        `Paroles trouvées (source : ${found.source || 'en ligne'}). Vérifiez l'aperçu avant / après puis cliquez sur « Appliquer ».`,
        'ok',
      );
      toast('Paroles trouvées : vérifiez l\'aperçu avant / après.', 'info', 3500);
    } catch (error) {
      setLyricsStatus(`Recherche des paroles impossible : ${error.message}`, 'err');
      toast(error.message, 'err', 7000);
    } finally {
      button.disabled = false;
      button.textContent = label;
      hideActivity();
    }
  }

  function importLyricsFile() {
    const input = $('#lyrics-file');
    const file = (input.files && input.files[0]) || null;
    input.value = '';
    if (!file) return;
    if (!/\.(txt|lrc)$/i.test(file.name) && file.type !== 'text/plain') {
      toast('Format non pris en charge : choisissez un fichier .txt ou .lrc.', 'err', 5000);
      return;
    }
    if (file.size > 1024 * 1024) {
      toast('Fichier de paroles trop volumineux (max 1 Mo).', 'err', 5000);
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      const text = cleanLyrics(reader.result);
      if (!text) {
        toast('Le fichier de paroles est vide.', 'err', 4000);
        return;
      }
      const common = $('#meta-lyrics');
      common.value = text;
      common.dispatchEvent(new Event('input', { bubbles: true }));
      flash(common);
      if (state.files.length > 1) {
        setLyricsStatus(`Paroles importées depuis ${file.name} dans le champ commun. Cliquez sur « Appliquer à toutes » ou modifiez chaque chanson.`, 'ok');
        toast(`Paroles importées (${file.name}) dans le champ commun. Cliquez sur « Appliquer à toutes » ou modifiez chaque chanson.`, 'ok', 5500);
      } else {
        setLyricsStatus(`Paroles importées depuis ${file.name}. Cliquez sur Enregistrer pour les écrire dans le fichier.`, 'ok');
        toast(`Paroles importées depuis ${file.name}. Cliquez sur Enregistrer pour les écrire dans le fichier.`, 'ok', 5000);
      }
    };
    reader.onerror = () => {
      setLyricsStatus('Impossible de lire le fichier de paroles.', 'err');
      toast('Impossible de lire le fichier de paroles.', 'err', 5000);
    };
    reader.readAsText(file, 'utf-8');
  }

  function clearLyrics() {
    const common = $('#meta-lyrics');
    common.value = '';
    common.dispatchEvent(new Event('input', { bubbles: true }));
    flash(common);
    if (state.files.length > 1) {
      setLyricsStatus('Champ commun vidé. Cliquez sur « Appliquer à toutes » pour retirer aussi les paroles de chaque chanson.', '');
      toast('Champ commun vidé. Cliquez sur « Appliquer à toutes » pour retirer aussi les paroles de chaque chanson.', 'info', 4500);
    } else {
      setLyricsStatus('Paroles effacées : cliquez sur Enregistrer pour les retirer du fichier.', '');
      toast('Paroles effacées : cliquez sur Enregistrer pour les retirer du fichier.', 'info', 4000);
    }
  }

  function applyCommonLyricsToAll() {
    if (!state.files.length) return;
    const value = $('#meta-lyrics').value;
    state.files.forEach((entry, index) => setEntryLyrics(index, value));
    flash($('#meta-lyrics'));
    setLyricsStatus(value
      ? 'Paroles communes appliquées à toutes les chansons.'
      : 'Paroles retirées de toutes les chansons.', 'ok');
    toast(value
      ? 'Paroles communes appliquées à toutes les chansons.'
      : 'Paroles retirées de toutes les chansons.', 'ok', 3500);
  }

  function resetEdits() {
    if (!state.files.length || state.busy) return;
    const total = state.files.length;
    const mainArtist = splitCollab(firstCommonValue('artist')).base;
    Object.entries(COMMON_FIELDS).forEach(([key, selector]) => {
      $(selector).value = key === 'artist' ? mainArtist : firstCommonValue(key);
    });
    state.files.forEach((entry, index) => {
      entry.title = splitCollab(songTitle(entry)).base || songTitle(entry);
      entry.collab = initialCollab(entry);
      entry.track = initialTrack(entry, index, total);
      entry.lyrics = cleanLyrics(entry.metadata.lyrics);
    });
    state.commonLyrics = firstCommonValue('lyrics');
    $('#meta-lyrics').value = state.commonLyrics;
    state.cover = state.savedCover ? { ...state.savedCover } : null;
    state.coverChanged = false;
    renderCover();
    renderRows();
    hidePreview();
    setLyricsStatus('');
    toast('Modifications annulées : le formulaire reflète les fichiers enregistrés.', 'info', 3500);
  }

  async function searchInfoOnline() {
    if (!state.files.length || state.busy) return;
    const button = $('#meta-search-info');
    const { artist, title } = searchTerms();
    if (!title && !artist) {
      toast('Renseignez au moins un titre ou un artiste, puis lancez la recherche.', 'err', 5000);
      return;
    }

    const includeLyrics = Boolean($('#meta-info-lyrics') && $('#meta-info-lyrics').checked);
    button.disabled = true;
    const label = button.textContent;
    button.textContent = 'Recherche…';
    showActivity(includeLyrics ? 'Recherche des infos et des paroles en ligne…' : 'Recherche des infos en ligne…');
    try {
      let info = null;
      let infoError = null;
      try {
        ({ info } = await api('/api/metadata/search-info', {
          method: 'POST',
          body: JSON.stringify({ artist, title }),
        }));
      } catch (error) {
        if (!includeLyrics) throw error;
        infoError = error;
      }

      let lyricsFound = null;
      let lyricsError = '';
      if (includeLyrics) {
        try {
          lyricsFound = await fetchLyricsRemote({
            ...searchTerms(),
            duration: Number((state.files[0].metadata || {}).duration) || undefined,
          });
        } catch (error) {
          lyricsError = error.message;
        }
      }

      const hasInfo = Boolean(info && Object.keys(info).length);
      const lyricsText = lyricsFound && !lyricsFound.instrumental
        ? cleanLyrics(lyricsFound.lyrics || lyricsFound.synced_lyrics || '')
        : '';
      if (!hasInfo && !lyricsText) {
        if (infoError && !lyricsError && !lyricsFound) throw infoError;
        if (lyricsError) {
          setLyricsStatus(`Recherche des paroles impossible : ${lyricsError}`, 'err');
          toast(`Recherche des paroles impossible : ${lyricsError}`, 'err', 7000);
          return;
        }
        if (lyricsFound && lyricsFound.instrumental) {
          toast('Titre instrumental : aucune parole trouvée en ligne.', 'info', 5000);
          return;
        }
        toast('Aucune correspondance trouvée en ligne pour cette chanson.', 'err', 6000);
        return;
      }

      const merged = { ...(info || {}) };
      let sourceNote = '';
      if (lyricsText) {
        merged.lyrics = lyricsText;
        sourceNote = ` + paroles (${lyricsFound.source || 'en ligne'})`;
        setLyricsStatus(`Paroles trouvées (source : ${lyricsFound.source || 'en ligne'}). Vérifiez l'aperçu puis appliquez.`, 'ok');
      } else if (includeLyrics && lyricsFound && lyricsFound.instrumental) {
        sourceNote = ' · titre instrumental, aucune parole';
        setLyricsStatus('Titre instrumental : aucune parole trouvée en ligne.', '');
      } else if (includeLyrics && lyricsError) {
        sourceNote = ' · paroles indisponibles';
        setLyricsStatus(`Paroles indisponibles : ${lyricsError}`, 'err');
        toast(`Paroles indisponibles : ${lyricsError}`, 'info', 5000);
      }

      // Nothing is applied yet: show the before/after differences first.
      // Album fields are shared; title/collab/track/lyrics concern the first
      // song, the other songs keep their own title and collaboration.
      const before = currentValues();
      const { rows, proposed } = infoDiff(before, merged);
      if (!rows.length) {
        toast('Déjà à jour : les infos en ligne correspondent à celles du fichier.', 'info', 4000);
        return;
      }
      state.pending = { kind: 'info', before, proposed };
      showPreview({
        subtitle: `Infos trouvées en ligne${sourceNote} — comparez l'avant et l'après, puis cliquez sur « Appliquer » (la pochette ne sera pas touchée).`,
        rows,
      });
      toast('Résultat trouvé : vérifiez l\'aperçu avant / après.', 'info', 3500);
    } catch (error) {
      toast(error.message, 'err', 7000);
    } finally {
      button.disabled = false;
      button.textContent = label;
      hideActivity();
    }
  }

  async function searchCoverOnline() {
    if (!state.files.length || state.busy) return;
    const button = $('#cover-search');
    const terms = searchTerms();
    if (!terms.title && !terms.artist && !terms.album) {
      toast('Renseignez un titre, un artiste ou un album, puis lancez la recherche.', 'err', 5000);
      return;
    }

    button.disabled = true;
    const label = button.textContent;
    button.textContent = 'Recherche…';
    showActivity('Recherche de la pochette en ligne…');
    try {
      const { cover } = await api('/api/metadata/search-cover', {
        method: 'POST',
        body: JSON.stringify(terms),
      });
      if (!cover) {
        toast('Aucune pochette trouvée en ligne pour cette chanson.', 'err', 6000);
        return;
      }
      const found = { mime: cover.mime, base64: cover.cover_base64 };
      if (state.cover && state.cover.base64 === found.base64) {
        toast('La pochette en ligne est déjà celle du fichier.', 'info', 4000);
        return;
      }
      state.pending = { kind: 'cover', cover: found };
      showPreview({
        subtitle: 'Pochette trouvée en ligne — comparez l\'avant et l\'après, puis cliquez sur « Appliquer » pour l\'utiliser sur toutes les chansons.',
        rows: [{
          label: 'Pochette',
          before: state.cover ? `Image actuelle (${state.cover.mime})` : '',
          after: `Pochette en ligne (${cover.mime})`,
        }],
        cover: { before: state.cover, after: found },
      });
      toast('Pochette trouvée : vérifiez l\'aperçu avant / après.', 'info', 3500);
    } catch (error) {
      toast(error.message, 'err', 7000);
    } finally {
      button.disabled = false;
      button.textContent = label;
      hideActivity();
    }
  }

  function extractCover() {
    if (!state.cover) return;
    const extensions = {
      'image/png': 'png',
      'image/jpeg': 'jpg',
      'image/webp': 'webp',
      'image/gif': 'gif',
    };
    const ext = extensions[state.cover.mime] || 'jpg';
    const first = state.files[0] || {};
    const base = ($('#meta-album').value.trim()
      || (first.title || '').trim()
      || (first.upload?.filename || 'pochette').replace(/\.[^.]+$/, ''))
      .replace(/[<>:"/\\|?*\x00-\x1f]/g, '_')
      .trim() || 'pochette';

    const link = document.createElement('a');
    link.href = `data:${state.cover.mime};base64,${state.cover.base64}`;
    link.download = `${base}.${ext}`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    toast('Image extraite du fichier.', 'ok', 3000);
  }

  /* -------------------------------------------------------------------- save */
  async function save() {
    if (!state.files.length || state.busy) return;
    const button = $('#meta-save');
    const label = button.textContent;
    button.disabled = true;
    showActivity('Enregistrement des métadonnées…');

    try {
      const shared = {};
      Object.entries(COMMON_FIELDS).forEach(([key, selector]) => {
        shared[key] = $(selector).value.trim();
      });
      const coverBase64 = state.coverChanged ? (state.cover ? state.cover.base64 : '') : undefined;

      const errors = [];
      let done = 0;
      for (let index = 0; index < state.files.length; index += 1) {
        const entry = state.files[index];
        const collab = cleanCollab(entry.collab);
        const artist = [shared.artist, collab ? `feat. ${collab}` : '']
          .filter(Boolean)
          .join(' ');

        button.textContent = state.files.length > 1
          ? `Enregistrement ${index + 1}/${state.files.length}…`
          : 'Enregistrement…';
        setActivityLabel(
          `Écriture des métadonnées ${index + 1}/${state.files.length} : ${entry.upload.filename}…`,
        );

        try {
          const payload = {
            id: entry.upload.id,
            fields: {
              ...shared,
              artist,
              title: (entry.title || '').trim(),
              track: (entry.track || '').trim(),
              lyrics: cleanLyrics(entry.lyrics || ''),
            },
          };
          if (coverBase64 !== undefined) payload.cover_base64 = coverBase64;

          const { metadata } = await api('/api/metadata/write', {
            method: 'POST',
            body: JSON.stringify(payload),
          });
          entry.metadata = metadata;
          setEntryLyrics(index, cleanLyrics(metadata.lyrics ?? entry.lyrics));
          done += 1;
        } catch (err) {
          errors.push(`${entry.upload.filename} : ${err.message}`);
        }
      }

      state.coverChanged = false;
      // The shared cover is now embedded in every file.
      if (state.cover) {
        state.files.forEach((entry) => { entry.metadata.cover = state.cover; });
      }
      if (done > 0) {
        state.savedCover = state.cover ? { ...state.cover } : null;
      }
      renderCover();

      if (errors.length) {
        toast(`Enregistré pour ${done} chanson(s). Échec : ${errors[0]}`, 'err', 8000);
      } else if (done > 1) {
        toast(`Métadonnées enregistrées pour les ${done} chansons (même pochette, même album).`, 'ok', 4000);
      } else if (done === 1) {
        toast('Métadonnées enregistrées.', 'ok', 3000);
      }
    } finally {
      button.disabled = false;
      button.textContent = label;
      hideActivity();
    }
  }

  document.addEventListener('DOMContentLoaded', init);
})();
