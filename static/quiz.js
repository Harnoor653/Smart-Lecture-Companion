// ===== QUIZ STATE =====
let quizState = null; // { quiz_id, topic, questions: [{question, options}], answered: [bool], attempts: [n] }

function openQuizModal() {
    document.getElementById("quiz-overlay").classList.remove("hidden");
    renderQuizSetup();
}

function closeQuizModal() {
    document.getElementById("quiz-overlay").classList.add("hidden");
}

function renderQuizSetup() {
    document.getElementById("quiz-modal-title").textContent = "Take a Quiz";
    document.getElementById("quiz-modal-body").innerHTML = `
        <p class="quiz-hint-text">Enter a topic from an uploaded video to generate a quiz.</p>
        <input type="text" id="quiz-topic-input" class="quiz-topic-input" placeholder="e.g. Loops in Python" />
        <div class="quiz-num-row">
            <label for="quiz-num-questions">Questions:</label>
            <select id="quiz-num-questions">
                <option value="3">3</option>
                <option value="5" selected>5</option>
                <option value="8">8</option>
            </select>
        </div>
        <button class="quiz-primary-btn" onclick="startQuiz()">Generate Quiz</button>
        <div id="quiz-setup-error" class="quiz-error hidden"></div>
    `;
    document.getElementById("quiz-topic-input").focus();
}

async function startQuiz() {
    const topic = document.getElementById("quiz-topic-input").value.trim();
    const num   = parseInt(document.getElementById("quiz-num-questions").value, 10);
    const errEl = document.getElementById("quiz-setup-error");
    errEl.classList.add("hidden");

    if (!topic) {
        errEl.textContent = "Please enter a topic.";
        errEl.classList.remove("hidden");
        return;
    }

    document.getElementById("quiz-modal-body").innerHTML = `<div class="quiz-loading"><div class="spinner"></div><span>Generating quiz on "${escHtmlQ(topic)}"...</span></div>`;

    try {
        const r = await fetch("/quiz/start", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ topic, num_questions: num })
        });
        const d = await r.json();
        if (!r.ok) throw new Error(d.error || "Failed to generate quiz");

        quizState = {
            quiz_id: d.quiz_id,
            topic: d.topic,
            questions: d.questions,
            answered: new Array(d.questions.length).fill(false),
            attempts: new Array(d.questions.length).fill(0),
            score: 0
        };
        renderQuizQuestions();
    } catch (err) {
        renderQuizSetup();
        const errEl2 = document.getElementById("quiz-setup-error");
        errEl2.textContent = "Error: " + err.message;
        errEl2.classList.remove("hidden");
    }
}

function renderQuizQuestions() {
    document.getElementById("quiz-modal-title").textContent = `Quiz: ${quizState.topic}`;
    const body = document.getElementById("quiz-modal-body");
    body.innerHTML = `
        <div id="quiz-questions-list"></div>
        <div class="quiz-footer">
            <span id="quiz-score">Score: 0 / ${quizState.questions.length}</span>
            <button class="quiz-primary-btn" onclick="renderQuizSetup()">New Quiz</button>
        </div>
    `;
    const list = document.getElementById("quiz-questions-list");
    quizState.questions.forEach((q, i) => {
        const card = document.createElement("div");
        card.className = "quiz-question-card";
        card.id = `quiz-q-${i}`;
        card.innerHTML = `
            <p class="quiz-question-text">${i + 1}. ${escHtmlQ(q.question)}</p>
            <div class="quiz-options">
                ${Object.entries(q.options).map(([key, val]) => `
                    <button class="quiz-option-btn" id="quiz-opt-${i}-${key}" onclick="submitAnswer(${i}, '${key}')">
                        <strong>${key}.</strong> ${escHtmlQ(val)}
                    </button>
                `).join("")}
            </div>
            <div id="quiz-feedback-${i}" class="quiz-feedback"></div>
        `;
        list.appendChild(card);
    });
}

async function submitAnswer(qIndex, selectedOption) {
    if (quizState.answered[qIndex]) return; // already answered correctly, locked

    quizState.attempts[qIndex] += 1;
    const feedbackEl = document.getElementById(`quiz-feedback-${qIndex}`);
    const optBtns    = document.querySelectorAll(`#quiz-q-${qIndex} .quiz-option-btn`);

    try {
        const r = await fetch("/quiz/answer", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                quiz_id: quizState.quiz_id,
                question_index: qIndex,
                selected_option: selectedOption,
                attempt_number: quizState.attempts[qIndex]
            })
        });
        const d = await r.json();
        if (!r.ok) throw new Error(d.error || "Something went wrong");

        optBtns.forEach(b => b.classList.add("disabled-temp"));
        document.getElementById(`quiz-opt-${qIndex}-${selectedOption}`).classList.add(d.correct ? "opt-correct" : "opt-wrong");

        if (d.correct) {
            quizState.answered[qIndex] = true;
            quizState.score += 1;
            feedbackEl.innerHTML = `<span class="fb-correct">✓ ${escHtmlQ(d.message)}</span>`;
            optBtns.forEach(b => b.classList.add("locked"));
            document.getElementById("quiz-score").textContent = `Score: ${quizState.score} / ${quizState.questions.length}`;
        } else if (d.hint) {
            feedbackEl.innerHTML = `<span class="fb-hint">💡 Hint: ${escHtmlQ(d.hint)}</span> <span class="fb-attempts">(${d.attempts_left} hint${d.attempts_left === 1 ? "" : "s"} left)</span>`;
            // allow retry — re-enable buttons after short delay
            setTimeout(() => optBtns.forEach(b => b.classList.remove("disabled-temp")), 400);
        } else {
            // no hints left, correct answer revealed
            quizState.answered[qIndex] = true;
            feedbackEl.innerHTML = `<span class="fb-reveal">${escHtmlQ(d.message)}</span>`;
            optBtns.forEach(b => b.classList.add("locked"));
            const correctBtn = document.getElementById(`quiz-opt-${qIndex}-${d.correct_option}`);
            if (correctBtn) correctBtn.classList.add("opt-correct");
        }
    } catch (err) {
        feedbackEl.innerHTML = `<span class="fb-wrong">Error: ${escHtmlQ(err.message)}</span>`;
    }
}

function escHtmlQ(t) {
    return String(t).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}
