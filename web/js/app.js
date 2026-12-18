import { api, toast, esc } from './api.js';

const VIEW_META = {
  dashboard: ['Studio Dashboard', 'Hardware telemetry, active pipelines, and recent productions'],
  'new-episode': ['New Episode Wizard', 'Choose documents, 2–4 hosts, script model, and production directions'],
  documents: ['Document Library', 'Upload PDF, DOCX, TXT, Markdown, HTML, and CSV source files'],
  hosts: ['Host Library & Voice Casting', 'Cast built-in voices with WAV previews and customize host identities'],
  'script-editor': ['Script Editor', 'Review, edit, approve, or regenerate structured dialogue turns'],
  'audio-studio': ['Audio Studio & Timeline', 'Inspect speaker recordings, multitrack timing, and final master'],
  queue: ['Production Queue', 'Monitor, pause, or resume background production jobs'],
  episodes: ['Episode Library', 'Replay finished podcasts, inspect sources, and export WAV/MP3'],
  settings: ['Studio Settings', 'Inference backends, shared/external APIs, memory limits, and mastering'],
};

const state = {
  view: 'dashboard',
  selectedEpisodeId: null,
  hosts: [],
  voices: [],
  supportedTags: [],
  documents: [],
  collections: [],
  episodes: [],
  jobs: [],
  presets: [],
  modelOptions: [],
  telemetry: null,
  settings: null,
  ws: null,
};

async function checkAuthAndBoot() {
  try {
    await api('/api/auth/me');
    document.getElementById('auth-overlay').classList.add('hidden');
    await refreshAll();
    connectWebSocket();
    render();
  } catch {
    document.getElementById('auth-overlay').classList.remove('hidden');
  }
}

window.addEventListener('studio:unauthorized', () => {
  document.getElementById('auth-overlay').classList.remove('hidden');
});

document.getElementById('login-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const errEl = document.getElementById('login-error');
  errEl.classList.add('hidden');
  try {
    await api('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({
        username: document.getElementById('login-username').value,
        password: document.getElementById('login-password').value,
      }),
    });
    document.getElementById('auth-overlay').classList.add('hidden');
    await refreshAll();
    connectWebSocket();
    render();
  } catch (err) {
    errEl.textContent = err.message;
    errEl.classList.remove('hidden');
  }
});

document.getElementById('logout-btn').addEventListener('click', async () => {
  await api('/api/auth/logout', { method: 'POST' }).catch(() => {});
  document.getElementById('auth-overlay').classList.remove('hidden');
});

document.getElementById('unload-workers-btn').addEventListener('click', async () => {
  try {
    await api('/api/system/workers/unload', { method: 'POST' });
    toast('Ephemeral GPU workers unloaded', 'ok');
    await refreshTelemetry();
    render();
  } catch (err) {
    toast(err.message, 'err');
  }
});

document.querySelectorAll('[data-view]').forEach((btn) => {
  btn.addEventListener('click', () => switchView(btn.dataset.view));
});
document.querySelectorAll('[data-goto]').forEach((btn) => {
  btn.addEventListener('click', () => switchView(btn.dataset.goto));
});

function switchView(view) {
  state.view = view;
  document.querySelectorAll('.nav-item').forEach((b) => b.classList.toggle('active', b.dataset.view === view));
  const [title, sub] = VIEW_META[view] || ['Studio', ''];
  document.getElementById('view-title').textContent = title;
  document.getElementById('view-subtitle').textContent = sub;
  render();
}

function connectWebSocket() {
  if (state.ws) state.ws.close();
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  const ws = new WebSocket(`${proto}//${location.host}/ws/events`);
  const dot = document.getElementById('ws-dot');
  const label = document.getElementById('ws-label');

  ws.onopen = () => {
    dot.className = 'dot online';
    label.textContent = 'Live Studio Connected';
  };
  ws.onclose = () => {
    dot.className = 'dot offline';
    label.textContent = 'Disconnected (retrying...)';
    setTimeout(connectWebSocket, 3000);
  };
  ws.onmessage = async (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      if (msg.type?.startsWith('job_')) {
        await refreshJobsAndHosts();
        if (msg.type === 'job_completed') {
          toast(`Completed: ${msg.payload?.job?.job_type || 'job'}`, 'ok');
        } else if (msg.type === 'job_failed') {
          toast(`Failed: ${msg.payload?.job?.error_message || 'job'}`, 'err');
        }
        if (['dashboard', 'queue', 'hosts', 'audio-studio', 'script-editor'].includes(state.view)) {
          render();
        }
      }
    } catch {}
  };
  state.ws = ws;
}

async function refreshTelemetry() {
  try {
    const tel = await api('/api/system/telemetry');
    state.telemetry = tel;
    const m = tel.memory;
    const ramPct = m.ram_total_mb ? Math.round((m.ram_used_mb / m.ram_total_mb) * 100) : 0;
    const gttPct = m.gtt_total_mb ? Math.round((m.gtt_used_mb / m.gtt_total_mb) * 100) : 0;
    document.getElementById('tel-ram').textContent = `${(m.ram_used_mb / 1024).toFixed(1)} / ${(m.ram_total_mb / 1024).toFixed(0)} GB`;
    document.getElementById('tel-ram-bar').style.width = `${ramPct}%`;
    document.getElementById('tel-gtt').textContent = `${(m.gtt_used_mb / 1024).toFixed(1)} / ${(m.gtt_total_mb / 1024).toFixed(0)} GB`;
    document.getElementById('tel-gtt-bar').style.width = `${gttPct}%`;
    document.getElementById('active-workers-pill').textContent = `${tel.active_workers.length} Active Worker${tel.active_workers.length === 1 ? '' : 's'}`;
  } catch {}
}

async function refreshJobsAndHosts() {
  const [j, h, v, e] = await Promise.all([
    api('/api/jobs'),
    api('/api/hosts'),
    api('/api/hosts/voices/available'),
    api('/api/episodes'),
  ]);
  state.jobs = j.jobs;
  state.hosts = h.hosts;
  state.voices = v.voices;
  state.supportedTags = v.supported_tags?.orpheus || [];
  state.episodes = e.episodes;
  if (!state.selectedEpisodeId && state.episodes.length) {
    state.selectedEpisodeId = state.episodes[0].id;
  }
}

async function refreshAll() {
  const [models, presets, docs, cols, settingsRes] = await Promise.all([
    api('/api/system/models'),
    api('/api/episodes/presets'),
    api('/api/documents'),
    api('/api/documents/collections'),
    api('/api/settings'),
  ]);
  state.modelOptions = models.script_model_options;
  state.presets = presets.presets;
  state.documents = docs.documents;
  state.collections = cols.collections;
  state.settings = settingsRes.settings;
  await Promise.all([refreshTelemetry(), refreshJobsAndHosts()]);
}

setInterval(refreshTelemetry, 10000);

function render() {
  const container = document.getElementById('view-container');
  switch (state.view) {
    case 'dashboard': return renderDashboard(container);
    case 'new-episode': return renderNewEpisode(container);
    case 'documents': return renderDocuments(container);
    case 'hosts': return renderHosts(container);
    case 'script-editor': return renderScriptEditor(container);
    case 'audio-studio': return renderAudioStudio(container);
    case 'queue': return renderQueue(container);
    case 'episodes': return renderEpisodes(container);
    case 'settings': return renderSettings(container);
  }
}

function renderDashboard(el) {
  const m = state.telemetry?.memory || {};
  const orph = state.telemetry?.tts_engines?.orpheus || {};
  const runningJobs = state.jobs.filter((j) => ['running', 'queued'].includes(j.status));
  const completedEps = state.episodes.filter((e) => e.status === 'completed');
  const errors = state.telemetry?.recent_errors || [];

  el.innerHTML = `
    <div class="grid grid-4" style="margin-bottom:18px;">
      <div class="card"><div class="muted small">Available Unified RAM</div><div class="stat-value">${((m.ram_available_mb || 0) / 1024).toFixed(1)} GB</div><div class="muted small">of ${((m.ram_total_mb || 0) / 1024).toFixed(1)} GB total</div></div>
      <div class="card"><div class="muted small">Free GPU GTT</div><div class="stat-value">${((m.gtt_free_mb || 0) / 1024).toFixed(1)} GB</div><div class="muted small">Radeon 8060S · Load ${m.cpu_load_1m ?? 0}</div></div>
      <div class="card"><div class="muted small">Episodes / Completed</div><div class="stat-value">${state.episodes.length} / ${completedEps.length}</div><div class="muted small">${state.hosts.length} Hosts · ${state.documents.length} Docs</div></div>
      <div class="card"><div class="muted small">Orpheus TTS Readiness</div><div class="stat-value">${orph.model_ready && orph.snac_worker_image_ready ? 'Ready' : 'Setup Needed'}</div><div class="muted small">${esc(orph.model || 'orpheus-3b-0.1-ft')}</div></div>
    </div>

    <div class="grid grid-2">
      <div class="card">
        <div class="card-header"><h3>Active &amp; Recent Jobs</h3><button class="btn ghost small" id="dash-go-queue">View Queue</button></div>
        ${state.jobs.slice(0, 6).map((j) => `
          <div class="row between" style="padding:8px 0; border-bottom:1px solid var(--border);">
            <div><strong>${esc(j.job_type)}</strong> <span class="muted small">· ${esc(j.current_step)}</span></div>
            <span class="pill ${j.status === 'completed' ? 'ok' : j.status === 'failed' ? 'err' : 'accent'}">${esc(j.status)} (${Math.round((j.progress || 0) * 100)}%)</span>
          </div>
        `).join('') || '<p class="muted">No production jobs yet.</p>'}
      </div>

      <div class="card">
        <div class="card-header"><h3>Recent Episodes</h3><button class="btn primary small" id="dash-new-ep">Create Episode</button></div>
        ${state.episodes.slice(0, 6).map((ep) => `
          <div class="row between" style="padding:8px 0; border-bottom:1px solid var(--border);">
            <div>
              <strong>${esc(ep.title)}</strong>
              <div class="muted small">${esc(ep.style_preset)} · ${ep.host_ids.length} hosts</div>
            </div>
            <button class="btn small" data-open-ep="${esc(ep.id)}">Open</button>
          </div>
        `).join('') || '<p class="muted">No episodes created yet.</p>'}
      </div>
    </div>

    <div class="card" style="margin-top:16px;">
      <div class="card-header"><h3>Recent Errors &amp; Alerts</h3><span class="pill">${errors.length}</span></div>
      ${errors.slice(0, 5).map((er) => `
        <div style="padding:6px 0; border-bottom:1px solid var(--border);">
          <span class="pill err">${esc(er.component)}</span> <span>${esc(er.message)}</span>
        </div>
      `).join('') || '<p class="muted">Zero errors logged.</p>'}
    </div>
  `;
  el.querySelector('#dash-go-queue')?.addEventListener('click', () => switchView('queue'));
  el.querySelector('#dash-new-ep')?.addEventListener('click', () => switchView('new-episode'));
  el.querySelectorAll('[data-open-ep]').forEach((b) =>
    b.addEventListener('click', () => {
      state.selectedEpisodeId = b.dataset.openEp;
      switchView('script-editor');
    })
  );
}

function renderNewEpisode(el) {
  el.innerHTML = `
    <form id="new-episode-form" class="grid grid-2">
      <div class="card">
        <div class="card-header"><h3>1. Topic, Documents &amp; Hosts</h3></div>
        <label><span>Episode Title</span><input name="title" required placeholder="e.g., Executive Brief: Local AI Inference Architecture" /></label>
        <label><span>Natural-Language Instructions / Topic</span><textarea name="topic_prompt" placeholder="Explain what this podcast should cover, key questions to debate, or how hosts should treat the documents..."></textarea></label>
        <div style="margin-bottom:12px;">
          <div class="muted small" style="margin-bottom:6px;">Select 2 to 4 Hosts (Custom Names &amp; Cast Voices)</div>
          <div class="grid" style="grid-template-columns:1fr 1fr; gap:8px;">
            ${state.hosts.map((h, i) => `
              <label style="flex-direction:row; align-items:center; gap:8px; margin:0; background:#101521; padding:8px 10px; border-radius:8px; border:1px solid var(--border);">
                <input type="checkbox" name="host_ids" value="${esc(h.id)}" ${i < 2 ? 'checked' : ''} style="width:auto;" />
                <span><strong>${esc(h.name)}</strong> <span class="muted small">(${esc(h.tts_engine)}:${esc(h.voice_id)})</span></span>
              </label>
            `).join('')}
          </div>
        </div>
        <div>
          <div class="muted small" style="margin-bottom:6px;">Source Documents (${state.documents.length} in library)</div>
          <div style="max-height:160px; overflow-y:auto; border:1px solid var(--border); border-radius:8px; padding:8px;">
            ${state.documents.map((d) => `
              <label style="flex-direction:row; align-items:center; gap:8px; margin-bottom:6px;">
                <input type="checkbox" name="document_ids" value="${esc(d.id)}" style="width:auto;" />
                <span>${esc(d.title)} <span class="muted small">(${esc(d.file_ext)}, ${d.page_count}p)</span></span>
              </label>
            `).join('') || '<span class="muted small">No documents uploaded yet (you can still create topic-based episodes).</span>'}
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-header"><h3>2. Script Model, Directions &amp; Production</h3></div>
        <label>
          <span>Scriptwriting Model</span>
          <select name="script_model_id">
            ${state.modelOptions.map((m) => `<option value="${esc(m.id)}" ${m.id === state.settings?.default_script_model ? 'selected' : ''}>${esc(m.label)}</option>`).join('')}
          </select>
        </label>
        <label>
          <span>Script Style Preset</span>
          <select name="style_preset" id="ep-style-preset">
            ${state.presets.map((p) => `<option value="${esc(p.id)}">${esc(p.name)} — ${esc(p.description)}</option>`).join('')}
          </select>
        </label>
        <label>
          <span>Script Writing Directions (Editable)</span>
          <textarea name="script_directions" id="ep-script-directions" placeholder="Custom writing directions: e.g. 'Present as a sharp technical brief to executive leadership...' or 'Two comedic hosts telling a bizarre story...'">${esc(state.presets[0]?.directions || '')}</textarea>
        </label>
        <div class="grid" style="grid-template-columns:1fr 1fr; gap:10px;">
          <label><span>Target Duration (min)</span><input type="number" name="target_duration_minutes" value="8" min="1" max="90" /></label>
          <label><span>Research Mode</span>
            <select name="research_mode">
              <option value="document_only">Document-Only (Strict Attribution)</option>
              <option value="supplementary">Supplementary Research</option>
            </select>
          </label>
        </div>
        <div class="grid" style="grid-template-columns:1fr 1fr; gap:10px;">
          <label><span>Audience</span><input name="intended_audience" value="curious technical & general listeners" /></label>
          <label><span>Tone</span><input name="tone" id="ep-tone" value="${esc(state.presets[0]?.recommended_tone || 'engaging, witty')}" /></label>
        </div>
        <label><span>Music Prompt (ACE-Step Turbo)</span><input name="music_prompt" value="Warm modern podcast intro theme, subtle analog synth and groove, uplifting" /></label>
        <button type="submit" class="btn primary full" style="margin-top:8px;">Create Episode Project</button>
      </div>
    </form>
  `;

  el.querySelector('#ep-style-preset').addEventListener('change', (e) => {
    const p = state.presets.find((x) => x.id === e.target.value);
    if (p) {
      el.querySelector('#ep-script-directions').value = p.directions;
      el.querySelector('#ep-tone').value = p.recommended_tone;
    }
  });

  el.querySelector('#new-episode-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const host_ids = fd.getAll('host_ids');
    if (host_ids.length < 2 || host_ids.length > 4) {
      return toast('Select between 2 and 4 hosts.', 'err');
    }
    try {
      const res = await api('/api/episodes', {
        method: 'POST',
        body: JSON.stringify({
          title: fd.get('title'),
          topic_prompt: fd.get('topic_prompt'),
          style_preset: fd.get('style_preset'),
          script_directions: fd.get('script_directions'),
          script_model_id: fd.get('script_model_id'),
          host_ids,
          document_ids: fd.getAll('document_ids'),
          research_mode: fd.get('research_mode'),
          target_duration_minutes: Number(fd.get('target_duration_minutes')),
          intended_audience: fd.get('intended_audience'),
          tone: fd.get('tone'),
          music_prompt: fd.get('music_prompt'),
        }),
      });
      state.selectedEpisodeId = res.episode.id;
      await refreshJobsAndHosts();
      toast('Episode project created!', 'ok');
      switchView('script-editor');
    } catch (err) {
      toast(err.message, 'err');
    }
  });
}

function renderDocuments(el) {
  el.innerHTML = `
    <div class="grid grid-2" style="margin-bottom:16px;">
      <form id="upload-doc-form" class="card">
        <div class="card-header"><h3>Upload Document</h3><span class="pill">PDF · DOCX · TXT · MD · HTML · CSV</span></div>
        <label><span>File</span><input type="file" name="file" required /></label>
        <label><span>Collection (optional)</span>
          <select name="collection_id">
            <option value="">Unassigned</option>
            ${state.collections.map((c) => `<option value="${esc(c.id)}">${esc(c.name)}</option>`).join('')}
          </select>
        </label>
        <button class="btn primary" type="submit">Upload &amp; Extract</button>
      </form>

      <form id="new-col-form" class="card">
        <div class="card-header"><h3>Collections (${state.collections.length})</h3></div>
        <label><span>Collection Name</span><input name="name" required placeholder="e.g., AI Papers Q4" /></label>
        <label><span>Description</span><input name="description" placeholder="Optional notes" /></label>
        <button class="btn" type="submit">Create Collection</button>
      </form>
    </div>

    <div class="card">
      <div class="card-header"><h3>Indexed Documents (${state.documents.length})</h3></div>
      ${state.documents.map((d) => `
        <div class="row between" style="padding:10px 0; border-bottom:1px solid var(--border);">
          <div>
            <strong>${esc(d.title)}</strong> <span class="pill">${esc(d.file_ext)}</span>
            <span class="pill ${d.status === 'ready' ? 'ok' : 'err'}">${esc(d.status)}</span>
            <div class="muted small">${esc(d.filename)} · ${d.page_count} page(s) · ${d.metadata?.chunk_count || 0} chunks · ${(d.file_size / 1024).toFixed(1)} KB</div>
          </div>
          <button class="btn danger small" data-del-doc="${esc(d.id)}">Delete</button>
        </div>
      `).join('') || '<p class="muted">No documents uploaded yet.</p>'}
    </div>
  `;

  el.querySelector('#upload-doc-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      await api('/api/documents/upload', { method: 'POST', body: fd });
      const docs = await api('/api/documents');
      state.documents = docs.documents;
      toast('Document ingested and indexed!', 'ok');
      render();
    } catch (err) {
      toast(err.message, 'err');
    }
  });

  el.querySelector('#new-col-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      await api('/api/documents/collections', {
        method: 'POST',
        body: JSON.stringify({ name: fd.get('name'), description: fd.get('description') }),
      });
      state.collections = (await api('/api/documents/collections')).collections;
      toast('Collection created', 'ok');
      render();
    } catch (err) {
      toast(err.message, 'err');
    }
  });

  el.querySelectorAll('[data-del-doc]').forEach((b) =>
    b.addEventListener('click', async () => {
      await api(`/api/documents/${b.dataset.delDoc}`, { method: 'DELETE' });
      state.documents = (await api('/api/documents')).documents;
      render();
    })
  );
}

function renderHosts(el) {
  el.innerHTML = `
    <div class="card" style="margin-bottom:18px;">
      <div class="card-header">
        <div>
          <h3>Voice Casting Booth (Orpheus Pretrained Voices)</h3>
          <p class="muted small" style="margin:2px 0 0;">Generate and audition WAV clips for each built-in voice, then assign any voice to any custom-named host (e.g., name "Alice" using voice "leah").</p>
        </div>
        <button id="cast-all-btn" class="btn primary small">Generate All 8 Casting WAVs</button>
      </div>
      <div class="grid grid-4">
        ${state.voices.map((v) => `
          <div class="voice-card">
            <div class="row between">
              <strong>${esc(v.display_name)} <span class="muted small">(${esc(v.voice_id)})</span></strong>
              <span class="pill">${esc(v.gender)}</span>
            </div>
            <div class="muted small">${esc(v.description)}</div>
            <div class="muted small">Best for: ${esc(v.recommended_for)}</div>
            ${v.sample ? `
              <audio controls preload="none" src="/api/hosts/voices/sample/${esc(v.sample.id)}/audio" style="width:100%; height:32px;"></audio>
              <div class="muted small">${(v.sample.duration_ms / 1000).toFixed(1)}s · ${esc(v.sample.backend)}</div>
            ` : '<div class="muted small">No casting WAV saved yet</div>'}
            <button class="btn small" data-cast-voice="${esc(v.voice_id)}" data-cast-engine="${esc(v.tts_engine)}">Generate / Refresh WAV</button>
          </div>
        `).join('')}
      </div>
    </div>

    <div class="grid grid-2">
      <form id="host-form" class="card">
        <div class="card-header"><h3 id="host-form-title">Create / Edit Host</h3><button type="button" id="host-reset-btn" class="btn ghost small">New Host</button></div>
        <input type="hidden" name="id" />
        <div class="grid" style="grid-template-columns:2fr 1fr; gap:10px;">
          <label><span>Host Script Name (e.g. Alice)</span><input name="name" required placeholder="Alice" /></label>
          <label><span>Assigned Voice</span>
            <select name="voice_id">
              ${state.voices.map((v) => `<option value="${esc(v.voice_id)}">${esc(v.display_name)} (${esc(v.gender)} · ${esc(v.voice_id)})</option>`).join('')}
            </select>
          </label>
        </div>
        <label><span>Short Description</span><input name="description" placeholder="Sharp product strategist who challenges assumptions" /></label>
        <label><span>Personality &amp; Temperament</span><textarea name="personality"></textarea></label>
        <label><span>Background &amp; Knowledge Strengths</span><input name="background" /></label>
        <div class="grid" style="grid-template-columns:1fr 1fr; gap:10px;">
          <label><span>Speaking Style</span><input name="speaking_style" /></label>
          <label><span>Sense of Humor</span><input name="humor_style" /></label>
        </div>
        <div class="grid" style="grid-template-columns:1fr 1fr; gap:10px;">
          <label><span>Conversational Habits</span><input name="habits" /></label>
          <label><span>Opinions &amp; Tendencies</span><input name="opinions" /></label>
        </div>
        <div class="grid" style="grid-template-columns:1fr 1fr 80px; gap:10px;">
          <label><span>TTS Engine</span>
            <select name="tts_engine">
              <option value="orpheus">Orpheus 3B</option>
            </select>
          </label>
          <label><span>Preferred Emotion</span><input name="preferred_emotion" value="conversational" /></label>
          <label><span>Color</span><input type="color" name="avatar_color" value="#6366f1" style="padding:2px; height:38px;" /></label>
        </div>
        <label><span>Pronunciation Dictionary (JSON: {"SQLite": "sequel-ite"})</span><input name="pronunciation_dict" value="{}" /></label>
        <button class="btn primary full" type="submit">Save Host</button>
      </form>

      <div class="card">
        <div class="card-header"><h3>Saved Hosts (${state.hosts.length})</h3></div>
        <div class="grid" style="gap:10px;">
          ${state.hosts.map((h) => `
            <div class="utterance-row host-card">
              <div class="row between">
                <div class="row">
                  <div class="avatar-badge" style="background:${esc(h.avatar_color)}">${esc(h.name[0]?.toUpperCase() || 'H')}</div>
                  <div>
                    <strong>${esc(h.name)}</strong>
                    <div class="muted small">Voice: <strong>${esc(h.voice_id)}</strong> (${esc(h.tts_engine)}) · ${esc(h.preferred_emotion)}</div>
                  </div>
                </div>
                <div class="row">
                  <button class="btn small" data-audition-host="${esc(h.id)}">Audition</button>
                  <button class="btn small" data-edit-host="${esc(h.id)}">Edit</button>
                  <button class="btn danger small" data-del-host="${esc(h.id)}">Del</button>
                </div>
              </div>
              <div class="muted small">${esc(h.description || h.personality)}</div>
              ${h.sample_audio_path ? `<audio controls preload="none" src="/api/hosts/${esc(h.id)}/sample/audio" style="width:100%; height:32px;"></audio>` : ''}
            </div>
          `).join('')}
        </div>
      </div>
    </div>
  `;

  const form = el.querySelector('#host-form');
  el.querySelector('#host-reset-btn').addEventListener('click', () => {
    form.reset();
    form.elements.id.value = '';
    el.querySelector('#host-form-title').textContent = 'Create / Edit Host';
  });

  el.querySelector('#cast-all-btn').addEventListener('click', async () => {
    try {
      await api('/api/hosts/voices/cast-all', { method: 'POST' });
      toast('Queued Voice Casting job for all 8 voices!', 'ok');
    } catch (err) {
      toast(err.message, 'err');
    }
  });

  el.querySelectorAll('[data-cast-voice]').forEach((b) =>
    b.addEventListener('click', async () => {
      try {
        await api('/api/hosts/voices/cast', {
          method: 'POST',
          body: JSON.stringify({ voice_id: b.dataset.castVoice, tts_engine: b.dataset.castEngine }),
        });
        toast(`Queued casting clip for '${b.dataset.castVoice}'`, 'ok');
      } catch (err) {
        toast(err.message, 'err');
      }
    })
  );

  el.querySelectorAll('[data-audition-host]').forEach((b) =>
    b.addEventListener('click', async () => {
      try {
        await api(`/api/hosts/${b.dataset.auditionHost}/audition`, { method: 'POST', body: JSON.stringify({}) });
        toast('Queued host audition recording!', 'ok');
      } catch (err) {
        toast(err.message, 'err');
      }
    })
  );

  el.querySelectorAll('[data-edit-host]').forEach((b) =>
    b.addEventListener('click', () => {
      const h = state.hosts.find((x) => x.id === b.dataset.editHost);
      if (!h) return;
      for (const k of ['id', 'name', 'description', 'personality', 'background', 'speaking_style', 'humor_style', 'habits', 'opinions', 'tts_engine', 'voice_id', 'preferred_emotion', 'avatar_color']) {
        if (form.elements[k]) form.elements[k].value = h[k] ?? '';
      }
      form.elements.pronunciation_dict.value = JSON.stringify(h.pronunciation_dict || {});
      el.querySelector('#host-form-title').textContent = `Editing: ${h.name}`;
    })
  );

  el.querySelectorAll('[data-del-host]').forEach((b) =>
    b.addEventListener('click', async () => {
      await api(`/api/hosts/${b.dataset.delHost}`, { method: 'DELETE' });
      await refreshJobsAndHosts();
      render();
    })
  );

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const fd = new FormData(form);
    let pron = {};
    try {
      pron = JSON.parse(fd.get('pronunciation_dict') || '{}');
    } catch {
      return toast('Pronunciation dictionary must be valid JSON.', 'err');
    }
    const payload = {
      name: fd.get('name'),
      description: fd.get('description'),
      personality: fd.get('personality'),
      background: fd.get('background'),
      speaking_style: fd.get('speaking_style'),
      humor_style: fd.get('humor_style'),
      habits: fd.get('habits'),
      opinions: fd.get('opinions'),
      tts_engine: fd.get('tts_engine'),
      voice_id: fd.get('voice_id'),
      preferred_emotion: fd.get('preferred_emotion'),
      avatar_color: fd.get('avatar_color'),
      pronunciation_dict: pron,
    };
    const id = fd.get('id');
    try {
      if (id) {
        await api(`/api/hosts/${id}`, { method: 'PUT', body: JSON.stringify(payload) });
      } else {
        await api('/api/hosts', { method: 'POST', body: JSON.stringify(payload) });
      }
      await refreshJobsAndHosts();
      toast('Host saved!', 'ok');
      render();
    } catch (err) {
      toast(err.message, 'err');
    }
  });
}

async function renderScriptEditor(el) {
  const ep = state.episodes.find((x) => x.id === state.selectedEpisodeId);
  if (!ep) {
    el.innerHTML = `<div class="card"><p class="muted">Create or select an episode first.</p></div>`;
    return;
  }
  const detail = await api(`/api/episodes/${ep.id}`);
  const script = detail.script;

  el.innerHTML = `
    <div class="card" style="margin-bottom:16px;">
      <div class="row between">
        <div>
          <select id="script-ep-select">
            ${state.episodes.map((x) => `<option value="${esc(x.id)}" ${x.id === ep.id ? 'selected' : ''}>${esc(x.title)}</option>`).join('')}
          </select>
          <span class="pill" style="margin-left:8px;">Model: ${esc(ep.script_model_id || 'default')}</span>
          <span class="pill accent">${esc(ep.style_preset)}</span>
        </div>
        <div class="row">
          <button class="btn small" id="gen-script-only-btn">Generate Script Only</button>
          <button class="btn primary small" id="run-full-pipeline-btn">Run Full Production Pipeline</button>
        </div>
      </div>
      <p class="muted small" style="margin:8px 0 0;">Directions: ${esc(ep.script_directions || ep.topic_prompt || 'Default preset directions')}</p>
    </div>

    <div class="card">
      <div class="card-header">
        <h3>Structured Dialogue (${script?.dialogue?.length || 0} utterances)</h3>
        ${script ? '<button class="btn small" id="save-script-btn">Save Script Edits</button>' : ''}
      </div>
      ${script ? script.dialogue.map((u, i) => `
        <div class="utterance-row" data-uidx="${i}" data-uid="${esc(u.id)}">
          <div class="row between" style="margin-bottom:6px;">
            <div class="row">
              <span class="pill">${esc(u.id)}</span>
              <strong>${esc(u.speaker_name || u.speaker)}</strong>
              <span class="pill accent">${esc(u.emotion)}</span>
              <span class="pill">${esc(u.conversational_function)}</span>
              <span class="pill">${esc(u.claim_type || 'interpretation')}</span>
            </div>
            <div class="row">
              <span class="muted small">${u.events?.map((ev) => `${ev.type}(${ev.target || ''})`).join(', ') || ''}</span>
              <button class="btn ghost small" data-regen-text="${esc(u.id)}">Rewrite Line</button>
              <button class="btn ghost small" data-regen-audio="${esc(u.id)}">Re-Take Audio</button>
            </div>
          </div>
          <textarea class="utt-text" style="width:100%; min-height:54px;">${esc(u.text)}</textarea>
        </div>
      `).join('') : '<p class="muted">No script generated yet. Click "Generate Script Only" to review before TTS, or "Run Full Production Pipeline".</p>'}
    </div>
  `;

  el.querySelector('#script-ep-select')?.addEventListener('change', (e) => {
    state.selectedEpisodeId = e.target.value;
    render();
  });

  el.querySelector('#gen-script-only-btn')?.addEventListener('click', async () => {
    try {
      await api(`/api/episodes/${ep.id}/run`, {
        method: 'POST',
        body: JSON.stringify({ stages: ['research', 'script'] }),
      });
      toast('Script generation job queued!', 'ok');
    } catch (err) {
      toast(err.message, 'err');
    }
  });

  el.querySelector('#run-full-pipeline-btn')?.addEventListener('click', async () => {
    try {
      await api(`/api/episodes/${ep.id}/run`, { method: 'POST', body: JSON.stringify({}) });
      toast('Full pipeline job queued!', 'ok');
    } catch (err) {
      toast(err.message, 'err');
    }
  });

  el.querySelectorAll('[data-regen-text]').forEach((b) =>
    b.addEventListener('click', async () => {
      const instruction = prompt('Optional direction for rewriting this line:', 'Make it punchier and more natural.') || '';
      try {
        await api(`/api/episodes/${ep.id}/utterances/${b.dataset.regenText}/regenerate-text`, {
          method: 'POST',
          body: JSON.stringify({ instruction }),
        });
        toast(`Rewrote ${b.dataset.regenText}`, 'ok');
        render();
      } catch (err) {
        toast(err.message, 'err');
      }
    })
  );

  el.querySelectorAll('[data-regen-audio]').forEach((b) =>
    b.addEventListener('click', async () => {
      try {
        await api(`/api/episodes/${ep.id}/utterances/${b.dataset.regenAudio}/regenerate-audio`, { method: 'POST' });
        toast(`Queued audio re-take for ${b.dataset.regenAudio}`, 'ok');
      } catch (err) {
        toast(err.message, 'err');
      }
    })
  );

  el.querySelector('#save-script-btn')?.addEventListener('click', async () => {
    if (!script) return;
    el.querySelectorAll('.utterance-row').forEach((row) => {
      const idx = Number(row.dataset.uidx);
      script.dialogue[idx].text = row.querySelector('.utt-text').value;
    });
    try {
      await api(`/api/episodes/${ep.id}/script`, { method: 'PUT', body: JSON.stringify(script) });
      toast('Script saved!', 'ok');
    } catch (err) {
      toast(err.message, 'err');
    }
  });
}

async function renderAudioStudio(el) {
  const ep = state.episodes.find((x) => x.id === state.selectedEpisodeId);
  if (!ep) {
    el.innerHTML = `<div class="card"><p class="muted">No episode selected.</p></div>`;
    return;
  }
  const detail = await api(`/api/episodes/${ep.id}`);
  const timeline = detail.timeline;
  const assets = detail.utterance_assets || [];
  const latestQc = (detail.qc_reports || [])[0];

  el.innerHTML = `
    <div class="card" style="margin-bottom:16px;">
      <div class="card-header">
        <h3>${esc(ep.title)} — Master &amp; Exports</h3>
        <div class="row">
          <span class="pill">${esc(ep.status)} · ${esc(ep.current_stage)}</span>
          <button class="btn small" id="remix-only-btn">Re-Mix Audio Only</button>
          <a class="btn ghost small" href="/api/episodes/${esc(ep.id)}/export-project" download>Export Backup (.zip)</a>
        </div>
      </div>
      ${ep.final_wav_path ? `
        <audio controls src="/api/episodes/${esc(ep.id)}/audio/final/mp3" style="width:100%; margin-bottom:10px;"></audio>
        <div class="row">
          <a class="btn small" href="/api/episodes/${esc(ep.id)}/audio/final/wav" download>Download Master WAV</a>
          <a class="btn small" href="/api/episodes/${esc(ep.id)}/audio/final/mp3" download>Download MP3</a>
        </div>
      ` : '<p class="muted">Final mix not rendered yet.</p>'}
    </div>

    ${latestQc ? `
      <div class="card" style="margin-bottom:16px;">
        <div class="card-header"><h3>Quality Control &amp; Director's Cut</h3><span class="pill ok">Flagged: ${latestQc.report?.flagged_count ?? 0}</span></div>
        <div class="muted small">Measured Loudness: ${latestQc.report?.loudness?.integrated_lufs ?? '--'} LUFS · True Peak: ${latestQc.report?.loudness?.true_peak_dbfs ?? '--'} dBFS</div>
        <p style="margin:8px 0;">${esc(latestQc.directors_cut?.summary || '')}</p>
        ${(latestQc.directors_cut?.suggestions || []).map((s) => `
          <div style="padding:4px 0;"><span class="pill accent">${esc(s.target || '')}</span> <span class="pill">${esc(s.type || '')}</span> ${esc(s.suggestion || '')}</div>
        `).join('')}
      </div>
    ` : ''}

    <div class="card" style="margin-bottom:16px;">
      <div class="card-header"><h3>Production Timeline</h3><span class="muted small">${timeline?.events?.length || 0} events</span></div>
      ${timeline ? `
        <div class="timeline-track">
          ${(timeline.events || []).slice(0, 60).map((ev) => `
            <span class="timeline-block ${ev.type?.startsWith('MUSIC') ? 'music' : ''}" title="${esc(ev.rationale || '')}">
              <strong>${esc(ev.type)}</strong> ${esc(ev.track_id || '')} (${(ev.start_ms / 1000).toFixed(1)}s–${(ev.end_ms / 1000).toFixed(1)}s)
            </span>
          `).join('')}
        </div>
      ` : '<p class="muted">Timeline will appear after audio analysis and direction.</p>'}
    </div>

    <div class="card">
      <div class="card-header"><h3>Individual Utterance Recordings (${assets.length})</h3></div>
      ${assets.map((a) => `
        <div class="row between" style="padding:8px 0; border-bottom:1px solid var(--border);">
          <div><strong>${esc(a.utterance_id)}</strong> <span class="muted small">· voice ${esc(a.voice_id)} · ${(a.duration_ms / 1000).toFixed(2)}s</span></div>
          <div class="row">
            <audio controls preload="none" src="/api/episodes/${esc(ep.id)}/audio/utterance/${esc(a.utterance_id)}" style="height:30px;"></audio>
            <button class="btn ghost small" data-retake-utt="${esc(a.utterance_id)}">Re-Take</button>
          </div>
        </div>
      `).join('') || '<p class="muted">No speaker recordings generated yet.</p>'}
    </div>
  `;

  el.querySelector('#remix-only-btn')?.addEventListener('click', async () => {
    try {
      await api(`/api/episodes/${ep.id}/run`, {
        method: 'POST',
        body: JSON.stringify({ stages: ['timeline', 'mix', 'qc'] }),
      });
      toast('Re-mix job queued (preserving existing TTS & music)!', 'ok');
    } catch (err) {
      toast(err.message, 'err');
    }
  });
  el.querySelectorAll('[data-retake-utt]').forEach((b) =>
    b.addEventListener('click', async () => {
      await api(`/api/episodes/${ep.id}/utterances/${b.dataset.retakeUtt}/regenerate-audio`, { method: 'POST' });
      toast(`Queued re-take for ${b.dataset.retakeUtt}`, 'ok');
    })
  );
}

function renderQueue(el) {
  el.innerHTML = `
    <div class="card">
      <div class="card-header"><h3>Production Jobs (${state.jobs.length})</h3></div>
      ${state.jobs.map((j) => `
        <div class="utterance-row">
          <div class="row between">
            <div>
              <strong>${esc(j.job_type)}</strong> <span class="muted small">${esc(j.id)}</span>
              <div class="muted small">Step: ${esc(j.current_step)}</div>
              ${j.error_message ? `<div class="error-text">${esc(j.error_message)}</div>` : ''}
            </div>
            <div class="row">
              <span class="pill ${j.status === 'completed' ? 'ok' : j.status === 'failed' ? 'err' : 'accent'}">${esc(j.status)} · ${Math.round((j.progress || 0) * 100)}%</span>
              ${['queued', 'running'].includes(j.status) ? `<button class="btn small" data-pause-job="${esc(j.id)}">Pause</button>` : ''}
              ${['paused', 'failed'].includes(j.status) ? `<button class="btn primary small" data-resume-job="${esc(j.id)}">Resume</button>` : ''}
            </div>
          </div>
          <div class="bar" style="margin-top:8px;"><div class="bar-fill" style="width:${Math.round((j.progress || 0) * 100)}%"></div></div>
        </div>
      `).join('') || '<p class="muted">No jobs in queue.</p>'}
    </div>
  `;
  el.querySelectorAll('[data-pause-job]').forEach((b) =>
    b.addEventListener('click', async () => {
      await api(`/api/jobs/${b.dataset.pauseJob}/pause`, { method: 'POST' });
      await refreshJobsAndHosts();
      render();
    })
  );
  el.querySelectorAll('[data-resume-job]').forEach((b) =>
    b.addEventListener('click', async () => {
      await api(`/api/jobs/${b.dataset.resumeJob}/resume`, { method: 'POST' });
      await refreshJobsAndHosts();
      render();
    })
  );
}

function renderEpisodes(el) {
  el.innerHTML = `
    <div class="grid grid-2">
      ${state.episodes.map((ep) => `
        <div class="card">
          <div class="card-header">
            <h3>${esc(ep.title)}</h3>
            <span class="pill ${ep.status === 'completed' ? 'ok' : 'accent'}">${esc(ep.status)}</span>
          </div>
          <p class="muted small">${esc(ep.style_preset)} · Model: ${esc(ep.script_model_id)} · Research: ${esc(ep.research_mode)}</p>
          ${ep.final_mp3_path ? `<audio controls preload="none" src="/api/episodes/${esc(ep.id)}/audio/final/mp3" style="width:100%; margin:8px 0;"></audio>` : ''}
          <div class="row">
            <button class="btn small" data-ep-script="${esc(ep.id)}">Script</button>
            <button class="btn small" data-ep-studio="${esc(ep.id)}">Audio Studio</button>
            <button class="btn danger small" data-ep-del="${esc(ep.id)}">Delete</button>
          </div>
        </div>
      `).join('') || '<div class="card"><p class="muted">No episodes yet.</p></div>'}
    </div>
  `;
  el.querySelectorAll('[data-ep-script]').forEach((b) =>
    b.addEventListener('click', () => { state.selectedEpisodeId = b.dataset.epScript; switchView('script-editor'); })
  );
  el.querySelectorAll('[data-ep-studio]').forEach((b) =>
    b.addEventListener('click', () => { state.selectedEpisodeId = b.dataset.epStudio; switchView('audio-studio'); })
  );
  el.querySelectorAll('[data-ep-del]').forEach((b) =>
    b.addEventListener('click', async () => {
      await api(`/api/episodes/${b.dataset.epDel}`, { method: 'DELETE' });
      await refreshJobsAndHosts();
      render();
    })
  );
}

function renderSettings(el) {
  const s = state.settings || {};
  el.innerHTML = `
    <div class="grid grid-2">
      <form id="settings-form" class="card">
        <div class="card-header"><h3>Compute, Models &amp; Mastering</h3></div>
        <label><span>Model Residency Policy</span>
          <select name="residency_policy">
            <option value="dedicated_on_demand" ${s.residency_policy === 'dedicated_on_demand' ? 'selected' : ''}>Dedicated On-Demand Containers (Isolated)</option>
            <option value="shared_when_idle" ${s.residency_policy === 'shared_when_idle' ? 'selected' : ''}>Shared Endpoints When Idle</option>
          </select>
        </label>
        <label><span>Default Scriptwriting Model</span>
          <select name="default_script_model">
            ${state.modelOptions.map((m) => `<option value="${esc(m.id)}" ${m.id === s.default_script_model ? 'selected' : ''}>${esc(m.label)}</option>`).join('')}
          </select>
        </label>
        <div class="grid" style="grid-template-columns:1fr 1fr; gap:10px;">
          <label><span>Orpheus Backend</span>
            <select name="orpheus_backend">
              <option value="vulkan" ${s.orpheus_backend === 'vulkan' ? 'selected' : ''}>Vulkan (Radeon 8060S)</option>
              <option value="cpu" ${s.orpheus_backend === 'cpu' ? 'selected' : ''}>CPU Fallback</option>
            </select>
          </label>
          <label><span>Music Backend (ACE-Step)</span>
            <select name="music_backend">
              <option value="vulkan" ${s.music_backend === 'vulkan' ? 'selected' : ''}>Vulkan (acestep.cpp)</option>
              <option value="cpu" ${s.music_backend === 'cpu' ? 'selected' : ''}>CPU Fallback</option>
            </select>
          </label>
        </div>
        <div class="grid" style="grid-template-columns:1fr 1fr 1fr; gap:10px;">
          <label><span>Min Free RAM (MB)</span><input type="number" name="min_free_ram_mb" value="${s.min_free_ram_mb ?? 6144}" /></label>
          <label><span>Target LUFS</span><input type="number" step="0.5" name="mastering_target_lufs" value="${s.mastering_target_lufs ?? -16}" /></label>
          <label><span>True Peak (dB)</span><input type="number" step="0.1" name="mastering_true_peak_db" value="${s.mastering_true_peak_db ?? -1.5}" /></label>
        </div>
        <button class="btn primary" type="submit">Save Settings</button>
      </form>

      <div class="card">
        <div class="card-header"><h3>External / 3rd-Party OpenAI-Compatible APIs</h3></div>
        <p class="muted small">Optional remote/3rd-party endpoints remain unused unless explicitly selected per episode.</p>
        <form id="ext-llm-form">
          <label><span>Display Name</span><input name="name" required placeholder="e.g. Custom Remote LLM" /></label>
          <label><span>Base URL</span><input name="base_url" required placeholder="https://api.example.com/v1" /></label>
          <div class="grid" style="grid-template-columns:1fr 1fr; gap:10px;">
            <label><span>Model ID</span><input name="model" required placeholder="gpt-4o" /></label>
            <label><span>API Key</span><input name="api_key" type="password" /></label>
          </div>
          <button class="btn" type="submit">Add API Endpoint</button>
        </form>
        <div style="margin-top:12px;">
          ${(s.external_llm_profiles || []).map((p) => `
            <div class="row between" style="padding:6px 0; border-bottom:1px solid var(--border);">
              <span><strong>${esc(p.name)}</strong> <span class="muted small">${esc(p.base_url)} (${esc(p.model)})</span></span>
              <button class="btn danger small" data-del-ext="${esc(p.id)}">Remove</button>
            </div>
          `).join('')}
        </div>
      </div>
    </div>
  `;

  el.querySelector('#settings-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const res = await api('/api/settings', {
      method: 'PUT',
      body: JSON.stringify({
        residency_policy: fd.get('residency_policy'),
        default_script_model: fd.get('default_script_model'),
        orpheus_backend: fd.get('orpheus_backend'),
        music_backend: fd.get('music_backend'),
        min_free_ram_mb: Number(fd.get('min_free_ram_mb')),
        mastering_target_lufs: Number(fd.get('mastering_target_lufs')),
        mastering_true_peak_db: Number(fd.get('mastering_true_peak_db')),
      }),
    });
    state.settings = res.settings;
    toast('Settings saved!', 'ok');
  });

  el.querySelector('#ext-llm-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    await api('/api/settings/external-llms', {
      method: 'POST',
      body: JSON.stringify({
        name: fd.get('name'),
        base_url: fd.get('base_url'),
        model: fd.get('model'),
        api_key: fd.get('api_key'),
      }),
    });
    await refreshAll();
    toast('API endpoint added!', 'ok');
    render();
  });

  el.querySelectorAll('[data-del-ext]').forEach((b) =>
    b.addEventListener('click', async () => {
      await api(`/api/settings/external-llms/${b.dataset.delExt}`, { method: 'DELETE' });
      await refreshAll();
      render();
    })
  );
}

checkAuthAndBoot();
