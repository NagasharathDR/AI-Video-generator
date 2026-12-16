# Free Setup & Hosting Guide (Phase 1: Telegram Approval Bot)

## 1. Get Your Free Keys (No Credit Card Needed)
1. **Telegram Bot (`@BotFather`):**
   - Message `@BotFather` on Telegram → `/newbot` → copy the `TELEGRAM_BOT_TOKEN`.
   - Message `@userinfobot` on Telegram → copy your numeric `Id` as `TELEGRAM_CHAT_ID`.
   - Send `/start` to your new bot once so it can message you.
2. **Free LLM Keys (pick 1 or all 3 for fallback):**
   - **Google Gemini Free Tier:** Create a free key in Google AI Studio → `GEMINI_API_KEY`.
   - **Groq Free Tier:** Create a free key in Groq Console → `GROQ_API_KEY`.
   - **DeepSeek Free via OpenRouter:** Create a free key at OpenRouter (`deepseek/deepseek-chat:free`) → `OPENROUTER_API_KEY`.
3. Copy `.env.example` to `.env` and paste your keys.

---

## 2. Option A — Run Free on Your Windows PC
```powershell
cd "D:\Projects\AI\AI-Video generator"
.\.venv\Scripts\python.exe telegram_bot.py
```
- Runs automatically at **11:00 AM & 7:00 PM IST**, or whenever you send `/new` in Telegram.
- Reply naturally in Telegram (`"make it funnier"`, `"switch to IPL"`, `"next news"`, `"post"`).

---

## 3. Option B — Host Free 24/7 on Oracle Cloud Always Free VM (Docker)
1. Create an **Oracle Cloud Always Free** Ubuntu VM (ARM/AMD instance) and open outbound HTTPS (no inbound ports needed because Telegram uses long-polling).
2. Install Docker on the VM and copy this project folder + your `.env` file.
3. Build and run continuously in the background:
```bash
docker build -t daily-india-reels .
docker run -d --restart unless-stopped --name reel-bot --env-file .env -v $(pwd)/data:/app/data -v $(pwd)/output:/app/output daily-india-reels
```
4. Check logs anytime with `docker logs -f reel-bot`.
