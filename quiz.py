import os, json
import vector_store
from pipeline import client, embed, ts

# In-memory store: quiz_id -> quiz data (correct answers + hints, never sent to client until needed)
_ACTIVE_QUIZZES = {}


def _get_context_for_topic(query, topn=8):
    """Reuse the same vector retrieval as answer_question to pull relevant chunks."""
    q_emb = embed([query])[0]
    rows = vector_store.search_chunks(q_emb, topn)

    context = "\n\n".join(
        f"[Video: {row.get('title', 'Video')} | {ts(row.get('start', 0))} - {ts(row.get('end', 0))}]\n{row['text']}"
        for row in rows
    )
    return context, rows


# ===== GENERATE QUIZ =====

def generate_quiz(topic, num_questions=5):
    """
    Generates a multiple-choice quiz from the video content related to `topic`.
    Each question includes 2 progressive hints, used only when the user answers wrong.
    Returns a quiz_id and the questions WITHOUT correct answers/hints (safe to send to client).
    """
    if vector_store.count() == 0:
        return {"error": "No videos processed yet. Please upload a video first."}

    context, _ = _get_context_for_topic(topic, topn=10)

    prompt = (
        "You are a an expert quiz generator for the given content.\n"
        f"Using ONLY the context below, generate exactly {num_questions} multiple-choice "
        f"questions about: {topic}\n\n"
        "CONTEXT:\n" + context +
        "\n\nReturn ONLY valid JSON (no markdown, no backticks) in this exact format:\n"
        "[\n"
        "  {\n"
        '    "question": "...",\n'
        '    "options": {"A": "...", "B": "...", "C": "...", "D": "..."},\n'
        '    "correct_option": "A",\n'
        '    "hints": ["gentle nudge without giving away the answer", "stronger hint, almost the answer"]\n'
        "  }\n"
        "]\n\n"
        "Rules:\n"
        "- Base every question strictly on the given context, never invent unrelated content\n"
        "- hints[0] should be a subtle nudge, hints[1] should almost reveal the answer\n"
        "- Do not repeat the correct answer inside the hints text directly"
    )

    raw = client.chat.completions.create(
        model="openai/gpt-oss-120b",
        messages=[{"role": "user", "content": prompt}],
        max_tokens=1500
    ).choices[0].message.content

    raw = raw.strip().strip("`")
    if raw.lower().startswith("json"):
        raw = raw[4:].strip()

    try:
        questions = json.loads(raw)
    except json.JSONDecodeError:
        return {"error": "Failed to generate quiz. Please try again."}

    quiz_id = f"quiz_{len(_ACTIVE_QUIZZES) + 1}_{topic[:20].replace(' ', '_')}"
    _ACTIVE_QUIZZES[quiz_id] = questions

    # strip correct answers + hints before sending to client
    safe_questions = [
        {"question": q["question"], "options": q["options"]}
        for q in questions
    ]

    return {"quiz_id": quiz_id, "topic": topic, "questions": safe_questions}


# ===== CHECK ANSWER =====

def check_answer(quiz_id, question_index, selected_option, attempt_number=1):
    """
    Checks the user's selected option for a given question.
    - Correct  -> reveals correctness, no hint needed.
    - Incorrect -> returns a progressive hint based on attempt_number (1st wrong -> hint 1, 2nd wrong -> hint 2).
    - After 2 wrong attempts, reveals the correct answer.
    """
    quiz = _ACTIVE_QUIZZES.get(quiz_id)
    if quiz is None:
        return {"error": "Quiz not found or expired."}
    if question_index < 0 or question_index >= len(quiz):
        return {"error": "Invalid question index."}

    q = quiz[question_index]
    correct = q["correct_option"]

    if selected_option == correct:
        return {"correct": True, "message": "Correct! Well done."}

    hints = q.get("hints", [])
    hint_idx = attempt_number - 1

    if hint_idx < len(hints):
        return {
            "correct": False,
            "hint": hints[hint_idx],
            "attempts_left": len(hints) - hint_idx
        }

    # no more hints left, reveal answer
    return {
        "correct": False,
        "hint": None,
        "correct_option": correct,
        "message": f"The correct answer was {correct}: {q['options'][correct]}"
    }
