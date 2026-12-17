import os
import uuid
import subprocess
from pathlib import Path
from fastapi import FastAPI, Request, Form, HTTPException
from fastapi.responses import HTMLResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
import yt_dlp

from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from google.oauth2.credentials import Credentials

app = FastAPI(title="Smart Video Clipper")

OUTPUT_DIR = Path("outputs")
OUTPUT_DIR.mkdir(exist_ok=True)

app.mount("/static", StaticFiles(directory="static"), name="static")
app.mount("/outputs", StaticFiles(directory="outputs"), name="outputs")
templates = Jinja2Templates(directory="templates")


def run_ffmpeg(cmd):
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def get_youtube_service():
    client_id = os.getenv("YT_CLIENT_ID")
    client_secret = os.getenv("YT_CLIENT_SECRET")
    refresh_token = os.getenv("YT_REFRESH_TOKEN")

    if not all([client_id, client_secret, refresh_token]):
        return None

    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
        scopes=["https://www.googleapis.com/auth/youtube.upload"]
    )
    return build("youtube", "v3", credentials=creds)


@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})


@app.post("/process")
async def process_video(
    url: str = Form(...),
    clip_duration: int = Form(30),
    num_clips: int = Form(3),
    auto_upload: bool = Form(False)
):
    job_id = str(uuid.uuid4())[:8]
    raw_video = OUTPUT_DIR / f"{job_id}_raw.mp4"

    ydl_opts = {
        "format": "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[height<=720][ext=mp4]/best",
        "outtmpl": str(raw_video),
        "quiet": True,
        "noplaylist": True,
    }

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            title = info.get("title", "Smart Short")
            total_duration = info.get("duration", 60)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Video download failed: {str(e)}")

    clips = []
    youtube_service = get_youtube_service() if auto_upload else None

    step = max(clip_duration, total_duration // max(num_clips, 1))
    for i in range(num_clips):
        start_time = i * step
        if start_time >= total_duration:
            break

        clip_name = f"{job_id}_short_{i+1}.mp4"
        thumb_name = f"{job_id}_thumb_{i+1}.jpg"
        clip_path = OUTPUT_DIR / clip_name
        thumb_path = OUTPUT_DIR / thumb_name

        ffmpeg_clip_cmd = [
            "ffmpeg", "-y",
            "-ss", str(start_time),
            "-i", str(raw_video),
            "-t", str(clip_duration),
            "-vf", "crop=ih*9/16:ih,scale=720:1280",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "26",
            "-c:a", "aac", "-b:a", "128k",
            str(clip_path)
        ]
        run_ffmpeg(ffmpeg_clip_cmd)

        ffmpeg_thumb_cmd = [
            "ffmpeg", "-y",
            "-ss", "2",
            "-i", str(clip_path),
            "-vframes", "1",
            str(thumb_path)
        ]
        run_ffmpeg(ffmpeg_thumb_cmd)

        short_title = f"{title[:70]} #Shorts #{i+1}"
        description = f"Auto-clipped short from: {title}\n\n#Shorts #Viral #Trending"
        upload_status = "Not uploaded"

        if youtube_service:
            try:
                body = {
                    "snippet": {
                        "title": short_title,
                        "description": description,
                        "tags": ["shorts", "viral", "clips"],
                        "categoryId": "22"
                    },
                    "status": {
                        "privacyStatus": "public",
                        "selfDeclaredMadeForKids": False
                    }
                }
                media = MediaFileUpload(str(clip_path), chunksize=-1, resumable=True)
                req = youtube_service.videos().insert(part="snippet,status", body=body, media_body=media)
                resp = req.execute()
                video_id = resp.get("id")

                if video_id and thumb_path.exists():
                    youtube_service.thumbnails().set(
                        videoId=video_id,
                        media_body=MediaFileUpload(str(thumb_path))
                    ).execute()

                upload_status = f"Uploaded: https://youtube.com/shorts/{video_id}"
            except Exception as e:
                upload_status = f"Upload failed: {str(e)}"
        elif auto_upload:
            upload_status = "YouTube API credentials missing in env"

        clips.append({
            "title": short_title,
            "video_url": f"/outputs/{clip_name}",
            "thumb_url": f"/outputs/{thumb_name}",
            "download_url": f"/download/{clip_name}",
            "upload_status": upload_status
        })

    if raw_video.exists():
        raw_video.unlink()

    return {"status": "success", "clips": clips}


@app.get("/download/{filename}")
async def download_file(filename: str):
    file_path = OUTPUT_DIR / filename
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(path=file_path, filename=filename, media_type="video/mp4")
