import os, subprocess, json, requests, dotenv
import re
from groq import Groq
from pydub import AudioSegment
from concurrent.futures import ThreadPoolExecutor, as_completed
import vector_store
from dotenv import load_dotenv
load_dotenv()

client = Groq(api_key=os.getenv("GROQ_API_KEY"))

# Anchor every data folder to this file's own location, not the process's current
# working directory. Launching the app from a different folder (VS Code "Run",
# a shortcut, a different terminal tab, ...) used to silently start a BRAND NEW
# set of empty videos/audios/jsons folders each time, which is why uploaded
# videos appeared to "disappear" after a restart.
BASE_DIR   = os.path.dirname(os.path.abspath(__file__))
VIDEOS_DIR = os.path.join(BASE_DIR, "videos")
AUDIOS_DIR = os.path.join(BASE_DIR, "audios")
JSONS_DIR  = os.path.join(BASE_DIR, "jsons")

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

def inference(prompt, max_tokens=2000):
    r = client.chat.completions.create(
        model="openai/gpt-oss-120b",
        messages=[{"role": "user", "content": prompt}],
        max_tokens=max_tokens
    )
    return r.choices[0].message.content


# ===== CASUAL / SMALL-TALK SHORT-CIRCUIT =====
# Greetings, thanks, byes etc. should get a friendly reply instead of being forced
# through RAG retrieval (which used to answer "Only course related questions allowed").
_CASUAL_REPLIES = {
    "greeting": (
        {"hi", "hii", "hiii", "hiiii", "hello", "helo", "hey", "heya", "hey there",
         "yo", "hola", "good morning", "good afternoon", "good evening", "good night",
         "namaste"},
        "Hey there! 👋 I'm your Smart Lecture Companion. Ask me anything about the "
        "videos or PDFs you've uploaded — or upload a new one using the + button."
    ),
    "wellbeing": (
        {"how are you", "how are you?", "how r u", "how are u", "hows it going",
         "how's it going", "whats up", "what's up", "sup", "wassup"},
        "I'm doing great and ready to help! What would you like to learn from your "
        "lectures or PDFs today?"
    ),
    "thanks": (
        {"thanks", "thank you", "thx", "ty", "thanks a lot", "thank you so much",
         "appreciate it"},
        "You're welcome! Let me know if you want to dig into anything else from "
        "your materials."
    ),
    "bye": (
        {"bye", "goodbye", "see you", "see ya", "cya", "good night bye", "take care"},
        "Goodbye! Come back anytime you want to review your lectures or PDFs. 👋"
    ),
    "identity": (
        {"who are you", "what are you", "what can you do", "what is this",
         "who r u"},
        "I'm your Smart Lecture Companion — a study assistant that answers "
        "questions using only your uploaded videos and PDFs, with clickable "
        "timestamps and page references."
    ),
}


def casual_reply(query):
    """Returns a friendly canned reply for small talk, or None if this looks like a real question."""
    q = re.sub(r"[!?.]+$", "", query.strip().lower()).strip()
    if not q:
        return None
    for phrases, reply in _CASUAL_REPLIES.values():
        if q in phrases:
            return reply
    return None

# nomic-embed-text's cosine similarity for genuinely relevant (but differently
# worded) text typically falls in ~0.20-0.55, almost never near 1.0 even for a
# strong match. Showing that raw number as "confidence" reads as artificially
# low to a user, even though the ranking it produces is correct. This rescales
# that realistic range onto an intuitive 0-99 display scale — still fully real
# and discriminative (a better match always scores higher), just calibrated to
# this embedding model's actual distribution instead of a naive 0..1 -> 0..100.
# Tune LOW (treated as ~0%) / HIGH (treated as ~top of scale) if this still
# feels off after more real usage.
#
# A straight linear map clips almost everything above _CONF_HIGH to the same
# 97 — most "good" answers land there and the score stops being discriminative
# again. A sqrt curve instead rises quickly through the "good match" zone
# (~80-85) and only approaches the 97 ceiling for the genuinely best matches,
# so the top of the scale isn't saturated by every decent answer.
_CONF_LOW, _CONF_HIGH = 0.20, 0.60

def calibrate_confidence(similarity):
    scaled = (similarity - _CONF_LOW) / (_CONF_HIGH - _CONF_LOW)
    scaled = max(0.0, min(1.0, scaled))
    return max(2, min(97, round(2 + 95 * (scaled ** 0.5))))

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

    if vector_store.get_chunks(where={"audio_file": audio_filename}):
        cb and cb("Embeddings exist, skipping...")
        return

    cb and cb("Generating embeddings...")
    content    = json.load(open(json_path, "r", encoding="utf-8"))
    embeddings = embed([c["text"] for c in content["chunks"]])

    rows = [{**c, "source_type": "video", "embedding": embeddings[i]} for i, c in enumerate(content["chunks"])]
    vector_store.upsert_chunks(rows)
    cb and cb("Embeddings saved ✓")


# ===== STEP 4: ANSWER QUESTION =====
def split_query_topics(query):
    """Make extra retrieval queries for multi-topic questions without changing the original prompt."""
    import re
    text = query.strip()
    parts = re.split(r"\n+|;|\?|,|\b(?:also explain|also cover|and explain|and tell me about|along with|plus|and)\b", text, flags=re.IGNORECASE)
    cleaned = []
    for part in parts:
        part = re.sub(r"^\s*(?:and|also|explain|describe|tell me about|what is|what are)\s+", "", part, flags=re.IGNORECASE).strip(" .:-")
        if len(part.split()) >= 1 and part.lower() not in {x.lower() for x in cleaned}:
            cleaned.append(part)
    # For requests such as "explain loops and functions", retrieve each named concept too.
    if len(cleaned) == 1:
        match = re.match(r"(?:explain|describe|teach me|tell me about)\s+(.+)", text, flags=re.IGNORECASE)
        if match:
            concepts = re.split(r"\s+(?:and|&)\s+", match.group(1), flags=re.IGNORECASE)
            if len(concepts) > 1:
                cleaned = [c.strip(" .:-") for c in concepts if c.strip(" .:-")]
    return cleaned[:8] or [text]

def answer_question(query, history=None):
    casual = casual_reply(query)
    if casual is not None:
        return {"answer": casual, "confidence": 100}

    if vector_store.count() == 0:
        return {"answer": "No videos or PDFs have been processed yet. Please upload a video or PDF first.", "confidence": 0}

    if history is None:
        history = []

    wc = len(query.split())
    # Longer prompts often contain several requested topics; retrieve a wider evidence set.
    topn = 8 if wc <= 3 else 14 if wc <= 8 else 22 if wc <= 18 else 30

    # Search the full question and its individual topic fragments so one topic cannot crowd out another.
    retrieval_queries = [query]
    retrieval_queries.extend(part for part in split_query_topics(query) if part.lower() != query.lower())
    seen_ids = set()
    rows = []
    for retrieval_query in retrieval_queries:
        q_emb = embed([retrieval_query])[0]
        for row in vector_store.search_chunks(q_emb, topn):
            if row["id"] not in seen_ids:
                seen_ids.add(row["id"])
                rows.append(row)
    rows = rows[:40]

    # Real confidence: average vector similarity of the best-matching chunks,
    # not how many chunks happened to come back. A question with 30 loosely
    # related chunks should NOT score higher than one with 3 tightly matching ones.
    confidence = 0
    if rows:
        top_scores = sorted((r.get("similarity", 0.0) for r in rows), reverse=True)[:5]
        avg_similarity = sum(top_scores) / len(top_scores)
        confidence = calibrate_confidence(avg_similarity)

    context_parts = []
    for row in rows:
        if row.get("source_type", "video") == "pdf":
            label = f"[PDF: {row.get('title') or row.get('file_name', 'document')} | Page {row.get('page', '?')}]"
        else:
            label = f"[Video: {row.get('title', 'Video')} | {ts(row.get('start', 0))} - {ts(row.get('end', 0))}]"
        context_parts.append(f"{label}\n{row['text']}")
    context = "\n\n".join(context_parts)

    history_str = ""
    if history:
        history_str = "\nCONVERSATION HISTORY:\n" + "\n".join(
            f"{'User' if m['role']=='user' else 'Assistant'}: {m['content']}"
            for m in history[-4:]
        )

    prompt = (
        "You are a study assistant for the user's uploaded lecture videos and PDF documents.\n"
        "The user may ask several topics or sub-questions in one message. Identify every distinct requested topic and answer them ONE BY ONE, in the same order the user asked. Never merge unrelated topics into one explanation. Do not stop after the first topic.\n"
        "Use only the provided retrieved context. If evidence for one topic is missing, clearly say so for that topic and still answer the other topics that have evidence.\n"
        "Keep explanations beginner-friendly, direct, and sufficiently detailed. Avoid repeating the same explanation across topics.\n"
        + history_str +
        "\nRETRIEVED SOURCES (video and PDF chunks may be mixed):\n" + context +
        "\n\nUSER QUESTION: " + query +
        "\n\nOUTPUT RULES:\n"
        "1. Create a separate heading for EACH requested topic, for example '## Topic 1: ...', '## Topic 2: ...'.\n"
        "2. Under each topic, include a short explanation and key points. Give a relevant example only when useful; for programming topics use a small relevant code example.\n"
        "3. Under each topic add 'Sources:' and cite only sources that support THAT topic. Do not mix all sources into one shared source list.\n"
        "4. For a video source, write a separate line exactly like '**Video: CLEAN VIDEO TITLE**' followed by one timestamp bullet per mention, in the exact format '- 01:25 secs'. Every topic that is backed by a video chunk in the context MUST include this line and at least one timestamp bullet — never skip it and never describe a timestamp in plain prose instead of this bullet format, because only this exact format is clickable to jump to and play that part of the video with audio.\n"
        "5. For a PDF source, write a line like '**PDF: filename.pdf — Page 4**'. Use the actual page number from context.\n"
        "6. A topic may cite both a video and a PDF if both genuinely support it, but keep those source citations inside that topic's section.\n"
        "7. Never invent titles, page numbers, timestamps, or facts. Never default to timestamp 0:00. If multiple topics are asked, include every one.\n"
        "8. Be concise enough that your ENTIRE answer (all topics, explanations and sources) finishes naturally within the token budget — never leave a sentence or a topic half-written. If you are close to running out of room, shorten earlier explanations rather than dropping the final topic's Sources section."
    )

    # More requested topics need more room to answer; scale the budget so a multi-topic
    # question never gets cut off before its later topics/sources are written.
    max_tokens = min(4000, 1200 + 450 * len(retrieval_queries))

    return {"answer": inference(prompt, max_tokens=max_tokens), "confidence": confidence}

# ===== PDF INGESTION =====

def process_pdf(pdf_path, original_name, cb=None):
    try:
        import fitz
        from werkzeug.utils import secure_filename
        cb and cb("Reading PDF pages...")
        doc = fitz.open(pdf_path)
        chunks = []
        for page_no, page in enumerate(doc, start=1):
            text = re.sub(r"\s+", " ", page.get_text("text")).strip()
            if not text:
                continue
            words = text.split()
            for i in range(0, len(words), 180):
                piece = " ".join(words[i:i + 180]).strip()
                if piece:
                    chunks.append({
                        "source_type": "pdf", "title": original_name,
                        "file_name": secure_filename(original_name),
                        "page": page_no, "start": 0, "end": 0, "text": piece
                    })
        if not chunks:
            raise ValueError("No selectable text found in this PDF. Scanned PDFs need OCR.")
        cb and cb(f"Creating vectors for {len(chunks)} PDF sections...")
        embeddings = embed([c["text"] for c in chunks])
        rows = [{**c, "embedding": embeddings[i]} for i, c in enumerate(chunks)]
        vector_store.upsert_chunks(rows)
        cb and cb("DONE")
        return True, "PDF processed"
    except Exception as e:
        cb and cb(f"ERROR: {e}")
        return False, str(e)


def get_processed_pdfs():
    rows = vector_store.get_chunks(where={"source_type": "pdf"})
    return sorted({r["file_name"] for r in rows if r.get("file_name")})


def delete_pdf(filename):
    vector_store.delete_where({"$and": [{"source_type": "pdf"}, {"file_name": filename}]})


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
    vector_store.delete_where({"audio_file": audio})


def get_processed_videos():
    rows = vector_store.get_chunks(where={"source_type": "video"})
    videos, seen = [], set()
    for row in rows:
        audio = row.get("audio_file")
        if not audio or audio in seen:
            continue
        seen.add(audio)
        base = os.path.splitext(audio)[0]
        for ext in [".mp4", ".mkv", ".avi", ".mov", ".webm"]:
            name = base + ext
            if os.path.exists(os.path.join(VIDEOS_DIR, name)):
                videos.append(name)
                break
    return videos