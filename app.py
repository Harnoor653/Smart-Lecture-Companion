from flask import Flask, render_template, request, jsonify, Response
from flask_socketio import SocketIO
from werkzeug.utils import secure_filename
import threading, os
from pipeline import run_full_pipeline, answer_question, get_processed_videos, delete_video
from quiz import generate_quiz, check_answer

app = Flask(__name__)
app.config["SECRET_KEY"]         = "videochat_secret"
app.config["UPLOAD_FOLDER"]      = "videos"
app.config["MAX_CONTENT_LENGTH"] = 500 * 1024 * 1024

socketio = SocketIO(app, cors_allowed_origins="*")
ALLOWED  = {"mp4", "mkv", "avi", "mov", "webm"}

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

@app.route("/chat", methods=["POST"])
def chat():
    data = request.get_json()
    q    = data.get("query", "").strip()
    if not q: return jsonify({"error": "No query"}), 400
    result = answer_question(q, data.get("history", []))
    return jsonify({"response": result["answer"], "confidence": result["confidence"]})

@app.route("/quiz/start", methods=["POST"])
def quiz_start():
    data  = request.get_json()
    topic = data.get("topic", "").strip()
    n     = data.get("num_questions", 5)
    if not topic: return jsonify({"error": "No topic"}), 400
    result = generate_quiz(topic, num_questions=n)
    if "error" in result: return jsonify(result), 400
    return jsonify(result)

@app.route("/quiz/answer", methods=["POST"])
def quiz_answer():
    data = request.get_json()
    quiz_id  = data.get("quiz_id")
    q_index  = data.get("question_index")
    selected = data.get("selected_option")
    attempt  = data.get("attempt_number", 1)
    if not quiz_id or q_index is None or not selected:
        return jsonify({"error": "Missing fields"}), 400
    result = check_answer(quiz_id, q_index, selected, attempt)
    if "error" in result: return jsonify(result), 400
    return jsonify(result)

@app.route("/videos")
def videos(): return jsonify({"videos": get_processed_videos()})

@app.route("/delete", methods=["POST"])
def delete():
    name = request.get_json().get("filename")
    if not name: return jsonify({"error": "No filename"}), 400
    delete_video(name)
    return jsonify({"message": "Deleted"})

@app.route("/video/<filename>")
def serve_video(filename):
    path = os.path.join("videos", secure_filename(filename))
    if not os.path.exists(path): return "Not found", 404
    def generate():
        with open(path, "rb") as f:
            while chunk := f.read(8192):
                yield chunk
    ext      = filename.rsplit(".", 1)[-1].lower()
    mimetype = {"mp4": "video/mp4", "mkv": "video/x-matroska", "webm": "video/webm", "avi": "video/x-msvideo", "mov": "video/quicktime"}.get(ext, "video/mp4")
    return Response(generate(), mimetype=mimetype)

@app.route("/export", methods=["POST"])
def export():
    data     = request.get_json()
    messages = data.get("messages", [])
    chat_name = data.get("name", "chat")
    lines    = [f"VideoChat Export — {chat_name}\n{'='*40}\n"]
    for m in messages:
        role = "You" if m["role"] == "user" else "Assistant"
        lines.append(f"{role}:\n{m['text']}\n")
    content = "\n".join(lines)
    return Response(
        content,
        mimetype="text/plain",
        headers={"Content-Disposition": f"attachment; filename={chat_name}.txt"}
    )

if __name__ == "__main__": socketio.run(app, debug=True)