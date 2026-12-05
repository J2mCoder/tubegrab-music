/* TubeGrab Music — metadata & cover editor */
'use strict';

(function () {
  const { $, api, toast, formatBytes } = window.TG;

  const FIELDS = {
    title: '#meta-title',
    artist: '#meta-artist',
    album: '#meta-album',
    albumartist: '#meta-albumartist',
    year: '#meta-year',
    genre: '#meta-genre',
    track: '#meta-track',
    disc: '#meta-disc',
    composer: '#meta-composer',
    comment: '#meta-comment',
  };

  const COVER_FALLBACK = `
    <span class="cover-fallback">
      <svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M9 18V6.5l9-2v11" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/><circle cx="6.8" cy="18" r="2.3" stroke="currentColor" stroke-width="1.7"/><circle cx="15.8" cy="15.5" r="2.3" stroke="currentColor" stroke-width="1.7"/></svg>
    </span>`;

  const state = {
    upload: null,
    metadata: null,
    cover: null,
    coverChanged: false,
  };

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
      if (input.files[0]) upload(input.files[0]);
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
      const file = event.dataTransfer.files && event.dataTransfer.files[0];
      if (file) upload(file);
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

    $('#meta-save').addEventListener('click', save);
  }

  async function upload(file) {
    if (state.upload) {
      api('/api/upload/remove', {
        method: 'POST',
        body: JSON.stringify({ id: state.upload.id }),
      }).catch(() => { /* best effort */ });
    }

    try {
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

      state.upload = data.upload;
      const { metadata } = await api('/api/metadata/read', {
        method: 'POST',
        body: JSON.stringify({ id: state.upload.id }),
      });
      state.metadata = metadata;
      state.cover = metadata.cover || null;
      state.coverChanged = false;
      fillForm();
      toast(`« ${metadata.filename} » chargé.`, 'ok', 3000);
    } catch (error) {
      toast(error.message, 'err', 7000);
    }
  }

  function fillForm() {
    Object.entries(FIELDS).forEach(([key, selector]) => {
      $(selector).value = (state.metadata && state.metadata[key]) || '';
    });

    renderCover();
    $('#meta-editor').hidden = false;
    $('#meta-actions').hidden = false;
    $('#meta-file-info').textContent = `${state.metadata.format} · ${formatBytes(state.metadata.size)}`;
    $('#meta-actions-name').textContent = state.metadata.filename || '';
    $('#meta-download').href = `/api/upload/file?id=${encodeURIComponent(state.upload.id)}`;
  }

  function renderCover() {
    const frame = $('#cover-frame');
    if (state.cover) {
      frame.innerHTML = `<img src="data:${state.cover.mime};base64,${state.cover.base64}" alt="Pochette">`;
    } else {
      frame.innerHTML = COVER_FALLBACK;
    }
  }

  async function save() {
    if (!state.upload) return;
    const button = $('#meta-save');
    button.disabled = true;

    try {
      const fields = {};
      Object.entries(FIELDS).forEach(([key, selector]) => {
        fields[key] = $(selector).value.trim();
      });

      const payload = { id: state.upload.id, fields };
      if (state.coverChanged) payload.cover_base64 = state.cover ? state.cover.base64 : '';

      const { metadata } = await api('/api/metadata/write', {
        method: 'POST',
        body: JSON.stringify(payload),
      });
      state.metadata = metadata;
      state.cover = metadata.cover || null;
      state.coverChanged = false;
      renderCover();
      toast('Métadonnées enregistrées.', 'ok', 3000);
    } catch (error) {
      toast(error.message, 'err', 7000);
    } finally {
      button.disabled = false;
    }
  }

  document.addEventListener('DOMContentLoaded', init);
})();
