/* TubeGrab Music — music search & download */
'use strict';

(function () {
  const { $, $$, api, toast, escapeHtml, formatDuration, ICONS } = window.TG;

  const SOURCE_LABELS = { youtube: 'YouTube', archive: 'Internet Archive', jamendo: 'Jamendo' };

  const state = {
    source: 'youtube',
    results: [],
    busy: false,
    lastQuery: '',
    jamendoMissing: false,
  };

  function updateSourceNote() {
    const note = $('#source-note');
    if (state.source === 'jamendo' && state.jamendoMissing) {
      note.hidden = false;
      note.innerHTML = 'Jamendo nécessite une clé gratuite : définissez <code>JAMENDO_CLIENT_ID</code>. Les autres sources fonctionnent sans configuration.';
    } else {
      note.hidden = true;
      note.innerHTML = '';
    }
  }

  function init() {
    $('#music-form').addEventListener('submit', (event) => {
      event.preventDefault();
      search($('#music-input').value);
    });

    $('#source-row').addEventListener('click', (event) => {
      const chip = event.target.closest('.source-chip');
      if (!chip) return;
      state.source = chip.dataset.source;
      $$('.source-chip').forEach((item) => item.classList.toggle('active', item === chip));
      updateSourceNote();
      if (state.lastQuery) search(state.lastQuery);
    });

    $('#music-results').addEventListener('click', (event) => {
      const button = event.target.closest('button[data-track]');
      if (!button) return;
      const result = state.results.find((item) => item.key === button.dataset.track);
      if (result) download(result, button);
    });

    checkSources();
  }

  async function checkSources() {
    try {
      const health = await api('/api/health');
      state.jamendoMissing = health.jamendo === false;
      updateSourceNote();
    } catch {
      /* serveur hors ligne : la recherche affichera l'erreur */
    }
  }

  function setBusy(busy) {
    const button = $('#music-search-btn');
    button.disabled = busy;
    $('.btn-label', button).textContent = busy ? 'Recherche…' : 'Rechercher';
    $('.spinner', button).hidden = !busy;
  }

  async function search(rawQuery) {
    const query = String(rawQuery || '').trim();
    if (!query || state.busy) return;

    state.busy = true;
    state.lastQuery = query;
    setBusy(true);
    renderLoading();

    try {
      const { results } = await api('/api/music/search', {
        method: 'POST',
        body: JSON.stringify({ query, source: state.source, limit: 12 }),
      });
      state.results = (results || []).map((item, index) => ({
        ...item,
        key: `${item.source}:${item.id}:${index}`,
      }));
      renderResults();
    } catch (error) {
      state.results = [];
      renderError(error.message);
      toast(error.message, 'err', 7000);
    } finally {
      state.busy = false;
      setBusy(false);
    }
  }

  function renderLoading() {
    $('#music-results').innerHTML = `
      <div class="empty">
        <span class="spinner"></span>
        <strong>Recherche en cours…</strong>
        <span>${escapeHtml(SOURCE_LABELS[state.source] || state.source)}</span>
      </div>`;
  }

  function renderError(message) {
    $('#music-results').innerHTML = `
      <div class="empty">
        <strong>Recherche impossible</strong>
        <span>${escapeHtml(message)}</span>
      </div>`;
  }

  function renderResults() {
    const root = $('#music-results');
    if (!state.results.length) {
      root.innerHTML = `
        <div class="empty">
          <strong>Aucun résultat</strong>
          <span>Essayez un autre titre ou une autre source.</span>
        </div>`;
      return;
    }

    root.innerHTML = state.results.map((item) => {
      const meta = [item.artist, item.album, item.duration ? formatDuration(item.duration) : '']
        .filter(Boolean)
        .map(escapeHtml)
        .join(' · ');
      return `
        <article class="track">
          <div class="track-cover">
            ${item.thumbnail ? `<img src="${escapeHtml(item.thumbnail)}" alt="" loading="lazy">` : ''}
          </div>
          <div class="track-main">
            <div class="track-title">
              <h3>${escapeHtml(item.title)}</h3>
              <span class="track-source">${escapeHtml(SOURCE_LABELS[item.source] || item.source)}</span>
            </div>
            <p>${meta || 'Artiste inconnu'}</p>
          </div>
          <button class="primary-btn small" type="button" data-track="${escapeHtml(item.key)}">
            ${ICONS.download}<span>Télécharger</span>
          </button>
        </article>`;
    }).join('');

    $$('.track-cover img', root).forEach((img) => {
      img.addEventListener('error', () => img.remove());
    });
  }

  async function download(result, button) {
    button.disabled = true;
    $('span', button).textContent = 'Envoi…';

    try {
      const { task } = await api('/api/music/download', {
        method: 'POST',
        body: JSON.stringify({
          url: result.url,
          source: result.source,
          title: result.title,
          artist: result.artist,
          album: result.album,
          thumbnail: result.thumbnail,
          format: $('#music-format').value,
        }),
      });
      toast('Téléchargement lancé.', 'ok', 3000);
      window.TG.upsertTask(task);
      await window.TG.refreshTasks();
      $('#queue-section').scrollIntoView({ behavior: 'smooth', block: 'start' });
    } catch (error) {
      toast(error.message, 'err', 7000);
    } finally {
      button.disabled = false;
      $('span', button).textContent = 'Télécharger';
    }
  }

  document.addEventListener('DOMContentLoaded', init);
})();
