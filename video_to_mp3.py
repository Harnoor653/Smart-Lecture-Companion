import os 
import subprocess

files = os.listdir("videos")
for file in files:
    tutorial_number = file.split('#')[-1].replace('.mp4', '')
    file_name = file.split(' - Day')[0]
    file_name = file_name.replace(' _ Python Tutorial', '')
    print(tutorial_number, file_name)
    subprocess.run(["ffmpeg", "-i", f"videos/{file}", f"audios/{tutorial_number}_{file_name}.mp3"])