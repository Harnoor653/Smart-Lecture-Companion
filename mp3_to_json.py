from groq import Groq
import json
import os
from pydub import AudioSegment
import os
from dotenv import load_dotenv
load_dotenv()

client = Groq(api_key=os.getenv("GROQ_API_KEY"))

# Split audio into chunks of given MB size
def split_audio(audio_path, max_mb=20):
    audio = AudioSegment.from_mp3(audio_path)
    max_bytes = max_mb * 1024 * 1024

    # estimate duration per chunk based on file size
    file_size = os.path.getsize(audio_path)
    total_duration = len(audio)  # in milliseconds

    # how many chunks do we need
    num_chunks = int(file_size / max_bytes) + 1
    chunk_duration = total_duration // num_chunks

    chunks = []
    for i in range(num_chunks):
        start = i * chunk_duration
        end = min((i + 1) * chunk_duration, total_duration)
        chunk = audio[start:end]
        chunk_path = f"{audio_path}_chunk_{i}.mp3"
        chunk.export(chunk_path, format="mp3")
        chunks.append(chunk_path)

    return chunks

def transcribe_file(audio_path, audio_filename):
    with open(audio_path, "rb") as f:
        result = client.audio.translations.create(
            file=(audio_filename, f),
            model="whisper-large-v3",
            response_format="verbose_json"
        )
    return result

audios = os.listdir("audios")

for audio in audios:
    if "_" in audio:
        number, rest = audio.split("_", 1)
        title = rest.rsplit(".", 1)[0]

        # sirf un files ko process karo jinki json nahi bani
        if os.path.exists(f"jsons/{audio}.json"):
            continue

        print(f"Processing: {number} {title}")

        audio_path = os.path.join("audios", audio)
        file_size = os.path.getsize(audio_path)

        chunks = []

        # check if file is larger than 25MB
        if file_size > 25 * 1024 * 1024:
            print(f"  File too large ({file_size // (1024*1024)}MB), splitting...")
            chunk_paths = split_audio(audio_path, max_mb=20)
            time_offset = 0.0

            for chunk_path in chunk_paths:
                print(f"  Transcribing chunk: {os.path.basename(chunk_path)}")
                result = transcribe_file(chunk_path, os.path.basename(chunk_path))

                for segment in result.segments:
                    chunks.append({
                        "number": number,
                        "title": title,
                        "start": round(segment.start + time_offset, 2),
                        "end": round(segment.end + time_offset, 2),
                        "text": segment.text
                    })

                # offset timestamps so they're continuous across chunks
                if result.segments:
                    time_offset += result.segments[-1].end

                # cleanup chunk file
                os.remove(chunk_path)

            full_text = " ".join([c["text"] for c in chunks])

        else:
            result = transcribe_file(audio_path, audio)
            for segment in result.segments:
                chunks.append({
                    "number": number,
                    "title": title,
                    "start": segment.start,
                    "end": segment.end,
                    "text": segment.text
                })
            full_text = result.text

        chunks_with_metadata = {
            "chunks": chunks,
            "text": full_text
        }

        with open(f"jsons/{audio}.json", "w", encoding="utf-8") as f:
            json.dump(chunks_with_metadata, f, ensure_ascii=False, indent=2)

        print(f"Done: {number} {title}")