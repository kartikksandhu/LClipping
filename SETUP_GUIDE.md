# Setup and Usage Guide

This guide takes you from zero to automatic YouTube Shorts. You paste a YouTube or Kick link, and the system finds the best moments, cuts them into vertical clips with subtitles, and uploads them to your YouTube channel. Everything runs on your own computer with free tools.

No programming is needed. You will copy and paste a few commands. Plan for about **45 to 60 minutes** the first time, mostly waiting for downloads.

---

## How it works

```
You paste a link
   -> the video is downloaded
   -> the speech is turned into text (Whisper)
   -> a local AI (Qwen via Ollama) picks the best moments
   -> each moment is cut into a vertical clip with subtitles and a title
   -> the clips are uploaded to YouTube Shorts
```

Four programs work together:

| Program | What it does |
|---|---|
| **Docker** | Runs the other tools in a tidy, isolated way |
| **n8n** | The workflow tool that connects every step |
| **Helper** | Our small service that downloads, transcribes and edits video |
| **Ollama** | Runs the AI model on your PC |

---

## What you need

- A computer with **Windows 10/11**, macOS or Linux
- **8 GB of RAM** or more (16 GB is more comfortable)
- About **10 GB** of free disk space
- A stable internet connection (the first setup downloads a few GB)
- A **Google account** with a YouTube channel

A graphics card is not required. Without one, things run slower but still work.

---

## Step 1: Install the programs

### 1.1 Docker Desktop

1. Download it from <https://www.docker.com/products/docker-desktop/> and install it.
2. Restart your computer if it asks you to.
3. Open **Docker Desktop** and wait until it shows **Engine running**.

### 1.2 Ollama

1. Download it from <https://ollama.com> and install it.
2. Open a terminal (on Windows, search for **PowerShell**) and download the AI model:
   ```
   ollama pull qwen3.5:4b
   ```
3. Check that it worked:
   ```
   ollama list
   ```
   You should see `qwen3.5:4b` in the list.

> **Linux users:** also make Ollama listen on all addresses so Docker can reach it. Set `OLLAMA_HOST=0.0.0.0` for the Ollama service and restart it.

---

## Step 2: Get the project files

Pick **one** of these ways.

**Option A: With Git**
```
git clone https://github.com/YOUR-USERNAME/clips-yt-auto.git
cd clips-yt-auto
```

**Option B: Without Git**
1. Open the project page on GitHub.
2. Click **Code -> Download ZIP**.
3. Unzip it, and open a terminal inside the unzipped folder.

Your folder should contain these files:

```
clips-yt-auto/
├── docker-compose.yml
├── helper/
│   ├── Dockerfile
│   └── app.py
└── video-to-clips-youtube.json
```

---

## Step 3: Start everything

In the terminal, inside the project folder, run:

```
docker compose up -d --build
```

The first time takes **3 to 10 minutes**, because it downloads and builds everything. When it finishes, check that both services are running:

```
docker compose ps
```

You should see `n8n` and `helper` with the status **Up**.

Then watch the helper start:

```
docker compose logs helper --tail 10
```

Wait until you see this line:

```
Uvicorn running on http://0.0.0.0:8000
```

> **Error "port is already allocated"?** Another program is using port 5678, often an older n8n container. Run `docker ps`, find it, and stop it with `docker stop <name>`. Then run `docker compose up -d` again.

---

## Step 4: Set up n8n

1. Open **<http://localhost:5678>** in your browser.
2. Create your owner account. Any email and password work. They stay on your computer.
3. Click **Create workflow**, then open the **...** menu in the top right and choose **Import from file**.
4. Select `video-to-clips-youtube.json` from the project folder.

You will see 10 connected boxes (nodes). Don't change anything yet.

---

## Step 5: Connect your YouTube channel

You do this once. It looks long, but each step is small.

### 5.1 Create a Google Cloud project

1. Go to <https://console.cloud.google.com> and sign in.
2. Click the project selector at the top, then **New project**. Name it `clips-yt-auto` and create it.

### 5.2 Turn on the YouTube API

1. Open **APIs & Services -> Library**.
2. Search for **YouTube Data API v3** and click **Enable**.

### 5.3 Set up the consent screen

1. Open **OAuth consent screen** (newer consoles call it **Google Auth Platform**).
2. Choose **External** and fill in the required fields (app name, your email).
3. Open **Audience** (or the **Test users** section) and click **Add users**.
4. Add **your own Google email** and save.

> Skipping this step causes `Error 403: access_denied`. Your own email must be on the Test users list.

### 5.4 Create the login credentials

1. Open **Credentials -> Create credentials -> OAuth client ID**.
2. Application type: **Web application**.
3. Under **Authorized redirect URIs**, click **Add URI** and paste exactly:
   ```
   http://localhost:5678/rest/oauth2-credential/callback
   ```
4. Click **Create**. Copy the **Client ID** and **Client Secret**.

### 5.5 Connect it in n8n

1. In n8n, double-click the last node, **Upload to YouTube**.
2. Next to *Credential*, click **Create new credential**.
3. Paste the Client ID and Client Secret.
4. Click **Sign in with Google** and choose your account.
5. You will see "Google hasn't verified this app". This is normal for your own app. Click **Advanced -> Go to clips-yt-auto (unsafe)**.
6. Tick the YouTube permission boxes and click **Continue**.
7. Back in n8n, close the credential window and save the workflow.

---

## Step 6: Make your first clips

Use a **short video (5 to 10 minutes)** for your first test.

1. In n8n, click **Execute workflow** at the bottom.
2. A form opens in your browser. Paste a video link and choose a **layout**:

   | Layout | Use it for |
   |---|---|
   | `fit` | Normal horizontal videos (podcasts, tutorials, interviews). Shows the full video in the middle with a blurred background. |
   | `stack` | Streams with a facecam in a corner. Facecam on top, gameplay below. |
   | `center` | Videos where the speaker is in the middle. A plain vertical crop. |

3. Submit the form and wait.

### How long does it take?

| Step | First run | Later runs |
|---|---|---|
| Download | 1 to 5 minutes | same |
| Whisper model download | 5 to 25 minutes (only once) | none |
| Transcription | about the video's length | same |
| AI picking | 1 to 2 minutes | seconds to a minute |
| Cutting each clip | 1 to 2 minutes | same |

The first run is slow because the speech model is downloaded once. Don't cancel it, and don't click Execute again while it's running, or the work will be done twice.

You can follow what's happening with:

```
docker compose logs -f helper
```

(Press **Ctrl + C** to stop watching.)

### Where are the results?

- The finished clips are in the **`media`** folder inside the project.
- The uploads appear in **YouTube Studio -> Content**.

---

## Settings you can change

Open the **Clip** node in n8n. You will see a block of settings. These are the useful ones:

| Setting | Example | What it does |
|---|---|---|
| `layout` | `'stack'` | Choose the layout (the form normally sets this) |
| `bg` | `'black'` | Use black bars instead of the blurred background |
| `cam` | `'tl'` | Facecam corner: `tl`, `tr`, `bl`, `br` (stack layout) |
| `cam_w`, `cam_h` | `0.3` | Facecam size as a fraction of the screen |
| `sub_y` | `1300` | Subtitle height. A smaller number moves them up. |
| `words_per_line` | `4` | Words shown at once in the subtitles |
| `subs` | `false` | Turn subtitles off |
| `bar` | `false` | Turn off the progress bar |

To get a more accurate transcript, set the Whisper model to `small`. Add this to the `helper` service in `docker-compose.yml`, then run `docker compose up -d`:

```yaml
    environment:
      - WHISPER_MODEL=small
```

It is more accurate but slower, and it needs another model download.

To change how many clips you get, or their length, edit the prompt in the **Chunk** node and the number `3` in the **Pick best** node.

---

## Starting it again later

1. Open **Docker Desktop** and wait for **Engine running**.
2. Open Ollama (it normally runs in the system tray).
3. In a terminal, inside the project folder:
   ```
   docker compose up -d
   ```
4. Open <http://localhost:5678>.

To stop everything: `docker compose stop`. Your workflows and data are kept.

---

## Troubleshooting

| What you see | What to do |
|---|---|
| `Cannot GET /` in the browser | Another program is using port 5678. Stop the old n8n container (`docker ps`, then `docker stop <name>`) and run `docker compose up -d`. |
| n8n says "connection refused" or "service refused the connection" | The helper is still starting. Run `docker compose logs helper --tail 10` and wait for `Uvicorn running`. |
| Transcribing seems stuck | The first run downloads the speech model. Watch `docker compose logs -f helper` and the size of the `models` folder. Give it time. |
| Ollama error or no response | Check `ollama list` shows `qwen3.5:4b`. On Linux, set `OLLAMA_HOST=0.0.0.0`. |
| `Pick best` returns nothing | Look at the Ollama node's output. If the clips are very short, run it again. The AI is not perfect. |
| "Referenced node doesn't exist" | A node was renamed. Use the imported workflow, or restore the original node names. |
| Read file: "access not allowed" | Check that `docker-compose.yml` has `N8N_RESTRICT_FILE_ACCESS_TO=/media` and run `docker compose up -d`. |
| Google: `Error 403: access_denied` | Add your email under **Test users** on the OAuth consent screen. |
| Google: `redirect_uri_mismatch` | The redirect URL in Google must match the one n8n shows exactly. Copy it again. |
| Downloads suddenly fail | The downloader needs updating: `docker compose build --no-cache helper` and then `docker compose up -d`. |
| The clip looks wrong (face cut off, wrong crop) | Change `layout`, `cam`, `cam_w` and `cam_h` in the **Clip** node. |
| Everything was done twice | A second run was started while the first was still going. Wait for each run to finish. |

If a helper step fails, the real error message is shown in n8n and in `docker compose logs helper --tail 40`. Include it when you ask for help.

---

## Good to know

- **Uploads are private at first.** Google forces videos uploaded by an unverified app to private. Check them in YouTube Studio and make the good ones public yourself.
- **Daily limit.** The YouTube API allows roughly **6 uploads per day** by default.
- **Weekly sign-in.** While your Google app is in Testing mode, the login expires after 7 days. In the n8n credential, click **Sign in with Google** again.
- **The AI makes mistakes.** A small 4B model finds decent moments, but not always the best ones. Check the clips before publishing.
- **Respect copyright.** Only use videos you own or have permission to use. Re-uploading other people's content can lead to copyright claims or strikes on your channel.
- **Your data stays local.** Videos, transcripts and AI requests stay on your computer. Only the final upload goes to YouTube.

---

## Need to remove everything?

```
docker compose down -v
```

This removes the containers and the n8n data. The `media` and `models` folders stay on disk, so delete them yourself to free up space.
