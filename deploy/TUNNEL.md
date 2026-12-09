# Share the app from your own PC with a free tunnel

The app keeps running on your PC (data, Ollama, indexes stay local). A tunnel gives it a public HTTPS address.
Sign-in (email + password + authenticator code) must stay on: do not set `WELL_AUTH=off`.

## 1. Start the app (in the project folder)

    python -m uvicorn server:app --host 127.0.0.1 --port 8765 --proxy-headers --forwarded-allow-ips=127.0.0.1

Keep it on 127.0.0.1: only the tunnel program on your PC can reach it, nobody else on your network.

## 2a. Cloudflare Tunnel (free, no account needed for a quick tunnel)

    winget install Cloudflare.cloudflared
    cloudflared tunnel --url http://127.0.0.1:8765

It prints an address like `https://random-words.trycloudflare.com`. It changes every time you start it.

## 2b. ngrok (free account, one fixed address)

    winget install ngrok.ngrok
    ngrok config add-authtoken <your token from dashboard.ngrok.com>
    ngrok http 8765

Use the fixed free domain from the ngrok dashboard (`ngrok http --url=your-name.ngrok-free.app 8765`) so the address does not change.

## 3. Tell the app its public address

Put it in `.env` and restart the app, so invite links and emails point at it:

    python -m well_reports_mcp.cli config set APP_URL https://your-address
    python -m well_reports_mcp.cli config set ADMIN_EMAIL you@company.com

Then invite people from Settings > Users. Anyone with the address sees the sign-in page, and only invited people can pass it.

## Things to know
- The PC must stay on, awake and online, with the app and the tunnel both running.
- Close the tunnel window to take the app offline at once.
- Never expose the app without sign-in. Sessions end when the app restarts.
