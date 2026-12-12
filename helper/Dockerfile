FROM python:3.11-slim
RUN apt-get update && apt-get install -y ffmpeg fonts-montserrat fonts-dejavu-core && rm -rf /var/lib/apt/lists/*
RUN pip install fastapi uvicorn yt-dlp faster-whisper opencv-python-headless numpy
WORKDIR /app
COPY app.py .
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]