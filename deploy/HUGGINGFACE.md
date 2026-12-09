# Deploy on Hugging Face Spaces (free CPU)

1. On huggingface.co: **New Space** > SDK **Docker** > hardware **CPU basic (free)**. Keep it **Private** if the reports are confidential.
2. In the Space's **Settings > Variables and secrets** add as *secrets*: `ADMIN_EMAIL` (the only email that may create the first admin),
   `GEMINI_API_KEY`, and optionally `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, `SLACK_*`, `GITHUB_*`.
   Add `APP_URL` as a variable: the Space's public address, e.g. `https://your-name-well-assistant.hf.space`.
3. The Space repo needs a `README.md` starting with:

       ---
       title: Well Assistant
       sdk: docker
       app_port: 7860
       ---

4. Push this project to the Space repo (`git remote add space https://huggingface.co/spaces/<you>/<space>` then `git push space main`).
   Never push `.env`; it is excluded by `.gitignore` and `.dockerignore`.
5. Open the Space, create the first admin with `ADMIN_EMAIL`, scan the QR code, then invite others from Settings > Users.

Free Spaces sleep when idle and lose their files on every restart: uploaded reports, indexes and accounts. After a restart,
re-create the admin (same email, new QR code) and re-upload reports. Persistent storage (paid) mounted as `/data` keeps them:
set `WELL_HOME=/data` as a variable.
