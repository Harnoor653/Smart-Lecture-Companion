from flask import Flask, render_template, request, jsonify, Response, send_file
from flask_socketio import SocketIO
from werkzeug.utils import secure_filename
from fpdf import FPDF
import threading, os, sqlite3, uuid
from pipeline import run_full_pipeline, answer_question, get_processed_videos, delete_video, process_pdf, get_processed_pdfs, delete_pdf
from quiz import generate_quiz, check_answer

# Anchor every path to this file's own folder, not the process's current working
# directory — otherwise starting the app from a different folder/shortcut creates
# brand-new empty videos/pdfs/chat_history.db each time and everything looks "gone".
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

app = Flask(__name__)
app.config["SECRET_KEY"]         = os.getenv("SECRET_KEY", "videochat_secret")
app.config["UPLOAD_FOLDER"]      = os.path.join(BASE_DIR, "videos")
app.config["MAX_CONTENT_LENGTH"] = 500 * 1024 * 1024

socketio = SocketIO(app, cors_allowed_origins="*")
ALLOWED  = {"mp4", "mkv", "avi", "mov", "webm"}
PDF_DIR = os.path.join(BASE_DIR, "pdfs")
os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
os.makedirs(PDF_DIR, exist_ok=True)
DB_PATH = os.path.join(BASE_DIR, "chat_history.db")

def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con

def init_db():
    with db() as con:
        con.execute("CREATE TABLE IF NOT EXISTS chats (id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP)")
        con.execute("CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL, confidence INTEGER, created_at TEXT DEFAULT CURRENT_TIMESTAMP)")
init_db()

@app.route("/")
def index(): return render_template("index.html")

@app.route("/upload", methods=["POST"])
def upload():
    f = request.files.get("video")
    if not f or f.filename == "": return jsonify({"error": "No file"}), 400
    if f.filename.rsplit(".", 1)[-1].lower() not in ALLOWED: return jsonify({"error": "Invalid file type"}), 400
    filename = secure_filename(f.filename)
    f.save(os.path.join(app.config["UPLOAD_FOLDER"], filename))
    threading.Thread(
        target=lambda: run_full_pipeline(filename, lambda m: socketio.emit("progress", {"message": m})),
        daemon=True
    ).start()
    return jsonify({"message": "Processing started", "filename": filename})

@app.route("/chats", methods=["GET", "POST"])
def chats_api():
    if request.method == "POST":
        data = request.get_json() or {}
        chat_id = data.get("id") or str(uuid.uuid4())
        name = (data.get("name") or "New Chat")[:100]
        with db() as con:
            con.execute("INSERT OR IGNORE INTO chats(id, name) VALUES (?, ?)", (chat_id, name))
            con.execute("UPDATE chats SET name=? WHERE id=?", (name, chat_id))
        return jsonify({"id": chat_id, "name": name})
    with db() as con:
        chats = [dict(r) for r in con.execute("SELECT id, name FROM chats ORDER BY created_at, rowid")]
        for chat in chats:
            chat["messages"] = [dict(m) for m in con.execute(
                "SELECT role, content AS text, confidence FROM messages WHERE chat_id=? ORDER BY id", (chat["id"],))]
            chat["history"] = [{"role": m["role"], "content": m["text"]} for m in chat["messages"]]
    return jsonify({"chats": chats})

@app.route("/chats/<chat_id>", methods=["DELETE"])
def delete_chat_api(chat_id):
    with db() as con:
        con.execute("DELETE FROM messages WHERE chat_id=?", (chat_id,))
        con.execute("DELETE FROM chats WHERE id=?", (chat_id,))
    return jsonify({"message": "Deleted"})

@app.route("/export", methods=["POST"])
def export_chat():
    data = request.get_json() or {}
    chat_id = data.get("chat_id")
    if not chat_id:
        return jsonify({"error": "Missing chat id"}), 400
    with db() as con:
        chat_row = con.execute("SELECT name FROM chats WHERE id=?", (chat_id,)).fetchone()
        if not chat_row:
            return jsonify({"error": "Chat not found"}), 404
        rows = [dict(r) for r in con.execute(
            "SELECT role, content FROM messages WHERE chat_id=? ORDER BY id", (chat_id,))]
    if not rows:
        return jsonify({"error": "This chat has no messages yet"}), 400

    chat_name = chat_row["name"] or "chat"

    def latin1(text):
        # fpdf2's built-in fonts are Latin-1 only; swap anything else for a safe placeholder.
        return (text or "").encode("latin-1", "replace").decode("latin-1")

    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 16)
    pdf.multi_cell(0, 10, latin1(chat_name))
    pdf.ln(2)
    for row in rows:
        speaker = "You" if row["role"] == "user" else "Assistant"
        pdf.set_font("Helvetica", "B", 11)
        pdf.multi_cell(0, 7, latin1(f"{speaker}:"))
        pdf.set_font("Helvetica", "", 11)
        pdf.multi_cell(0, 6, latin1(row["content"]))
        pdf.ln(3)

    raw_output = pdf.output(dest="S")
    # fpdf2's output() normally returns a bytearray, but some installed versions
    # (or the older "fpdf" package under the same import name) return a plain str.
    # bytes(str) without an explicit encoding throws "string argument without an
    # encoding" — handle both so export works regardless of which is installed.
    pdf_bytes = raw_output.encode("latin-1") if isinstance(raw_output, str) else bytes(raw_output)
    filename = secure_filename(chat_name) or "chat"
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f"attachment; filename={filename}.pdf"},
    )


@app.route("/pdfs", methods=["GET"])
def pdfs():
    return jsonify({"pdfs": get_processed_pdfs()})

@app.route("/upload-pdf", methods=["POST"])
def upload_pdf():
    f = request.files.get("pdf")
    if not f or not f.filename:
        return jsonify({"error": "No PDF provided"}), 400
    if not f.filename.lower().endswith(".pdf"):
        return jsonify({"error": "Only PDF files are allowed"}), 400
    filename = secure_filename(f.filename)
    path = os.path.join(PDF_DIR, filename)
    f.save(path)
    def work():
        ok, message = process_pdf(path, filename, lambda m: socketio.emit("progress", {"message": m}))
        if not ok:
            print("PDF processing failed:", message)
    threading.Thread(target=work, daemon=True).start()
    return jsonify({"message": "PDF processing started", "filename": filename})

@app.route("/pdf/<path:filename>")
def serve_pdf(filename):
    path = os.path.join(PDF_DIR, secure_filename(filename))
    if not os.path.exists(path): return "Not found", 404
    return Response(open(path, "rb"), mimetype="application/pdf")

@app.route("/delete-pdf", methods=["POST"])
def remove_pdf():
    name = (request.get_json() or {}).get("filename")
    if not name: return jsonify({"error": "No filename"}), 400
    delete_pdf(name)
    path = os.path.join(PDF_DIR, secure_filename(name))
    if os.path.exists(path): os.remove(path)
    return jsonify({"message": "Deleted"})

@app.route("/chat", methods=["POST"])
def chat():
    data = request.get_json()
    q    = data.get("query", "").strip()
    if not q: return jsonify({"error": "No query"}), 400
    chat_id = data.get("chat_id")
    if not chat_id:
        return jsonify({"error": "Missing chat id"}), 400
    with db() as con:
        con.execute("INSERT OR IGNORE INTO chats(id, name) VALUES (?, ?)", (chat_id, q[:28]))
        con.execute("INSERT INTO messages(chat_id, role, content) VALUES (?, 'user', ?)", (chat_id, q))
        recent = [dict(r) for r in con.execute(
            "SELECT role, content FROM messages WHERE chat_id=? ORDER BY id DESC LIMIT 8", (chat_id,))]
    history = list(reversed(recent[1:]))
    result = answer_question(q, history)
    with db() as con:
        con.execute("INSERT INTO messages(chat_id, role, content, confidence) VALUES (?, 'assistant', ?, ?)",
                    (chat_id, result["answer"], result["confidence"]))
    return jsonify({"response": result["answer"], "confidence": result["confidence"]})

@app.route("/quiz/start", methods=["POST"])
def quiz_start():
    data = request.get_json() or {}
    topic = data.get("topic", "").strip()
    try:
        n = max(1, min(10, int(data.get("num_questions", 5))))
    except (TypeError, ValueError):
        n = 5
    if not topic:
        return jsonify({"error": "Please enter a quiz topic"}), 400
    result = generate_quiz(topic, num_questions=n)
    if "error" in result:
        return jsonify(result), 400
    return jsonify(result)

@app.route("/quiz/answer", methods=["POST"])
def quiz_answer():
    data = request.get_json() or {}
    quiz_id = data.get("quiz_id")
    q_index = data.get("question_index")
    selected = data.get("selected_option")
    attempt = data.get("attempt_number", 1)
    if not quiz_id or q_index is None or not selected:
        return jsonify({"error": "Missing quiz answer fields"}), 400
    result = check_answer(quiz_id, q_index, selected, attempt)
    if "error" in result:
        return jsonify(result), 400
    return jsonify(result)

@app.route("/videos")
def videos(): return jsonify({"videos": get_processed_videos()})

@app.route("/delete", methods=["POST"])
def delete():
    name = request.get_json().get("filename")
    if not name: return jsonify({"error": "No filename"}), 400
    delete_video(name)
    return jsonify({"message": "Deleted"})

@app.route("/video/<path:filename>")
def serve_video(filename):
    path = os.path.join(app.config["UPLOAD_FOLDER"], secure_filename(filename))
    if not os.path.exists(path): return "Not found", 404
    ext = filename.rsplit(".", 1)[-1].lower()
    mimetype = {"mp4": "video/mp4", "mkv": "video/x-matroska", "webm": "video/webm", "avi": "video/x-msvideo", "mov": "video/quicktime"}.get(ext, "video/mp4")
    # send_file with conditional=True supports HTTP byte ranges needed for reliable seeking.
    return send_file(path, mimetype=mimetype, conditional=True, etag=True, max_age=0)

if __name__ == "__main__": socketio.run(app, debug=True)