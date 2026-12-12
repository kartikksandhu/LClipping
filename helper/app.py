import hashlib
import random
import re
import time
import json
import os
import subprocess
import threading

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

app = FastAPI()

MODEL_NAME = os.getenv("WHISPER_MODEL", "small")  # tiny / base / small / medium
BEAM = int(os.getenv("WHISPER_BEAM", "1"))        # 1 = fastest, 2-5 = slightly more accurate
_model = None
_lock = threading.Lock()

LEAD_IN = 0.25   # seconds added before the chosen start (don't cut the first word)
TAIL = 0.45      # seconds added after the chosen end (don't cut the last word)


def log(*a):
    print(*a, flush=True)


def get_model():
    global _model
    with _lock:
        if _model is None:
            from faster_whisper import WhisperModel

            log(f"[whisper] loading '{MODEL_NAME}' (first run downloads it)...")
            _model = WhisperModel(MODEL_NAME, device="cpu", compute_type="int8")
            log("[whisper] model ready")
    return _model


def run(cmd, label):
    """Run a command, stream its output to the log, raise a readable error on failure."""
    log(f"[{label}] start")
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    lines = []
    for line in p.stdout:
        line = line.rstrip()
        if line:
            lines.append(line)
            log(f"[{label}] {line}")
    p.wait()
    if p.returncode != 0:
        raise HTTPException(status_code=500, detail=f"{label} failed:\n" + "\n".join(lines[-15:]))
    log(f"[{label}] done")


def need_file(path):
    if not os.path.exists(path):
        raise HTTPException(status_code=400, detail=f"File not found: {path}")


def has_audio(path):
    p = subprocess.run(["ffmpeg", "-hide_banner", "-i", path], capture_output=True, text=True, errors="replace")
    return "Audio:" in (p.stderr or "")


def loudness(path):
    """Loudness of every second of the video as a z-score (positive = louder than usual)."""
    import numpy as np

    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", path, "-vn", "-ac", "1",
           "-ar", "8000", "-f", "s16le", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    rms, buf, sec = [], b"", 16000
    while True:
        chunk = p.stdout.read(sec * 60)
        if not chunk:
            break
        buf += chunk
        n = len(buf) // sec
        if n:
            arr = np.frombuffer(buf[: n * sec], dtype=np.int16).astype(np.float32).reshape(n, -1)
            rms.extend(np.sqrt((arr ** 2).mean(axis=1)).tolist())
            buf = buf[n * sec:]
    p.wait()
    if not rms:
        return []
    a = np.array(rms)
    z = (a - a.mean()) / (a.std() or 1.0)
    return [round(float(x), 2) for x in z]


class DL(BaseModel):
    url: str


class TR(BaseModel):
    path: str
    prompt: str = ""   # optional names / jargon to help Whisper spell them right


class Clip(BaseModel):
    path: str
    start: float
    end: float
    layout: str = "fit"       # "fit" = full video centred, "stack" = facecam + game, "center" = plain crop
    bg: str = "blur"          # for "fit": "blur" or "black"
    cam: str = "br"           # facecam corner: tl, tr, bl, br
    cam_w: float = 0.25
    cam_h: float = 0.25
    cx: float = 0.5
    hook: str = ""            # on-screen title for the first 3 seconds
    subs: bool = True
    sub_y: int = 0            # 0 = automatic for the layout
    words_per_line: int = 3
    bar: bool = True          # thin progress bar at the top
    words_path: str = ""      # word timings saved by /transcribe (avoids re-transcribing every clip)
    trim_silence: bool = True # cut dead air between sentences (jump-cut pacing)
    max_gap: float = 0.6      # pauses longer than this (seconds) are cut
    style: str = "classic"    # classic, hype, clean, neon, boxed
    color: str = "none"       # none, vivid, cinematic, bw
    punch_in: bool = False    # alternate zoom between cuts
    emph_zoom: bool = False   # quick zoom on numbers and keywords
    track: bool = False       # face-tracking crop for "center"
    keywords: str = ""        # comma-separated words to highlight in captions
    music: str = ""           # "" none, "auto" random from /media/music, or a file name
    music_vol: float = 0.12
    sfx: bool = False         # whoosh on zoom cuts
    sfx_vol: float = 0.5
    cta: str = ""             # optional text in the last 2 seconds, e.g. "Follow for more"


# size, highlight (BGR), outline colour, outline width, border style, uppercase, bar colour
STYLES = {
    "classic": (84, "00FFFF", "&H00000000", 9, 1, True, "0xFFD400"),
    "hype": (104, "66FF00", "&H00000000", 12, 1, True, "0x00FF66"),
    "clean": (66, "66E0FF", "&H00000000", 4, 1, False, "0xFFFFFF"),
    "neon": (88, "FF33FF", "&H00601030", 8, 1, True, "0xFF33FF"),
    "boxed": (70, "00D4FF", "&H60000000", 14, 3, False, "0x00D4FF"),
}
COLORS = {"vivid": "eq=saturation=1.3:contrast=1.08,", "cinematic": "eq=saturation=0.85:contrast=1.12,vignette,",
          "bw": "hue=s=0,eq=contrast=1.1,"}


def punch_times(ivs, total, extra=(), alt=True):
    """Zoom windows in output time: alternate at cuts (and every 7 s), plus short zooms at `extra` times."""
    wins = []
    if alt:
        marks, t = [0.0], 0.0
        for a, b in ivs:
            t += b - a
            while t - marks[-1] > 7:
                marks.append(marks[-1] + 5)
            if t - marks[-1] >= 2:
                marks.append(t)
        marks.append(total)
        wins = [(marks[i], marks[i + 1]) for i in range(1, len(marks) - 1, 2)]
    wins += [(x, min(x + 0.9, total)) for x in extra]
    wins.sort()
    return "+".join(f"between(t,{a:.2f},{b:.2f})" for a, b in wins), [a for a, _ in wins]


def cleanup():
    """Delete old downloads and clips (MEDIA_KEEP_DAYS, default 7). The music folder is never touched."""
    cutoff = time.time() - float(os.getenv("MEDIA_KEEP_DAYS", "7")) * 86400
    for f in os.listdir("/media"):
        fp = os.path.join("/media", f)
        if os.path.isfile(fp) and os.path.getmtime(fp) < cutoff:
            os.remove(fp)
            log(f"[cleanup] removed {f}")


def pick_music(name):
    d = "/media/music"
    if not name or not os.path.isdir(d):
        return ""
    files = sorted(f for f in os.listdir(d) if f.lower().endswith((".mp3", ".wav", ".m4a", ".ogg")))
    if not files:
        log("[clip] /media/music is empty")
        return ""
    if name == "auto":
        return os.path.join(d, random.choice(files))
    n = os.path.basename(name)
    return os.path.join(d, n) if n in files else ""


def scene_changes(path):
    try:
        p = subprocess.run(["ffmpeg", "-hide_banner", "-an", "-i", path, "-vf",
                            "fps=2,scale=160:-1,select='gt(scene,0.35)',showinfo", "-f", "null", "-"],
                           capture_output=True, text=True, errors="replace")
        return [round(float(m), 1) for m in re.findall(r"pts_time:([\d.]+)", p.stderr)]
    except Exception:
        return []


def face_expr(path, s0, dur, ivs):
    """ffmpeg crop-x expression that follows the main face (times remapped to the trimmed clip)."""
    try:
        import cv2
        casc = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        cap, pts, t, step = cv2.VideoCapture(path), [], 0.0, max(1.0, dur / 50)
        while t < dur:
            cap.set(cv2.CAP_PROP_POS_MSEC, (s0 + t) * 1000)
            ok, fr = cap.read()
            if ok:
                h, w = fr.shape[:2]
                g = cv2.cvtColor(cv2.resize(fr, (480, int(h * 480 / w))), cv2.COLOR_BGR2GRAY)
                f = casc.detectMultiScale(g, 1.2, 5, minSize=(30, 30))
                if len(f):
                    x, _, fw, fh = max(f, key=lambda r: r[2] * r[3])
                    pts.append((t, (x + fw / 2) / 480))
            t += step
        cap.release()
    except Exception as e:
        log(f"[track] failed: {e}")
        return None
    if len(pts) < 3:
        return None
    cs = [c for _, c in pts]
    k = [(remap(pts[i][0], ivs), sum(cs[max(i - 2, 0):i + 3]) / len(cs[max(i - 2, 0):i + 3])) for i in range(len(pts))]
    expr = f"{k[-1][1]:.3f}"
    for (t0, c0), (t1, c1) in reversed(list(zip(k, k[1:]))):
        if t1 > t0:
            expr = f"if(lt(t,{t1:.2f}),{c0:.3f}+({c1 - c0:.3f})*(t-{t0:.2f})/{t1 - t0:.2f},{expr})"
    return f"min(max(({expr})*iw-ow/2,0),iw-ow)"


# ---------------------------------------------------------------- subtitles

def ts(t):
    t = max(t, 0)
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


def clean(w, upper=True):
    w = w.strip().upper() if upper else w.strip()
    w = w.replace("{", "").replace("}", "").replace("\\", "")
    return w.replace(",", "").replace(".", "").replace(";", "").replace(":", "")


EMPH = {"never", "always", "secret", "mistake", "million", "billion", "free", "worst", "best", "stop",
        "truth", "money", "wrong", "crazy", "insane", "biggest", "nobody"}


def is_emph(word, extra=()):
    t = re.sub(r"[^\w']", "", word.lower())
    return any(c.isdigit() for c in t) or t in EMPH or t in extra


def make_groups(words, n):
    """Group words into caption lines; also break at sentence ends."""
    n = max(int(n), 1)
    groups, cur = [], []
    for w in words:
        cur.append(w)
        if len(cur) >= n or w["word"].strip()[-1:] in ".?!":
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    return groups


def make_ass(words, sub_y, hook, hook_y, n, cta="", dur=0.0, style="classic", emph=()):
    size, hi, oc, ow, bs, upper, _ = STYLES.get(style, STYLES["classic"])
    head = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sub,Montserrat,@SIZE,&H00FFFFFF,&H00FFFFFF,@OC,&H80000000,-1,0,0,0,100,100,1,0,@BS,@OW,3,5,40,40,0,1
Style: Hook,Montserrat,58,&H00000000,&H00000000,&H0000D4FF,&H00000000,-1,0,0,0,100,100,0,0,3,20,0,5,90,90,0,1
Style: Cta,Montserrat,54,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,1,0,1,7,2,5,60,60,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    for k, v in (("@SIZE", size), ("@OC", oc), ("@BS", bs), ("@OW", ow)):
        head = head.replace(k, str(v))
    lines = []
    if hook:
        h = hook.replace("{", "").replace("}", "").replace("\\", "")
        h = h.replace("\r", " ").replace("\n", " ").strip().upper()
        lines.append(
            f"Dialogue: 1,{ts(0.15)},{ts(3.2)},Hook,,0,0,0,,"
            f"{{\\an5\\pos(540,{hook_y})\\fad(200,300)\\fscx90\\fscy90\\t(0,200,\\fscx100\\fscy100)}}{h}"
        )
    for group in make_groups(words, n):
        for i, w in enumerate(group):
            start = w["start"]
            end = group[i + 1]["start"] if i + 1 < len(group) else w["end"]
            end = max(end, start + 0.08)
            parts = []
            for j, x in enumerate(group):
                txt = clean(x["word"], upper)
                if not txt:
                    continue
                hot = is_emph(x["word"], emph)
                parts.append("{\\c&H" + hi + "&}" + txt + "{\\c&HFFFFFF&}" if j == i else (
                    "{\\c&H00A5FF&\\fscx112\\fscy112}" + txt + "{\\c&HFFFFFF&\\fscx100\\fscy100}" if hot else txt))
            if not parts:
                continue
            pop = "\\fscx85\\fscy85\\t(0,90,\\fscx100\\fscy100)" if i == 0 else ""
            lines.append(
                f"Dialogue: 0,{ts(start)},{ts(end)},Sub,,0,0,0,,{{\\an5\\pos(540,{sub_y}){pop}}}"
                + " ".join(parts)
            )
    if cta and dur > 6:
        c = cta.replace("{", "").replace("}", "").replace("\\", "").replace("\n", " ").strip()
        lines.append(f"Dialogue: 1,{ts(dur - 2.3)},{ts(dur - 0.15)},Cta,,0,0,0,,"
                     f"{{\\an5\\pos(540,1700)\\fad(250,250)}}{c}")
    return head + "\n".join(lines) + "\n"


# ---------------------------------------------------------------- silence trimming

def keep_intervals(words, dur, max_gap=0.6, pad=0.12):
    """Words (times relative to clip start) -> list of (a, b) pieces to keep; long pauses are cut out."""
    cuts = []
    for x, y in zip(words, words[1:]):
        if y["start"] - x["end"] > max_gap:
            cuts.append((x["end"] + pad, y["start"] - pad))
    keep, t = [], 0.0
    for c0, c1 in cuts:
        keep.append((t, c0))
        t = c1
    keep.append((t, dur))
    return [(a, b) for a, b in keep if b - a > 0.05]


def remap(t, ivs):
    """Time in the original clip -> time in the trimmed clip."""
    acc = 0.0
    for a, b in ivs:
        if t < a:
            return acc
        if t <= b:
            return acc + (t - a)
        acc += b - a
    return acc


def pre_graph(ivs, audio):
    """Cut the kept pieces and join them. Produces [vc] (and [ac] if there is audio)."""
    n = len(ivs)
    if n == 1:
        return "[0:v]null[vc];" + ("[0:a]anull[ac];" if audio else "")
    g = f"[0:v]split={n}" + "".join(f"[sv{i}]" for i in range(n)) + ";"
    if audio:
        g += f"[0:a]asplit={n}" + "".join(f"[sa{i}]" for i in range(n)) + ";"
    for i, (a, b) in enumerate(ivs):
        g += f"[sv{i}]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[tv{i}];"
        if audio:
            g += f"[sa{i}]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS[ta{i}];"
    g += "".join(f"[tv{i}]" + (f"[ta{i}]" if audio else "") for i in range(n))
    g += f"concat=n={n}:v=1:a={1 if audio else 0}[vc]" + ("[ac];" if audio else ";")
    return g


# ---------------------------------------------------------------- layouts

def build_layout(b, src="[vc]", trackx=None):
    """Vertical 1080x1920 layout. Returns (graph ending in [s], y position of the hook title)."""
    if b.layout == "stack":
        fx = 1 - b.cam_w if b.cam[1] == "r" else 0
        fy = 1 - b.cam_h if b.cam[0] == "b" else 0
        return (
            f"{src}split=2[a][b];"
            f"[a]crop=iw*{b.cam_w}:ih*{b.cam_h}:iw*{fx}:ih*{fy},"
            "scale=1080:640:force_original_aspect_ratio=increase,crop=1080:640[cam];"
            "[b]crop=ih*1080/1280:ih,scale=1080:1280[game];"
            "[cam][game]vstack[s];"
        ), 640
    if b.layout == "zoom":
        return (
            f"{src}split=2[bg][fg];"
            "[bg]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,"
            "boxblur=6:2,scale=1080:1920,eq=brightness=-0.15[bgb];"
            "[fg]scale=-2:1350,crop='min(iw,1080)':1350[fgs];"
            "[bgb][fgs]overlay=(W-w)/2:(H-h)/2[s];"
        ), 220
    if b.layout == "fit":
        if b.bg == "blur":
            return (
                f"{src}split=2[bg][fg];"
                "[bg]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,"
                "boxblur=6:2,scale=1080:1920,eq=brightness=-0.12[bgb];"
                "[fg]scale=1080:1920:force_original_aspect_ratio=decrease[fgs];"
                "[bgb][fgs]overlay=(W-w)/2:(H-h)/2[s];"
            ), 480
        return (
            f"{src}scale=1080:1920:force_original_aspect_ratio=decrease,"
            "pad=1080:1920:(ow-iw)/2:(oh-ih)/2:black[s];"
        ), 480
    x = f"'{trackx}'" if trackx else f"(iw-ih*9/16)*{b.cx}"
    return f"{src}crop=ih*9/16:ih:{x}:0,scale=1080:1920[s];", 300


# ---------------------------------------------------------------- endpoints

@app.get("/health")
def health():
    return {"ok": True, "model": MODEL_NAME, "model_loaded": _model is not None}


def video_info(url):
    """Title and channel name (used to give the AI context and to credit the source)."""
    try:
        r = subprocess.run(["yt-dlp", "--no-playlist", "--skip-download", "--print", "%(title)s\t%(uploader)s", url],
                           capture_output=True, text=True, timeout=60, errors="replace")
        line = (r.stdout.strip().splitlines() or [""])[-1]
        title, _, uploader = line.partition("\t")
        up = uploader.strip()
        return title.strip(), ("" if up == "NA" else up)
    except Exception:
        return "", ""


@app.post("/download")
def download(b: DL):
    cleanup()
    out = f"/media/{hashlib.sha1(b.url.strip().encode()).hexdigest()[:10]}.mp4"
    if not os.path.exists(out):
        run(["yt-dlp", "--no-playlist", "--no-progress", "-f", "bv*[height<=1080]+ba/b",
         "--merge-output-format", "mp4", "--remux-video", "mp4", "-o", out, b.url], "download")
    need_file(out)
    title, uploader = video_info(b.url)
    return {"path": out, "title": title, "uploader": uploader}


@app.post("/transcribe")
def transcribe(b: TR):
    need_file(b.path)
    cache, key = b.path + ".transcript.json", [MODEL_NAME, b.prompt.strip(), "v3"]
    if os.path.exists(cache):
        with open(cache, encoding="utf-8") as f:
            saved = json.load(f)
        if saved["key"] == key and os.path.exists(saved["data"]["words_path"]):
            log("[transcribe] using cached transcript")
            return saved["data"]
    model, extra = get_model(), {}
    batch = int(os.getenv("WHISPER_BATCH", "4"))
    if batch > 1:
        from faster_whisper import BatchedInferencePipeline
        model, extra = BatchedInferencePipeline(model=model), {"batch_size": batch, "without_timestamps": False}
    segs_iter, info = model.transcribe(
        b.path, **extra, vad_filter=True, vad_parameters={"min_silence_duration_ms": 500}, beam_size=BEAM,
        word_timestamps=True, condition_on_previous_text=False, initial_prompt=(b.prompt.strip() or None))
    total = info.duration or 1
    segments, words, last = [], [], -10
    for s in segs_iter:
        segments.append({"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip()})
        for w in (s.words or []):
            if w.start is not None and w.end is not None and w.word.strip():
                words.append({"word": w.word, "start": round(w.start, 2), "end": round(w.end, 2)})
        pct = int(s.end / total * 100)
        if pct >= last + 10:
            last = pct
            log(f"[transcribe] {pct}% ({s.end:.0f}s of {total:.0f}s)")
    log(f"[transcribe] finished, {len(segments)} segments, {len(words)} words")
    words_path = b.path.rsplit(".", 1)[0] + ".words.json"
    with open(words_path, "w", encoding="utf-8") as f:
        json.dump(words, f)
    energy = loudness(b.path)
    data = {"segments": segments, "words_path": words_path, "duration": round(total, 1),
            "language": info.language, "energy": energy, "scenes": scene_changes(b.path)}
    with open(cache, "w", encoding="utf-8") as f:
        json.dump({"key": key, "data": data}, f)
    return data


@app.post("/clip")
def clip(b: Clip):
    need_file(b.path)
    if b.end - b.start <= 1:
        raise HTTPException(status_code=400, detail=f"Bad times: start={b.start} end={b.end}")
    if b.cam not in ("tl", "tr", "bl", "br"):
        raise HTTPException(status_code=400, detail="cam must be tl, tr, bl or br")

    s0 = max(b.start - LEAD_IN, 0.0)
    dur = (b.end + TAIL) - s0
    base = b.path.rsplit(".", 1)[0] + f"_{int(b.start)}_{b.layout}_{b.style}"
    out, wav, ass = base + ".mp4", base + ".wav", base + ".ass"
    audio = has_audio(b.path)

    # 1) word timings inside this clip (relative to the clip start)
    words = []
    if b.words_path and os.path.exists(b.words_path):
        with open(b.words_path, encoding="utf-8") as f:
            for w in json.load(f):
                if w["start"] >= s0 - 0.01 and w["end"] <= s0 + dur + 0.01:
                    words.append({"word": w["word"], "start": max(w["start"] - s0, 0.0), "end": max(w["end"] - s0, 0.05)})
    elif b.subs and audio:
        run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{s0:.2f}", "-t", f"{dur:.2f}",
             "-i", b.path, "-vn", "-ac", "1", "-ar", "16000", wav], "clip-audio")
        segs, _ = get_model().transcribe(wav, word_timestamps=True, vad_filter=True, beam_size=BEAM)
        for s in segs:
            for w in (s.words or []):
                if w.start is not None and w.end is not None and w.word.strip():
                    words.append({"word": w.word, "start": w.start, "end": w.end})

    # 2) cut dead air
    ivs = [(0.0, dur)]
    if b.trim_silence and len(words) > 5:
        gap = max(b.max_gap, 0.3)
        for _ in range(3):
            ivs = keep_intervals(words, dur, gap)
            if len(ivs) <= 40:
                break
            gap += 0.3
        if sum(y - x for x, y in ivs) < 12:   # never trim a clip down to almost nothing
            ivs = [(0.0, dur)]
    dur_out = sum(y - x for x, y in ivs)
    if len(ivs) > 1:
        words = [{"word": w["word"], "start": remap(w["start"], ivs), "end": remap(w["end"], ivs)} for w in words]
        log(f"[clip] trimmed {dur - dur_out:.1f}s of dead air in {len(ivs) - 1} places")

    # 3) video graph: trim -> layout -> subtitles -> fades -> progress bar
    emph = {k.strip().lower() for k in b.keywords.split(",") if k.strip()}
    trackx = face_expr(b.path, s0, dur, ivs) if (b.track and b.layout == "center") else None
    layout, hook_y = build_layout(b, trackx=trackx)
    sub_y = b.sub_y or (1400 if b.layout == "fit" else 1500)
    switches = []
    if b.punch_in or b.emph_zoom:
        ex, last = [], -9
        for w in (words if b.emph_zoom else []):
            if is_emph(w["word"], emph) and w["start"] - last > 4:
                ex.append(w["start"])
                last = w["start"]
        times, switches = punch_times(ivs, dur_out, ex, b.punch_in)
        if times:
            layout += ("[s]split[p0][p1];[p1]scale=1166:2074,crop=1080:1920[pz];"
                       f"[p0][pz]overlay=enable='{times}'[sp];")
    with open(ass, "w", encoding="utf-8") as f:
        f.write(make_ass(words if b.subs else [], sub_y, b.hook, hook_y, b.words_per_line, b.cta, dur_out, b.style, emph))
    fade_out = max(dur_out - 0.3, 0)
    post = f"setsar=1,{COLORS.get(b.color, '')}subtitles={ass},fade=t=in:d=0.3,fade=t=out:st={fade_out:.2f}:d=0.3"
    if b.bar:
        tail = (f"[s]{post}[v0];color=c={STYLES.get(b.style, STYLES['classic'])[6]}:s=1080x12[bar];"
                f"[v0][bar]overlay=x='-w+w*t/{dur_out:.2f}':y=0:shortest=1[v]")
    else:
        tail = f"[s]{post}[v]"
    if "[sp]" in layout:
        tail = tail.replace("[s]", "[sp]", 1)
    fc = pre_graph(ivs, audio) + layout + tail

    # 4) audio: gentle voice clean-up, level to the Shorts standard, fades
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{s0:.2f}", "-t", f"{dur:.2f}", "-i", b.path]
    maps = ["-map", "[v]"]
    music_in = []
    if audio:
        fmt = "aformat=sample_rates=48000:channel_layouts=stereo"
        fc += f";[ac]highpass=f=70,acompressor=threshold=0.125:ratio=3:attack=5:release=80,{fmt}[va]"
        ins = "[va]"
        mp = pick_music(b.music)
        if mp:
            music_in = ["-stream_loop", "-1", "-i", mp]
            fc += (f";[1:a]{fmt},atrim=duration={dur_out:.2f},volume={b.music_vol},"
                   f"afade=t=in:d=1,afade=t=out:st={max(dur_out - 1.5, 0):.2f}:d=1.2[mu]")
            ins += "[mu]"
        for k, t in enumerate(switches[:12] if b.sfx else []):
            ms = int(t * 1000)
            fc += (f";anoisesrc=d=0.4:c=pink:r=48000:a=0.6,bandpass=f=2000:w=1800,afade=t=in:d=0.2,"
                   f"afade=t=out:st=0.2:d=0.2,volume={b.sfx_vol},adelay={ms},{fmt}[fx{k}]")
            ins += f"[fx{k}]"
        n = ins.count("[")
        fc += (f";{ins}amix=inputs={n}:duration=first:normalize=0[mix]" if n > 1 else ";[va]anull[mix]")
        fc += f";[mix]loudnorm=I=-14:TP=-1.5:LRA=11,afade=t=in:d=0.3,afade=t=out:st={fade_out:.2f}:d=0.3[aout]"
        maps += ["-map", "[aout]"]
    cmd += music_in + ["-filter_complex", fc] + maps + ["-t", f"{dur_out:.2f}", "-r", "30", "-pix_fmt", "yuv420p",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "19"]
    if audio:
        cmd += ["-c:a", "aac", "-b:a", "160k"]
    cmd += ["-movflags", "+faststart", out]
    try:
        run(cmd, "clip-render")
    finally:
        for f in (wav, ass):
            if os.path.exists(f):
                os.remove(f)
    return {"path": out, "duration": round(dur_out, 1)}
