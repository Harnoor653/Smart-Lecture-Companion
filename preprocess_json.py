import requests
import os
import json
import pandas as pd
import joblib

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

        emb = data.get('embedding') or (
            data.get('embeddings')[0] if data.get('embeddings') else None
        )

        if emb is None:
            raise Exception(f"Embedding failed for text: {text}")

        embeddings.append(emb)

    return embeddings


jsons = os.listdir("jsons")

my_dicts = []
chunk_id = 0

for json_file in jsons:
    with open(f"jsons/{json_file}", "r") as f:
        content = json.load(f)

    print(f"Creating embeddings for {json_file}")

    embeddings = create_embedding([c['text'] for c in content['chunks']])

    for i, chunk in enumerate(content['chunks']):
        chunk['chunk_id'] = chunk_id
        chunk['embedding'] = embeddings[i]

        chunk_id += 1
        my_dicts.append(chunk)

    #break   # remove later if you want all files


df = pd.DataFrame.from_records(my_dicts)

joblib.dump(df, 'embeddings.joblib')

print("Embeddings saved successfully.")