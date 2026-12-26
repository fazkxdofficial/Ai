const form = document.getElementById('job-form');
const fileInput = document.getElementById('file');
const fileName = document.getElementById('file-name');
const dropzone = document.getElementById('dropzone');
const submitBtn = document.getElementById('submit-btn');
const formError = document.getElementById('form-error');
const jobList = document.getElementById('job-list');
const detail = document.getElementById('detail');
const detailTitle = document.getElementById('detail-title');
const statusBadge = document.getElementById('status-badge');
const detailStage = document.getElementById('detail-stage');
const detailError = document.getElementById('detail-error');
const progressBar = document.getElementById('progress-bar');
const outputGrid = document.getElementById('output-grid');
const logEl = document.getElementById('log');
const cancelBtn = document.getElementById('cancel-btn');
const deleteBtn = document.getElementById('delete-btn');
const pipelineSelect = document.getElementById('pipeline');
const quantModeField = document.getElementById('quant-mode-field');
const cpuOffloadRow = document.getElementById('cpu-offload-row');
const healthEl = document.getElementById('health');
const apiBaseInput = document.getElementById('api-base');
const saveBackendBtn = document.getElementById('save-backend');

const STORAGE_KEY = 'anime-layer-studio:api-base';
let apiBase = localStorage.getItem(STORAGE_KEY) || '';
let jobs = [];
let selectedId = null;
let eventSource = null;
let currentJob = null;

function baseUrl() {
  return apiBase.replace(/\/+$/, '');
}

function fmtSize(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(2)} MB`;
}

async function api(url, options = {}) {
  const res = await fetch(baseUrl() + url, options);
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try { msg = (await res.json()).detail || msg; } catch (_) {}
    throw new Error(msg);
  }
  return res.status === 204 ? null : res.json();
}

async function loadHealth() {
  if (!baseUrl()) {
    healthEl.textContent = 'No GPU backend connected';
    healthEl.className = 'health no';
    return false;
  }
  try {
    const h = await api('/api/health');
    const gpu = h.gpu.available ? h.gpu.devices[0] : 'Backend reachable, no NVIDIA GPU detected';
    healthEl.textContent = gpu;
    healthEl.className = `health ${h.gpu.available ? 'ok' : 'no'}`;
    return true;
  } catch (err) {
    healthEl.textContent = `Backend unreachable: ${err.message}`;
    healthEl.className = 'health no';
    return false;
  }
}

function updatePipelineOptions() {
  const p = pipelineSelect.value;
  quantModeField.hidden = p !== 'quantized';
  cpuOffloadRow.hidden = p !== 'quantized';
}

function fileUrl(jobId, relPath) {
  return `${baseUrl()}/api/jobs/${encodeURIComponent(jobId)}/files/${relPath.split('/').map(encodeURIComponent).join('/')}`;
}

function renderOutputs(job) {
  outputGrid.innerHTML = '';
  const outputs = job.outputs || [];
  if (!outputs.length) {
    outputGrid.innerHTML = '<p class="hint">No output files yet.</p>';
    return;
  }
  for (const f of outputs) {
    const card = document.createElement('div');
    card.className = 'output-card';
    const url = fileUrl(job.id, f.path);
    if (['png', 'jpg', 'jpeg', 'webp', 'bmp'].includes(f.kind)) {
      const img = document.createElement('img');
      img.src = url;
      img.alt = f.name;
      img.loading = 'lazy';
      card.appendChild(img);
    }
    const info = document.createElement('div');
    info.className = 'info';
    const name = document.createElement('span');
    name.className = 'name';
    name.textContent = f.path;
    const size = document.createElement('span');
    size.className = 'size';
    size.textContent = fmtSize(f.size);
    const link = document.createElement('a');
    link.href = url;
    link.download = f.name;
    link.textContent = 'Download';
    info.append(name, size, link);
    card.appendChild(info);
    outputGrid.appendChild(card);
  }
}

function renderJob(job) {
  if (job.id !== selectedId) return;
  const changed = currentJob === null || job.revision !== currentJob.revision;
  currentJob = job;
  detail.hidden = false;
  detailTitle.textContent = `${job.source_filename} · ${job.id}`;
  statusBadge.textContent = job.status;
  statusBadge.className = `badge ${job.status}`;
  detailStage.textContent = job.stage || '';
  progressBar.style.width = `${job.percent || 0}%`;
  cancelBtn.disabled = !['queued', 'running'].includes(job.status);
  deleteBtn.disabled = ['queued', 'running'].includes(job.status);
  detailError.hidden = !job.error;
  detailError.textContent = job.error || '';
  if (changed) {
    logEl.textContent = (job.logs || []).join('\n');
    logEl.scrollTop = logEl.scrollHeight;
    renderOutputs(job);
  }
}

function connectEvents(jobId) {
  if (eventSource) eventSource.close();
  eventSource = new EventSource(`${baseUrl()}/api/jobs/${encodeURIComponent(jobId)}/events`);
  eventSource.onmessage = (event) => {
    const job = JSON.parse(event.data);
    const idx = jobs.findIndex(j => j.id === job.id);
    if (idx >= 0) jobs[idx] = job;
    renderJobList();
    renderJob(job);
    if (['succeeded', 'failed', 'cancelled'].includes(job.status)) {
      eventSource.close();
      eventSource = null;
    }
  };
  eventSource.onerror = () => {
    if (eventSource) eventSource.close();
    eventSource = null;
    setTimeout(() => { if (selectedId === jobId) connectEvents(jobId); }, 2000);
  };
}

function renderJobList() {
  jobList.innerHTML = '';
  if (!jobs.length) {
    jobList.innerHTML = '<li class="empty">No jobs yet</li>';
    return;
  }
  for (const j of jobs) {
    const li = document.createElement('li');
    if (j.id === selectedId) li.className = 'active';
    const left = document.createElement('span');
    left.textContent = j.source_filename;
    const right = document.createElement('span');
    right.className = 'job-meta';
    right.textContent = `${j.status} · ${j.options.pipeline} · ${j.created_at.slice(11, 19)}`;
    li.append(left, right);
    li.addEventListener('click', () => selectJob(j.id));
    jobList.appendChild(li);
  }
}

async function selectJob(jobId) {
  selectedId = jobId;
  currentJob = null;
  renderJobList();
  try {
    const job = await api(`/api/jobs/${encodeURIComponent(jobId)}`);
    renderJob(job);
    if (['queued', 'running'].includes(job.status)) connectEvents(jobId);
    else if (eventSource) { eventSource.close(); eventSource = null; }
  } catch (err) {
    formError.textContent = err.message;
    formError.hidden = false;
  }
}

async function refreshJobs() {
  if (!baseUrl()) return;
  jobs = await api('/api/jobs');
  renderJobList();
  if (selectedId) {
    const match = jobs.find(j => j.id === selectedId);
    if (!match) { selectedId = null; currentJob = null; detail.hidden = true; }
    else renderJob(match);
  }
}

fileInput.addEventListener('change', () => {
  fileName.textContent = fileInput.files[0]?.name || 'PNG, JPG, WebP or BMP';
});
['dragenter', 'dragover'].forEach(evt => dropzone.addEventListener(evt, e => {
  e.preventDefault(); dropzone.classList.add('drag');
}));
['dragleave', 'drop'].forEach(evt => dropzone.addEventListener(evt, e => {
  e.preventDefault(); dropzone.classList.remove('drag');
}));
dropzone.addEventListener('drop', e => {
  if (e.dataTransfer.files.length) {
    fileInput.files = e.dataTransfer.files;
    fileName.textContent = fileInput.files[0].name;
  }
});
pipelineSelect.addEventListener('change', updatePipelineOptions);

saveBackendBtn.addEventListener('click', async () => {
  const value = apiBaseInput.value.trim().replace(/\/+$/, '');
  if (value && !/^https?:\/\//i.test(value)) {
    formError.textContent = 'Backend URL must start with http:// or https://';
    formError.hidden = false;
    return;
  }
  formError.hidden = true;
  apiBase = value;
  localStorage.setItem(STORAGE_KEY, apiBase);
  await fetch('/api/settings', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({backend: apiBase})}).catch(() => {});
  const ok = await loadHealth();
  if (ok) await refreshJobs().catch(() => {});
  else if (apiBase) {
    formError.textContent = 'Saved, but could not reach /api/health on that backend.';
    formError.hidden = false;
  }
});

form.addEventListener('submit', async e => {
  e.preventDefault();
  formError.hidden = true;
  if (!baseUrl()) {
    formError.textContent = 'Connect a GPU backend URL first.';
    formError.hidden = false;
    return;
  }
  submitBtn.disabled = true;
  submitBtn.textContent = 'Uploading...';
  try {
    const body = new FormData(form);
    for (const key of ['group_offload', 'tblr_split', 'save_to_psd', 'cpu_offload']) {
      body.set(key, String(document.getElementById(key).checked));
    }
    const job = await api('/api/jobs', { method: 'POST', body });
    jobs.unshift(job);
    await selectJob(job.id);
  } catch (err) {
    formError.textContent = err.message;
    formError.hidden = false;
  } finally {
    submitBtn.disabled = false;
    submitBtn.textContent = 'Run real inference';
  }
});

cancelBtn.addEventListener('click', async () => {
  if (!selectedId) return;
  await api(`/api/jobs/${encodeURIComponent(selectedId)}/cancel`, { method: 'POST' });
  await selectJob(selectedId);
});

deleteBtn.addEventListener('click', async () => {
  if (!selectedId) return;
  await api(`/api/jobs/${encodeURIComponent(selectedId)}`, { method: 'DELETE' });
  selectedId = null;
  currentJob = null;
  detail.hidden = true;
  await refreshJobs();
});

document.getElementById('refresh-btn').addEventListener('click', () => refreshJobs().catch(() => {}));

apiBaseInput.value = apiBase;
updatePipelineOptions();
(async () => {
  try {
    const s = await (await fetch('/api/settings')).json();
    if (s.backend && !apiBase) { apiBase = s.backend; apiBaseInput.value = apiBase; }
  } catch (_) {}
  loadHealth();
  refreshJobs().catch(() => {});
})();
setInterval(loadHealth, 30000);
