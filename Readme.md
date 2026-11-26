# Smart Lecture Companion

A Flask-based RAG app for asking questions about lecture videos and PDF documents.

## Features
- Video upload, audio transcription, timestamped chunks, and question answering.
- PDF upload, page-aware text extraction, chunking, embeddings, and page citations.
- ChromaDB persistent vector database for semantic retrieval.
- SQLite chat history that remains available after restarting the app.
- One chat can ask questions across all processed videos and PDFs.

## Setup
1. Install Python 3.10+ and FFmpeg (needed for video processing).
2. Install Ollama and pull the embedding model: `ollama pull nomic-embed-text`.
3. Install dependencies: `pip install -r requirements.txt`.
4. Set `GROQ_API_KEY` as an environment variable. Do not commit your API key.
5. Start Ollama, then run: `python app.py`.
6. Open the local Flask address shown in the terminal.

## Storage
- `vector_db/`: persistent ChromaDB vectors.
- `chat_history.db`: saved chats and messages.
- `embeddings.joblib`: chunk metadata and embeddings used by the app.
- `videos/`, `pdfs/`, `audios/`, `jsons/`: uploaded/processed content.

Text-based PDFs work directly. Scanned PDFs that contain only images need OCR, which this version does not include.


## Latest UX and RAG updates
- Added a ChatGPT-style attachment (+) menu in the message composer for video and PDF uploads.
- Video serving supports HTTP byte ranges, improving seeking/timestamp playback in the browser.
- Timestamp links wait for video metadata before seeking and preserve the player's current volume/mute state.
- Multi-topic questions retrieve evidence for the full prompt and its topic fragments, and the answer prompt requires separate topic sections with source citations per topic.
- Video timestamps and PDF page citations are requested under each relevant topic instead of one mixed source list.
