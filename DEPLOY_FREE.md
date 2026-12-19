# Free Setup & Hosting Guide (Vibe Pettige V5)

## 1. Option A — Free 24/7 Cloud Hosting on Hugging Face Spaces (Gradio + ZeroGPU Free, Zero Card)
1. Create a Space at `huggingface.co/new-space`:
   - **SDK:** `Gradio` -> `Blank`
   - **Hardware:** `ZeroGPU (Free)` (`$0`, no credit card required)
   - **Visibility:** `Private` (or `Public` if restricted on your account tier)
2. In your Space **Settings -> Variables and secrets**, add these **Secrets**:
   - **Telegram & Branding:** `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `REEL_HANDLE`
   - **Free LLMs:** `GEMINI_API_KEY`, `GEMINI_MODEL`, `GROQ_API_KEY`, `GROQ_MODEL`, `OPENROUTER_API_KEY`, `OPENROUTER_MODEL`
   - **YouTube OAuth (replaces JSON files):** `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN` (from `data/youtube_token.json` after switching Google Auth Platform Audience to **In production** and running `auth_youtube.py`)
   - **Meta (Facebook & Instagram):** `META_ACCESS_TOKEN`, `IG_USER_ID`, `FB_PAGE_ID`
   - **Optional Free State Persistence across Space restarts:** `STATE_GIST_ID`, `GITHUB_TOKEN` (a Secret GitHub Gist + PAT with `gist` scope so `history.json`, `bot_state.json`, and `ad_config.json` survive container restarts)
3. Push code to your Space:
   ```powershell
   git remote add hf https://huggingface.co/spaces/<your-hf-username>/<your-space-name>
   git push hf bunty_voice_7max_Ad:main
   ```
4. Hugging Face reads `README.md` (`sdk: gradio`, `app_file: app.py`), installs `ffmpeg` and Noto/Liberation fonts via `packages.txt`, launches `app.py` on port `7860`, and starts `telegram_bot.py` in a daemon thread.
5. **Stop any local PC copy** of `telegram_bot.py` so only the cloud Space polls Telegram (avoids `HTTP 409 Conflict`).

---

## 2. Option B — Run Free on Your Windows PC
```powershell
cd "D:\Projects\AI\AI-Video generator"
.\.venv\Scripts\python.exe telegram_bot.py
```
- Runs automatically at **11:00 AM & 7:00 PM IST**, or whenever you send `/new` in Telegram.

---

## 3. Option C — Host Free 24/7 on Oracle Cloud Always Free VM (Docker)
1. Create an **Oracle Cloud Always Free** Ubuntu VM (ARM/AMD instance) and open outbound HTTPS.
2. Copy this project folder + `.env` (and optional `PORT=7860` for `/health`).
3. Build and run continuously:
```bash
docker build -t daily-india-reels .
docker run -d --restart unless-stopped --name reel-bot --env-file .env -v $(pwd)/data:/app/data -v $(pwd)/output:/app/output daily-india-reels
```
4. Check logs anytime with `docker logs -f reel-bot`.
