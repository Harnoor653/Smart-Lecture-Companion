const socket = io();
let busy = false;
let chats = {};
let activeChatId = null;
let currentVideo = null;

// ===== CHAT MANAGEMENT =====

function generateId() { return "chat_" + Date.now(); }

function newChat() {
    const id  = generateId();
    chats[id] = { name: "New Chat " + (Object.keys(chats).length + 1), history: [], messages: [] };
    switchChat(id);
    renderChats();
}

function switchChat(id) {
    activeChatId = id;
    renderChats();
    renderMessages();
}

function deleteChat(id) {
    delete chats[id];
    const remaining = Object.keys(chats);
    if (activeChatId === id) {
        remaining.length > 0 ? switchChat(remaining[remaining.length - 1]) : (activeChatId = null, clearMessages());
    }
    renderChats();
}

function renameChat(id, firstMsg) {
    chats[id].name = firstMsg.length > 28 ? firstMsg.slice(0, 28) + "..." : firstMsg;
    renderChats();
}

function renderChats() {
    const list = document.getElementById("chats-list");
    const ids  = Object.keys(chats);
    if (!ids.length) { list.innerHTML = '<p class="muted">No chats yet</p>'; return; }
    list.innerHTML = [...ids].reverse().map(id => `
        <div class="chat-item ${id === activeChatId ? "active" : ""}" onclick="switchChat('${id}')">
            <span title="${chats[id].name}">${chats[id].name}</span>
            <button class="chat-del" onclick="event.stopPropagation();deleteChat('${id}')">🗑</button>
        </div>`).join("");
}

function renderMessages() {
    const msgs = document.getElementById("messages");
    if (!activeChatId || !chats[activeChatId].messages.length) { clearMessages(); return; }
    msgs.innerHTML = "";
    chats[activeChatId].messages.forEach(m => addMsgToDOM(m.role, m.text, m.confidence));
}

function clearMessages() {
    document.getElementById("messages").innerHTML = `
        <div class="welcome">
            <div style="font-size:48px">🎬</div>
            <h2>Welcome to VideoChat</h2>
            <p>Upload a video and ask me anything about it!</p>
        </div>`;
}


// ===== VIDEO PLAYER =====

function openVideo(filename, displayName) {
    if (currentVideo !== filename) {
        currentVideo = filename;
        document.getElementById("video-player").src = `/video/${filename}`;
    }
    document.getElementById("video-title").textContent = displayName;
    document.getElementById("video-panel").classList.remove("hidden");
}

function closeVideo() {
    document.getElementById("video-panel").classList.add("hidden");
    document.getElementById("video-player").src = "";
    currentVideo = null;
}

function seekVideo(seconds) {
    const player = document.getElementById("video-player");
    if (!currentVideo) { alert("Open a video first."); return; }
    document.getElementById("video-panel").classList.remove("hidden");
    player.currentTime = seconds;
    player.play();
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

function makeTimestampsClickable(html) {
    const lines = html.split('\n');
    let currentVideoTitle = null;

    const processedLines = lines.map(line => {
        // Detect video title line — ends with colon, not a bullet/list item
        const titleMatch = line.match(/^([^-\s*#`][^:\n]{2,}):\s*$/);
        if (titleMatch) {
            currentVideoTitle = titleMatch[1].trim();
        }

        // Replace timestamps in this line
        return line.replace(/\b(\d{1,2}:\d{2}(?::\d{2})?)\s*secs?\b/gi, (match, ts) => {
            const secs = parseTimestamp(ts);
            const vid  = currentVideoTitle || "";
            return `<span class="ts-link" onclick="seekToVideo('${encodeURIComponent(vid)}', ${secs})">${ts} secs</span>`;
        });
    });

    return processedLines.join('\n');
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


// ===== UPLOAD (multi-file, sequential) =====

document.getElementById("file-input").addEventListener("change", async e => {
    const files = Array.from(e.target.files);
    if (!files.length) return;
    if (busy) { alert("Already processing. Please wait."); return; }

    busy = true;
    document.querySelector(".upload-btn").disabled = true;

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

            // Wait for pipeline DONE/ERROR before uploading next file
            await new Promise((resolve, reject) => {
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
    document.querySelector(".upload-btn").disabled = false;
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


// ===== EXPORT =====

async function exportChat() {
    if (!activeChatId || !chats[activeChatId].messages.length) {
        alert("No messages to export.");
        return;
    }
    const chat = chats[activeChatId];
    const r    = await fetch("/export", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ messages: chat.messages, name: chat.name })
    });
    const blob = await r.blob();
    const url  = URL.createObjectURL(blob);
    const a    = document.createElement("a");
    a.href     = url;
    a.download = `${chat.name}.txt`;
    a.click();
    URL.revokeObjectURL(url);
}


// ===== CHAT =====

function handleKey(e) {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); }
}

async function send() {
    const input = document.getElementById("user-input");
    const q     = input.value.trim();
    if (!q || busy) return;
    if (!activeChatId) newChat();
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
            body: JSON.stringify({ query: q, history: chats[activeChatId].history })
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
        ? makeTimestampsClickable(marked.parse(text))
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

document.getElementById("user-input").addEventListener("input", function () {
    this.style.height = "auto";
    this.style.height = Math.min(this.scrollHeight, 150) + "px";
});

loadVideos();
newChat();
