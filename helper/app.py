import os
import subprocess
import threading
import uuid

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

app = FastAPI()

MODEL_NAME = os.getenv("WHISPER_MODEL", "small")  # tiny / base / small / medium
_model = None
_lock = threading.Lock()

LEAD_IN = 0.25  # seconds added before the AI's start (avoids cutting the first word)
TAIL = 0.45  # seconds added after the AI's end (avoids cutting the last word)


def log(*a):
    print(*a, flush=True)


def get_model():
    global _model
    with _lock:
        if _model is None:
            from faster_whisper import WhisperModel

            log(
                f"[whisper] loading '{MODEL_NAME}' (first run downloads it, be patient)..."
            )
            _model = WhisperModel(MODEL_NAME, device="cpu", compute_type="int8")
            log("[whisper] model ready")
    return _model


def run(cmd, label):
    log(f"[{label}] start")
    p = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
    )
    lines = []
    for line in p.stdout:
        line = line.rstrip()
        if line:
            lines.append(line)
            log(f"[{label}] {line}")
    p.wait()
    if p.returncode != 0:
        raise HTTPException(
            status_code=500, detail=f"{label} failed:\n" + "\n".join(lines[-15:])
        )
    log(f"[{label}] done")


def need_file(path):
    if not os.path.exists(path):
        raise HTTPException(status_code=400, detail=f"File not found: {path}")


def transcribe_file(path, words=False, label="transcribe"):
    segs, info = get_model().transcribe(
        path, vad_filter=True, beam_size=1, word_timestamps=words
    )
    total = info.duration or 1
    out, last = [], -10
    for s in segs:
        out.append(s)
        pct = int(s.end / total * 100)
        if pct >= last + 10:
            last = pct
            log(f"[{label}] {pct}% ({s.end:.0f}s of {total:.0f}s)")
    log(f"[{label}] finished, {len(out)} segments")
    return out


class DL(BaseModel):
    url: str


class TR(BaseModel):
    path: str


class Clip(BaseModel):
    path: str
    start: float
    end: float
    layout: str = "fit"  # "fit" = full video centred, "stack" = facecam + game, "center" = plain crop
    bg: str = "blur"  # for "fit": "blur" = blurred copy of the video behind it, "black" = black bars
    cam: str = "br"  # facecam corner: tl, tr, bl, br
    cam_w: float = 0.25
    cam_h: float = 0.25
    cx: float = 0.5
    hook: str = ""  # title shown during the first 3 seconds
    subs: bool = True
    sub_y: int = 1400  # vertical position of subtitles (0 = top, 1920 = bottom)
    words_per_line: int = 3
    bar: bool = True  # thin progress bar at the top


def ts(t):
    t = max(t, 0)
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


def clean(w):
    w = w.strip().upper().replace("{", "").replace("}", "").replace("\\", "")
    return w.replace(",", "").replace(".", "").replace(";", "").replace(":", "")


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


def make_ass(words, sub_y, hook, hook_y, n):
    head = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sub,Montserrat,84,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,1,0,1,9,3,5,40,40,0,1
Style: Hook,Montserrat,58,&H00000000,&H00000000,&H0000D4FF,&H00000000,-1,0,0,0,100,100,0,0,3,20,0,5,90,90,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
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
                txt = clean(x["word"])
                if not txt:
                    continue
                parts.append(
                    "{\\c&H00FFFF&}" + txt + "{\\c&HFFFFFF&}" if j == i else txt
                )
            if not parts:
                continue
            pop = "\\fscx85\\fscy85\\t(0,90,\\fscx100\\fscy100)" if i == 0 else ""
            lines.append(
                f"Dialogue: 0,{ts(start)},{ts(end)},Sub,,0,0,0,,{{\\an5\\pos(540,{sub_y}){pop}}}"
                + " ".join(parts)
            )
    return head + "\n".join(lines) + "\n"


def build_filter(b, dur, ass):
    """Returns (filtergraph, hook_y)."""
    if b.layout == "stack":
        fx = 1 - b.cam_w if b.cam[1] == "r" else 0
        fy = 1 - b.cam_h if b.cam[0] == "b" else 0
        fc = (
            "[0:v]split=2[a][b];"
            f"[a]crop=iw*{b.cam_w}:ih*{b.cam_h}:iw*{fx}:ih*{fy},"
            "scale=1080:640:force_original_aspect_ratio=increase,crop=1080:640[cam];"
            "[b]crop=ih*1080/1280:ih,scale=1080:1280[game];"
            "[cam][game]vstack[s];"
        )
        hook_y = 640
    elif b.layout == "fit":
        if b.bg == "blur":
            fc = (
                "[0:v]split=2[bg][fg];"
                "[bg]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,"
                "boxblur=6:2,scale=1080:1920,eq=brightness=-0.12[bgb];"
                "[fg]scale=1080:1920:force_original_aspect_ratio=decrease[fgs];"
                "[bgb][fgs]overlay=(W-w)/2:(H-h)/2[s];"
            )
        else:
            fc = (
                "[0:v]scale=1080:1920:force_original_aspect_ratio=decrease,"
                "pad=1080:1920:(ow-iw)/2:(oh-ih)/2:black[s];"
            )
        hook_y = 480
    else:
        fc = f"[0:v]crop=ih*9/16:ih:(iw-ih*9/16)*{b.cx}:0,scale=1080:1920[s];"
        hook_y = 300

    fade_out = max(dur - 0.3, 0)
    post = (
        f"setsar=1,subtitles={ass},fade=t=in:d=0.3,fade=t=out:st={fade_out:.2f}:d=0.3"
    )
    if b.bar:
        fc += (
            f"[s]{post}[v0];"
            "color=c=0xFFD400:s=1080x12[bar];"
            f"[v0][bar]overlay=x='-w+w*t/{dur:.2f}':y=0:shortest=1[v]"
        )
    else:
        fc += f"[s]{post}[v]"
    return fc, hook_y


@app.get("/health")
def health():
    return {"ok": True, "model": MODEL_NAME, "model_loaded": _model is not None}


@app.post("/download")
def download(b: DL):
    out = f"/media/{uuid.uuid4().hex[:8]}.mp4"
    run(
        [
            "yt-dlp",
            "--no-playlist",
            "--no-progress",
            "-f",
            "bv*[height<=1080]+ba/b",
            "--merge-output-format",
            "mp4",
            "--remux-video",
            "mp4",
            "-o",
            out,
            b.url,
        ],
        "download",
    )
    need_file(out)
    return {"path": out}


@app.post("/transcribe")
def transcribe(b: TR):
    need_file(b.path)
    segs = transcribe_file(b.path, words=False, label="transcribe")
    return {
        "segments": [
            {"start": round(s.start, 1), "end": round(s.end, 1), "text": s.text.strip()}
            for s in segs
        ]
    }


@app.post("/clip")
def clip(b: Clip):
    need_file(b.path)
    if b.end - b.start <= 1:
        raise HTTPException(
            status_code=400, detail=f"Bad times: start={b.start} end={b.end}"
        )
    if b.cam not in ("tl", "tr", "bl", "br"):
        raise HTTPException(status_code=400, detail="cam must be tl, tr, bl or br")

    s0 = max(b.start - LEAD_IN, 0)
    dur = (b.end + TAIL) - s0

    base = b.path.replace(".mp4", f"_{int(b.start)}")
    out, wav, ass = base + ".mp4", base + ".wav", base + ".ass"

    words = []
    if b.subs:
        run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-ss",
                f"{s0:.2f}",
                "-t",
                f"{dur:.2f}",
                "-i",
                b.path,
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                wav,
            ],
            "clip-audio",
        )
        for s in transcribe_file(wav, words=True, label="clip-subs"):
            for w in s.words or []:
                if w.start is None or w.end is None or not w.word.strip():
                    continue
                words.append({"word": w.word, "start": w.start, "end": w.end})

    fc, hook_y = build_filter(b, dur, ass)
    with open(ass, "w", encoding="utf-8") as f:
        f.write(make_ass(words, b.sub_y, b.hook, hook_y, b.words_per_line))

    fade_out = max(dur - 0.3, 0)
    af = f"loudnorm=I=-16:TP=-1.5:LRA=11,afade=t=in:d=0.3,afade=t=out:st={fade_out:.2f}:d=0.3"
    try:
        run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-ss",
                f"{s0:.2f}",
                "-t",
                f"{dur:.2f}",
                "-i",
                b.path,
                "-filter_complex",
                fc,
                "-map",
                "[v]",
                "-map",
                "0:a?",
                "-af",
                af,
                "-t",
                f"{dur:.2f}",
                "-r",
                "30",
                "-pix_fmt",
                "yuv420p",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "20",
                "-c:a",
                "aac",
                "-b:a",
                "160k",
                "-movflags",
                "+faststart",
                out,
            ],
            "clip-render",
        )
    finally:
        for f in (wav, ass):
            if os.path.exists(f):
                os.remove(f)
    return {"path": out}
