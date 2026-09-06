import whisper 

model = whisper.load_model("large-v2")

result = model.transcribe(audio=r"D:\Work\Harnoor\DATA SCI COURSE\project\audios\9_Typecasting in Python  Python Tutorial.mp3" , language = "hi", task ="translate", word_timestamps=False )
print(result["segments"])
chunks=[]
for segment in result["segments"]:
    chunks.append({"start": segment["start"] ,"end": segment["end"], "text": segment["text"]})

print(chunks)