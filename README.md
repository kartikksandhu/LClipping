# LClipping

Paste a YouTube or Kick link, get vertical, subtitled YouTube Shorts uploaded automatically. Everything runs on your own PC with free, local tools. No paid APIs.

```
Form (link, layout, editing style, clips, privacy, upload yes/no)
  -> Settings        all your options in one node
  -> Edit style      turns the chosen style into render settings
  -> Download        yt-dlp (cached per link)
  -> Transcribe      faster-whisper (batched, cached) + loudness + scene cuts
  -> Chunk           7 minute windows with 1 minute overlap
  -> Find moments    your Ollama model picks clips by line number
  -> Rank & snap     score, snap to sentence boundaries, drop overlaps, keep the top N
  -> Write metadata  title, on-screen hook, description, hashtags
  -> Clip            ffmpeg: layout, captions, zooms, music, audio clean-up
  -> Review?         optional pause so you can skip clips
  -> Upload?         optional YouTube upload, with optional scheduling
```

n8n is the orchestrator. The heavy lifting (download, transcription, rendering) lives in a small **helper** service (FastAPI) that n8n calls over HTTP.

## Features

- Works with YouTube and Kick links (anything yt-dlp supports)
- Local speech-to-text with word timestamps
- Local LLM picks the clips, and its output is validated in code
- **Six editing styles** picked from the form: `hype`, `classic`, `clean`, `neon`, `cinematic`, `podcast`
- **Four layouts:** `fit`, `stack`, `center` (with face tracking) and `zoom`
- Word-by-word captions with the spoken word highlighted, plus colour emphasis on numbers and power words
- Punch-in zooms at cuts and on key phrases, with an optional whoosh sound effect
- Optional background music from your own files
- Dead-air trimming, hook title, fades, loudness normalisation and a progress bar
- Optional review step before upload and optional scheduled publishing
- Any Ollama model: change one line in the **Settings** node

## What changed in this version

### Editing

| Change | What it does |
|---|---|
| Editing styles | One dropdown sets captions, colour grade, zooms, pacing and progress bar together. |
| `zoom` layout | Larger picture over a blurred background. Crops the sides of widescreen video. |
| Face-tracking crop | `center` follows the main face instead of using a fixed crop. Falls back to a fixed crop if no face is found. |
| Caption emphasis | Numbers and words like "never", "million", "secret" are shown in orange and slightly larger. Add your own with `keywords`. |
| Zoom on key phrases | `emph_zoom` gives a short zoom on emphasised words (at most one every 4 seconds). |
| Punch-in zooms | `punch_in` alternates between normal and zoomed at every cut, and at least every 7 seconds. |
| Sound effects | `sfx` adds a short whoosh on zoom cuts. |
| Background music | Random or chosen track from `media/music/`, mixed under the speech. |
| Colour grades | `vivid`, `cinematic` or `bw`. |

### Clip picking

- The AI now returns **transcript line numbers** instead of timestamps. Small models get timestamps wrong far more often.
- Output is forced into a **JSON schema**, so it can't come back in the wrong shape.
- Each clip gets four scores from 0 to 10: **hook**, **payoff**, **standalone**, **emotion**. The code combines them (40% hook, 25% payoff, 20% standalone, 15% emotion) and drops anything below `min_score`.
- The system prompt tells the model to be strict and to reject greetings, sponsor reads, small talk and openings that refer back to earlier context.
- Loudness peaks and scene cuts add a small bonus when ranking.
- Times are snapped to real sentence boundaries, overlapping clips are dropped, and clips with weak openings are penalised.
- If the AI finds too few clips, a speech-pattern fallback fills up to two.

### Workflow nodes

| Node | Purpose |
|---|---|
| **Settings** | One place for model, clip length, score cut-off, facecam, music, review, scheduling and more. |
| **Edit style** | Holds the style presets. Edit them or add your own. |
| **Review?** / **Wait for review** | Optional pause that lists the clips and lets you type numbers to skip. |
| **Apply skips** | Removes skipped clips and sets publish times when scheduling is on. |
| **Upload?** | Turns the YouTube upload on or off (form question). |

### Efficiency

- **Download cache:** the same link is never downloaded twice.
- **Transcript cache:** the same video, Whisper model and keywords reuse the saved transcript. Trying another style is much faster.
- **Batched Whisper:** transcription runs in batches (`WHISPER_BATCH`, default 4).
- **One Ollama context size** for both AI steps, so Ollama doesn't reload the model in between. The model stays loaded for 10 minutes.
- **Auto-cleanup:** files in `media/` older than 7 days are deleted when a download starts.

## Requirements

- Windows, macOS or Linux with [Docker Desktop](https://www.docker.com/products/docker-desktop/)
- [Ollama](https://ollama.com) with a model pulled, for example `ollama pull qwen3.5:4b`
- A Google account for the YouTube upload
- Roughly 8 GB RAM. A GPU is optional, since Whisper runs on CPU by default.

## Project layout

```
clips-yt-auto/
├── docker-compose.yml
├── helper/
│   ├── Dockerfile
│   └── app.py
├── media/                 downloads and finished clips (git-ignored)
│   └── music/             your background tracks (mp3, wav, m4a, ogg)
├── models/                Whisper model cache (git-ignored)
└── video-to-clips-youtube.json    importable n8n workflow
```

## Setup

Plan for 45 to 60 minutes the first time, mostly waiting for downloads. You only copy and paste a few commands.

### 1. Install Docker Desktop

1. Download it from <https://www.docker.com/products/docker-desktop/> and install it.
2. Restart your computer if it asks.
3. Open **Docker Desktop** and wait until it shows **Engine running**.

### 2. Install Ollama and a model

1. Download Ollama from <https://ollama.com> and install it.
2. Open a terminal (on Windows, search for **PowerShell**) and pull a model:
   ```
   ollama pull qwen3.5:4b
   ```
3. Check it with `ollama list`.

You can use any model. A bigger one (7-8B) picks better clips if your PC can run it. Whatever you pull, put its exact name in the `model` setting of the **Settings** node later.

On Linux, also set `OLLAMA_HOST=0.0.0.0` for the Ollama service so Docker can reach it. Windows and macOS work out of the box.

### 3. Get the project files

With Git:
```
git clone https://github.com/YOUR-USERNAME/clips-yt-auto.git
cd clips-yt-auto
```
Or on GitHub click **Code -> Download ZIP**, unzip it, and open a terminal inside the folder. It should contain `docker-compose.yml`, the `helper/` folder and `video-to-clips-youtube.json`.

### 4. Start everything

In the project folder:
```
docker compose up -d --build
```
The first time takes 3 to 10 minutes. Then check:
```
docker compose ps
docker compose logs helper --tail 10
```
You should see `n8n` and `helper` as **Up**, and a line saying `Uvicorn running on http://0.0.0.0:8000`.

If you get "port is already allocated", an older n8n container holds port 5678. Run `docker ps`, then `docker stop <name>`, then `docker compose up -d` again.

### 5. Set up n8n

1. Open <http://localhost:5678> and create your owner account. Any email and password work, and they stay on your computer.
2. Click **Create workflow**, open the **...** menu at the top right and choose **Import from file**.
3. Select `video-to-clips-youtube.json`.

You should now see the connected nodes: Video Form, Settings, Edit style, Download, Transcribe, and so on, up to Upload to YouTube.

### 6. Connect YouTube (one time, only for uploading)

Skip this if you only want clips on disk. Set **Upload to YouTube?** to `no` in the form and nothing is uploaded.

1. Go to <https://console.cloud.google.com>, sign in, and create a new project (e.g. `clips-yt-auto`).
2. Open **APIs & Services -> Library**, search for **YouTube Data API v3** and click **Enable**.
3. Open **OAuth consent screen** (newer consoles call it **Google Auth Platform**), choose **External** and fill in the app name and your email.
4. Under **Audience / Test users**, add your own Google email. Skipping this causes `Error 403: access_denied`.
5. Open **Credentials -> Create credentials -> OAuth client ID**, choose **Web application**, and add this redirect URI exactly:
   `http://localhost:5678/rest/oauth2-credential/callback`
6. Copy the **Client ID** and **Client Secret**.
7. In n8n, double-click the **Upload to YouTube** node, click **Create new credential**, paste both values and click **Sign in with Google**.
8. On the "Google hasn't verified this app" screen choose **Advanced -> Go to clips-yt-auto (unsafe)**. This is normal for your own app. Tick the YouTube permissions and continue.
9. Close the credential window and save the workflow.

### 7. Optional: add background music

Create a `media/music/` folder and drop your mp3, wav, m4a or ogg files into it. Then set `music` to `"auto"` in the **Settings** node (see below).

## Usage

### First run

Use a short video (5 to 10 minutes) for your first test.

1. In n8n, click **Execute workflow**. A form opens in your browser.
2. Fill it in:
   - **Video link:** a YouTube or Kick URL.
   - **Layout:** `fit`, `stack`, `center` or `zoom` (see the table below).
   - **Editing style:** `hype`, `classic`, `clean`, `neon`, `cinematic` or `podcast`.
   - **Upload to YouTube?:** choose `no` for your first test.
   - **Max clips** and **Privacy:** as you like.
   - **Topic focus** (optional): tells the AI what to prefer, e.g. "AI, startups".
   - **Names / keywords** (optional): names and jargon so Whisper spells them right.
3. Submit and wait. Don't click Execute again while it runs, or the work is done twice.
4. Find the finished clips in the `media/` folder. If you enabled upload, they also appear in **YouTube Studio -> Content**.

| Step | First run | Later runs |
|---|---|---|
| Download | 1 to 5 minutes | skipped for the same link |
| Whisper model download | 5 to 25 minutes, once | none |
| Transcription | about the video's length | skipped for the same link |
| AI picking | 1 to 2 minutes | seconds to a minute |
| Cutting each clip | 1 to 2 minutes | same |

Follow progress with `docker compose logs -f helper` (press Ctrl + C to stop watching).

### Every day

1. Start Docker Desktop and Ollama.
2. In the project folder run `docker compose up -d`.
3. Open <http://localhost:5678>, open the workflow and click **Execute workflow**.

To stop everything: `docker compose stop`. Your workflows and data are kept.

### Changing settings

Most options live in the **Settings** node:

1. Double-click **Settings** in n8n.
2. Edit the values in the JSON (see the Settings table below).
3. Close the node and save the workflow.

For one-off tweaks without touching the other settings, use `overrides`, for example:
```
"overrides": { "words_per_line": 1, "punch_in": false, "sub_y": 1300 }
```

Other common changes:

- **Switch AI model:** set `model` in **Settings** to any model you have pulled.
- **More accurate transcripts:** add this to the `helper` service in `docker-compose.yml`, then run `docker compose up -d`:
  ```yaml
      environment:
        - WHISPER_MODEL=medium
  ```
  Larger models are slower and download once.
- **Your own style:** edit the presets in the **Edit style** node.
- **Longer or shorter clips:** change `min_seconds` and `max_seconds`.
- **Fewer, stronger clips:** raise `min_score`. More clips: lower it a little.
- **Add a facecam layout:** use `stack` and set `cam`, `cam_w`, `cam_h` in **Settings**.

### Removing everything

```
docker compose down -v
```
This removes the containers and the n8n data. The `media/` and `models/` folders stay on disk, so delete them yourself to free up space.

### Layouts

| Layout | Use it for |
|---|---|
| `fit` | Normal horizontal video. Full frame in the middle with a blurred (or black) background. |
| `stack` | Streams with a facecam in a corner. Facecam on top, gameplay below. |
| `center` | A speaker in the middle. Vertical crop that follows the face when `track` is on. |
| `zoom` | Talking-head videos where you want the picture bigger. Crops the sides. |

### Editing styles

| Style | Captions | Colour | Zooms | Extras |
|---|---|---|---|---|
| `hype` | Large, green highlight, 2 words | vivid | punch-in + key-phrase zoom | whoosh, tight cuts |
| `classic` | Yellow highlight, 3 words | none | none | progress bar |
| `clean` | Smaller, sentence case, 4 words | none | none | no bar |
| `neon` | Magenta highlight, purple outline, 2 words | vivid | punch-in | progress bar |
| `cinematic` | Clean captions, 4 words | cinematic | none | slower cuts, no bar |
| `podcast` | Text on a dark box, 3 words | none | punch-in | progress bar |

Edit the presets in the **Edit style** node.

## Settings node

| Setting | Default | What it does |
|---|---|---|
| `model` | `qwen3.5:4b` | Any Ollama model you have pulled. |
| `min_seconds`, `max_seconds` | `20`, `58` | Clip length limits. |
| `min_score` | `6.5` | Clips scoring lower are dropped. Raise it for fewer, stronger clips. |
| `cam`, `cam_w`, `cam_h` | `br`, `0.25`, `0.25` | Facecam corner and size for `stack`. |
| `bg` | `blur` | `blur` or `black` for `fit` and `zoom`. |
| `cta` | empty | Text shown in the last 2 seconds, e.g. "Follow for more". |
| `track` | `true` | Face tracking for `center`. |
| `keywords` | empty | Comma-separated words to highlight in captions. |
| `emph_zoom` | `false` | Quick zoom on emphasised words (on by default in `hype`). |
| `music` | empty | `"auto"` for a random track, or a file name from `media/music/`. |
| `music_vol` | `0.12` | Music volume under the speech. |
| `sfx` | `false` | Whoosh on zoom cuts (on by default in `hype`). |
| `review` | `false` | Pause before upload and let you skip clips. |
| `schedule_gap_hours` | `0` | If above 0, spread uploads this many hours apart. |
| `first_publish_in_hours` | `1` | Delay before the first scheduled upload. |
| `overrides` | `{}` | Any render option, applied last. Example: `{"words_per_line": 1, "punch_in": false}` |

### Render options (the `overrides` keys)

`layout`, `style` (`classic`, `hype`, `clean`, `neon`, `boxed`), `color` (`none`, `vivid`, `cinematic`, `bw`), `punch_in`, `emph_zoom`, `track`, `bg`, `cam`, `cam_w`, `cam_h`, `cx` (horizontal position for `center` without tracking), `hook`, `subs`, `sub_y`, `words_per_line`, `bar`, `trim_silence`, `max_gap`, `cta`, `keywords`, `music`, `music_vol`, `sfx`, `sfx_vol`.

### Helper environment variables

| Variable | Default | What it does |
|---|---|---|
| `WHISPER_MODEL` | `small` | `tiny`, `base`, `small` or `medium`. |
| `WHISPER_BEAM` | `1` | Higher is slightly more accurate and slower. |
| `WHISPER_BATCH` | `4` | Batch size. Set to `1` if you run out of memory. |
| `MEDIA_KEEP_DAYS` | `7` | Files in `media/` older than this are deleted. |

## Review and scheduling

- **Review:** with `review` on, the workflow pauses after rendering and shows a form listing each clip with its file path. Preview them in `media/`, type the numbers to skip (e.g. `2,3`), and submit. Open the waiting execution in n8n to find the form.
- **Scheduling:** with `schedule_gap_hours` above 0, each clip gets a publish time and is uploaded as private until then. Unverified Google projects may still force uploads to private.

## Troubleshooting

| Problem | Fix |
|---|---|
| `Cannot GET /` or port 5678 in use | An older n8n container holds the port. `docker ps`, then `docker stop <name>`. |
| n8n: "connection refused" to the helper | The helper is still starting. Check `docker compose logs helper`. |
| `Transcribe` looks stuck | First run downloads the Whisper model. Watch `docker compose logs -f helper`. |
| Out of memory while transcribing | Set `WHISPER_BATCH=1` or use a smaller `WHISPER_MODEL`. |
| Few or no clips found | Lower `min_score` slightly, or try a larger Ollama model. |
| Face tracking not following | It only works for front-facing faces. Turn `track` off and use `cx`. |
| Music not playing | Check the file is in `media/music/` and the name matches exactly. |
| "Referenced node doesn't exist" | A node was renamed. Use the imported workflow. |
| Read file: "access not allowed" | Make sure `N8N_RESTRICT_FILE_ACCESS_TO=/media` is set on the n8n service. |
| Google: `Error 403: access_denied` | Add your account under **Test users**. |
| Downloads suddenly fail | Update yt-dlp: `docker compose build --no-cache helper && docker compose up -d`. |

## Limits and good to know

- **YouTube quota:** the default is 10,000 units per day, and an upload costs about 1,600, so roughly 6 uploads per day.
- **Private uploads:** videos uploaded through the API by an unverified Google project are forced to private. Publish them in YouTube Studio, or complete Google's API audit.
- **Token expiry:** in Testing mode the Google login expires after 7 days. Click **Sign in with Google** again in the n8n credential.
- **Model quality:** small models find decent clips but not always the best ones. Check clips before publishing, or turn on `review`.
- **Speed:** transcription and rendering on CPU are slow for long videos.
- **Rights:** only upload content you own or have permission to use. Re-uploading other people's streams can cause Content ID claims or strikes.
- **Music:** only use tracks you have the rights to.

## Roadmap

- Batch mode (several links in one run)
- Auto B-roll
- Emoji in captions
- Laughter detection
- A simple web UI

## Tech stack

n8n, Docker, FastAPI, yt-dlp, faster-whisper, OpenCV, ffmpeg, Ollama, YouTube Data API v3.
