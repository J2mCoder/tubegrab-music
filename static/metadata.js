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

  // state.files: [{ upload, metadata, title, collab, track }] — one entry per song.
  const state = {
    files: [],
    cover: null,
    coverChanged: false,
  };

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

    // Per-song inputs (title / collaboration / track) update the model live.
    $('#batch-list').addEventListener('input', (event) => {
      const inputEl = event.target.closest('input[data-field]');
      if (!inputEl) return;
      const entry = state.files[Number(inputEl.dataset.index)];
      if (entry) entry[inputEl.dataset.field] = inputEl.value;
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
    for (const file of files) {
      try {
        loaded.push(await uploadOne(file));
      } catch (err) {
        error = err;
        break;
      }
    }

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
    }));
    state.cover = (state.files.find((entry) => entry.metadata.cover) || {}).metadata?.cover || null;
    state.coverChanged = false;

    fillForm();
    if (error) {
      toast(`Chargement interrompu : ${error.message}`, 'err', 7000);
    } else if (total > 1) {
      toast(`${total} chansons chargées — une seule pochette et les mêmes métadonnées d'album pour toutes.`, 'ok', 4000);
    } else {
      toast(`« ${state.files[0].metadata.filename} » chargé.`, 'ok', 3000);
    }
  }

  function fillForm() {
    // Common fields: first non-empty value wins; the user edits them once.
    const mainArtist = splitCollab(firstCommonValue('artist')).base;
    Object.entries(COMMON_FIELDS).forEach(([key, selector]) => {
      $(selector).value = key === 'artist' ? mainArtist : firstCommonValue(key);
    });

    renderCover();
    renderRows();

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
  }

  function renderRows() {
    const list = $('#batch-list');
    list.innerHTML = state.files.map((entry, index) => `
      <div class="batch-row" data-index="${index}">
        <div class="batch-name" title="${escapeHtml(entry.upload.filename || '')}">
          <span class="batch-index">${index + 1}</span>
          <span>${escapeHtml(entry.upload.filename || entry.metadata.filename || '')}</span>
        </div>
        <input type="text" data-index="${index}" data-field="title"
               value="${escapeHtml(entry.title)}" placeholder="Titre de la chanson" autocomplete="off">
        <input type="text" data-index="${index}" data-field="collab"
               value="${escapeHtml(entry.collab)}" placeholder="Ex. Artiste invité" autocomplete="off">
        <input type="text" data-index="${index}" data-field="track"
               value="${escapeHtml(entry.track)}" placeholder="${index + 1}/${state.files.length}" autocomplete="off">
      </div>`).join('');
  }

  function renderCover() {
    const frame = $('#cover-frame');
    if (state.cover) {
      frame.innerHTML = `<img src="data:${state.cover.mime};base64,${state.cover.base64}" alt="Pochette">`;
    } else {
      frame.innerHTML = COVER_FALLBACK;
    }
  }

  /* -------------------------------------------------------------------- save */
  async function save() {
    if (!state.files.length) return;
    const button = $('#meta-save');
    const label = button.textContent;
    button.disabled = true;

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

        try {
          const payload = {
            id: entry.upload.id,
            fields: {
              ...shared,
              artist,
              title: (entry.title || '').trim(),
              track: (entry.track || '').trim(),
            },
          };
          if (coverBase64 !== undefined) payload.cover_base64 = coverBase64;

          const { metadata } = await api('/api/metadata/write', {
            method: 'POST',
            body: JSON.stringify(payload),
          });
          entry.metadata = metadata;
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
    }
  }

  document.addEventListener('DOMContentLoaded', init);
})();
