# Shorts Clipper:https://video-clipper-3qfd.onrender.com/

Paste video links, the app finds hook moments, cuts vertical captioned Shorts, lets you review them, then uploads to YouTube.

**Use only videos you own or have written permission to clip.** The app asks for the creator name and your proof of permission and saves them in `permissions_log.csv`.

## One-time setup (Windows)

1. Install Python (python.org). Tick **"Add Python to PATH"**.
2. Double-click **setup.bat**. It creates the `venv` folder, installs the packages, and downloads FFmpeg into the `ffmpeg` folder (about 200 MB, one time).
3. Get a free Gemini API key at Google AI Studio.
4. YouTube upload access (Google Cloud Console):
   - Create a project and enable **YouTube Data API v3**.
   - OAuth consent screen: choose External, add your own Google account as a **test user**.
   - Credentials > Create credentials > OAuth client ID > **Desktop app**.
   - Download the JSON file. You will upload it in the app's sidebar as `client_secret.json`.

Mac/Linux: `brew install ffmpeg` (or your package manager), then `pip install -r requirements.txt`.

## Run

Double-click **start.bat** (or run `streamlit run app.py`).

The sidebar's **System check** shows whether FFmpeg and Deno were found.

A page opens in your browser.

## Daily use

1. Sidebar: paste your Gemini key, upload `client_secret.json` (first time only).
2. Tab 1: paste links, creator name, proof of permission, tick the box, click **Find hook moments**.
3. Tick the clip ideas you like (adjust start/end if needed) and click **Cut selected clips**.
4. Tab 2: watch each clip, edit title/description, choose visibility, click **Upload to YouTube**.
   The first upload opens a browser window to log in to your channel.
5. Tab 3: upload an image, choose WebP quality, then compress and download it. Images are processed temporarily on the app server; files are not kept after compression.

## Notes

- Visibility defaults to `private` so you can check the clip in YouTube Studio before making it public.
- Uploads from a new, unverified API project may be forced to private until Google audits it. Check YouTube's current API rules.
- The default API quota allows only a handful of uploads per day.
- Aim for 2-4 good clips a day, not dozens.
- Transcribing is slow on weak laptops. Use the `tiny` or `base` Whisper model.
- Keys are only held in the browser session. `token.json` (your YouTube login) is saved in this folder, so don't share the folder.
