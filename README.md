# RATUL HTML DECODER PRO

A Telegram bot starter project. It accepts `.html`, `.htm`, and `.txt` documents up to 20 MB and attempts safe, non-executing decoding of common reversible formats.

## Supported transforms
- Whole-file Base64
- HTML entities
- URL/percent encoding
- Common JavaScript Unicode and hex escapes
- GZIP / ZLIB compressed text
- Printable Base64 data URI payloads embedded in source

## Important limitations
This is not a universal decompiler or decryption tool. It cannot guarantee recovery from custom encryption, password-protected encryption, server-side code, runtime-generated JavaScript, or unknown proprietary packers. It never executes uploaded code.

## Run locally
1. Install Python 3.10+.
2. `pip install -r requirements.txt`
3. Copy `.env.example` values into your environment (or set them in your hosting dashboard).
4. Set `BOT_TOKEN` from BotFather.
5. Run `python main.py`.

## Deploy on Render
1. Upload this folder to a new GitHub repository.
2. In Render, create a **Background Worker** from that repository.
3. Render can read `render.yaml`; add `BOT_TOKEN` under Environment.
4. Deploy. Keep the token private.

The included `render.yaml` uses a free worker setting where available; hosting provider free-tier availability and sleep/usage policies can change. SQLite data may not persist across worker replacement/redeploy unless a persistent disk is configured. For durable history, attach a persistent disk or switch to a managed database.

## Configuration
- `BOT_TOKEN`: required
- `MAX_FILE_MB`: upload limit (default 20 MB; Telegram's hosted Bot API file download limit applies)
- `MAX_OUTPUT_MB`: decoded output safety limit (default 60)
- `DEVELOPER_LINK`: developer button URL
- `DB_PATH`: SQLite database path
