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
        gpuBox.textContent = 'No NVIDIA GPU detected';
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

loadInfo();
setInterval(refreshStatus, 15000);
