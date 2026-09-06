import os, subprocess, json, requests, joblib, dotenv
import numpy as np
import pandas as pd
import re
from groq import Groq
from pydub import AudioSegment
from sklearn.metrics.pairwise import cosine_similarity
from sklearn.cluster import AgglomerativeClustering
from concurrent.futures import ThreadPoolExecutor, as_completed
from rank_bm25 import BM25Okapi
from dotenv import load_dotenv
load_dotenv()

client = Groq(api_key=os.getenv("GROQ_API_KEY"))

VIDEOS_DIR      = "videos"
AUDIOS_DIR      = "audios"
JSONS_DIR       = "jsons"
EMBEDDINGS_FILE = "embeddings.joblib"

for d in [VIDEOS_DIR, AUDIOS_DIR, JSONS_DIR]:
    os.makedirs(d, exist_ok=True)


def get_val(seg, key):
    return seg[key] if isinstance(seg, dict) else getattr(seg, key)

def embed(texts):
    result = [None] * len(texts)
    def _single(i, t):
        r = requests.post("http://localhost:11434/api/embed", json={"model": "nomic-embed-text", "input": t}).json()
        e = r.get("embedding") or (r.get("embeddings", [None])[0])
        if e is None: raise Exception(f"Embed failed: {t[:40]}")
        return i, e
    with ThreadPoolExecutor(max_workers=5) as ex:
        for f in as_completed({ex.submit(_single, i, t): i for i, t in enumerate(texts)}):
            i, e = f.result()
            result[i] = e
    return result

def inference(prompt):
    r = client.chat.completions.create(
        model="openai/gpt-oss-120b",
        messages=[{"role": "user", "content": prompt}],
        max_tokens=1000
    )
    return r.choices[0].message.content

def clean_title(title):
    title = re.sub(r'[\-_]', ' ', title)
    title = re.sub(r'\b(1080p|720p|480p|h264|h265|mp4|mkv|aac)\b', '', title, flags=re.IGNORECASE)
    return re.sub(r'\s+', ' ', title).strip()

def merge_chunks(chunks, max_words=80):
    merged, cur_text, cur_start, cur_end, cur_meta = [], "", None, None, None
    for c in chunks:
        t = c["text"].strip()
        if cur_start is None:
            cur_start, cur_meta = c["start"], c
        if len(cur_text.split()) + len(t.split()) <= max_words:
            cur_text += " " + t
            cur_end   = c["end"]
        else:
            if cur_text.strip():
                merged.append({**cur_meta, "start": cur_start, "end": cur_end, "text": cur_text.strip()})
            cur_text, cur_start, cur_end, cur_meta = t, c["start"], c["end"], c
    if cur_text.strip():
        merged.append({**cur_meta, "start": cur_start, "end": cur_end, "text": cur_text.strip()})
    return merged

def ts(s):
    return f"{int(s)//60}:{int(s)%60:02d}"


# ===== STEP 1: VIDEO TO MP3 =====

def convert_to_audio(video_filename, cb=None):
    base  = os.path.splitext(video_filename)[0]
    audio = f"{base}.mp3"
    out   = os.path.join(AUDIOS_DIR, audio)
    if os.path.exists(out):
        cb and cb("Audio exists, skipping...")
        return audio
    cb and cb("Converting video to audio...")
    subprocess.run([
        "ffmpeg", "-i", os.path.join(VIDEOS_DIR, video_filename),
        "-vn", "-ar", "16000", "-ac", "1", "-b:a", "32k", out
    ], check=True, capture_output=True)
    cb and cb("Converted to audio ✓")
    return audio


# ===== STEP 2: MP3 TO JSON =====

def transcribe_audio(audio_filename, cb=None):
    audio_path = os.path.join(AUDIOS_DIR, audio_filename)
    json_path  = os.path.join(JSONS_DIR, f"{audio_filename}.json")

    if os.path.exists(json_path):
        cb and cb("Transcription exists, skipping...")
        return

    base  = os.path.splitext(audio_filename)[0]
    parts = base.split("_", 1) if "_" in base else ["1", base]
    number, title = (parts[0], parts[1]) if parts[0].isdigit() else ("1", base)
    title = clean_title(title)

    def transcribe_chunk(path, fname):
        with open(path, "rb") as f:
            return client.audio.translations.create(
                file=(fname, f), model="whisper-large-v3", response_format="verbose_json"
            )

    def extract_segments(result, offset=0.0):
        segs = []
        for s in (result.segments or []):
            segs.append({
                "number": number, "title": title, "audio_file": audio_filename,
                "start":  round(get_val(s, "start") + offset, 2),
                "end":    round(get_val(s, "end")   + offset, 2),
                "text":   get_val(s, "text")
            })
        last = get_val(result.segments[-1], "end") if result.segments else 0
        return segs, last

    cb and cb("Transcribing with Groq...")
    chunks_data = []
    file_size   = os.path.getsize(audio_path)

    if file_size > 25 * 1024 * 1024:
        audio  = AudioSegment.from_mp3(audio_path)
        n      = int(file_size / (20 * 1024 * 1024)) + 1
        dur    = len(audio) // n
        offset = 0.0
        for i in range(n):
            cb and cb(f"Transcribing chunk {i+1}/{n}...")
            cpath = f"{audio_path}_chunk_{i}.mp3"
            audio[i*dur : min((i+1)*dur, len(audio))].export(cpath, format="mp3")
            segs, last_end = extract_segments(transcribe_chunk(cpath, os.path.basename(cpath)), offset)
            chunks_data.extend(segs)
            offset += last_end
            os.remove(cpath)
        full_text = " ".join(c["text"] for c in chunks_data)
    else:
        result = transcribe_chunk(audio_path, audio_filename)
        chunks_data, _ = extract_segments(result)
        full_text = result.text

    chunks_data = merge_chunks(chunks_data)
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump({"chunks": chunks_data, "text": full_text}, f, ensure_ascii=False, indent=2)
    cb and cb("Transcription complete ✓")


# ===== STEP 3: GENERATE EMBEDDINGS =====

def generate_embeddings(audio_filename, cb=None):
    json_path = os.path.join(JSONS_DIR, f"{audio_filename}.json")
    existing  = joblib.load(EMBEDDINGS_FILE) if os.path.exists(EMBEDDINGS_FILE) else pd.DataFrame()

    if not existing.empty and "audio_file" in existing.columns and audio_filename in existing["audio_file"].values:
        cb and cb("Embeddings exist, skipping...")
        return

    cb and cb("Generating embeddings...")
    content    = json.load(open(json_path, "r", encoding="utf-8"))
    embeddings = embed([c["text"] for c in content["chunks"]])
    base_id    = len(existing)

    rows     = [{**c, "chunk_id": base_id+i, "embedding": embeddings[i]} for i, c in enumerate(content["chunks"])]
    new_df   = pd.DataFrame(rows)
    final_df = new_df if existing.empty else pd.concat([existing, new_df], ignore_index=True)
    joblib.dump(final_df, EMBEDDINGS_FILE)
    cb and cb("Embeddings saved ✓")


# ===== STEP 4: ANSWER QUESTION =====
def answer_question(query, history=None):
    if not os.path.exists(EMBEDDINGS_FILE):
        return {"answer": "No videos processed yet. Please upload a video first.", "confidence": 0}

    if history is None:
        history = []

    df   = joblib.load(EMBEDDINGS_FILE)
    wc   = len(query.split())
    topn = 6  if wc <= 3 else 12 if wc <= 8 else 18
    thr  = 0.9 if wc <= 3 else 1.15 if wc <= 8 else 1.4

    q_emb    = np.array(embed([query])[0]).reshape(1, -1)
    all_emb  = np.vstack(df["embedding"].values)
    d_scores = cosine_similarity(q_emb, all_emb)[0]
    bm25     = BM25Okapi([t.lower().split() for t in df["text"].values])
    b_scores = bm25.get_scores(query.lower().split())

    def norm(s): return (s - s.min()) / (s.max() - s.min() + 1e-9)

    combined = 0.6 * norm(d_scores) + 0.4 * norm(b_scores)
    top_idx  = combined.argsort()[::-1][:topn]
    rdf      = df.loc[top_idx].copy()

    # confidence — average of top 3 scores
    confidence = round(float(combined[top_idx[:3]].mean()) * 100)
    confidence = min(confidence, 99)

    labels = AgglomerativeClustering(n_clusters=None, distance_threshold=thr).fit_predict(
        np.vstack(rdf["embedding"].values)
    )
    rdf["cluster"] = labels

    context = "\n\n".join(
        f"[Video: {row['title']} | {ts(row['start'])} - {ts(row['end'])}]\n{row['text']}"
        for cid in sorted(rdf["cluster"].unique())
        for _, row in rdf[rdf["cluster"] == cid].iterrows()
    )

    history_str = ""
    if history:
        history_str = "\nCONVERSATION HISTORY:\n" + "\n".join(
            f"{'User' if m['role']=='user' else 'Assistant'}: {m['content']}"
            for m in history[-4:]
        )

    prompt = (
        "You are an expert Python tutor for '100 Days of Python' by CodeWithHarry.\n"
        "Answer using ONLY the context below. Be specific to the video content, not generic.\n"
        + history_str +
        "\nCONTEXT:\n" + context +
        "\n\nQUESTION: " + query +
        "\n\nReply in EXACTLY this format:\n\n"
        "Topic: [specific topic name]\n\n"
        "Summary:\n"
        "[Explain in 3-5 sentences as if teaching a beginner. Use simple real-world analogies.]\n\n"
        "Key Points:\n"
        "- [main concept 1]\n"
        "- [main concept 2]\n"
        "- [main concept 3]\n\n"
        "Example:\n"
        "```python\n"
        "[Code must directly answer the question asked. Never write a generic unrelated example.]\n"
        "```\n\n"
        "Timestamps:\n"
        "[Group all timestamps of same video together:\n"
        "Video Title (clean name, no resolution/quality tags, no underscores):\n"
        "  - MM:SS secs\n"
        "  - MM:SS secs]\n"
        "[Only include timestamps you are 100% sure about from context. Never default to 0:00.]\n\n"
        "Rules:\n"
        "- Replace all underscores with spaces in video names\n"
        "- Never guess or hallucinate timestamps\n"
        "- Code must directly relate to the question\n"
        "- Use real-world analogies in summary\n"
        "- If unrelated to Python say: Only course related Python questions allowed."
    )

    return {"answer": inference(prompt), "confidence": confidence}

# ===== FULL PIPELINE =====

def run_full_pipeline(video_filename, cb=None):
    try:
        audio = convert_to_audio(video_filename, cb)
        transcribe_audio(audio, cb)
        generate_embeddings(audio, cb)
        cb and cb("DONE")
        return True, "Success"
    except Exception as e:
        cb and cb(f"ERROR: {e}")
        return False, str(e)

def delete_video(video_filename):
    base  = os.path.splitext(video_filename)[0]
    audio = f"{base}.mp3"
    for path in [
        os.path.join(VIDEOS_DIR, video_filename),
        os.path.join(AUDIOS_DIR, audio),
        os.path.join(JSONS_DIR,  f"{audio}.json")
    ]:
        if os.path.exists(path): os.remove(path)
    if os.path.exists(EMBEDDINGS_FILE):
        df = joblib.load(EMBEDDINGS_FILE)
        df = df[df["audio_file"] != audio].reset_index(drop=True)
        df["chunk_id"] = df.index
        os.remove(EMBEDDINGS_FILE) if df.empty else joblib.dump(df, EMBEDDINGS_FILE)


def get_processed_videos():
    if not os.path.exists(EMBEDDINGS_FILE):
        return []

    df = joblib.load(EMBEDDINGS_FILE)

    if df.empty or "audio_file" not in df.columns:
        return []

    videos = []

    for audio in df["audio_file"].unique():
        base = os.path.splitext(audio)[0]

        for ext in [".mp4", ".mkv", ".avi", ".mov", ".webm"]:
            name = base + ext

            if os.path.exists(os.path.join(VIDEOS_DIR, name)):
                videos.append(name)
                break

    return videos