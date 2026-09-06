import requests
import pandas as pd
from sklearn.metrics.pairwise import cosine_similarity
import numpy as np
import joblib
from sklearn.cluster import AgglomerativeClustering


# ---------------- EMBEDDING ----------------
def create_embedding(text_list):
    embeddings = []

    for text in text_list:
        r = requests.post(
            "http://localhost:11434/api/embed",
            json={
                "model": "nomic-embed-text",
                "input": text
            }
        )

        data = r.json()

        emb = data.get("embedding") or (
            data.get("embeddings")[0] if data.get("embeddings") else None
        )

        if emb is None:
            emb = [0.0] * 1024

        embeddings.append(emb)

    return embeddings


# ---------------- LLM CALL ----------------
def inference(prompt):
    r = requests.post(
        "http://localhost:11434/api/generate",
        json={
            "model": "llama3.2",
            "prompt": prompt,
            "stream": False
        }
    )

    return r.json()["response"]


# ---------------- LOAD DATA ----------------
df = joblib.load("embeddings.joblib")

incoming_query = input("Ask a Question: ")


# ---------------- QUERY EMBEDDING ----------------
question_embedding = create_embedding([incoming_query])[0]
question_embedding = np.array(question_embedding).reshape(1, -1)

all_embeddings = np.vstack(df["embedding"].values)


# ---------------- SIMILARITY SEARCH ----------------
similarities = cosine_similarity(question_embedding, all_embeddings)[0]

top_results = 12
max_indx = similarities.argsort()[::-1][:top_results]

new_df = df.loc[max_indx].copy()


# ---------------- CLUSTERING ----------------
embeddings_subset = np.vstack(new_df["embedding"].values)

clustering = AgglomerativeClustering(
    n_clusters=None,
    distance_threshold=1.15
)

labels = clustering.fit_predict(embeddings_subset)

new_df["cluster"] = labels


# ---------------- BUILD CLEAN TOPIC SUMMARIES ----------------
final_topics = []

for cid in sorted(new_df["cluster"].unique()):

    cluster_data = new_df[new_df["cluster"] == cid]

    combined_text = "\n".join(cluster_data["text"].tolist())

    summary_prompt = f"""
You are an expert Python teacher.

Read the content and return EXACTLY in this format:

Topic: topic name

Summary:
simple short explanation

Example:
one python example

Timestamps:
1. Actual Video Name : 0:00 secs, 5:30 secs
2. Actual Video Name : 10:15 secs

Rules:
- Use REAL video names only
- Never write "Video Name"
- After every timestamp write secs
- Group timestamps of same video together
- Use available timestamps only
- Clean output
- No extra text

CONTENT:
{combined_text}
"""

    summary = inference(summary_prompt)

    final_topics.append(summary)


# ---------------- FINAL PROMPT ----------------
final_prompt = f"""
You are a Python tutor for "100 Days of Python" by CodeWithHarry.

Use only given topic summaries.

Answer user question in EXACTLY this format:

Topic: topic name

Summary:
clear explanation

Example:
python example

Timestamps:
1. Actual Video Name : 0:00 secs, 5:30 secs
2. Actual Video Name : 10:15 secs

Rules:
- Use REAL video names only
- Never write Video Name
- After every timestamp write secs
- Use only relevant topics
- Keep answer short and clean
- If unrelated question say:
Only course related Python questions allowed.

TOPICS DATA:
{final_topics}

USER QUESTION:
{incoming_query}
"""


# ---------------- SAVE PROMPT ----------------
with open("prompt.txt", "w", encoding="utf-8") as f:
    f.write(final_prompt)


# ---------------- FINAL ANSWER ----------------
response = inference(final_prompt)

print("\n================ ANSWER ================\n")
print(response)


# ---------------- SAVE RESPONSE ----------------
with open("response.txt", "w", encoding="utf-8") as f:
    f.write(response)