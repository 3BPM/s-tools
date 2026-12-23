const messagesEl = document.getElementById('messages');
const formEl = document.getElementById('chat-form');
const inputEl = document.getElementById('input');
const sendBtn = document.getElementById('send-btn');
const clearBtn = document.getElementById('clear-btn');
const modeBadge = document.getElementById('mode-badge');

let history = [];
let sending = false;

function escapeHtml(text) {
    return String(text)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
}

// Minimal Markdown: code blocks, inline code and bold; otherwise plain text with line breaks.
function renderMarkdown(text) {
    const blocks = [];
    let safe = escapeHtml(text);
    safe = safe.replace(/```([\s\S]*?)```/g, (_, code) => {
        blocks.push('<pre><code>' + code.replace(/^\n/, '') + '</code></pre>');
        return '\u0000' + (blocks.length - 1) + '\u0000';
    });
    safe = safe.replace(/`([^`\n]+)`/g, '<code>$1</code>');
    safe = safe.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    safe = safe.replace(/\u0000(\d+)\u0000/g, (_, i) => blocks[Number(i)]);
    return safe;
}

function addMessage(role, content, toolsUsed) {
    const div = document.createElement('div');
    div.className = 'msg ' + role;
    let html = renderMarkdown(content);
    if (toolsUsed && toolsUsed.length) {
        html += '<span class="tools-tag">Tools used: ' + escapeHtml(toolsUsed.join(', ')) + '</span>';
    }
    div.innerHTML = html;
    messagesEl.appendChild(div);
    messagesEl.scrollTop = messagesEl.scrollHeight;
    return div;
}

function addNote(text) {
    const div = document.createElement('div');
    div.className = 'msg system-note';
    div.textContent = text;
    messagesEl.appendChild(div);
    messagesEl.scrollTop = messagesEl.scrollHeight;
}

function setBar(id, value) {
    const bar = document.getElementById(id);
    bar.style.width = Math.min(100, Math.max(0, value)) + '%';
    bar.classList.remove('warn', 'danger');
    if (value >= 90) bar.classList.add('danger');
    else if (value >= 70) bar.classList.add('warn');
}

function renderStatus(s) {
    if (!s || s.error) {
        document.getElementById('cpu-val').textContent = 'unavailable';
        return;
    }
    document.getElementById('cpu-val').textContent = s.cpu_percent + '%';
    setBar('cpu-bar', s.cpu_percent);
    document.getElementById('mem-val').textContent =
        s.memory_percent + '% (' + s.memory_used_gb + '/' + s.memory_total_gb + ' GB)';
    setBar('mem-bar', s.memory_percent);
    document.getElementById('disk-val').textContent =
        s.disk_percent + '% (' + s.disk_used_gb + '/' + s.disk_total_gb + ' GB)';
    setBar('disk-bar', s.disk_percent);
    document.getElementById('host-val').textContent = s.hostname;
    document.getElementById('platform-val').textContent = s.platform;
    document.getElementById('cwd-val').textContent = s.cwd;

    const gpuBox = document.getElementById('gpu-box');
    gpuBox.innerHTML = '';
    if (s.gpu && s.gpu.length) {
        s.gpu.forEach((g) => {
            const item = document.createElement('div');
            item.className = 'gpu-item';
            item.textContent =
                'GPU' + g.index + ' ' + g.name + ' | ' +
                g.memory_used + '/' + g.memory_total + ' MB | util ' + g.utilization + '%';
            gpuBox.appendChild(item);
        });
    } else {
        gpuBox.textContent = 'No GPU detected (NVIDIA or AMD)';
    }
}

async function loadInfo() {
    try {
        const res = await fetch('/api/info');
        const info = await res.json();
        if (info.mode === 'api') {
            modeBadge.textContent = 'API mode | ' + info.model;
            modeBadge.className = 'badge badge-api';
            addNote('Connected to model ' + info.model + '. I can call local tools when needed.');
        } else {
            modeBadge.textContent = 'Local demo mode';
            modeBadge.className = 'badge badge-local';
            addNote('No API key configured. Local demo mode shows system status, directory contents and built-in commands.');
        }
        renderStatus(info.system);
    } catch (err) {
        modeBadge.textContent = 'Connection failed';
        addNote('Cannot reach the backend: ' + err.message);
    }
}

async function refreshStatus() {
    try {
        const res = await fetch('/api/info');
        const info = await res.json();
        renderStatus(info.system);
    } catch (err) { /* ignore */ }
}

async function sendMessage(text) {
    text = (text || '').trim();
    if (!text || sending) return;
    sending = true;
    sendBtn.disabled = true;
    addMessage('user', text);
    history.push({ role: 'user', content: text });

    const loading = addMessage('assistant', '');
    loading.innerHTML = '<span class="typing"><span></span><span></span><span></span></span>';

    try {
        const res = await fetch('/api/chat', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ messages: history }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
        const reply = data.reply || '(empty reply)';
        loading.remove();
        addMessage('assistant', reply, data.tools_used);
        history.push({ role: 'assistant', content: reply });
        refreshStatus();
    } catch (err) {
        loading.remove();
        addMessage('assistant', 'Request failed: ' + err.message);
    } finally {
        sending = false;
        sendBtn.disabled = false;
        inputEl.focus();
    }
}

formEl.addEventListener('submit', (e) => {
    e.preventDefault();
    const text = inputEl.value;
    inputEl.value = '';
    sendMessage(text);
});

inputEl.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        const text = inputEl.value;
        inputEl.value = '';
        sendMessage(text);
    }
});

document.querySelectorAll('.quick-btn').forEach((btn) => {
    btn.addEventListener('click', () => sendMessage(btn.dataset.text));
});

clearBtn.addEventListener('click', () => {
    messagesEl.innerHTML = '';
    history = [];
    loadInfo();
});

// ---- Settings modal: configure API key / base URL / model from the browser ----
const settingsBtn = document.getElementById('settings-btn');
const settingsModal = document.getElementById('settings-modal');
const settingsForm = document.getElementById('settings-form');
const settingsClose = document.getElementById('settings-close');
const settingsCancel = document.getElementById('settings-cancel');
const settingsSave = document.getElementById('settings-save');
const cfgBaseUrl = document.getElementById('cfg-base-url');
const cfgApiKey = document.getElementById('cfg-api-key');
const cfgToggleKey = document.getElementById('cfg-toggle-key');
const cfgKeyHint = document.getElementById('cfg-key-hint');
const cfgModelSelect = document.getElementById('cfg-model-select');
const cfgModelCustom = document.getElementById('cfg-model-custom');
const cfgModelsStatus = document.getElementById('cfg-models-status');
const cfgFetchModels = document.getElementById('cfg-fetch-models');
const cfgClearKey = document.getElementById('cfg-clear-key');
const cfgError = document.getElementById('cfg-error');

let cfgState = {};
let modelsTimer = null;
let modelsSeq = 0;

function showCfgError(msg) {
    if (!msg) {
        cfgError.textContent = '';
        cfgError.classList.add('hidden');
        return;
    }
    cfgError.textContent = msg;
    cfgError.classList.remove('hidden');
}

function setModelsStatus(text, isError) {
    cfgModelsStatus.textContent = text;
    cfgModelsStatus.classList.toggle('status-error', !!isError);
}

function setModelOptions(models, current) {
    const list = Array.isArray(models) ? models.slice() : [];
    if (current && !list.includes(current)) list.unshift(current);
    cfgModelSelect.innerHTML = '';
    if (!list.length) {
        const ph = document.createElement('option');
        ph.value = '';
        ph.textContent = 'No models found — fetch or choose custom';
        cfgModelSelect.appendChild(ph);
    }
    list.forEach((id) => {
        const opt = document.createElement('option');
        opt.value = id;
        opt.textContent = id;
        cfgModelSelect.appendChild(opt);
    });
    const customOpt = document.createElement('option');
    customOpt.value = '__custom__';
    customOpt.textContent = 'Custom model...';
    cfgModelSelect.appendChild(customOpt);
    if (list.length) {
        cfgModelSelect.value = current && list.includes(current) ? current : list[0];
    } else {
        cfgModelSelect.value = '';
    }
    cfgModelCustom.classList.add('hidden');
}

function getModelValue() {
    if (cfgModelSelect.value === '__custom__') return cfgModelCustom.value.trim();
    return cfgModelSelect.value.trim();
}

function applyConfigToForm(cfg) {
    cfgState = cfg || {};
    cfgBaseUrl.value = cfg.base_url || '';
    setModelOptions([], cfg.model || '');
    cfgApiKey.value = '';
    cfgApiKey.type = 'password';
    cfgToggleKey.textContent = 'Show';
    showCfgError('');
    const hasKey = !!cfg.has_api_key;
    cfgApiKey.placeholder = hasKey ? 'Leave blank to keep saved key' : 'sk-...';
    cfgKeyHint.textContent = hasKey
        ? 'Saved key: ' + cfg.api_key_masked + ' (leave blank to keep it).'
        : 'No API key saved. You can also rely on AGENT_API_KEY / DEEPSEEK_API_KEY / OPENAI_API_KEY env vars.';
    cfgClearKey.classList.toggle('hidden', !hasKey);
    setModelsStatus(cfg.base_url ? 'Loading models...' : 'Enter a base URL to load available models.', false);
}

function fillModelOptions(models) {
    const current = getModelValue();
    setModelOptions(models, current);
    if (!cfgModelSelect.value && models.length) cfgModelSelect.value = models[0];
}

async function fetchModels() {
    const baseUrl = cfgBaseUrl.value.trim();
    if (!baseUrl) {
        setModelsStatus('Enter a base URL to load available models.', false);
        return;
    }
    if (!/^https?:\/\//i.test(baseUrl)) {
        setModelsStatus('Base URL must start with http:// or https://', true);
        return;
    }
    const seq = ++modelsSeq;
    cfgFetchModels.disabled = true;
    setModelsStatus('Fetching models...', false);
    try {
        const res = await fetch('/api/models', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ base_url: baseUrl, api_key: cfgApiKey.value.trim() }),
        });
        const data = await res.json();
        if (seq !== modelsSeq) return; // a newer request superseded this one
        if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
        const models = data.models || [];
        fillModelOptions(models);
        // If the server only answered after adding /v1, update the field so chat calls use the working base URL.
        const usedBase = (data.base_url || '').replace(/\/+$/, '');
        if (usedBase && usedBase !== cfgBaseUrl.value.trim().replace(/\/+$/, '')) {
            cfgBaseUrl.value = usedBase;
        }
        const shown = models.slice(0, 8).join(', ') + (models.length > 8 ? ', ...' : '');
        setModelsStatus('Found ' + models.length + ' models from ' + data.base_url + (models.length ? ' — ' + shown : ''), false);
        if (!cfgModelSelect.value && models.length) {
            cfgModelSelect.value = models[0];
        }
    } catch (err) {
        if (seq !== modelsSeq) return;
        setModelsStatus('Failed to fetch models: ' + err.message, true);
    } finally {
        if (seq === modelsSeq) cfgFetchModels.disabled = false;
    }
}

function scheduleFetchModels(delay) {
    clearTimeout(modelsTimer);
    modelsTimer = setTimeout(fetchModels, delay == null ? 600 : delay);
}

async function openSettings() {
    applyConfigToForm({});
    settingsModal.classList.remove('hidden');
    try {
        const res = await fetch('/api/config');
        const cfg = await res.json();
        if (!res.ok) throw new Error(cfg.error || ('HTTP ' + res.status));
        applyConfigToForm(cfg);
        if (cfg.base_url) scheduleFetchModels(0);
    } catch (err) {
        showCfgError('Cannot load settings: ' + err.message);
    }
}

function closeSettings() {
    settingsModal.classList.add('hidden');
    clearTimeout(modelsTimer);
}

settingsBtn.addEventListener('click', openSettings);
settingsClose.addEventListener('click', closeSettings);
settingsCancel.addEventListener('click', closeSettings);
settingsModal.addEventListener('click', (e) => {
    if (e.target === settingsModal) closeSettings();
});
document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !settingsModal.classList.contains('hidden')) closeSettings();
});

cfgBaseUrl.addEventListener('input', () => scheduleFetchModels(600));
cfgApiKey.addEventListener('input', () => scheduleFetchModels(600));
cfgFetchModels.addEventListener('click', () => {
    clearTimeout(modelsTimer);
    fetchModels();
});

cfgModelSelect.addEventListener('change', () => {
    if (cfgModelSelect.value === '__custom__') {
        cfgModelCustom.classList.remove('hidden');
        cfgModelCustom.focus();
    } else {
        cfgModelCustom.classList.add('hidden');
    }
});

cfgToggleKey.addEventListener('click', () => {
    const hidden = cfgApiKey.type === 'password';
    cfgApiKey.type = hidden ? 'text' : 'password';
    cfgToggleKey.textContent = hidden ? 'Hide' : 'Show';
});

settingsForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    showCfgError('');
    const baseUrl = cfgBaseUrl.value.trim();
    if (baseUrl && !/^https?:\/\//i.test(baseUrl)) {
        showCfgError('Base URL must start with http:// or https://');
        return;
    }
    const payload = {
        base_url: baseUrl,
        model: getModelValue(),
    };
    const key = cfgApiKey.value.trim();
    if (key) payload.api_key = key;
    settingsSave.disabled = true;
    try {
        const res = await fetch('/api/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
        closeSettings();
        await loadInfo();
    } catch (err) {
        showCfgError('Save failed: ' + err.message);
    } finally {
        settingsSave.disabled = false;
    }
});

cfgClearKey.addEventListener('click', async () => {
    if (!window.confirm('Remove the saved API key and switch back to local demo mode?')) return;
    showCfgError('');
    try {
        const res = await fetch('/api/config', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ clear_api_key: true }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
        applyConfigToForm(data);
        await loadInfo();
    } catch (err) {
        showCfgError('Failed to clear key: ' + err.message);
    }
});

// ---- Agent Skills page ----
const chatView = document.getElementById('chat-view');
const skillsView = document.getElementById('skills-view');
const viewTabs = document.querySelectorAll('.view-tab');
const skillsListEl = document.getElementById('skills-list');
const skillsSearch = document.getElementById('skills-search');
const skillsRefresh = document.getElementById('skills-refresh');
const skillsNew = document.getElementById('skills-new');
const skillsManagedHint = document.getElementById('skills-managed-hint');
const skillModal = document.getElementById('skill-modal');
const skillModalTitle = document.getElementById('skill-modal-title');
const skillModalClose = document.getElementById('skill-modal-close');
const skillView = document.getElementById('skill-view');
const skillViewMeta = document.getElementById('skill-view-meta');
const skillViewContent = document.getElementById('skill-view-content');
const skillViewClose = document.getElementById('skill-view-close');
const skillForm = document.getElementById('skill-form');
const skillName = document.getElementById('skill-name');
const skillSlug = document.getElementById('skill-slug');
const skillSlugHint = document.getElementById('skill-slug-hint');
const skillDesc = document.getElementById('skill-desc');
const skillBody = document.getElementById('skill-body');
const skillError = document.getElementById('skill-error');
const skillCancel = document.getElementById('skill-cancel');
const skillSave = document.getElementById('skill-save');

let allSkills = [];
let skillEditId = null;
let skillSlugTouched = false;

function switchView(name) {
    viewTabs.forEach((tab) => tab.classList.toggle('active', tab.dataset.view === name));
    chatView.classList.toggle('hidden', name !== 'chat');
    skillsView.classList.toggle('hidden', name !== 'skills');
    if (name === 'skills') loadSkills();
}

viewTabs.forEach((tab) => {
    tab.addEventListener('click', () => switchView(tab.dataset.view));
});

function showSkillError(msg) {
    if (!msg) {
        skillError.textContent = '';
        skillError.classList.add('hidden');
        return;
    }
    skillError.textContent = msg;
    skillError.classList.remove('hidden');
}

async function loadSkills() {
    skillsListEl.innerHTML = '<div class="skills-empty">Loading skills...</div>';
    try {
        const res = await fetch('/api/skills');
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
        allSkills = data.skills || [];
        skillsManagedHint.textContent = 'Managed directory (editable): ' + (data.managed_dir || '');
        renderSkills();
    } catch (err) {
        skillsListEl.innerHTML = '<div class="skills-empty error">Failed to load skills: ' + escapeHtml(err.message) + '</div>';
    }
}

function renderSkills() {
    const q = skillsSearch.value.trim().toLowerCase();
    const filtered = allSkills.filter((s) =>
        !q ||
        s.name.toLowerCase().includes(q) ||
        s.description.toLowerCase().includes(q) ||
        s.slug.toLowerCase().includes(q)
    );
    skillsListEl.innerHTML = '';
    if (!filtered.length) {
        skillsListEl.innerHTML = '<div class="skills-empty">' +
            (allSkills.length ? 'No skills match your search.' : 'No skills found. Click “+ New skill” to create one.') +
            '</div>';
        return;
    }
    filtered.forEach((skill) => {
        const card = document.createElement('div');
        card.className = 'skill-card' + (skill.enabled ? '' : ' disabled');
        const badges =
            '<span class="skill-badge ' + (skill.enabled ? 'on' : 'off') + '">' + (skill.enabled ? 'Enabled' : 'Disabled') + '</span>' +
            '<span class="skill-badge source">' + escapeHtml(skill.source) + '</span>' +
            (skill.editable ? '' : '<span class="skill-badge readonly">read-only</span>');
        card.innerHTML =
            '<div class="skill-card-head"><h3>' + escapeHtml(skill.name) + '</h3><div class="skill-badges">' + badges + '</div></div>' +
            '<p class="skill-card-desc">' + escapeHtml(skill.description || '(no description)') + '</p>' +
            '<div class="skill-card-path">' + escapeHtml(skill.path) + '</div>' +
            '<div class="skill-card-foot">' +
                '<span class="skill-updated">Updated ' + escapeHtml(skill.updated_at) + '</span>' +
                '<div class="skill-card-actions">' +
                    '<button class="mini-btn" data-action="view" data-id="' + skill.id + '">View</button>' +
                    (skill.editable ? '<button class="mini-btn" data-action="edit" data-id="' + skill.id + '">Edit</button>' : '') +
                    '<button class="mini-btn" data-action="toggle" data-id="' + skill.id + '">' + (skill.enabled ? 'Disable' : 'Enable') + '</button>' +
                    (skill.editable ? '<button class="mini-btn danger" data-action="delete" data-id="' + skill.id + '">Delete</button>' : '') +
                '</div>' +
            '</div>';
        skillsListEl.appendChild(card);
    });
}

function closeSkillModal() {
    skillModal.classList.add('hidden');
}

async function fetchSkillDetail(id) {
    const res = await fetch('/api/skills/' + encodeURIComponent(id));
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
    return data;
}

async function viewSkill(id) {
    try {
        const skill = await fetchSkillDetail(id);
        skillModalTitle.textContent = skill.name;
        skillViewMeta.innerHTML =
            '<div class="skill-badges">' +
                '<span class="skill-badge ' + (skill.enabled ? 'on' : 'off') + '">' + (skill.enabled ? 'Enabled' : 'Disabled') + '</span>' +
                '<span class="skill-badge source">' + escapeHtml(skill.source) + '</span>' +
            '</div>' +
            '<p class="skill-view-desc">' + escapeHtml(skill.description || '(no description)') + '</p>' +
            '<div class="skill-card-path">' + escapeHtml(skill.path) + '</div>';
        skillViewContent.textContent = skill.content || '';
        skillView.classList.remove('hidden');
        skillForm.classList.add('hidden');
        skillModal.classList.remove('hidden');
    } catch (err) {
        window.alert('Cannot load skill: ' + err.message);
    }
}

function openNewSkillForm() {
    skillEditId = null;
    skillSlugTouched = false;
    skillModalTitle.textContent = 'New Skill';
    skillForm.reset();
    skillSlug.disabled = false;
    skillSlugHint.textContent = 'Lowercase letters, digits, - and _. The skill is stored under the managed skills directory.';
    showSkillError('');
    skillView.classList.add('hidden');
    skillForm.classList.remove('hidden');
    skillModal.classList.remove('hidden');
    skillName.focus();
}

async function editSkill(id) {
    try {
        const skill = await fetchSkillDetail(id);
        skillEditId = id;
        skillSlugTouched = true;
        skillModalTitle.textContent = 'Edit Skill';
        skillName.value = skill.name || '';
        skillSlug.value = skill.slug || '';
        skillSlug.disabled = true;
        skillSlugHint.textContent = 'Folder name cannot be changed after creation.';
        skillDesc.value = skill.description || '';
        skillBody.value = skill.body || '';
        showSkillError('');
        skillView.classList.add('hidden');
        skillForm.classList.remove('hidden');
        skillModal.classList.remove('hidden');
    } catch (err) {
        window.alert('Cannot load skill: ' + err.message);
    }
}

async function toggleSkill(id) {
    const skill = allSkills.find((s) => s.id === id);
    if (!skill) return;
    try {
        const res = await fetch('/api/skills/' + encodeURIComponent(id) + '/toggle', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ enabled: !skill.enabled }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
        await loadSkills();
    } catch (err) {
        window.alert('Failed to update skill: ' + err.message);
    }
}

async function deleteSkill(id) {
    const skill = allSkills.find((s) => s.id === id);
    if (!skill) return;
    if (!window.confirm('Delete skill "' + skill.name + '"? This removes ' + skill.dir + ' permanently.')) return;
    try {
        const res = await fetch('/api/skills/' + encodeURIComponent(id), { method: 'DELETE' });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
        await loadSkills();
    } catch (err) {
        window.alert('Failed to delete skill: ' + err.message);
    }
}

skillsListEl.addEventListener('click', (e) => {
    const btn = e.target.closest('button[data-action]');
    if (!btn) return;
    const { action, id } = btn.dataset;
    if (action === 'view') viewSkill(id);
    else if (action === 'edit') editSkill(id);
    else if (action === 'toggle') toggleSkill(id);
    else if (action === 'delete') deleteSkill(id);
});

skillsRefresh.addEventListener('click', loadSkills);
skillsSearch.addEventListener('input', renderSkills);
skillsNew.addEventListener('click', openNewSkillForm);
skillModalClose.addEventListener('click', closeSkillModal);
skillViewClose.addEventListener('click', closeSkillModal);
skillCancel.addEventListener('click', closeSkillModal);
skillModal.addEventListener('click', (e) => {
    if (e.target === skillModal) closeSkillModal();
});
document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !skillModal.classList.contains('hidden')) closeSkillModal();
});

skillName.addEventListener('input', () => {
    if (skillEditId || skillSlugTouched) return;
    const slug = skillName.value.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
    skillSlug.value = slug;
});
skillSlug.addEventListener('input', () => { skillSlugTouched = true; });

skillForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    showSkillError('');
    const payload = {
        name: skillName.value.trim(),
        slug: skillSlug.value.trim(),
        description: skillDesc.value.trim(),
        content: skillBody.value,
    };
    if (!payload.name) {
        showSkillError('Name is required.');
        return;
    }
    skillSave.disabled = true;
    try {
        const url = skillEditId ? '/api/skills/' + encodeURIComponent(skillEditId) : '/api/skills';
        const res = await fetch(url, {
            method: skillEditId ? 'PUT' : 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
        closeSkillModal();
        await loadSkills();
    } catch (err) {
        showSkillError('Save failed: ' + err.message);
    } finally {
        skillSave.disabled = false;
    }
});

loadInfo();
setInterval(refreshStatus, 15000);
