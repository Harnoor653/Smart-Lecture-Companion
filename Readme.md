# How to use this RAG AI Teaching assistant on your own data.

## Step 1 - Collect your videos
Move all your videos to the videos folder

## Step 2 - Convert to mp3
Convert all the video files to mp3 by running video_to_mp3 using FFMPEG.

## Step 3 - Convert all the mp3 file to json 
 Convert all the mp3 files to json by running mp3_to_json using Small model.

## Step 4 - Convert json files to Vectors
Use the file preprocess_json to convert json files to a dataframe with embeddings using nomic-embed-text.

## Step 5 - Prompt generation and feeding it to LLM

Read the joblib file and load it into thr memory. Perform similarity search using OpenAi's Model "llama3.2" .Then create a relevant prompt as per the user query and feed it to LLM.



