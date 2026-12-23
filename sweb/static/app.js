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

// Markdown renderer: escapes first, then builds a small safe HTML subset
// (headings, lists, tables, fenced code, quotes, rules, links, emphasis).
const TABLE_SEP_RE = /^[|\s:-]+$/;
const UL_RE = /^[-*+]\s+(.*)$/;
const OL_RE = /^\d+[.)]\s+(.*)$/;
const HR_RE = /^([-*_])(\s*\1){2,}$/;

function safeUrl(url) {
    const value = String(url || '').trim();
    if (/^(https?:|mailto:)/i.test(value)) return value;
    if (value.startsWith('/') || value.startsWith('#')) return value;
    return '';
}

function renderInline(text) {
    let html = escapeHtml(text);
    html = html.replace(/`([^`\n]+)`/g, '<code>$1</code>');
    html = html.replace(/\*\*\*([^*\n]+)\*\*\*/g, '<strong><em>$1</em></strong>');
    html = html.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>');
    html = html.replace(/(^|[^*\w])\*([^*\n]+)\*(?!\*)/g, '$1<em>$2</em>');
    html = html.replace(/~~([^~\n]+)~~/g, '<del>$1</del>');
    html = html.replace(/\[([^\]\n]+)\]\(([^)\s]+)\)/g, (match, label, url) => {
        const href = safeUrl(url);
        if (!href) return match;
        return '<a href="' + href + '" target="_blank" rel="noopener noreferrer">' + label + '</a>';
    });
    return html;
}

function isTableSeparator(line) {
    const text = String(line || '').trim();
    return text.includes('|') && text.includes('-') && TABLE_SEP_RE.test(text);
}

function splitTableRow(line) {
    let text = String(line || '').trim();
    if (text.startsWith('|')) text = text.slice(1);
    if (text.endsWith('|')) text = text.slice(0, -1);
    return text.split('|').map((cell) => cell.trim());
}

function cellAlign(token) {
    const text = String(token || '').trim();
    const left = text.startsWith(':');
    const right = text.endsWith(':');
    if (left && right) return 'center';
    if (right) return 'right';
    if (left) return 'left';
    return '';
}

function alignAttr(align) {
    return align ? ' style="text-align:' + align + '"' : '';
}

function renderTable(headerLine, separatorLine, rows) {
    const header = splitTableRow(headerLine);
    const aligns = splitTableRow(separatorLine).map(cellAlign);
    let html = '<table><thead><tr>';
    header.forEach((cell, idx) => {
        html += '<th' + alignAttr(aligns[idx]) + '>' + renderInline(cell) + '</th>';
    });
    html += '</tr></thead><tbody>';
    rows.forEach((row) => {
        html += '<tr>';
        header.forEach((_, idx) => {
            html += '<td' + alignAttr(aligns[idx]) + '>' + renderInline(row[idx] || '') + '</td>';
        });
        html += '</tr>';
    });
    return html + '</tbody></table>';
}

function startsBlock(line, next) {
    const text = String(line || '').trim();
    if (!text) return true;
    if (/^```/.test(text)) return true;
    if (/^#{1,6}\s/.test(text)) return true;
    if (/^>/.test(text)) return true;
    if (UL_RE.test(text) || OL_RE.test(text)) return true;
    if (HR_RE.test(text)) return true;
    if (text.includes('|') && isTableSeparator(next)) return true;
    return false;
}

function renderMarkdown(text) {
    const lines = String(text == null ? '' : text).replace(/\r\n?/g, '\n').split('\n');
    const out = [];
    let i = 0;

    while (i < lines.length) {
        const line = lines[i];
        const trimmed = line.trim();

        if (!trimmed) {
            i += 1;
            continue;
        }

        const fence = /^```(.*)$/.exec(trimmed);
        if (fence) {
            const lang = fence[1].trim().split(/\s+/)[0];
            const code = [];
            i += 1;
            while (i < lines.length && !/^```/.test(lines[i].trim())) {
                code.push(lines[i]);
                i += 1;
            }
            i += 1;
            out.push(
                '<pre><code' + (lang ? ' class="lang-' + escapeHtml(lang) + '"' : '') + '>' +
                escapeHtml(code.join('\n')) + '</code></pre>'
            );
            continue;
        }

        if (trimmed.includes('|') && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
            const headerLine = line;
            const separatorLine = lines[i + 1];
            const rows = [];
            i += 2;
            while (i < lines.length && lines[i].trim() && lines[i].includes('|')) {
                rows.push(splitTableRow(lines[i]));
                i += 1;
            }
            out.push(renderTable(headerLine, separatorLine, rows));
            continue;
        }

        const heading = /^(#{1,6})\s+(.*)$/.exec(trimmed);
        if (heading) {
            const level = heading[1].length;
            out.push(
                '<h' + level + '>' + renderInline(heading[2].replace(/\s+#+\s*$/, '')) + '</h' + level + '>'
            );
            i += 1;
            continue;
        }

        if (HR_RE.test(trimmed)) {
            out.push('<hr>');
            i += 1;
            continue;
        }

        if (/^>/.test(trimmed)) {
            const quoted = [];
            while (i < lines.length && /^\s*>/.test(lines[i])) {
                quoted.push(lines[i].replace(/^\s*>\s?/, ''));
                i += 1;
            }
            out.push('<blockquote>' + quoted.map(renderInline).join('<br>') + '</blockquote>');
            continue;
        }

        const ordered = OL_RE.test(trimmed);
        if (ordered || UL_RE.test(trimmed)) {
            const items = [];
            while (i < lines.length) {
                const text = lines[i].trim();
                const bullet = ordered ? OL_RE.exec(text) : UL_RE.exec(text);
                if (bullet) {
                    items.push(bullet[1]);
                    i += 1;
                    continue;
                }
                if (!text) break;
                if (!ordered && UL_RE.test(text)) break;
                if (ordered && OL_RE.test(text)) break;
                if (/^\s{2,}/.test(lines[i]) && items.length) {
                    items[items.length - 1] += ' ' + text;
                    i += 1;
                    continue;
                }
                break;
            }
            const tag = ordered ? 'ol' : 'ul';
            out.push(
                '<' + tag + '>' +
                items.map((item) => '<li>' + renderInline(item) + '</li>').join('') +
                '</' + tag + '>'
            );
            continue;
        }

        const paragraph = [line];
        i += 1;
        while (i < lines.length && !startsBlock(lines[i], lines[i + 1])) {
            paragraph.push(lines[i]);
            i += 1;
        }
        out.push('<p>' + paragraph.map(renderInline).join('<br>') + '</p>');
    }

    return out.join('');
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

    const diskBox = document.getElementById('disk-box');
    diskBox.innerHTML = '';
    (s.disks || []).forEach((d) => {
        const item = document.createElement('div');
        item.className = 'gpu-item';
        const parts = [
            (d.mountpoint === '/' ? '/ (root)' : d.mountpoint),
            d.device + ' (' + d.fstype + ')',
            d.percent + '% (' + d.used_gb + '/' + d.total_gb + ' GB)',
        ];
        if (d.readonly) parts.push('read-only');
        item.textContent = parts.join(' | ');
        diskBox.appendChild(item);
    });
    document.getElementById('host-val').textContent = s.hostname;
    document.getElementById('platform-val').textContent = s.platform;
    document.getElementById('cwd-val').textContent = s.cwd;

    const gpuBox = document.getElementById('gpu-box');
    gpuBox.innerHTML = '';
    if (s.gpu && s.gpu.length) {
        s.gpu.forEach((g) => {
            const item = document.createElement('div');
            item.className = 'gpu-item';
            const gpuParts = [
                'GPU' + g.index + ' ' + g.name,
                g.memory_used + '/' + g.memory_total + ' MB' + (g.vram_percent != null ? ' (' + g.vram_percent + '%)' : ''),
                'util ' + g.utilization + '%',
            ];
            if (g.temperature_c != null) gpuParts.push(g.temperature_c + '°C');
            if (g.power_w != null) gpuParts.push(g.power_w + ' W');
            if (g.clock_mhz != null) gpuParts.push(g.clock_mhz + ' MHz');
            item.textContent = gpuParts.join(' | ');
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
        renderUnlockButton(info);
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
        renderUnlockButton(info);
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
        const msgEl = addMessage('assistant', reply, data.tools_used);
        if (data.trace_id) {
            const traceBtn = document.createElement('button');
            traceBtn.type = 'button';
            traceBtn.className = 'trace-link-btn';
            traceBtn.textContent = 'View trajectory #' + data.trace_id;
            traceBtn.addEventListener('click', () => {
                switchView('traces');
                openTrace(data.trace_id);
            });
            msgEl.appendChild(traceBtn);
        }
        history.push({ role: 'assistant', content: reply });
        refreshStatus();
        if (!historyView.classList.contains('hidden')) loadHistory();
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
    btn.addEventListener('click', () => {
        if (!btn.dataset.text) return;
        sendMessage(btn.dataset.text);
    });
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
const cfgAuthBadge = document.getElementById('cfg-auth-badge');
const cfgSudoUser = document.getElementById('cfg-sudo-user');
const cfgUnlockMinutes = document.getElementById('cfg-unlock-minutes');
const cfgSudoPass = document.getElementById('cfg-sudo-pass');
const cfgSudoShow = document.getElementById('cfg-sudo-show');
const cfgSudoRemember = document.getElementById('cfg-sudo-remember');
const cfgPermanent = document.getElementById('cfg-permanent');
const cfgSudoHint = document.getElementById('cfg-sudo-hint');
const cfgUnlockBtn = document.getElementById('cfg-unlock-btn');
const cfgLockBtn = document.getElementById('cfg-lock-btn');
const cfgForgetBtn = document.getElementById('cfg-forget-btn');
const cfgAuthMsg = document.getElementById('cfg-auth-msg');
const permSshLogs = document.getElementById('perm-ssh-logs');
const permRunCommand = document.getElementById('perm-run-command');
const permAnyPath = document.getElementById('perm-any-path');

let cfgState = {};
let modelsTimer = null;
let modelsSeq = 0;

const quickUnlockBtn = document.getElementById('quick-unlock');

function renderUnlockButton(state) {
    if (!quickUnlockBtn) return;
    state = state || {};
    const remaining = Math.max(0, Number(state.unlock_remaining_sec) || 0);
    const unlocked = !!state.unlocked && remaining > 0;
    quickUnlockBtn.classList.toggle('unlocked', unlocked);
    if (unlocked && state.unlock_permanent) {
        quickUnlockBtn.textContent = '🔓 已永久解锁';
    } else if (unlocked) {
        quickUnlockBtn.textContent = '🔓 已解锁 · 剩 ' + Math.ceil(remaining / 60) + ' 分钟';
    } else {
        quickUnlockBtn.textContent = '🔓 一键解锁';
    }
}

async function quickUnlock() {
    if (!quickUnlockBtn) return;
    quickUnlockBtn.disabled = true;
    try {
        const res = await fetch('/api/auth/unlock', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({}),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
        addNote(data.message || '已解锁');
        renderUnlockButton(data);
        renderAuthState(data);
        refreshStatus();
    } catch (err) {
        addNote('一键解锁失败：' + err.message + '。请打开 Settings → Permissions，输入一次 sudo 密码并勾选保存。');
    } finally {
        quickUnlockBtn.disabled = false;
    }
}

if (quickUnlockBtn) quickUnlockBtn.addEventListener('click', quickUnlock);

function showAuthMsg(msg, isError) {
    if (!msg) {
        cfgAuthMsg.textContent = '';
        cfgAuthMsg.classList.add('hidden');
        cfgAuthMsg.classList.remove('error');
        return;
    }
    cfgAuthMsg.textContent = msg;
    cfgAuthMsg.classList.remove('hidden');
    cfgAuthMsg.classList.toggle('error', !!isError);
}

function renderAuthState(cfg) {
    cfg = cfg || {};
    const remaining = Math.max(0, Number(cfg.unlock_remaining_sec) || 0);
    const unlocked = !!cfg.unlocked && remaining > 0;
    const permanent = !!cfg.unlock_permanent;
    if (unlocked) {
        const mins = Math.ceil(remaining / 60);
        cfgAuthBadge.textContent = permanent ? 'Unlocked · permanent' : 'Unlocked · ' + mins + ' min left';
        cfgAuthBadge.className = 'badge badge-api';
    } else {
        cfgAuthBadge.textContent = 'Locked';
        cfgAuthBadge.className = 'badge badge-local';
    }
    cfgSudoUser.value = cfg.sudo_user || 'root';
    const osUser = cfg.os_user || 'current user';
    if (cfg.has_sudo_password) {
        cfgSudoHint.textContent = 'Encrypted sudo password saved for ' + osUser + ' → ' + (cfg.sudo_user || 'root') + '. Leave password blank for one-click unlock.';
    } else {
        cfgSudoHint.textContent = 'No sudo password saved. Enter the sudo password of ' + osUser + '.';
    }
    cfgSudoPass.placeholder = cfg.has_sudo_password ? 'Leave blank to use saved password' : 'Sudo password for ' + osUser;
    cfgForgetBtn.classList.toggle('hidden', !cfg.has_sudo_password);
    cfgLockBtn.disabled = !unlocked;
    cfgUnlockBtn.textContent = unlocked ? 'Extend unlock' : 'Verify & unlock';
    cfgState = Object.assign({}, cfgState, {
        has_sudo_password: !!cfg.has_sudo_password,
        sudo_user: cfg.sudo_user || 'root',
        os_user: cfg.os_user || osUser,
        permissions: cfg.permissions || { ssh_logs: false, run_command: false, any_path: false },
        unlocked: unlocked,
        unlock_remaining_sec: remaining,
        unlock_minutes: cfg.unlock_minutes || 30,
        unlock_permanent: permanent,
        allow_commands: !!cfg.allow_commands,
        allow_any_path: !!cfg.allow_any_path,
        ssh_logs: !!cfg.ssh_logs,
    });
    renderUnlockButton(cfgState);
}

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
    cfgUnlockMinutes.value = cfg.unlock_minutes || 30;
    cfgPermanent.checked = !!cfg.unlock_permanent;
    cfgSudoPass.value = '';
    cfgSudoPass.type = 'password';
    cfgSudoShow.textContent = 'Show';
    cfgSudoRemember.checked = true;
    const perms = cfg.permissions || {};
    permSshLogs.checked = !!perms.ssh_logs;
    permRunCommand.checked = !!perms.run_command;
    permAnyPath.checked = !!perms.any_path;
    showAuthMsg('');
    renderAuthState(cfg);
    setModelsStatus(cfg.base_url ? 'Loading models...' : 'Enter a base URL to load available models.', false);
}

async function refreshAuthStatus() {
    if (settingsModal.classList.contains('hidden')) return;
    try {
        const res = await fetch('/api/config');
        if (!res.ok) return;
        const cfg = await res.json();
        renderAuthState(cfg);
    } catch (err) { /* ignore */ }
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

cfgSudoShow.addEventListener('click', () => {
    const hidden = cfgSudoPass.type === 'password';
    cfgSudoPass.type = hidden ? 'text' : 'password';
    cfgSudoShow.textContent = hidden ? 'Hide' : 'Show';
});

async function unlockPermissions() {
    showAuthMsg('');
    const password = cfgSudoPass.value;
    const sudoUser = cfgSudoUser.value.trim() || 'root';
    let minutes = parseInt(cfgUnlockMinutes.value, 10);
    if (!minutes || minutes < 1) minutes = 30;
    minutes = Math.max(1, Math.min(1440, minutes));
    if (!password && !cfgState.has_sudo_password) {
        showAuthMsg('Enter the sudo password for ' + (cfgState.os_user || 'the current user') + ' first.', true);
        return;
    }
    cfgUnlockBtn.disabled = true;
    cfgUnlockBtn.textContent = 'Verifying...';
    try {
        const res = await fetch('/api/auth/unlock', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                password: password,
                sudo_user: sudoUser,
                minutes: minutes,
                remember: cfgSudoRemember.checked,
                permanent: cfgPermanent.checked,
                permissions: {
                    ssh_logs: permSshLogs.checked,
                    run_command: permRunCommand.checked,
                    any_path: permAnyPath.checked,
                },
            }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
        cfgSudoPass.value = '';
        renderAuthState(data);
        showAuthMsg(data.message || 'Unlocked');
        refreshStatus();
    } catch (err) {
        showAuthMsg('Unlock failed: ' + err.message, true);
    } finally {
        cfgUnlockBtn.disabled = false;
        if (!cfgState.unlocked) cfgUnlockBtn.textContent = 'Verify & unlock';
        else renderAuthState(cfgState);
    }
}

cfgUnlockBtn.addEventListener('click', unlockPermissions);

cfgLockBtn.addEventListener('click', async () => {
    showAuthMsg('');
    try {
        const res = await fetch('/api/auth/lock', { method: 'POST' });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
        cfgSudoPass.value = '';
        renderAuthState(data);
        showAuthMsg('Locked. Sudo-gated permissions are now disabled.');
        refreshStatus();
    } catch (err) {
        showAuthMsg('Lock failed: ' + err.message, true);
    }
});

cfgForgetBtn.addEventListener('click', async () => {
    if (!window.confirm('Forget the saved encrypted sudo password and lock privileged permissions?')) return;
    showAuthMsg('');
    try {
        const res = await fetch('/api/auth/forget', { method: 'POST' });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
        renderAuthState(data);
        showAuthMsg(data.message || 'Saved password removed');
        refreshStatus();
    } catch (err) {
        showAuthMsg('Failed to forget password: ' + err.message, true);
    }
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
        unlock_minutes: Math.max(1, Math.min(1440, parseInt(cfgUnlockMinutes.value, 10) || 30)),
        unlock_permanent: cfgPermanent.checked,
        permissions: {
            ssh_logs: permSshLogs.checked,
            run_command: permRunCommand.checked,
            any_path: permAnyPath.checked,
        },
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
        if (data.message) addNote(data.message);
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
const historyView = document.getElementById('history-view');
const tracesView = document.getElementById('traces-view');
const viewTabs = document.querySelectorAll('.view-tab');
const skillsListEl = document.getElementById('skills-list');
const skillsSearch = document.getElementById('skills-search');
const skillsRefresh = document.getElementById('skills-refresh');
const skillsNew = document.getElementById('skills-new');
const skillsManagedHint = document.getElementById('skills-managed-hint');
const toolsCatalogEl = document.getElementById('tools-catalog');
const toolsCountEl = document.getElementById('tools-count');
const skillModal = document.getElementById('skill-modal');
const skillModalTitle = document.getElementById('skill-modal-title');
const skillModalClose = document.getElementById('skill-modal-close');
const skillView = document.getElementById('skill-view');
const skillViewMeta = document.getElementById('skill-view-meta');
const skillViewExtra = document.getElementById('skill-view-extra');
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
const historyFilter = document.getElementById('history-filter');
const historySearch = document.getElementById('history-search');
const historyRefresh = document.getElementById('history-refresh');
const historyClear = document.getElementById('history-clear');
const historyListEl = document.getElementById('history-list');
const historyCountEl = document.getElementById('history-count');

let allSkills = [];
let allToolsCatalog = [];
let skillEditId = null;
let skillSlugTouched = false;

function formatBytes(size) {
    if (size == null) return '';
    if (size < 1024) return size + ' B';
    if (size < 1024 * 1024) return (size / 1024).toFixed(1) + ' KB';
    return (size / (1024 * 1024)).toFixed(2) + ' MB';
}

function switchView(name) {
    viewTabs.forEach((tab) => tab.classList.toggle('active', tab.dataset.view === name));
    chatView.classList.toggle('hidden', name !== 'chat');
    skillsView.classList.toggle('hidden', name !== 'skills');
    historyView.classList.toggle('hidden', name !== 'history');
    tracesView.classList.toggle('hidden', name !== 'traces');
    if (name === 'skills') loadSkills();
    if (name === 'history') loadHistory();
    if (name === 'traces') loadTraces();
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
        allToolsCatalog = data.tools_catalog || [];
        skillsManagedHint.textContent = 'Managed directory (editable): ' + (data.managed_dir || '');
        renderToolsCatalog();
        renderSkills();
    } catch (err) {
        skillsListEl.innerHTML = '<div class="skills-empty error">Failed to load skills: ' + escapeHtml(err.message) + '</div>';
    }
}

function renderToolsCatalog() {
    if (!toolsCatalogEl) return;
    toolsCountEl.textContent = String(allToolsCatalog.length);
    if (!allToolsCatalog.length) {
        toolsCatalogEl.innerHTML = '<div class="skills-empty">No tools reported by the backend.</div>';
        return;
    }
    toolsCatalogEl.innerHTML = '';
    allToolsCatalog.forEach((tool) => {
        const card = document.createElement('div');
        card.className = 'tool-card tool-' + (tool.status || 'active');
        const badgeClass = tool.status === 'active' ? 'on' : (tool.status === 'locked' ? 'off' : 'readonly');
        const badgeText = tool.status === 'active' ? 'Active' : (tool.status === 'locked' ? 'Locked' : 'Restricted');
        const perm = tool.required_permission
            ? '<span class="tool-gate">requires <code>' + escapeHtml(tool.required_permission) + '</code></span>'
            : '<span class="tool-gate none">no permission gate</span>';
        card.innerHTML =
            '<div class="tool-card-head"><code class="tool-name">' + escapeHtml(tool.name) + '</code>' +
            '<span class="skill-badge ' + badgeClass + '">' + badgeText + '</span></div>' +
            '<div class="tool-card-label">' + escapeHtml(tool.group || '') + (tool.label ? ' · ' + escapeHtml(tool.label) : '') + '</div>' +
            '<p class="tool-card-desc">' + escapeHtml(tool.description || '') + '</p>' +
            '<div class="tool-card-foot">' + perm + (tool.reason ? '<span class="tool-reason">' + escapeHtml(tool.reason) + '</span>' : '') + '</div>';
        toolsCatalogEl.appendChild(card);
    });
}

function renderSkills() {
    const q = skillsSearch.value.trim().toLowerCase();
    const filtered = allSkills.filter((s) =>
        !q ||
        s.name.toLowerCase().includes(q) ||
        s.description.toLowerCase().includes(q) ||
        s.slug.toLowerCase().includes(q) ||
        (s.tools || []).some((t) => t.toLowerCase().includes(q)) ||
        (s.files || []).some((f) => f.relative.toLowerCase().includes(q))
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
        const toolChips = (skill.tools || [])
            .map((n) => '<code class="tool-chip-inline">' + escapeHtml(n) + '</code>')
            .join('');
        const filesCount = (skill.files || []).length;
        card.innerHTML =
            '<div class="skill-card-head"><h3>' + escapeHtml(skill.name) + '</h3><div class="skill-badges">' + badges + '</div></div>' +
            '<p class="skill-card-desc">' + escapeHtml(skill.description || '(no description)') + '</p>' +
            '<div class="skill-card-tools">' +
                (toolChips || '<span class="skill-no-tools">no linked tools</span>') +
                '<span class="skill-files-count">' + filesCount + ' file' + (filesCount === 1 ? '' : 's') + '</span>' +
            '</div>' +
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

function renderSkillExtra(skill) {
    const catalogMap = {};
    allToolsCatalog.forEach((t) => { catalogMap[t.name] = t; });
    const tools = skill.tools || [];
    const files = skill.files || [];
    let html = '';
    html += '<div class="skill-extra-block"><div class="skill-extra-title">Related agent tools (' + tools.length + ')</div>';
    if (tools.length) {
        html += '<div class="tool-chip-list">' + tools.map((name) => {
            const t = catalogMap[name];
            const status = t ? t.status : 'unknown';
            return '<span class="tool-chip ' + escapeHtml(status) + '" title="' + escapeHtml(t ? t.description : '') + '">' +
                '<code>' + escapeHtml(name) + '</code><em>' + escapeHtml(t ? status : 'unknown') + '</em></span>';
        }).join('') + '</div>';
    } else {
        html += '<div class="skill-extra-empty">No SWeb tool names detected in this skill. It may contain instructions or scripts only.</div>';
    }
    html += '</div><div class="skill-extra-block"><div class="skill-extra-title">Bundled files (' + files.length + ')</div>';
    if (files.length) {
        html += '<div class="skill-files">' + files.map((f) =>
            '<div class="skill-file-row"><span class="skill-file-kind">' + escapeHtml(f.kind || 'file') + '</span>' +
            '<code title="' + escapeHtml(f.path || '') + '">' + escapeHtml(f.relative || f.path || '') + '</code>' +
            '<span class="skill-file-size">' + escapeHtml(formatBytes(f.size)) + '</span></div>'
        ).join('') + '</div>';
    } else {
        html += '<div class="skill-extra-empty">No bundled scripts or reference files.</div>';
    }
    html += '</div>';
    return html;
}

async function viewSkill(id) {
    try {
        const skill = await fetchSkillDetail(id);
        skillModalTitle.textContent = skill.name;
        skillViewMeta.innerHTML =
            '<div class="skill-badges">' +
                '<span class="skill-badge ' + (skill.enabled ? 'on' : 'off') + '">' + (skill.enabled ? 'Enabled' : 'Disabled') + '</span>' +
                '<span class="skill-badge source">' + escapeHtml(skill.source) + '</span>' +
                (skill.editable ? '<span class="skill-badge on">editable</span>' : '<span class="skill-badge readonly">read-only</span>') +
            '</div>' +
            '<p class="skill-view-desc">' + escapeHtml(skill.description || '(no description)') + '</p>' +
            '<div class="skill-meta-grid">' +
                '<span>Slug</span><code>' + escapeHtml(skill.slug || '') + '</code>' +
                '<span>Size</span><span>' + escapeHtml(formatBytes(skill.size)) + '</span>' +
                '<span>Updated</span><span>' + escapeHtml(skill.updated_at || '') + '</span>' +
                '<span>Path</span><span class="skill-meta-path">' + escapeHtml(skill.path) + '</span>' +
            '</div>';
        skillViewExtra.innerHTML = renderSkillExtra(skill);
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

// ---- Trajectory / tool-use trace page ----
const tracesListEl = document.getElementById('traces-list');
const traceDetailEl = document.getElementById('trace-detail');
const tracesRefresh = document.getElementById('traces-refresh');
const tracesClear = document.getElementById('traces-clear');

let traceItems = [];
let currentTraceId = null;

function prettyJson(value) {
    if (typeof value === 'string') {
        try {
            return JSON.stringify(JSON.parse(value), null, 2);
        } catch (err) {
            return value;
        }
    }
    try {
        return JSON.stringify(value, null, 2);
    } catch (err) {
        return String(value);
    }
}

function shortText(text, max) {
    text = String(text || '').replace(/\s+/g, ' ').trim();
    return text.length > max ? text.slice(0, max) + '…' : text;
}

function renderTraceList() {
    if (!traceItems.length) {
        tracesListEl.innerHTML = '<div class="skills-empty">No trajectories yet. Send a chat message first.</div>';
        return;
    }
    tracesListEl.innerHTML = '';
    traceItems.forEach((t) => {
        const item = document.createElement('button');
        item.type = 'button';
        item.className = 'trace-item' + (t.id === currentTraceId ? ' active' : '');
        item.dataset.id = t.id;
        const tools = (t.tools_used || []).map((n) => '<span class="skill-badge source">' + escapeHtml(n) + '</span>').join('');
        const time = (t.started_at || '').split(' ').pop();
        item.innerHTML =
            '<div class="trace-item-top"><span class="trace-item-msg">' + escapeHtml(shortText(t.user_message, 80)) + '</span>' +
            '<span class="trace-item-time">' + escapeHtml(time) + '</span></div>' +
            '<div class="trace-item-meta">#' + escapeHtml(t.id) + ' · ' + escapeHtml(t.mode || '') +
            (t.model ? ' · ' + escapeHtml(t.model) : '') +
            ' · ' + (t.duration_ms != null ? escapeHtml(String(t.duration_ms)) + ' ms' : '') +
            ' · ' + (t.llm_rounds || 0) + ' LLM · ' + (t.tool_call_count || 0) + ' tool</div>' +
            '<div class="trace-item-tools">' + (tools || '<span class="trace-item-none">no tools</span>') + '</div>';
        tracesListEl.appendChild(item);
    });
}

async function loadTraces() {
    try {
        const res = await fetch('/api/traces');
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
        traceItems = data.traces || [];
        renderTraceList();
        if (traceItems.length) {
            const stillThere = traceItems.some((t) => t.id === currentTraceId);
            if (!stillThere) openTrace(traceItems[0].id);
        } else {
            currentTraceId = null;
            traceDetailEl.innerHTML = '<div class="skills-empty">Select a run to inspect its trajectory.</div>';
        }
    } catch (err) {
        tracesListEl.innerHTML = '<div class="skills-empty error">Failed to load trajectories: ' + escapeHtml(err.message) + '</div>';
    }
}

function renderTraceStep(step, idx) {
    const type = step.type || 'step';
    const headParts = ['<span class="trace-step-idx">' + (idx + 1) + '</span>'];
    let body = '';
    let cls = 'trace-step';
    if (type === 'llm') {
        cls += ' llm';
        headParts.push('<span class="trace-step-title">LLM call · round ' + escapeHtml(step.round) +
            '</span><span class="trace-step-meta">' + escapeHtml(step.duration_ms != null ? step.duration_ms + ' ms' : '') +
            ' · messages ' + escapeHtml(step.messages_count) + '</span>');
        const offered = (step.tools_offered || []).map((n) => '<span class="skill-badge source">' + escapeHtml(n) + '</span>').join(' ');
        body = (step.note ? '<div class="trace-note">' + escapeHtml(step.note) + '</div>' : '') +
            '<div class="trace-kv"><span>Tools offered</span><div class="trace-kv-val">' + (offered || '—') + '</div></div>';
    } else if (type === 'assistant') {
        cls += ' assistant';
        const calls = step.tool_calls || [];
        headParts.push('<span class="trace-step-title">Assistant → ' + calls.length + ' tool call' + (calls.length === 1 ? '' : 's') + '</span>');
        const callList = calls.map((c) => '<div class="trace-call"><code>' + escapeHtml(c.name) + '</code>(<span class="trace-args-inline">' +
            escapeHtml(shortText(c.arguments, 160)) + '</span>)</div>').join('');
        body = (step.content ? '<div class="trace-text">' + escapeHtml(step.content) + '</div>' : '') +
            callList +
            (step.reasoning ? '<details class="trace-details"><summary>Reasoning</summary><pre>' + escapeHtml(step.reasoning) + '</pre></details>' : '');
    } else if (type === 'tool') {
        cls += ' tool ' + (step.status === 'error' ? 'error' : 'ok');
        headParts.push('<span class="trace-step-title">Tool: ' + escapeHtml(step.name) + '</span>' +
            '<span class="trace-step-meta">' + escapeHtml(step.duration_ms != null ? step.duration_ms + ' ms' : '') +
            ' · ' + escapeHtml(step.status || '') + '</span>');
        const argsText = prettyJson(step.arguments != null ? step.arguments : step.raw_arguments);
        const res = step.result || {};
        const resText = res.preview != null ? res.preview : prettyJson(res);
        body =
            '<details class="trace-details" open><summary>Arguments</summary><pre>' + escapeHtml(argsText) + '</pre></details>' +
            '<details class="trace-details" open><summary>Result' +
            (res.chars != null ? ' · ' + escapeHtml(String(res.chars)) + ' chars' + (res.truncated ? ' (truncated)' : '') : '') +
            '</summary><pre>' + escapeHtml(resText) + '</pre></details>';
    } else if (type === 'final') {
        cls += ' final';
        headParts.push('<span class="trace-step-title">Final answer</span>');
        body = '<div class="trace-text">' + escapeHtml(step.content || '') + '</div>';
    } else if (type === 'local') {
        cls += ' local';
        headParts.push('<span class="trace-step-title">Local mode reply</span>');
        const used = (step.tools_used || []).join(', ');
        body = '<div class="trace-text">' + escapeHtml(step.content || '') + '</div>' +
            (used ? '<div class="trace-note">Builtin: ' + escapeHtml(used) + '</div>' : '');
    } else if (type === 'error') {
        cls += ' error';
        headParts.push('<span class="trace-step-title">Error</span>');
        body = '<div class="trace-text error-text">' + escapeHtml(step.message || '') + '</div>';
    } else {
        headParts.push('<span class="trace-step-title">' + escapeHtml(type) + '</span>');
        body = '<pre>' + escapeHtml(prettyJson(step)) + '</pre>';
    }
    return '<div class="' + cls + '"><div class="trace-step-head">' + headParts.join('') + '</div>' +
        '<div class="trace-step-body">' + body + '</div></div>';
}

function renderTraceDetail(trace) {
    const badges =
        '<span class="skill-badge source">' + escapeHtml(trace.mode || '') + '</span>' +
        (trace.model ? '<span class="skill-badge on">' + escapeHtml(trace.model) + '</span>' : '') +
        (trace.error ? '<span class="skill-badge off">error</span>' : '');
    const stepsHtml = (trace.steps || []).map(renderTraceStep).join('');
    // renderTraceStep receives (step, idx) because map passes index as 2nd argument
    traceDetailEl.innerHTML =
        '<div class="trace-head-card">' +
            '<div class="trace-head-top"><span class="trace-id">#' + escapeHtml(trace.id) + '</span>' + badges +
            '<span class="trace-head-meta">' + escapeHtml(trace.started_at || '') + ' · ' +
            escapeHtml(trace.duration_ms != null ? String(trace.duration_ms) + ' ms' : '') + '</span></div>' +
            '<div class="trace-user"><span class="trace-label">User</span>' + escapeHtml(trace.user_message || '') + '</div>' +
            '<div class="trace-kv"><span>Tools used</span><div class="trace-kv-val">' +
                ((trace.tools_used || []).map((n) => '<span class="skill-badge source">' + escapeHtml(n) + '</span>').join(' ') || '—') +
            '</div></div>' +
        '</div>' +
        '<div class="trace-timeline">' + (stepsHtml || '<div class="skills-empty">No steps recorded.</div>') + '</div>' +
        (trace.system_prompt
            ? '<details class="trace-details trace-system"><summary>System prompt</summary><pre>' + escapeHtml(trace.system_prompt) + '</pre></details>'
            : '');
}

async function openTrace(id) {
    currentTraceId = id;
    renderTraceList();
    traceDetailEl.innerHTML = '<div class="skills-empty">Loading trajectory…</div>';
    try {
        const res = await fetch('/api/traces/' + encodeURIComponent(id));
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
        renderTraceDetail(data);
    } catch (err) {
        traceDetailEl.innerHTML = '<div class="skills-empty error">Failed to load trajectory: ' + escapeHtml(err.message) + '</div>';
    }
}

tracesListEl.addEventListener('click', (e) => {
    const item = e.target.closest('.trace-item');
    if (item) openTrace(item.dataset.id);
});
tracesRefresh.addEventListener('click', loadTraces);
tracesClear.addEventListener('click', async () => {
    if (!window.confirm('Clear all stored trajectories?')) return;
    try {
        await fetch('/api/traces', { method: 'DELETE' });
        currentTraceId = null;
        await loadTraces();
    } catch (err) {
        window.alert('Failed to clear trajectories: ' + err.message);
    }
});

// ---- Persistent Activity History page ----
let historySearchTimer = null;

const HISTORY_CAT_LABELS = {
    chat: 'CHAT',
    tool: 'TOOL',
    auth: 'AUTH',
    skill: 'SKILL',
    settings: 'SETTINGS',
    config: 'CONFIG',
};

async function loadHistory() {
    historyListEl.innerHTML = '<div class="skills-empty">Loading history...</div>';
    const params = new URLSearchParams({ limit: '500' });
    if (historyFilter.value && historyFilter.value !== 'all') params.set('category', historyFilter.value);
    const q = historySearch.value.trim();
    if (q) params.set('q', q);
    try {
        const res = await fetch('/api/history?' + params.toString());
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
        renderHistory(data.entries || [], data.count || 0, data.history_file || '');
    } catch (err) {
        historyListEl.innerHTML = '<div class="skills-empty error">Failed to load history: ' + escapeHtml(err.message) + '</div>';
    }
}

function renderHistory(entries, count, file) {
    historyCountEl.textContent = count + ' event' + (count === 1 ? '' : 's') + (file ? ' · stored in ' + file : '');
    historyListEl.innerHTML = '';
    if (!entries.length) {
        historyListEl.innerHTML = '<div class="skills-empty">No history entries match the current filter.</div>';
        return;
    }
    entries.forEach((entry) => {
        const cat = entry.category || 'event';
        const sev = entry.severity === 'error' ? ' error' : '';
        const meta = entry.meta || {};
        const bits = [];
        if (meta.model) bits.push('model ' + meta.model);
        if (meta.mode) bits.push(meta.mode);
        if (meta.duration_ms != null) bits.push(meta.duration_ms + ' ms');
        if (Array.isArray(meta.tools_used) && meta.tools_used.length) bits.push('tools: ' + meta.tools_used.join(', '));
        if (meta.tool) bits.push('tool ' + meta.tool);
        if (meta.sudo_user) bits.push('sudo ' + meta.sudo_user);
        if (meta.arguments) bits.push('args ' + shortText(meta.arguments, 120));
        const item = document.createElement('div');
        item.className = 'history-item cat-' + escapeHtml(cat) + sev;
        item.innerHTML =
            '<span class="history-cat">' + escapeHtml(HISTORY_CAT_LABELS[cat] || cat.toUpperCase()) + '</span>' +
            '<div class="history-main">' +
                '<div class="history-top"><span class="history-title">' + escapeHtml(entry.title || '') + '</span>' +
                '<span class="history-ts">' + escapeHtml(entry.ts || '') + '</span></div>' +
                (entry.detail ? '<div class="history-detail">' + escapeHtml(entry.detail) + '</div>' : '') +
                '<div class="history-foot">' +
                    '<span class="history-meta">' + escapeHtml(bits.join(' · ')) + '</span>' +
                    (meta.trace_id
                        ? '<button type="button" class="trace-link-btn history-trace-btn" data-trace="' + escapeHtml(meta.trace_id) + '">View trajectory #' + escapeHtml(meta.trace_id) + '</button>'
                        : '') +
                '</div>' +
            '</div>';
        historyListEl.appendChild(item);
    });
}

historyListEl.addEventListener('click', (e) => {
    const btn = e.target.closest('button[data-trace]');
    if (!btn) return;
    switchView('traces');
    openTrace(btn.dataset.trace);
});
historyFilter.addEventListener('change', loadHistory);
historySearch.addEventListener('input', () => {
    clearTimeout(historySearchTimer);
    historySearchTimer = setTimeout(loadHistory, 300);
});
historyRefresh.addEventListener('click', loadHistory);
historyClear.addEventListener('click', async () => {
    if (!window.confirm('Clear all persisted activity history? This cannot be undone.')) return;
    try {
        const res = await fetch('/api/history', { method: 'DELETE' });
        if (!res.ok) throw new Error('HTTP ' + res.status);
        await loadHistory();
    } catch (err) {
        window.alert('Failed to clear history: ' + err.message);
    }
});

loadInfo();
setInterval(refreshStatus, 15000);
setInterval(refreshAuthStatus, 15000);
