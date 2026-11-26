const socket = io();
let busy = false;
let chats = {};
let activeChatId = null;
let currentVideo = null;

// ===== CHAT MANAGEMENT (stored in SQLite on the server) =====

function generateId() { return "chat_" + Date.now() + "_" + Math.random().toString(36).slice(2, 7); }

async function newChat() {
    const id = generateId();
    const name = "New Chat";
    const response = await fetch("/chats", {
        method: "POST", headers: {"Content-Type":"application/json"},
        body: JSON.stringify({id, name})
    });
    const data = await response.json();
    chats[data.id] = {name: data.name, history: [], messages: []};
    switchChat(data.id);
    renderChats();
}

function switchChat(id) {
    activeChatId = id;
    renderChats();
    renderMessages();
}

async function deleteChat(id) {
    await fetch(`/chats/${encodeURIComponent(id)}`, {method:"DELETE"});
    delete chats[id];
    const remaining = Object.keys(chats);
    if (activeChatId === id) {
        if (remaining.length) switchChat(remaining[remaining.length - 1]);
        else { activeChatId = null; clearMessages(); await newChat(); }
    }
    renderChats();
}

function renameChat(id, firstMsg) {
    chats[id].name = firstMsg.length > 28 ? firstMsg.slice(0, 28) + "..." : firstMsg;
    fetch("/chats", {method:"POST", headers:{"Content-Type":"application/json"},
        body:JSON.stringify({id, name:chats[id].name})});
    renderChats();
}

function renderChats() {
    const list = document.getElementById("chats-list");
    const ids = Object.keys(chats);
    if (!ids.length) { list.innerHTML = '<p class="muted">No chats yet</p>'; return; }
    list.innerHTML = [...ids].reverse().map(id => `
        <div class="chat-item ${id === activeChatId ? "active" : ""}" onclick="switchChat('${id}')">
            <span title="${escHtml(chats[id].name)}">${escHtml(chats[id].name)}</span>
            <button class="chat-del" onclick="event.stopPropagation();deleteChat('${id}')">🗑</button>
        </div>`).join("");
}

function renderMessages() {
    const msgs = document.getElementById("messages");
    if (!activeChatId || !chats[activeChatId] || !chats[activeChatId].messages.length) { clearMessages(); return; }
    msgs.innerHTML = "";
    chats[activeChatId].messages.forEach(m => addMsgToDOM(m.role, m.text, m.confidence));
}

function clearMessages() {
    document.getElementById("messages").innerHTML = `
        <div class="welcome"><div style="font-size:48px">📚</div>
        <h2>Smart Lecture Companion</h2>
        <p>Upload a video or PDF, then ask questions across your materials.</p></div>`;
}

async function loadChats() {
    const response = await fetch("/chats");
    const data = await response.json();
    chats = {};
    data.chats.forEach(c => chats[c.id] = {name:c.name, history:c.history, messages:c.messages});
    const ids = Object.keys(chats);
    if (ids.length) switchChat(ids[ids.length - 1]);
    else await newChat();
    renderChats();
}

// ===== VIDEO PLAYER =====

function openVideo(filename, displayName) {
    const player = document.getElementById("video-player");
    document.getElementById("video-title").textContent = displayName;
    document.getElementById("video-panel").classList.remove("hidden");
    if (currentVideo !== filename) {
        currentVideo = filename;
        const previousVolume = player.volume;
        const previousMuted = player.muted;
        player.src = `/video/${encodeURIComponent(filename)}`;
        player.load();
        player.volume = previousVolume;
        player.muted = previousMuted;
    }
}

function closeVideo() {
    const player = document.getElementById("video-player");
    player.pause();
    document.getElementById("video-panel").classList.add("hidden");
    player.removeAttribute("src");
    player.load();
    currentVideo = null;
}

async function seekVideo(seconds) {
    const player = document.getElementById("video-player");
    if (!currentVideo) { alert("Open a video first."); return; }
    document.getElementById("video-panel").classList.remove("hidden");
    if (player.readyState < 1) {
        await new Promise(resolve => {
            if (player.readyState >= 1) return resolve();
            player.addEventListener("loadedmetadata", resolve, { once: true });
            player.addEventListener("error", resolve, { once: true });
        });
    }
    player.currentTime = Math.max(0, Number(seconds) || 0);
    try { await player.play(); } catch (err) { console.warn("Playback needs a user click:", err); }
}

function parseTimestamp(ts) {
    const parts = ts.split(":").map(Number);
    return parts.length === 2 ? parts[0] * 60 + parts[1] : parts[0] * 3600 + parts[1] * 60 + parts[2];
}


// ===== TIMESTAMP CLICK → CORRECT VIDEO + SEEK =====

function cleanName(n) {
    return n.replace(/[\-_]/g, ' ')
            .replace(/\b(1080p|720p|480p|h264|h265|mp4|mkv|aac)\b/gi, '')
            .replace(/\.[^.]+$/, '')
            .replace(/\s+/g, ' ').trim().toLowerCase();
}

async function seekToVideo(encodedTitle, seconds) {
    const title = decodeURIComponent(encodedTitle);
    const { videos } = await fetch("/videos").then(r => r.json());

    const matched = videos.find(v =>
        cleanName(v).includes(cleanName(title)) ||
        cleanName(title).includes(cleanName(v))
    );

    if (!matched) {
        alert(`Could not find video for: "${title}"\nPlease open it manually from the sidebar.`);
        return;
    }

    if (currentVideo !== matched) {
        openVideo(matched, matched);
        await new Promise(r => setTimeout(r, 900));
    }

    seekVideo(seconds);
}

function makeTimestampsClickable(text) {
    const lines = text.split("\n");
    let currentVideoTitle = null;
    const processedLines = lines.map(line => {
        const titleMatch = line.match(/^\s*(?:[-*]\s*)?\*\*Video:\s*(.+?)\*\*\s*$/i)
            || line.match(/^\s*Video:\s*(.+?)\s*$/i);
        if (titleMatch) currentVideoTitle = titleMatch[1].trim();
        return line.replace(/\b(\d{1,2}:\d{2}(?::\d{2})?)\s*secs?\b/gi, (match, ts) => {
            const secs = parseTimestamp(ts);
            const vid = currentVideoTitle || "";
            return `<span class="ts-link" role="button" tabindex="0" onclick="seekToVideo('${encodeURIComponent(vid)}', ${secs})" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();seekToVideo('${encodeURIComponent(vid)}', ${secs})}">${ts} secs</span>`;
        });
    });
    return processedLines.join("\n");
}

// ===== CONFIDENCE BAR =====

function confidenceHtml(score) {
    const cls   = score >= 70 ? "conf-high" : score >= 40 ? "conf-mid" : "conf-low";
    const label = score >= 70 ? "High" : score >= 40 ? "Medium" : "Low";
    return `<div class="confidence">
        <div class="confidence-bar"><div class="confidence-fill ${cls}" style="width:${score}%"></div></div>
        <span>${label} confidence (${score}%)</span>
    </div>`;
}


// ===== SOCKET PROGRESS =====

socket.on("progress", ({ message }) => {
    const banner = document.getElementById("progress-banner");
    const msg    = document.getElementById("progress-msg");
    if (message === "DONE") {
        msg.textContent = "✓ Ready! You can now ask questions.";
        setTimeout(() => { banner.classList.add("hidden"); resetBanner(); }, 2000);
    } else if (message.startsWith("ERROR:")) {
        banner.style.cssText = "background:#2a1515;border-color:#6f2a2a;color:#fa8a8a";
        document.querySelector(".spinner").style.display = "none";
        msg.textContent = message;
        setTimeout(() => { banner.classList.add("hidden"); resetBanner(); }, 4000);
    } else {
        banner.classList.remove("hidden");
        msg.textContent = message;
    }
});

function resetBanner() {
    document.getElementById("progress-banner").style.cssText = "";
    document.querySelector(".spinner").style.display = "";
}

// Waits for the next pipeline DONE/ERROR progress event. Used by both the video
// and PDF upload flows instead of each duplicating its own listener.
function waitForPipeline() {
    return new Promise((resolve, reject) => {
        const handler = ({ message }) => {
            if (message === "DONE") {
                socket.off("progress", handler);
                resolve();
            } else if (message.startsWith("ERROR:")) {
                socket.off("progress", handler);
                reject(new Error(message));
            }
        };
        socket.on("progress", handler);
    });
}


// ===== CHATGPT-STYLE ATTACHMENT MENU =====
function toggleAttachMenu() {
    document.getElementById("attach-menu").classList.toggle("hidden");
}
function chooseUpload(inputId) {
    document.getElementById("attach-menu").classList.add("hidden");
    document.getElementById(inputId).click();
}
document.addEventListener("click", event => {
    const wrap = document.querySelector(".attach-wrap");
    if (wrap && !wrap.contains(event.target)) document.getElementById("attach-menu").classList.add("hidden");
});

// ===== UPLOAD (multi-file, sequential) =====

document.getElementById("file-input").addEventListener("change", async e => {
    const files = Array.from(e.target.files);
    if (!files.length) return;
    if (busy) { alert("Already processing. Please wait."); return; }

    busy = true;
    document.getElementById("attach-btn").disabled = true;

    for (let i = 0; i < files.length; i++) {
        const file = files[i];
        const banner = document.getElementById("progress-banner");
        resetBanner();
        banner.classList.remove("hidden");
        document.getElementById("progress-msg").textContent =
            `Uploading ${file.name} (${i + 1}/${files.length})...`;

        const fd = new FormData();
        fd.append("video", file);

        try {
            const r = await fetch("/upload", { method: "POST", body: fd });
            const d = await r.json();
            if (!r.ok) throw new Error(d.error);
            document.getElementById("progress-msg").textContent =
                `Processing ${file.name}... (${i + 1}/${files.length})`;

            await waitForPipeline(); // wait for DONE/ERROR before uploading next file

        } catch (err) {
            const banner = document.getElementById("progress-banner");
            banner.style.cssText = "background:#2a1515;border-color:#6f2a2a;color:#fa8a8a";
            document.querySelector(".spinner").style.display = "none";
            document.getElementById("progress-msg").textContent = `Error: ${err.message}`;
            await new Promise(r => setTimeout(r, 3000));
            banner.classList.add("hidden");
            resetBanner();
        }
    }

    busy = false;
    document.getElementById("attach-btn").disabled = false;
    loadVideos();
    e.target.value = "";
});


// ===== VIDEOS LIST =====

async function loadVideos() {
    const { videos } = await fetch("/videos").then(r => r.json());
    const list = document.getElementById("videos-list");
    list.innerHTML = videos.length ? videos.map(v => `
        <div class="video-item">
            <span title="${v}" onclick="openVideo('${v}','${v}')">${v.length > 20 ? v.slice(0, 20) + "..." : v}</span>
            <button class="del-btn" onclick="deleteVideo('${v}')" title="Delete">🗑</button>
        </div>`).join("") : '<p class="muted">No videos yet</p>';
}

async function deleteVideo(name) {
    if (!confirm(`Delete "${name}"?`)) return;
    await fetch("/delete", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ filename: name }) });
    if (currentVideo === name) closeVideo();
    loadVideos();
}


// ===== CHAT =====

function handleKey(e) {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); }
}

async function send() {
    const input = document.getElementById("user-input");
    const q     = input.value.trim();
    if (!q || busy) return;
    if (!activeChatId) await newChat();
    busy = true;
    input.value = "";
    input.style.height = "auto";
    document.getElementById("send-btn").disabled = true;
    document.querySelector(".welcome")?.remove();
    if (chats[activeChatId].messages.length === 0) renameChat(activeChatId, q);
    chats[activeChatId].history.push({ role: "user", content: q });
    chats[activeChatId].messages.push({ role: "user", text: q });
    addMsgToDOM("user", q);
    const tid = addThinking();
    try {
        const r = await fetch("/chat", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ query: q, chat_id: activeChatId })
        });
        const d = await r.json();
        removeEl(tid);
        const reply = r.ok ? d.response : `Error: ${d.error}`;
        const conf  = r.ok ? d.confidence : null;
        chats[activeChatId].history.push({ role: "assistant", content: reply });
        chats[activeChatId].messages.push({ role: "assistant", text: reply, confidence: conf });
        addMsgToDOM("assistant", reply, conf);
    } catch (err) {
        removeEl(tid);
        addMsgToDOM("assistant", `Error: ${err.message}`);
    }
    busy = false;
    document.getElementById("send-btn").disabled = false;
    input.focus();
}

function addMsgToDOM(role, text, confidence = null) {
    const msgs = document.getElementById("messages");
    const div  = document.createElement("div");
    div.className = `message ${role}`;
    let contentHtml = role === "assistant"
        ? marked.parse(makeTimestampsClickable(text))
        : escHtml(text);
    if (role === "assistant" && confidence !== null) {
        contentHtml += confidenceHtml(confidence);
    }
    div.innerHTML = `<div class="avatar">${role === "user" ? "👤" : "🤖"}</div><div class="content">${contentHtml}</div>`;
    msgs.appendChild(div);
    msgs.scrollTop = msgs.scrollHeight;
}

function addThinking() {
    const msgs = document.getElementById("messages");
    const id   = "t" + Date.now();
    const div  = document.createElement("div");
    div.className = "message assistant";
    div.id = id;
    div.innerHTML = `<div class="avatar">🤖</div><div class="content"><div class="thinking"><span></span><span></span><span></span></div></div>`;
    msgs.appendChild(div);
    msgs.scrollTop = msgs.scrollHeight;
    return id;
}

function removeEl(id) { document.getElementById(id)?.remove(); }

function escHtml(t) {
    return t.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/\n/g, "<br>");
}

// ===== EXPORT CHAT AS PDF =====

async function exportChat() {
    if (!activeChatId || !chats[activeChatId] || !chats[activeChatId].messages.length) {
        alert("No messages to export yet.");
        return;
    }
    try {
        const r = await fetch("/export", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ chat_id: activeChatId })
        });
        if (!r.ok) {
            const d = await r.json().catch(() => ({}));
            throw new Error(d.error || "Export failed");
        }
        const blob = await r.blob();
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = `${chats[activeChatId].name || "chat"}.pdf`;
        a.click();
        URL.revokeObjectURL(url);
    } catch (err) {
        alert("Export failed: " + err.message);
    }
}

document.getElementById("user-input").addEventListener("input", function () {
    this.style.height = "auto";
    this.style.height = Math.min(this.scrollHeight, 150) + "px";
});

async function loadPDFs() {
    const {pdfs} = await fetch("/pdfs").then(r => r.json());
    const list = document.getElementById("pdfs-list");
    list.innerHTML = pdfs.length ? pdfs.map(name => `
        <div class="video-item"><a href="/pdf/${encodeURIComponent(name)}" target="_blank" title="${escHtml(name)}">${escHtml(name.length > 22 ? name.slice(0,22)+"..." : name)}</a>
        <button class="del-btn" onclick="deletePDF('${encodeURIComponent(name)}')" title="Delete">🗑</button></div>`).join("") : '<p class="muted">No PDFs yet</p>';
}

async function deletePDF(encodedName) {
    const name = decodeURIComponent(encodedName);
    if (!confirm(`Delete "${name}"?`)) return;
    await fetch("/delete-pdf", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({filename:name})});
    loadPDFs();
}

document.getElementById("pdf-input").addEventListener("change", async e => {
    const files = Array.from(e.target.files);
    for (const file of files) {
        const fd = new FormData(); fd.append("pdf", file);
        const banner = document.getElementById("progress-banner");
        banner.classList.remove("hidden");
        document.getElementById("progress-msg").textContent = `Uploading ${file.name}...`;
        try {
            const r = await fetch("/upload-pdf", {method:"POST", body:fd});
            const d = await r.json();
            if (!r.ok) throw new Error(d.error || "Upload failed");
            await waitForPipeline();
        } catch(err) { alert(err.message); }
    }
    document.getElementById("progress-banner").classList.add("hidden");
    loadPDFs(); e.target.value = "";
});

loadVideos();
loadPDFs();
loadChats();
