# Phase 2 Setup: Auto-Post to YouTube Shorts, Instagram Reels & Facebook Reels

Once you connect any 1, 2, or all 3 channels below, replying **`post`** (or tapping **Post All**) in Telegram uploads your approved `output/reel.mp4` directly — with no extra hosting or S3 bucket needed.

Run `/channels` in Telegram anytime to verify which channels are connected.

---

## 1. YouTube Shorts (Fastest — ~3 Minutes, Free)

1. Go to [Google Cloud Console](https://console.cloud.google.com/) and create/select a project.
2. Open **APIs & Services → Library**, search for **YouTube Data API v3**, and click **Enable**.
3. Open **APIs & Services → OAuth consent screen**:
   - Choose **External** → fill App name (e.g., `Daily News Shorts`) and your email.
   - Under **Test users**, add your own Google/YouTube account email.
4. Open **APIs & Services → Credentials → Create Credentials → OAuth client ID**:
   - Application type: **Desktop app**.
   - Click **Download JSON**, rename it to **`client_secrets.json`**, and save it in `D:\Projects\AI\AI-Video generator\client_secrets.json`.
5. Run the one-time authorization helper from PowerShell:
   ```powershell
   cd "D:\Projects\AI\AI-Video generator"
   .\.venv\Scripts\python.exe auth_youtube.py
   ```
   Sign in with your YouTube channel Google account and allow upload access. It saves a long-lived refresh token to `data/youtube_token.json`.

> **Note on Google OAuth Testing Mode:**
> Google locks videos uploaded by unverified OAuth apps to `private` until the project passes YouTube's free compliance audit (or you toggle them Public inside YouTube Studio). If an upload returns an error on `public`, set `YT_PRIVACY_STATUS=private` in `.env`.

---

## 2. Instagram Reels & Facebook Page Reels (Meta Graph API — Free)

Meta requires:
- An **Instagram Business or Creator** account (not Personal), **linked** to a **Facebook Page** you manage.
- A free app at [Meta for Developers](https://developers.facebook.com/).

### Setup Steps
1. Open [Meta for Developers](https://developers.facebook.com/) → **My Apps → Create App** → choose **Business / Other** (with **Facebook Login for Business**).
2. Add the **Instagram Graph API** / **Pages** product permissions:
   - `instagram_basic`
   - `instagram_content_publish`
   - `pages_show_list`
   - `pages_read_engagement`
   - `pages_manage_posts` *(needed for Facebook Page Reels)*
3. In **Graph API Explorer** (or System User in Meta Business Suite for a non-expiring token):
   - Select your App, grant the permissions above, click **Generate Access Token**, and extend it to a Long-Lived Token / System User Token.
4. Find your IDs in Graph API Explorer:
   - Run `GET /me/accounts?fields=id,name,access_token,instagram_business_account`:
     - Copy your Facebook Page `id` → **`FB_PAGE_ID`** (and its `access_token` → **`FB_PAGE_ACCESS_TOKEN`**, optional if your User token can read Page tokens).
     - Copy `instagram_business_account.id` → **`IG_USER_ID`**.
5. Add them to `.env`:
   ```env
   META_ACCESS_TOKEN=your_long_lived_token
   IG_USER_ID=17841400000000000
   FB_PAGE_ID=100000000000000
   FB_PAGE_ACCESS_TOKEN=optional_page_token
   ```
6. Restart `telegram_bot.py` and send `/channels` in Telegram to confirm!
