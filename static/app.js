/* TubeGrab — front-end logic */
'use strict';

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

const ICONS = {
  download: '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M12 3v11m0 0 4.2-4.2M12 14l-4.2-4.2" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/><path d="M4 17v1.5A2.5 2.5 0 0 0 6.5 21h11a2.5 2.5 0 0 0 2.5-2.5V17" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/></svg>',
  cancel: '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/></svg>',
  play: '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M8 5.5v13l11-6.5-11-6.5Z" fill="currentColor"/></svg>',
  save: '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M12 4v10m0 0 4-4m-4 4-4-4" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/><path d="M5 16v2.2A1.8 1.8 0 0 0 6.8 20h10.4a1.8 1.8 0 0 0 1.8-1.8V16" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>',
  folder: '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M3 7.5A2.5 2.5 0 0 1 5.5 5h3.2l2 2.2h7.8A2.5 2.5 0 0 1 21 9.7v7.8a2.5 2.5 0 0 1-2.5 2.5h-13A2.5 2.5 0 0 1 3 17.5v-10Z" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/></svg>',
  trash: '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M4 7h16M9 7V5.5A1.5 1.5 0 0 1 10.5 4h3A1.5 1.5 0 0 1 15 5.5V7m-8 0 .8 11.2A1.8 1.8 0 0 0 9.6 20h4.8a1.8 1.8 0 0 0 1.8-1.8L17 7" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  ok: '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="m5 12.5 4.5 4.5L19 7" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  err: '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><circle cx="12" cy="12" r="8.5" stroke="currentColor" stroke-width="1.8"/><path d="M12 7.5V13m0 3.4v.01" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>',
  info: '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><circle cx="12" cy="12" r="8.5" stroke="currentColor" stroke-width="1.8"/><path d="M12 11v5m0-8.4v.01" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>',
  video: '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><rect x="3" y="6" width="18" height="12" rx="3" stroke="currentColor" stroke-width="1.6"/><path d="m10 9.5 5 2.5-5 2.5v-5Z" fill="currentColor"/></svg>',
  audio: '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M9 18V6.5l9-2v11" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/><circle cx="6.8" cy="18" r="2.3" stroke="currentColor" stroke-width="1.7"/><circle cx="15.8" cy="15.5" r="2.3" stroke="currentColor" stroke-width="1.7"/></svg>',
};

const STATUS_LABELS = {
  queued: 'En attente',
  downloading: 'Téléchargement',
  processing: 'Traitement',
  completed: 'Terminé',
  error: 'Erreur',
  cancelled: 'Annulé',
};

const ACTIVE_STATUSES = new Set(['queued', 'downloading', 'processing']);

const SETTINGS_KEY = 'tubegrab.settings';

const state = {
  url: '',
  info: null,
  kind: 'video',
  quality: 'best',
  container: 'mp4',
  audioFormat: 'mp3',
  autoImpersonate: false,
  tasks: [],
  cards: new Map(),
  statuses: new Map(),
  queueSignature: null,
  health: null,
};

const EMPTY_HTML = `
  <div class="empty" id="queue-empty">
    <span class="empty-icon">
      <svg viewBox="0 0 24 24" fill="none"><path d="M12 3v12m0 0 4.5-4.5M12 15l-4.5-4.5" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/><path d="M4 17v1.5A2.5 2.5 0 0 0 6.5 21h11a2.5 2.5 0 0 0 2.5-2.5V17" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg>
    </span>
    <strong>Aucun téléchargement</strong>
    <span>Collez un lien ou cherchez une chanson pour commencer.</span>
  </div>`;

/* ---------------------------------------------------------------- utilities */
function escapeHtml(value) {
  return String(value ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

const numberFmt = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 1 });
const compactFmt = new Intl.NumberFormat('fr-FR', { notation: 'compact', maximumFractionDigits: 1 });

function formatBytes(bytes) {
  if (!bytes || bytes <= 0) return '—';
  const units = ['o', 'Ko', 'Mo', 'Go', 'To'];
  let value = bytes;
  let index = 0;
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024;
    index += 1;
  }
  return `${numberFmt.format(value)} ${units[index]}`;
}

function formatSpeed(bytesPerSecond) {
  return bytesPerSecond ? `${formatBytes(bytesPerSecond)}/s` : '';
}

function formatDuration(seconds) {
  if (!seconds && seconds !== 0) return '';
  const total = Math.max(0, Math.round(seconds));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  const pad = (n) => String(n).padStart(2, '0');
  return hours > 0 ? `${hours}:${pad(minutes)}:${pad(secs)}` : `${minutes}:${pad(secs)}`;
}

function formatEta(seconds) {
  if (!seconds && seconds !== 0) return '';
  const total = Math.max(0, Math.round(seconds));
  const minutes = Math.floor(total / 60);
  const secs = total % 60;
  if (minutes >= 60) {
    const hours = Math.floor(minutes / 60);
    return `${hours} h ${String(minutes % 60).padStart(2, '0')} min`;
  }
  if (minutes > 0) return `${minutes} min ${String(secs).padStart(2, '0')} s`;
  return `${secs} s`;
}

function formatViews(views) {
  return compactFmt.format(views);
}

function formatDate(yyyymmdd) {
  if (!yyyymmdd || yyyymmdd.length !== 8) return '';
  const year = Number(yyyymmdd.slice(0, 4));
  const month = Number(yyyymmdd.slice(4, 6)) - 1;
  const day = Number(yyyymmdd.slice(6, 8));
  const date = new Date(year, month, day);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleDateString('fr-FR', { day: 'numeric', month: 'long', year: 'numeric' });
}

function qualityLabel(quality, compact = false) {
  const parts = [quality.label];
  if (quality.badge && !['SD', 'Low'].includes(quality.badge)) parts.push(quality.badge);
  if (!compact && quality.fps && quality.fps >= 50) parts.push(`${Math.round(quality.fps)} fps`);
  if (!compact && quality.codec) parts.push(String(quality.codec).toUpperCase());
  if (quality.size) parts.push(`~${formatBytes(quality.size)}`);
  return parts.join(' · ');
}

function truncate(text, length = 60) {
  const value = String(text || '');
  return value.length > length ? `${value.slice(0, length - 1)}…` : value;
}

function toast(message, type = 'info', duration = 4800) {
  const root = $('#toasts');
  const el = document.createElement('div');
  el.className = `toast ${type}`;
  el.innerHTML = `${ICONS[type] || ICONS.info}<div>${escapeHtml(message)}</div>`;
  root.appendChild(el);
  setTimeout(() => {
    el.classList.add('out');
    setTimeout(() => el.remove(), 260);
  }, duration);
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  });
  let data = null;
  try {
    data = await response.json();
  } catch {
    throw new Error(`Erreur serveur (${response.status})`);
  }
  if (!response.ok || data?.ok === false) {
    throw new Error(data?.error || `Erreur serveur (${response.status})`);
  }
  return data;
}

/* ----------------------------------------------------------------- settings */
function readSettings() {
  try {
    return JSON.parse(localStorage.getItem(SETTINGS_KEY) || '{}') || {};
  } catch {
    return {};
  }
}

function currentOptions() {
  return {
    browser: $('#browser-select').value || '',
    proxy: $('#proxy-input').value.trim(),
    impersonate: $('#impersonate-check').checked,
  };
}

function saveSettings() {
  try {
    localStorage.setItem(SETTINGS_KEY, JSON.stringify(currentOptions()));
  } catch {
    /* stockage indisponible (navigation privée) : on ignore */
  }
}

function applySettings() {
  const settings = readSettings();
  if (settings.browser) $('#browser-select').value = settings.browser;
  if (settings.proxy) $('#proxy-input').value = settings.proxy;
  $('#impersonate-check').checked = Boolean(settings.impersonate);
}

/* ------------------------------------------------------------------- health */
async function loadHealth() {
  const pill = $('#health-pill');
  const text = $('#health-text');
  try {
    const health = await api('/api/health');
    state.health = health;
    pill.classList.remove('ok', 'warn', 'err');
    if (health.ffmpeg) {
      pill.classList.add('ok');
      text.textContent = 'Moteur prêt';
      $('#ffmpeg-banner').hidden = true;
    } else {
      pill.classList.add('warn');
      text.textContent = 'ffmpeg manquant';
      $('#ffmpeg-banner').hidden = false;
    }
    $('#download-dir').textContent = health.download_dir || '';
    $('#download-dir').title = health.download_dir || '';

    if (!health.curl_cffi) {
      $('#impersonate-check').disabled = true;
      $('#impersonate-row').classList.add('disabled');
      $('#impersonate-row').title = 'Installez curl-cffi : python -m pip install curl-cffi';
      $('#advanced-note').innerHTML +=
        ' <strong>Impersonation indisponible</strong> — installez <code>curl-cffi</code>.';
    }
    if (health.mutagen === false) {
      toast('mutagen manquant : les fonctions musique seront indisponibles (python -m pip install mutagen).', 'err', 8000);
    }
    if (health.cookies_file) {
      $('#advanced-note').innerHTML +=
        ' <strong>cookies.txt détecté</strong> et utilisé automatiquement.';
    }
  } catch {
    pill.classList.remove('ok', 'warn');
    pill.classList.add('err');
    text.textContent = 'Serveur hors ligne';
  }
}

/* ----------------------------------------------------------------- analysis */
function setAnalyzing(busy) {
  const button = $('#analyze-btn');
  button.disabled = busy;
  $('.btn-label', button).textContent = busy ? 'Analyse…' : 'Analyser';
  $('.spinner', button).hidden = !busy;
}

async function analyze(rawUrl) {
  const url = (rawUrl || '').trim();
  if (!url) {
    toast('Collez un lien YouTube pour commencer.', 'info');
    $('#url-input').focus();
    return;
  }

  setAnalyzing(true);
  try {
    const { info } = await api('/api/info', {
      method: 'POST',
      body: JSON.stringify({ url, ...currentOptions() }),
    });
    state.url = url;
    state.info = info;
    state.kind = 'video';
    state.quality = 'best';
    state.container = 'mp4';
    state.audioFormat = 'mp3';
    state.autoImpersonate = Boolean(info.impersonate);
    renderResult(info);
    if (info.impersonate) {
      toast('Impersonation activée automatiquement pour ce site.', 'info', 3500);
    }
    toast('Vidéo analysée. Choisissez vos options puis téléchargez.', 'ok', 3200);
  } catch (error) {
    toast(error.message, 'err', 7000);
  } finally {
    setAnalyzing(false);
  }
}

function renderResult(info) {
  const qualities = info.qualities || [];
  const best = qualities[0];
  const bestText = best
    ? `Meilleure · ${best.label}${best.badge ? ` ${best.badge}` : ''}`
    : 'Meilleure disponible';

  const qualityOptions = [
    `<option value="best">${escapeHtml(bestText)}</option>`,
    ...qualities.map((quality) => (
      `<option value="${quality.height}">${escapeHtml(qualityLabel(quality, true))}</option>`
    )),
  ].join('');

  const badges = qualities.slice(0, 6).map((quality) => (
    `<span class="badge${quality.height >= 2160 ? ' hot' : ''}">${escapeHtml(quality.label)}${quality.badge ? ` · ${escapeHtml(quality.badge)}` : ''}</span>`
  )).join('');

  const audioBadge = info.audio?.bitrate
    ? `<span class="badge">Audio ${Math.round(info.audio.bitrate)} kbps</span>`
    : '';

  const extractor = info.extractor ? `<span class="badge">${escapeHtml(info.extractor)}</span>` : '';

  const metaParts = [];
  if (info.uploader) metaParts.push(`<span class="channel">${escapeHtml(info.uploader)}</span>`);
  if (info.view_count) metaParts.push('<span class="sep"></span>', `<span>${formatViews(info.view_count)} vues</span>`);
  if (info.upload_date) metaParts.push('<span class="sep"></span>', `<span>${formatDate(info.upload_date)}</span>`);

  $('#result').innerHTML = `
    <article class="video-card">
      <div class="video-top">
        <div class="thumb">
          ${info.thumbnail ? `<img src="${escapeHtml(info.thumbnail)}" alt="">` : ''}
          ${info.duration ? `<span class="duration">${formatDuration(info.duration)}</span>` : ''}
        </div>
        <div class="video-meta">
          <h3>${escapeHtml(info.title)}</h3>
          <div class="meta-row">${metaParts.join('')}</div>
          <div class="badges">${badges}${audioBadge}${extractor}</div>
        </div>
      </div>
      <div class="video-options">
        <div class="opt-group">
          <span class="opt-label">Type</span>
          <div class="segmented" id="kind-seg" role="group" aria-label="Type de téléchargement">
            <button type="button" data-kind="video" class="active">Vidéo + Audio</button>
            <button type="button" data-kind="audio">Audio seul</button>
          </div>
        </div>
        <div class="opt-group" id="quality-group">
          <span class="opt-label">Qualité</span>
          <div class="select-wrap"><select id="quality-select">${qualityOptions}</select></div>
        </div>
        <div class="opt-group" id="container-group">
          <span class="opt-label">Conteneur</span>
          <div class="select-wrap">
            <select id="container-select">
              <option value="mp4">MP4 · compatible</option>
              <option value="mkv">MKV · qualité max</option>
            </select>
          </div>
        </div>
        <div class="opt-group hidden" id="audio-group">
          <span class="opt-label">Audio</span>
          <div class="select-wrap">
            <select id="audio-select">
              <option value="mp3">MP3 · 320 kbps</option>
              <option value="m4a">M4A · original</option>
            </select>
          </div>
        </div>
        <button type="button" class="primary-btn big" id="download-btn">
          ${ICONS.download}<span>Télécharger</span>
        </button>
      </div>
    </article>`;

  const thumb = $('.thumb img', $('#result'));
  if (thumb) thumb.addEventListener('error', () => thumb.remove());

  bindResultEvents();
  $('#result').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

function bindResultEvents() {
  const kindSeg = $('#kind-seg');
  const qualitySelect = $('#quality-select');
  const containerSelect = $('#container-select');
  const audioSelect = $('#audio-select');
  const downloadBtn = $('#download-btn');

  kindSeg.addEventListener('click', (event) => {
    const button = event.target.closest('button[data-kind]');
    if (!button) return;
    state.kind = button.dataset.kind;
    $$('button', kindSeg).forEach((item) => item.classList.toggle('active', item === button));

    const isAudio = state.kind === 'audio';
    $('#quality-group').classList.toggle('hidden', isAudio);
    $('#container-group').classList.toggle('hidden', isAudio);
    $('#audio-group').classList.toggle('hidden', !isAudio);
    $('span', downloadBtn).textContent = isAudio ? 'Télécharger l\'audio' : 'Télécharger';
  });

  qualitySelect.addEventListener('change', () => { state.quality = qualitySelect.value; });
  containerSelect.addEventListener('change', () => { state.container = containerSelect.value; });
  audioSelect.addEventListener('change', () => { state.audioFormat = audioSelect.value; });
  downloadBtn.addEventListener('click', startDownload);
}

async function startDownload() {
  if (!state.info) return;
  const button = $('#download-btn');
  button.disabled = true;

  try {
    const options = currentOptions();
    const payload = {
      url: state.url,
      ...options,
      impersonate: options.impersonate || state.autoImpersonate,
      kind: state.kind,
      quality: state.quality,
      container: state.container,
      audio_format: state.audioFormat,
      title: state.info.title,
      thumbnail: state.info.thumbnail,
    };
    const { task } = await api('/api/download', {
      method: 'POST',
      body: JSON.stringify(payload),
    });

    toast('Téléchargement lancé.', 'ok', 3000);
    upsertTask(task);
    await refreshTasks();
    $('#queue-section').scrollIntoView({ behavior: 'smooth', block: 'start' });
  } catch (error) {
    toast(error.message, 'err', 7000);
  } finally {
    button.disabled = false;
  }
}

/* -------------------------------------------------------------------- queue */
function upsertTask(task) {
  const index = state.tasks.findIndex((item) => item.id === task.id);
  if (index >= 0) state.tasks[index] = task;
  else state.tasks.unshift(task);
  renderQueue(state.tasks);
}

async function refreshTasks() {
  try {
    const { tasks } = await api('/api/tasks');
    trackTransitions(tasks);
    state.tasks = tasks;
    renderQueue(tasks);
  } catch {
    /* the server may be restarting — retry on the next tick */
  }
}

function trackTransitions(tasks) {
  for (const task of tasks) {
    const previous = state.statuses.get(task.id);
    if (previous && previous !== task.status) {
      if (task.status === 'completed') {
        toast(`« ${truncate(task.title || task.filename, 64)} » est prêt.`, 'ok');
      } else if (task.status === 'error') {
        toast(`Échec : ${task.error || 'erreur inconnue'}`, 'err', 8000);
      }
    }
    state.statuses.set(task.id, task.status);
  }
}

function queueSignature(tasks) {
  return tasks.map((task) => [
    task.id,
    task.status,
    task.progress,
    task.speed ?? '',
    task.eta ?? '',
    task.downloaded,
    task.total,
    task.filename,
    task.filesize,
    task.error,
    task.title,
  ].join('|')).join('~');
}

function createCard(task) {
  const card = document.createElement('article');
  card.className = 'dl';
  card.dataset.id = task.id;
  card.innerHTML = `
    <div class="dl-cover">
      <span class="fallback">${ICONS.video}</span>
      <span class="dl-kind">VIDÉO</span>
    </div>
    <div class="dl-main">
      <div class="dl-head">
        <h3 class="dl-title"></h3>
        <span class="dl-status"></span>
      </div>
      <div class="dl-bar"><span></span></div>
      <div class="dl-info"></div>
    </div>
    <div class="dl-actions"></div>`;
  return card;
}

function updateCard(card, task) {
  card.dataset.status = task.status;

  const title = card.querySelector('.dl-title');
  const titleText = task.title || 'Vidéo YouTube';
  if (title.textContent !== titleText) {
    title.textContent = titleText;
    title.title = task.title || '';
  }

  const cover = card.querySelector('.dl-cover');
  const fallback = cover.querySelector('.fallback');
  const existingImg = cover.querySelector('img');
  if (task.thumbnail && !existingImg) {
    const img = document.createElement('img');
    img.alt = '';
    img.loading = 'lazy';
    img.src = task.thumbnail;
    img.addEventListener('error', () => img.remove());
    cover.insertBefore(img, fallback);
  }

  const kind = task.kind === 'music' ? 'MUSIQUE' : task.kind === 'audio' ? 'AUDIO' : 'VIDÉO';
  const kindEl = card.querySelector('.dl-kind');
  if (kindEl.textContent !== kind) kindEl.textContent = kind;

  const statusText = STATUS_LABELS[task.status] || task.status;
  const statusEl = card.querySelector('.dl-status');
  if (statusEl.textContent !== statusText) statusEl.textContent = statusText;

  const bar = card.querySelector('.dl-bar span');
  const progress = task.status === 'completed' ? 100 : Math.max(0, Math.min(100, task.progress || 0));
  const width = `${progress}%`;
  if (bar.style.width !== width) bar.style.width = width;

  const info = card.querySelector('.dl-info');
  const infoHtml = buildInfo(task, progress);
  if (info.innerHTML !== infoHtml) info.innerHTML = infoHtml;

  const actions = card.querySelector('.dl-actions');
  const actionsKey = `${task.status}|${task.kind}`;
  if (actions.dataset.key !== actionsKey) {
    actions.dataset.key = actionsKey;
    actions.innerHTML = buildActions(task);
  }
}

function buildInfo(task, progress) {
  if (task.status === 'error') {
    return `<span class="error-text" title="${escapeHtml(task.error)}">${escapeHtml(task.error || 'Erreur inconnue')}</span>`;
  }

  if (task.status === 'completed') {
    return [
      `<span class="stage">${escapeHtml(task.filename || 'Fichier prêt')}</span>`,
      `<span>${formatBytes(task.filesize)}</span>`,
    ].join('');
  }

  if (task.status === 'cancelled') {
    return '<span class="stage">Téléchargement annulé</span>';
  }

  if (task.status === 'queued') {
    return '<span class="stage">En attente d\'un créneau…</span>';
  }

  if (task.status === 'processing') {
    return `<span class="stage">${escapeHtml(task.stage || 'Traitement')}</span><span>Veuillez patienter…</span>`;
  }

  const parts = [
    `<span class="pct">${numberFmt.format(progress)} %</span>`,
  ];
  if (task.total) {
    parts.push(`<span>${formatBytes(task.downloaded)} / ${formatBytes(task.total)}</span>`);
  } else if (task.downloaded) {
    parts.push(`<span>${formatBytes(task.downloaded)}</span>`);
  }
  if (task.speed) parts.push(`<span>${formatSpeed(task.speed)}</span>`);
  if (task.eta) parts.push(`<span>reste ${formatEta(task.eta)}</span>`);
  return parts.join('');
}

function buildActions(task) {
  if (ACTIVE_STATUSES.has(task.status)) {
    return `<button class="act danger" type="button" data-action="cancel" title="Annuler" aria-label="Annuler">${ICONS.cancel}</button>`;
  }

  if (task.status === 'completed') {
    return [
      `<button class="act" type="button" data-action="preview" title="Aperçu" aria-label="Aperçu">${ICONS.play}</button>`,
      `<button class="act primary" type="button" data-action="download" title="Télécharger le fichier" aria-label="Télécharger le fichier">${ICONS.save}</button>`,
      `<button class="act" type="button" data-action="reveal" title="Ouvrir le dossier" aria-label="Ouvrir le dossier">${ICONS.folder}</button>`,
      `<button class="act danger" type="button" data-action="delete" title="Supprimer le fichier" aria-label="Supprimer le fichier">${ICONS.trash}</button>`,
    ].join('');
  }

  return `<button class="act danger" type="button" data-action="remove" title="Retirer de la liste" aria-label="Retirer de la liste">${ICONS.trash}</button>`;
}

function renderQueue(tasks) {
  // Skip the whole render when nothing changed: this is what caused the
  // visible blinking (the queue was rebuilt on every poll).
  const signature = queueSignature(tasks);
  if (signature === state.queueSignature) return;
  state.queueSignature = signature;

  const queue = $('#queue');
  const count = $('#queue-count');
  if (count.textContent !== String(tasks.length)) count.textContent = tasks.length;

  if (!tasks.length) {
    state.cards.clear();
    if (!$('#queue-empty')) queue.innerHTML = EMPTY_HTML;
    return;
  }

  const empty = $('#queue-empty');
  if (empty) empty.remove();

  const seen = new Set();
  tasks.forEach((task) => {
    seen.add(task.id);
    let card = state.cards.get(task.id);
    if (!card) {
      card = createCard(task);
      state.cards.set(task.id, card);
    }
    updateCard(card, task);
  });

  for (const [id, card] of state.cards) {
    if (!seen.has(id)) {
      card.remove();
      state.cards.delete(id);
    }
  }

  // Keep DOM order in sync without moving cards that are already in place
  // (re-inserting a node restarts its CSS animation and causes flicker).
  tasks.forEach((task, index) => {
    const card = state.cards.get(task.id);
    if (!card) return;
    if (queue.children[index] !== card) {
      queue.insertBefore(card, queue.children[index] || null);
    }
  });
}

/* ------------------------------------------------------------------ actions */
async function handleAction(action, id) {
  const task = state.tasks.find((item) => item.id === id);
  if (!task) return;

  if (action === 'cancel') {
    try {
      await api('/api/cancel', { method: 'POST', body: JSON.stringify({ id }) });
      toast('Annulation en cours…', 'info', 2500);
      await refreshTasks();
    } catch (error) {
      toast(error.message, 'err');
    }
    return;
  }

  if (action === 'download') {
    window.location.href = `/api/file?id=${encodeURIComponent(id)}`;
    return;
  }

  if (action === 'preview') {
    openPreview(task);
    return;
  }

  if (action === 'reveal') {
    try {
      await api('/api/reveal', { method: 'POST', body: JSON.stringify({ id }) });
    } catch (error) {
      toast(error.message, 'err');
    }
    return;
  }

  if (action === 'delete') {
    const confirmed = window.confirm(`Supprimer définitivement « ${task.filename || task.title} » du disque ?`);
    if (!confirmed) return;
    try {
      await api('/api/remove', { method: 'POST', body: JSON.stringify({ id, delete_file: true }) });
      toast('Fichier supprimé.', 'ok', 3000);
      state.statuses.delete(id);
      await refreshTasks();
    } catch (error) {
      toast(error.message, 'err');
    }
    return;
  }

  if (action === 'remove') {
    try {
      await api('/api/remove', { method: 'POST', body: JSON.stringify({ id, delete_file: false }) });
      state.statuses.delete(id);
      await refreshTasks();
    } catch (error) {
      toast(error.message, 'err');
    }
  }
}

function openPreview(task) {
  const overlay = document.createElement('div');
  overlay.className = 'modal';
  const src = `/api/preview?id=${encodeURIComponent(task.id)}`;
  const media = ['audio', 'music'].includes(task.kind)
    ? `<audio controls autoplay src="${src}"></audio>`
    : `<video controls autoplay playsinline src="${src}"></video>`;

  overlay.innerHTML = `
    <div class="modal-backdrop" data-close></div>
    <div class="modal-body" role="dialog" aria-modal="true" aria-label="Aperçu">
      <button class="modal-close" type="button" data-close aria-label="Fermer">${ICONS.cancel}</button>
      ${media}
      <div class="modal-caption">${escapeHtml(task.title || task.filename)}</div>
    </div>`;

  document.body.appendChild(overlay);
  document.body.style.overflow = 'hidden';

  const close = () => {
    overlay.remove();
    document.body.style.overflow = '';
    document.removeEventListener('keydown', onKey);
  };
  const onKey = (event) => { if (event.key === 'Escape') close(); };

  document.addEventListener('keydown', onKey);
  overlay.addEventListener('click', (event) => {
    if (event.target.closest('[data-close]')) close();
  });
}

/* --------------------------------------------------------------------- tabs */
function initTabs() {
  const tabs = $$('#main-tabs .tab');
  const panels = { video: $('#tab-video'), music: $('#tab-music'), metadata: $('#tab-metadata') };

  const activate = (name) => {
    tabs.forEach((tab) => {
      const active = tab.dataset.tab === name;
      tab.classList.toggle('active', active);
      tab.setAttribute('aria-selected', String(active));
    });
    Object.entries(panels).forEach(([key, panel]) => { panel.hidden = key !== name; });
    try { localStorage.setItem('tubegrab.tab', name); } catch { /* stockage indisponible */ }
  };

  const sidebar = $('#sidebar');
  const menuToggle = $('#menu-toggle');
  const closeMenu = () => {
    if (!sidebar.classList.contains('menu-open')) return;
    sidebar.classList.remove('menu-open');
    menuToggle.setAttribute('aria-expanded', 'false');
    menuToggle.setAttribute('aria-label', 'Ouvrir le menu');
  };
  const openMenu = () => {
    sidebar.classList.add('menu-open');
    menuToggle.setAttribute('aria-expanded', 'true');
    menuToggle.setAttribute('aria-label', 'Fermer le menu');
  };
  menuToggle.addEventListener('click', () => {
    if (sidebar.classList.contains('menu-open')) closeMenu();
    else openMenu();
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && sidebar.classList.contains('menu-open')) {
      closeMenu();
      menuToggle.focus();
    }
  });
  document.addEventListener('pointerdown', (event) => {
    if (sidebar.classList.contains('menu-open') && !sidebar.contains(event.target)) closeMenu();
  });

  $('#main-tabs').addEventListener('click', (event) => {
    const tab = event.target.closest('.tab');
    if (tab) {
      activate(tab.dataset.tab);
      closeMenu();
    }
  });

  let saved = 'video';
  try { saved = localStorage.getItem('tubegrab.tab') || 'video'; } catch { /* stockage indisponible */ }
  if (panels[saved]) activate(saved);
}

/* --------------------------------------------------------------------- init */
function init() {
  initTabs();
  applySettings();
  ['browser-select', 'impersonate-check'].forEach((id) => {
    document.getElementById(id).addEventListener('change', saveSettings);
  });
  const proxyInput = $('#proxy-input');
  proxyInput.addEventListener('input', saveSettings);

  $('#url-form').addEventListener('submit', (event) => {
    event.preventDefault();
    analyze($('#url-input').value);
  });

  $('#paste-btn').addEventListener('click', async () => {
    try {
      const text = await navigator.clipboard.readText();
      if (!text) {
        toast('Le presse-papiers est vide.', 'info');
        return;
      }
      $('#url-input').value = text.trim();
      $('#url-input').focus();
    } catch {
      toast('Collez avec Ctrl+V dans le champ.', 'info');
      $('#url-input').focus();
    }
  });

  $('#open-folder-btn').addEventListener('click', async () => {
    try {
      await api('/api/open-folder', { method: 'POST', body: '{}' });
    } catch (error) {
      toast(error.message, 'err');
    }
  });

  $('#queue').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-action]');
    if (!button) return;
    const card = button.closest('.dl');
    if (!card) return;
    handleAction(button.dataset.action, card.dataset.id);
  });

  $('#url-input').addEventListener('paste', () => {
    setTimeout(() => $('#url-input').select(), 0);
  });

  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) refreshTasks();
  });

  loadHealth();
  refreshTasks();

  const tick = async () => {
    const active = state.tasks.some((task) => ACTIVE_STATUSES.has(task.status));
    if (!document.hidden) await refreshTasks();
    setTimeout(tick, active ? 800 : 2500);
  };
  setTimeout(tick, 1200);
}

document.addEventListener('DOMContentLoaded', init);

/* Shared namespace for music.js and metadata.js (loaded after this file). */
window.TG = {
  $, $$, api, toast, escapeHtml, truncate,
  formatBytes, formatDuration, formatDate,
  ICONS, upsertTask, refreshTasks,
};
