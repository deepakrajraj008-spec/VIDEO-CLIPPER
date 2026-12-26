"""Shorts Clipper - paste links, find hook moments, cut vertical Shorts, review, upload.

Run:  streamlit run app.py
Use ONLY with videos you own or have permission to clip.
"""
import csv
import base64
import hashlib
import html
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import streamlit as st

APP_DIR = Path(__file__).parent
# Downloads go outside Desktop/OneDrive so sync and antivirus don't lock the files
DATA_DIR = Path.home() / "shorts_clipper_data"
WORK = DATA_DIR / "work"
CLIPS = DATA_DIR / "clips"
WORK.mkdir(parents=True, exist_ok=True)
CLIPS.mkdir(parents=True, exist_ok=True)
TOKEN = APP_DIR / "token.json"
SECRET = APP_DIR / "client_secret.json"
UPLOAD_LOG = APP_DIR / "uploads_log.json"
PERMISSION_LOG = APP_DIR / "permissions_log.csv"
SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]

st.set_page_config(page_title="Shorts Clipper", layout="wide")
st.session_state.setdefault("cands", [])
st.session_state.setdefault("trans", {})
st.session_state.setdefault("clips", [])
st.session_state.setdefault("run", 0)

BRAND_LOGO = base64.b64encode((APP_DIR / "clipper-logo.svg").read_bytes()).decode("ascii")
st.markdown(
    f"""
    <style>
    [data-testid="stAppViewContainer"] {{
        background:
            radial-gradient(850px circle at 8% 0%, rgba(37, 99, 235, .13), transparent 58%),
            radial-gradient(760px circle at 100% 10%, rgba(124, 58, 237, .11), transparent 55%);
    }}
    [data-testid="stAppViewContainer"]::after {{
        content: "";
        position: fixed;
        width: min(62vw, 680px);
        aspect-ratio: 1;
        top: 54%;
        left: 58%;
        transform: translate(-50%, -50%);
        background: url("data:image/svg+xml;base64,{BRAND_LOGO}") center / contain no-repeat;
        opacity: .045;
        pointer-events: none;
        z-index: 0;
    }}
    [data-testid="stAppViewContainer"] > .main {{
        position: relative;
        z-index: 1;
    }}
    .clipper-brand {{
        display: flex;
        align-items: center;
        gap: 16px;
        margin: 0 0 1.25rem;
    }}
    .clipper-brand img {{
        width: 68px;
        height: 68px;
        filter: drop-shadow(0 8px 18px rgba(37, 99, 235, .24));
    }}
    .clipper-brand h1 {{
        margin: 0;
        font-size: 2rem;
        letter-spacing: -.04em;
    }}
    .clipper-brand p {{
        margin: .25rem 0 0;
        opacity: .72;
    }}
    @media (max-width: 640px) {{
        [data-testid="stAppViewContainer"]::after {{
            width: 90vw;
            left: 50%;
            opacity: .035;
        }}
    }}
    </style>
    <div class="clipper-brand">
        <img src="data:image/svg+xml;base64,{BRAND_LOGO}" alt="Shorts Clipper logo">
        <div><h1>Shorts Clipper</h1><p>Find the moment. Make it a Short.</p></div>
    </div>
    """,
    unsafe_allow_html=True,
)


# ---------------------------------------------------------------- FFmpeg / tools
def find_ffmpeg():
    """Find ffmpeg: project folder first (setup.bat puts it there), then PATH, then the pip fallback."""
    exe = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    for p in (APP_DIR / "ffmpeg" / "bin" / exe, APP_DIR / "ffmpeg" / exe):
        if p.exists():
            return str(p)
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def ffmpeg_has_subtitles(path):
    """Burned-in captions need the 'subtitles' filter (libass)."""
    try:
        r = subprocess.run([path, "-hide_banner", "-filters"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=30)
        return " subtitles " in r.stdout
    except Exception:
        return False


FFMPEG = find_ffmpeg()
HAS_SUBS = bool(FFMPEG) and ffmpeg_has_subtitles(FFMPEG)
# Make ffmpeg (for yt-dlp) and the venv's deno (yt-dlp's YouTube JS runtime) visible to child processes
_extra = [str(Path(sys.executable).parent)]
if FFMPEG:
    _extra.append(str(Path(FFMPEG).parent))
os.environ["PATH"] = os.pathsep.join(_extra + [os.environ.get("PATH", "")])


def need_ffmpeg():
    if not FFMPEG:
        raise RuntimeError("FFmpeg was not found. Run setup.bat again (it downloads FFmpeg into the 'ffmpeg' folder).")
    return FFMPEG


def compress_image(image_data, extension, quality):
    """Convert an uploaded image to WebP and return the compressed bytes."""
    with tempfile.TemporaryDirectory(prefix="image-compress-", dir=WORK) as temp_dir:
        source = Path(temp_dir) / f"source.{extension}"
        output = Path(temp_dir) / "compressed.webp"
        source.write_bytes(image_data)
        cmd = [
            need_ffmpeg(), "-y", "-nostdin", "-hide_banner", "-loglevel", "error",
            "-i", str(source), "-frames:v", "1", "-c:v", "libwebp",
            "-quality", str(quality), "-compression_level", "6", str(output),
        ]
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("Image compression took too long. Try a smaller image.") from exc
        if result.returncode != 0:
            detail = result.stderr.strip()[-800:]
            raise RuntimeError("Could not compress this image." + (f" {detail}" if detail else ""))
        if not output.is_file() or output.stat().st_size == 0:
            raise RuntimeError("FFmpeg did not produce a compressed image.")
        return output.read_bytes()


# ---------------------------------------------------------------- helpers
def srt_time(t):
    t = max(t, 0)
    ms = int(round((t - int(t)) * 1000))
    s = int(t)
    return f"{s // 3600:02d}:{(s % 3600) // 60:02d}:{s % 60:02d},{ms:03d}"


_last_pct = {}


def term(label, p):
    """Print progress to the terminal every 5%."""
    pct = int(p * 100) // 5 * 5
    if _last_pct.get(label) != pct:
        _last_pct[label] = pct
        print(f"[{label}] {pct}%", flush=True)


def download(url, height=720, on_progress=None):
    import yt_dlp

    last = [0.0]

    def hook(d):
        if on_progress and d.get("status") == "downloading" and time.time() - last[0] > 0.5:
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            if total:
                last[0] = time.time()
                on_progress(min(d["downloaded_bytes"] / total, 1.0))

    opts = {
        "progress_hooks": [hook],
        "format": f"bv*[height<={height}]+ba/b[height<={height}]/b",
        "merge_output_format": "mp4",
        "outtmpl": str(WORK / "%(id)s.%(ext)s"),
        "quiet": True,
        "noprogress": True,
        "noplaylist": True,
        "concurrent_fragment_downloads": 1,
        "retries": 10,
        "fragment_retries": 10,
        "file_access_retries": 10,
    }
    if FFMPEG:
        opts["ffmpeg_location"] = str(Path(FFMPEG).parent)
    with yt_dlp.YoutubeDL(opts) as y:
        info = y.extract_info(url, download=True)
    path = info["requested_downloads"][0]["filepath"]
    return info["id"], info.get("title", ""), path


@st.cache_resource
def load_whisper(size):
    from faster_whisper import WhisperModel

    return WhisperModel(size, device="cpu", compute_type="int8")


def load_audio(path):
    """Read audio with FFmpeg (16 kHz mono) so we don't depend on the 'av' package."""
    import numpy as np

    cmd = [need_ffmpeg(), "-nostdin", "-i", path, "-vn", "-f", "s16le", "-ac", "1", "-ar", "16000", "-"]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0:
        raise RuntimeError("FFmpeg could not read the audio: " + r.stderr.decode(errors="ignore")[-500:])
    return np.frombuffer(r.stdout, np.int16).astype(np.float32) / 32768.0


def transcribe(path, size, on_progress=None):
    cache = Path(path).with_suffix(".transcript.json")
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    audio = load_audio(path)
    total = max(len(audio) / 16000, 1)
    segments, _ = load_whisper(size).transcribe(audio, vad_filter=True)
    out = []
    for s in segments:
        out.append({"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip()})
        if on_progress:
            on_progress(min(s.end / total, 1.0))
    cache.write_text(json.dumps(out), encoding="utf-8")
    return out


PROMPT = """You pick YouTube Shorts clips from a video transcript.
Return ONLY a JSON list of up to {n} objects with keys:
start, end (seconds, numbers), hook (the opening line or an on-screen hook, under 10 words),
title (under 70 characters), score (1-10), reason (one short sentence).
Rules: each clip is 20-{maxlen} seconds long; it starts exactly at a strong hook sentence;
it makes sense without extra context; it ends on a payoff; clips do not overlap.
Transcript lines look like [start-end] text.

{transcript}
"""


def rank_clips(api_key, model, segs, per_window, maxlen):
    from google import genai

    client = genai.Client(api_key=api_key)
    windows, cur, wstart = [], [], None
    for s in segs:
        if wstart is None:
            wstart = s["start"]
        if s["start"] - wstart > 900 and cur:
            windows.append(cur)
            cur, wstart = [], s["start"]
        cur.append(s)
    if cur:
        windows.append(cur)

    results = []
    for w in windows:
        text = "\n".join(f"[{s['start']:.0f}-{s['end']:.0f}] {s['text']}" for s in w)
        resp = client.models.generate_content(
            model=model,
            contents=PROMPT.format(n=per_window, maxlen=maxlen, transcript=text),
            config={"response_mime_type": "application/json"},
        )
        try:
            items = json.loads(resp.text)
        except Exception:
            continue
        for it in items:
            try:
                a, b = float(it["start"]), float(it["end"])
                b = min(b, a + maxlen)
                if b - a < 10:
                    continue
                results.append(
                    {
                        "start": a,
                        "end": b,
                        "hook": str(it.get("hook", "")),
                        "title": str(it.get("title", ""))[:100],
                        "score": float(it.get("score", 0)),
                        "reason": str(it.get("reason", "")),
                    }
                )
            except Exception:
                continue
    return sorted(results, key=lambda r: r["score"], reverse=True)


def fmt(t):
    t = int(t)
    h, m, sec = t // 3600, (t % 3600) // 60, t % 60
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def ass_time(t):
    cs = int(round(max(t, 0) * 100))
    return f"{cs // 360000}:{(cs // 6000) % 60:02d}:{(cs // 100) % 60:02d}.{cs % 100:02d}"


def clean(text):
    return " ".join(str(text).replace("{", "(").replace("}", ")").replace("\\", "").split())


def write_ass(segs, start, end, hook, hook_secs, captions, cap_size, path):
    """Big hook text at the top for the first seconds + short 4-word captions near the bottom."""
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,Arial,{cap_size},&H00FFFFFF,&H000000FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,6,2,2,70,70,340,1
Style: Hook,Arial,{int(cap_size * 1.35)},&H0000FFFF,&H000000FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,8,3,8,70,70,230,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = []
    hook = clean(hook).upper()
    if hook:
        ev.append(
            "Dialogue: 1," + ass_time(0) + "," + ass_time(min(hook_secs, end - start))
            + ",Hook,,0,0,0,,{\\fad(120,250)\\fscx70\\fscy70\\t(0,150,\\fscx100\\fscy100)}" + hook
        )
    if captions:
        for sg in segs:
            if sg["end"] <= start or sg["start"] >= end:
                continue
            words = clean(sg["text"]).upper().split()
            if not words:
                continue
            dur = max(sg["end"] - sg["start"], 0.1)
            n = len(words)
            for k in range(0, n, 4):
                chunk = words[k:k + 4]
                t0 = sg["start"] + dur * k / n
                t1 = sg["start"] + dur * (k + len(chunk)) / n
                if t1 <= start or t0 >= end:
                    continue
                ev.append(
                    "Dialogue: 0," + ass_time(max(t0, start) - start) + "," + ass_time(min(t1, end) - start)
                    + ",Cap,,0,0,0,," + " ".join(chunk)
                )
    path.write_text(head + "\n".join(ev) + "\n", encoding="utf-8")


# label -> (crf, x264 preset). Lower crf = better quality, bigger file.
QUALITY = {
    "High (slower, best quality)": (18, "medium"),
    "Balanced": (21, "fast"),
    "Fast (smaller file)": (24, "veryfast"),
}


def cut_clip(src, segs, start, end, out, opt):
    ff = need_ffmpeg()
    use_subs = HAS_SUBS and (opt["captions"] or opt["hook"])
    if use_subs:
        write_ass(segs, start, end, opt["hook"], opt["hook_secs"], opt["captions"], opt["cap_size"], WORK / "clip.ass")
    subs = ",subtitles=clip.ass" if use_subs else ""  # relative name: avoids Windows drive-letter (C:) escaping problems
    if opt["layout"] == "blur":
        graph = (
            "[0:v]split=2[a][b];"
            "[a]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=30:6,eq=brightness=-0.1[bg];"
            "[b]scale=1080:1920:force_original_aspect_ratio=decrease:flags=lanczos[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2{subs}[v]"
        )
    else:
        graph = (
            f"[0:v]crop='min(iw,ih*9/16)':'min(ih,iw*16/9)':x='(iw-ow)*{opt['crop_x']}':y='(ih-oh)/2',"
            f"scale=1080:1920:flags=lanczos{subs}[v]"
        )
    crf, preset = opt["quality"]
    cmd = [
        ff, "-y", "-nostdin", "-ss", str(start), "-i", str(src), "-t", str(end - start),
        "-filter_complex", graph, "-map", "[v]", "-map", "0:a?",
        "-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out),
    ]
    r = subprocess.run(cmd, cwd=WORK, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-800:])


def log_permission(url, creator, proof):
    new = not PERMISSION_LOG.exists()
    with open(PERMISSION_LOG, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["time", "url", "creator", "proof_of_permission"])
        w.writerow([dt.datetime.now().isoformat(timespec="seconds"), url, creator, proof])


def uploads_today():
    if not UPLOAD_LOG.exists():
        return 0
    today = dt.date.today().isoformat()
    return sum(1 for d in json.loads(UPLOAD_LOG.read_text()) if d == today)


def log_upload():
    data = json.loads(UPLOAD_LOG.read_text()) if UPLOAD_LOG.exists() else []
    data.append(dt.date.today().isoformat())
    UPLOAD_LOG.write_text(json.dumps(data))


def youtube_service():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    creds = Credentials.from_authorized_user_file(str(TOKEN), SCOPES) if TOKEN.exists() else None
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
    elif not creds or not creds.valid:
        flow = InstalledAppFlow.from_client_secrets_file(str(SECRET), SCOPES)
        creds = flow.run_local_server(port=0)  # opens your browser once to log in
    TOKEN.write_text(creds.to_json())
    return build("youtube", "v3", credentials=creds)


def upload_video(path, title, desc, privacy):
    from googleapiclient.http import MediaFileUpload

    yt = youtube_service()
    body = {
        "snippet": {"title": title[:100], "description": desc, "categoryId": "20"},
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False},
    }
    req = yt.videos().insert(part="snippet,status", body=body, media_body=MediaFileUpload(path, chunksize=-1, resumable=True))
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    return resp["id"]


# ---------------------------------------------------------------- saved settings
SETTINGS = DATA_DIR / "settings.json"


def load_settings():
    try:
        return json.loads(SETTINGS.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_key():
    SETTINGS.write_text(json.dumps({"gemini_key": st.session_state.get("gkey", "")}), encoding="utf-8")
    st.session_state["key_msg"] = "Saved on this computer."


def _forget_key():
    SETTINGS.unlink(missing_ok=True)
    st.session_state["gkey"] = ""
    st.session_state["key_msg"] = "Saved key removed."


st.session_state.setdefault("gkey", os.getenv("GEMINI_API_KEY") or load_settings().get("gemini_key", ""))


# ---------------------------------------------------------------- sidebar
with st.sidebar:
    st.header("Settings")
    gemini_key = st.text_input("Gemini API key", type="password", key="gkey")
    b1, b2 = st.columns(2)
    b1.button("Save key", on_click=_save_key)
    b2.button("Forget key", on_click=_forget_key)
    if st.session_state.get("key_msg"):
        st.caption(st.session_state.pop("key_msg"))
    st.caption("Saved as plain text in your user folder (shorts_clipper_data). Don't share that folder.")
    model_name = st.text_input("Gemini model", "gemini-3.5-flash-lite")
    whisper_size = st.selectbox("Whisper model", ["tiny", "base", "small"], index=1)
    quality = st.selectbox("Download quality (max height)", [480, 720, 1080], index=2)
    per_window = st.slider("Clip ideas per 15 min of video", 1, 5, 3)
    maxlen = st.slider("Max clip length (seconds)", 20, 60, 45)
    st.divider()
    st.subheader("Look and quality")
    layout_label = st.selectbox("Layout", ["Blurred background (full video visible)", "Center crop (fills the screen)"])
    layout = "blur" if layout_label.startswith("Blurred") else "crop"
    crop_x = st.slider("Crop position (left to right)", 0, 100, 50) / 100 if layout == "crop" else 0.5
    captions_on = st.checkbox("Burn in captions", value=True)
    cap_size = st.slider("Caption size", 50, 100, 72)
    hook_secs = st.slider("Hook text on screen (seconds)", 1.5, 6.0, 3.5, step=0.5)
    quality_label = st.selectbox("Output video quality", list(QUALITY), index=0)
    st.divider()
    st.subheader("YouTube upload")
    up = st.file_uploader("client_secret.json (OAuth, from Google Cloud)", type="json")
    if up:
        SECRET.write_bytes(up.getvalue())
    st.write("client_secret.json: " + ("found" if SECRET.exists() else "missing"))
    st.write("Logged in: " + ("yes" if TOKEN.exists() else "not yet (happens on first upload)"))
    st.divider()
    st.subheader("System check")
    st.write("FFmpeg: " + (f"found ({FFMPEG})" if FFMPEG else "MISSING - run setup.bat"))
    if FFMPEG and not HAS_SUBS:
        st.warning("This FFmpeg build has no caption support (libass). Clips will be cut WITHOUT captions/hook text. Run setup.bat to get a full build.")
    st.write("Deno (YouTube downloads): " + ("found" if shutil.which("deno") else "not found - run setup.bat"))
    st.caption("Keys stay on this computer. Nothing is sent anywhere except to Google and the video sites.")

if not FFMPEG:
    st.error("FFmpeg is missing, so downloading, transcribing and cutting will fail. Close this window and run setup.bat.")
tab1, tab2, tab3 = st.tabs(["1. Find clips", "2. Review and upload", "3. Image compressor"])

# ---------------------------------------------------------------- tab 1
with tab1:
    links = st.text_area("Video links (one per line)", height=120)
    creator = st.text_input("Creator name (used for credit in the description)")
    proof = st.text_input("Proof of permission (e.g. 'DM on 12 Dec', link to clipping policy)")
    ok = st.checkbox("I own these videos or have the creator's permission to clip them.")

    if st.button("Find hook moments", type="primary"):
        urls = [u.strip() for u in links.splitlines() if u.strip()]
        if not urls or not creator or not proof or not ok:
            st.error("Add links, creator name, proof of permission, and tick the box.")
        elif not gemini_key:
            st.error("Add your Gemini API key in the sidebar.")
        else:
            st.session_state.cands = []
            st.session_state.run += 1
            for url in urls:
                with st.status(f"Processing {url}", expanded=True) as status:
                    try:
                        dbar = st.progress(0.0, text="Downloading... 0%")
                        vid, vtitle, path = download(
                            url, quality, lambda p: (dbar.progress(p, text=f"Downloading... {int(p * 100)}%"), term("download", p))
                        )
                        dbar.progress(1.0, text="Download done")
                        log_permission(url, creator, proof)
                        print("[transcribe] starting (first run downloads the Whisper model)...", flush=True)
                        tbar = st.progress(0.0, text="Transcribing... 0% (first run also downloads the Whisper model)")
                        segs = transcribe(
                            path, whisper_size, lambda p: (tbar.progress(p, text=f"Transcribing... {int(p * 100)}%"), term("transcribe", p))
                        )
                        tbar.progress(1.0, text="Transcription done")
                        st.session_state.trans[vid] = segs
                        st.write("Asking Gemini for the best hooks...")
                        ranked = rank_clips(gemini_key, model_name, segs, per_window, maxlen)
                        dur = max([sg["end"] for sg in segs] + [1.0])
                        for r in ranked:
                            st.session_state.cands.append(
                                {**r, "vid": vid, "vtitle": vtitle, "path": path, "creator": creator, "url": url, "duration": dur}
                            )
                        status.update(label=f"Done: {vtitle or url} ({len(ranked)} ideas)", state="complete")
                    except Exception as e:
                        status.update(label=f"Failed: {url}", state="error")
                        st.error(str(e))

    cands = st.session_state.cands
    if cands:
        run = st.session_state.run
        st.subheader(f"{len(cands)} clip ideas")

        # one timeline bar per video: each block is a suggested clip (greener = higher score)
        for vid in dict.fromkeys(c["vid"] for c in cands):
            group = [(i, c) for i, c in enumerate(cands) if c["vid"] == vid]
            dur = group[0][1]["duration"]
            blocks = ""
            for i, c in group:
                left = c["start"] / dur * 100
                width = max((c["end"] - c["start"]) / dur * 100, 0.8)
                hue = int(120 * min(max(c["score"], 0), 10) / 10)
                tip = html.escape(f"#{i + 1}: {c['title']}", quote=True)
                blocks += (
                    f'<div title="{tip}" style="position:absolute;left:{left:.2f}%;width:{width:.2f}%;top:3px;bottom:3px;'
                    f'background:hsl({hue},70%,42%);border-radius:4px;color:#fff;font-size:11px;text-align:center;'
                    f'line-height:22px;overflow:hidden">{i + 1}</div>'
                )
            st.markdown(f"**Timeline: {group[0][1]['vtitle']}** ({fmt(dur)})")
            st.markdown(
                f'<div style="position:relative;height:28px;background:rgba(128,128,128,.25);border-radius:6px">{blocks}</div>'
                f'<div style="display:flex;justify-content:space-between;font-size:12px;opacity:.7"><span>0:00</span><span>{fmt(dur)}</span></div>',
                unsafe_allow_html=True,
            )

        for i, c in enumerate(cands):
            with st.container(border=True):
                left_col, right_col = st.columns([3, 2])
                left_col.checkbox(f"#{i + 1}  {c['title']}  (score {c['score']:.0f})", key=f"sel{run}_{i}")
                rng = left_col.slider(
                    "Clip range (seconds)", 0.0, float(max(c["duration"], c["end"] + 1)),
                    (float(c["start"]), float(c["end"])), step=0.5, key=f"r{run}_{i}",
                )
                left_col.caption(f"{fmt(rng[0])} to {fmt(rng[1])}  ({rng[1] - rng[0]:.0f} s)  |  {c['reason']}")
                if rng[1] - rng[0] > 60:
                    left_col.warning("Longer than 60 s - it may not count as a Short.")
                right_col.text_input("Hook text on screen", c["hook"], key=f"h{run}_{i}")
                if right_col.checkbox("Preview source clip", key=f"pv{run}_{i}"):
                    right_col.video(c["path"], start_time=int(rng[0]), end_time=int(rng[1]))

        if st.button("Cut selected clips"):
            made = 0
            for i, c in enumerate(cands):
                if not st.session_state.get(f"sel{run}_{i}"):
                    continue
                s_, e_ = st.session_state[f"r{run}_{i}"]
                hook = st.session_state[f"h{run}_{i}"]
                out = CLIPS / f"{c['vid']}_{int(s_)}_{int(e_)}.mp4"
                opt = {
                    "hook": hook, "hook_secs": hook_secs, "captions": captions_on, "cap_size": cap_size,
                    "layout": layout, "crop_x": crop_x, "quality": QUALITY[quality_label],
                }
                try:
                    with st.spinner(f"Cutting #{i + 1} {c['title']}..."):
                        cut_clip(c["path"], st.session_state.trans[c["vid"]], s_, e_, out, opt)
                    desc = (
                        f"{hook}\n\nClip from \"{c['vtitle']}\" by {c['creator']}\n"
                        f"Original: {c['url']}\nUsed with permission.\n\n#Shorts #gaming"
                    )
                    st.session_state.clips.append({"path": str(out), "title": c["title"], "desc": desc})
                    made += 1
                except Exception as ex:
                    st.error(f"Cut failed: {ex}")
            st.success(f"{made} clip(s) ready. Go to the Review and upload tab.")

# ---------------------------------------------------------------- tab 2
with tab2:
    clips = st.session_state.clips
    if not clips:
        st.info("No clips yet. Cut some in tab 1.")
    n_today = uploads_today()
    if n_today >= 4:
        st.warning(f"You already uploaded {n_today} today. Posting many similar clips a day can get flagged as spam.")
    for i, c in enumerate(clips):
        with st.container(border=True):
            v, form = st.columns([1, 2])
            v.video(c["path"])
            title = form.text_input("Title", c["title"], key=f"t{i}")
            desc = form.text_area("Description", c["desc"], key=f"d{i}", height=140)
            privacy = form.selectbox("Visibility", ["private", "unlisted", "public"], key=f"p{i}")
            if form.button("Upload to YouTube", key=f"u{i}"):
                if not SECRET.exists():
                    form.error("Upload client_secret.json in the sidebar first.")
                else:
                    try:
                        with st.spinner("Uploading..."):
                            vid_id = upload_video(c["path"], title, desc, privacy)
                        log_upload()
                        form.success(f"Uploaded: https://youtube.com/shorts/{vid_id}")
                    except Exception as ex:
                        form.error(str(ex))

# ---------------------------------------------------------------- tab 3
with tab3:
    st.subheader("Compress an image")
    st.caption("Convert an image to WebP and download a smaller file. Images are processed on this app server; temporary files are removed after compression.")
    image_upload = st.file_uploader(
        "Choose an image (JPG, PNG, WebP, BMP or TIFF)",
        type=["jpg", "jpeg", "png", "webp", "bmp", "tif", "tiff"],
        key="image_compressor_upload",
    )
    image_quality = st.slider("WebP quality", 30, 95, 78, help="Lower quality creates smaller files.")

    if image_upload:
        image_bytes = image_upload.getvalue()
        if len(image_bytes) > 20 * 1024 * 1024:
            st.error("Image is larger than 20 MB. Choose a smaller file.")
            st.session_state.pop("compressed_image", None)
        else:
            signature = hashlib.sha256(image_bytes).hexdigest() + f":{image_quality}"
            saved_image = st.session_state.get("compressed_image")
            if saved_image and saved_image["signature"] != signature:
                st.session_state.pop("compressed_image", None)

            before, after = st.columns(2)
            with before:
                st.image(image_bytes, caption=f"Original · {len(image_bytes) / 1024:.1f} KB", use_container_width=True)
            with after:
                saved_image = st.session_state.get("compressed_image")
                if saved_image:
                    saved_bytes = saved_image["data"]
                    reduction = max(0, round((1 - len(saved_bytes) / len(image_bytes)) * 100))
                    st.image(saved_bytes, caption=f"WebP · {len(saved_bytes) / 1024:.1f} KB · {reduction}% smaller", use_container_width=True)
                else:
                    st.info("Compress to preview the WebP result.")

            if st.button("Compress image", type="primary", key="compress_image_button"):
                extension = Path(image_upload.name).suffix.lower().lstrip(".")
                if extension == "jpeg":
                    extension = "jpg"
                try:
                    with st.spinner("Compressing image..."):
                        compressed_data = compress_image(image_bytes, extension, image_quality)
                    st.session_state["compressed_image"] = {
                        "signature": signature,
                        "data": compressed_data,
                    }
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))

            saved_image = st.session_state.get("compressed_image")
            if saved_image and saved_image["signature"] == signature:
                output_name = Path(image_upload.name).stem + "-compressed.webp"
                st.download_button(
                    "Download compressed WebP",
                    data=saved_image["data"],
                    file_name=output_name,
                    mime="image/webp",
                    key="download_compressed_image",
                )
    else:
        st.session_state.pop("compressed_image", None)
