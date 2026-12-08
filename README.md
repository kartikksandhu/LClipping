# clips-yt-auto

Paste a YouTube or Kick link, get vertical, subtitled YouTube Shorts uploaded automatically. Everything runs on your own PC with free, local tools. No paid APIs.

```
Form (video link)
  -> Download        yt-dlp
  -> Transcribe      faster-whisper (local)
  -> Chunk           split the transcript into ~8 minute windows
  -> Ollama          Qwen 3.5 4B picks the best moments (JSON)
  -> Pick best       validate, drop overlaps, keep the top 3
  -> Clip            ffmpeg: 9:16 layout, hook title, subtitles, progress bar
  -> Upload          YouTube Data API (Shorts)
```

n8n is the orchestrator. The heavy lifting (download, transcription, rendering) lives in a small **helper** service (FastAPI) that n8n calls over HTTP.

## Features

- Works with YouTube and Kick links (anything yt-dlp supports)
- Local speech-to-text with word timestamps
- Local LLM picks the clips, and its output is validated in code
- Three layouts: `fit` (full video centred, blurred or black background), `stack` (facecam on top, gameplay below) and `center` (plain 9:16 crop)
- Burned-in word-by-word captions with the spoken word highlighted
- Hook title for the first 3 seconds, fades, loudness normalisation and a progress bar
- Titles and descriptions come from the AI, with `#Shorts` added

## Requirements

- Windows, macOS or Linux with [Docker Desktop](https://www.docker.com/products/docker-desktop/)
- [Ollama](https://ollama.com) with the model pulled: `ollama pull qwen3.5:4b`
- A Google account for the YouTube upload
- Roughly 8 GB RAM. A GPU is optional, since Whisper runs on CPU by default.

## Project layout

```
clips-yt-auto/
├── docker-compose.yml
├── helper/
│   ├── Dockerfile
│   └── app.py
├── media/                 downloaded videos and finished clips (git-ignored)
├── models/                Whisper model cache (git-ignored)
└── video-to-clips-youtube.json    importable n8n workflow
```

## Setup

### 1. Docker Compose

`docker-compose.yml`:

```yaml
services:
  n8n:
    image: n8nio/n8n
    ports:
      - "5678:5678"
    environment:
      - N8N_DEFAULT_BINARY_DATA_MODE=filesystem
      - N8N_RESTRICT_FILE_ACCESS_TO=/media
    extra_hosts:
      - "host.docker.internal:host-gateway"
    volumes:
      - n8n_data:/home/node/.n8n
      - ./media:/media
    restart: unless-stopped
  helper:
    build: ./helper
    ports:
      - "8000:8000"
    volumes:
      - ./media:/media
      - ./models:/root/.cache/huggingface
    restart: unless-stopped

volumes:
  n8n_data:
```

`helper/Dockerfile`:

```dockerfile
FROM python:3.11-slim
RUN apt-get update && apt-get install -y ffmpeg fonts-montserrat fonts-dejavu-core && rm -rf /var/lib/apt/lists/*
RUN pip install fastapi uvicorn yt-dlp faster-whisper
WORKDIR /app
COPY app.py .
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
```

`helper/app.py` is the FastAPI service with the endpoints `/download`, `/transcribe`, `/clip` and `/health`.

### 2. Start it

```bash
docker compose up -d --build
docker compose logs -f helper     # wait for "Uvicorn running on http://0.0.0.0:8000"
```

Open n8n at <http://localhost:5678> and create your owner account.

### 3. Make Ollama reachable from Docker

On Windows and macOS this works out of the box through `host.docker.internal`. On Linux, set `OLLAMA_HOST=0.0.0.0` for the Ollama service.

### 4. Import the workflow

In n8n: **... -> Import from file** and choose `video-to-clips-youtube.json`.

### 5. Connect YouTube (one time)

1. In [Google Cloud Console](https://console.cloud.google.com), create a project.
2. Enable **YouTube Data API v3**.
3. Under **OAuth consent screen / Google Auth Platform**, choose **External** and add your own Google account under **Test users**.
4. Create credentials: **OAuth client ID -> Web application**, and add this redirect URI:
   `http://localhost:5678/rest/oauth2-credential/callback`
5. In n8n, open the **Upload to YouTube** node, create a YouTube credential with the Client ID and Secret, and click **Sign in with Google**. Choose **Advanced -> Continue** on the "unverified app" warning.

## Usage

1. Click **Execute workflow** in n8n. The form opens.
2. Paste a video link and choose a layout (`fit`, `stack` or `center`).
3. Wait. The first run downloads the Whisper model, and transcription on CPU takes a while.
4. Check the clips in the `media/` folder and in YouTube Studio.

## Clip options

These are set in the `Clip` node's JSON body:

| Option | Default | Description |
|---|---|---|
| `layout` | `fit` | `fit`, `stack` or `center` |
| `bg` | `blur` | For `fit`: `blur` or `black` background |
| `cam` | `br` | Facecam corner for `stack`: `tl`, `tr`, `bl`, `br` |
| `cam_w`, `cam_h` | `0.25` | Facecam size as a fraction of the frame |
| `cx` | `0.5` | Horizontal position for `center` (0 left, 1 right) |
| `hook` | empty | Title shown for the first 3 seconds |
| `subs` | `true` | Burn in subtitles |
| `sub_y` | `1400` | Subtitle height (0 top, 1920 bottom) |
| `words_per_line` | `3` | Words per caption |
| `bar` | `true` | Progress bar at the top |

The Whisper model is set with the `WHISPER_MODEL` environment variable on the helper (`tiny`, `base`, `small`, `medium`). The default is `base`.

## Troubleshooting

| Problem | Fix |
|---|---|
| `Cannot GET /` or port 5678 already in use | An older n8n container holds the port. Run `docker ps`, then `docker stop <name>`. |
| n8n: "connection refused" to the helper | The helper is still starting. Check `docker compose logs helper` for `Uvicorn running`. |
| `Transcribe` looks stuck | The first run downloads the Whisper model. Watch `docker compose logs -f helper` and the size of `models/`. |
| "Referenced node doesn't exist" | A node name doesn't match the expression. Use the imported workflow, which has matching names. |
| Read file: "access not allowed" | Make sure `N8N_RESTRICT_FILE_ACCESS_TO=/media` is set on the n8n service. |
| Google: `Error 403: access_denied` | Add your account under **Test users** on the OAuth consent screen. |
| Downloads suddenly fail | Update yt-dlp: `docker compose build --no-cache helper && docker compose up -d`. |

## Limits and good to know

- **YouTube quota:** the default is 10,000 units per day, and an upload costs about 1,600, so roughly 6 uploads per day.
- **Private uploads:** videos uploaded through the API by an unverified Google project are forced to private. Publish them manually in YouTube Studio, or complete Google's API audit.
- **Token expiry:** in Testing mode the Google login expires after 7 days. Click **Sign in with Google** again in the n8n credential.
- **Small-model quality:** a 4B model finds decent clips but can return wrong timestamps, so the output is validated and filtered in code.
- **Speed:** transcription and rendering on CPU are slow for long videos. Test with short ones first.
- **Rights:** only upload content you own or have permission to use. Re-uploading other people's streams can cause Content ID claims or strikes.

## Roadmap

- Cut dead air inside clips
- Face-tracking crop for `center`
- Optional background music
- Scheduled posting, spread across the day
- A simple web UI so n8n isn't needed to start a job

## Tech stack

n8n, Docker, FastAPI, yt-dlp, faster-whisper, ffmpeg, Ollama (Qwen 3.5 4B), YouTube Data API v3.