# Deploying

Backend: one Linux server with Docker (PostgreSQL + the API + Caddy for free Let's Encrypt HTTPS).
Frontend: Vercel. Three files do it: `server.sh`, `docker-compose.server.yml`, `Caddyfile`.

## Backend (the server)

1. **DNS:** an `A` record for the API domain (for example `api.example.com`) pointing to the
   server's public IP.
2. **Firewall:** open ports 80 and 443. Port 8000 stays closed; the API is reached over HTTPS.
3. **Run the script** on the server (upload `server.sh`, or use the copy in the repository):

   ```bash
   bash server.sh api.example.com https://github.com/<you>/<repo>.git development
   ```

   The first run installs Docker, clones the code into `~/frameforge`, writes `server.env` (the API
   domain and a database password generated on the server) and stops after creating a
   `backend/.env` template. Fill it in (`nano ~/frameforge/backend/.env`) and run the same command
   again: it builds, starts everything and checks the API.

4. **Check:** `curl https://api.example.com/healthz` prints `{"status":"ok"}`.

**Update later:** `cd ~/frameforge && git pull && bash server.sh api.example.com <repo-url> development`.
Database migrations run when the API starts. `backend/.env` and the database password are never
overwritten.

**Video workers during an update:** the API is updated first. The `frameforge-workers` service then
replaces the YouTube workers in the background, one at a time. A worker that is making a video finishes
it first (up to 4 hours); the other workers go on taking new videos. With one worker (the default), new
videos wait in the queue until its video is ready.

An old worker is removed only when its replacement is healthy (it has read the queue). If the new
version does not get healthy within 5 minutes, it is removed, the old worker is started again and the
other workers are not touched. The API keeps the new version; fix the worker and deploy again.

- **Check it:** `sudo journalctl -u frameforge-workers -n 20`. The last line says that all workers are up
  to date, that one is being replaced, or `FAILED` with the reason. `server.sh` prints DONE before this
  is finished.
- **One deploy at a time:** a second `server.sh` waits until the first is done.
- **After a reboot** the service runs by itself and finishes a build or a replacement that was cut off.
  A reboot does not wait for a video: Docker or the system ends a busy worker after a short time, and
  its video starts again from the beginning (a Premium video that fails is charged and flagged). Reboot
  when no video is being made.
- **To keep the workers off on purpose:**
  `sudo systemctl disable --now frameforge-workers`, then stop them; the next `server.sh` turns them on.
- **More workers:** a deploy keeps the number of workers that the server has.
- **HyperFrames version:** fixed in the worker image (`HYPERFRAMES_VERSION` in
  `openmontage_worker/Dockerfile`, D-110). Each worker logs `HyperFrames version: ...` when it starts.
  Render test videos before a deploy that changes it.
- Always update with `server.sh`, never with one `docker compose up` for every service: Compose starts
  nothing until all old containers have stopped, so the API would be down until the video is ready. The
  workers are in the compose profile `workers`: add `--profile workers` to see them in `ps` or `logs`.

**Long videos (D-111) are off.** `YT_LONG_VIDEO_ENABLED=true` in `backend/.env` turns them on for every
customer. Before that:

1. Deploy with the setting off and wait until `journalctl -u frameforge-workers` says that all workers
   are up to date. An older worker does not know long videos and would make one as a short video.
2. All workers must use the same `/data` folder (they do on one server). Segments are not shared
   through S3, so workers on a second server cannot help.
3. Make a real long video in a test environment first; see the open points in D-111.

Turning it off again stops new long videos only. Going back to a version without them: turn it off, wait
until none is unfinished, then downgrade (the migration refuses while one is unfinished).

**Automatic scaling is not supported yet.** Do not start the `youtube` compose profile (the
`worker-scaler` service) on a server. Open points: it can remove workers while a deploy is replacing
them, it forgets which workers it stopped when it restarts, `server.sh` does not update it, and its
Docker socket gives it root access to the server, including `backend/.env`. `YT_MIN_WORKERS`,
`YT_MAX_WORKERS` and `YT_SCALE_DOWN_IDLE_SECONDS` do nothing without it.

**Logs:** `cd ~/frameforge && sudo docker compose --env-file server.env -f docker-compose.server.yml logs -f backend`
(use `caddy` instead of `backend` for the certificate).

### backend/.env on the server

```
AVATAR_ENV=production
AVATAR_PROVIDER=fal
FAL_KEY=...
AVATAR_MAX_AUDIO_SECONDS=12
AVATAR_PAYMENTS=razorpay
RAZORPAY_KEY_ID=...
RAZORPAY_KEY_SECRET=...
USER_EMAIL=...
USER_EMAIL_PASSWORD=...
AVATAR_SUPPORT_EMAIL=...
AVATAR_APP_URL=https://<the website address>
AVATAR_ALLOWED_ORIGINS=https://<the website address>
AVATAR_BANNERS=on
AVATAR_S3_BUCKET=<bucket name>
AWS_REGION=ap-south-1
```

`AVATAR_APP_URL` and `AVATAR_ALLOWED_ORIGINS` are the **website's** address (the Vercel site or
your own domain on it), exactly as in the browser's address bar, with no slash at the end; several
addresses are separated by commas. They are not the API domain. A request from any other website
gets 403 `origin_refused`.

### S3 without keys (EC2)

Attach an IAM role to the instance allowing `s3:PutObject`, `s3:GetObject`, `s3:DeleteObject` on
`arn:aws:s3:::<bucket>/videos/*`, and set the instance's metadata hop limit to 2 (EC2 console >
instance > Actions > Instance settings > Modify instance metadata options), because the API runs
inside Docker. The bucket needs public access blocked, a lifecycle rule deleting `videos/` after
30 days, and CORS allowing `GET` and `HEAD` from the website's address (for the Download button).

## Render (Blueprint)

An alternative to the server above. [`render.yaml`](../render.yaml) at the repository root creates
the API (Docker, from `backend/`), PostgreSQL 17 and a 5 GB disk at `/data`, in Singapore.

**It starts in safe mode:** mock video provider, mock payments, and emails written to the
service log (`AVATAR_ENV=development`), so no paid service is called. The confirm-email and
reset links appear in the Render log, not in an inbox.

**Not free.** Render's free plan has no persistent disk, sleeps after 15 minutes, blocks SMTP ports
465 and 587, and deletes its free database after 30 days (Render docs, read 2026-12-01). The
Blueprint therefore uses the paid `0.5c-512mb` web plan and the `0.1c-256mb` database plan. Check
the prices on render.com before applying.

1. Push the branch to GitHub (Render reads the Blueprint from the repository).
2. Render dashboard → **New → Blueprint** → choose the repository and the `development` branch.
3. Fill the two prompted values: `AVATAR_APP_URL` and `AVATAR_ALLOWED_ORIGINS`, both the website's
   address (for example the Vercel address), no slash at the end.
4. Apply. When the deploy is green, `https://<service>.onrender.com/healthz` prints `{"status":"ok"}`.
5. Point the frontend at it: change the `/api/*` destination in `frontend/vercel.json` to the
   `onrender.com` address (see Frontend below).

How it fits Render: the start script listens on `$PORT` (Render sets it; 8000 elsewhere), runs
the database migrations at start, and stops with a plain message if `/data` is not writable.
Render's `postgresql://` address is switched to the psycopg 3 driver by the app. Keep one
instance: the job poller and payment reconciler run inside the API process.

**Going live later** (owner approval first, Gate C): in the service's Environment tab set
`AVATAR_ENV=production`, `AVATAR_PAYMENTS=razorpay` with the Razorpay keys and webhook secret,
`AVATAR_PROVIDER=fal` with `FAL_KEY`, `AVATAR_S3_BUCKET` with `AWS_REGION`,
`AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` (no EC2 role on Render), and email. Production
refuses to start without SMTP. Whether Render's paid plans allow SMTP on port 587 is not
verified; test it before going live, or move email to an HTTPS email API.

## Frontend (Vercel)

Import the repository with **Root Directory = `frontend`**. No environment variable is needed:
`frontend/vercel.json` forwards `/api/*` to the backend, `https://api.130-210-30-132.sslip.io` (the Oracle server; sslip.io needs no DNS record). To use another
backend, change the `destination` in that file, commit and push.

The address must be written out in `vercel.json`. Vercel reads its configuration without running
code, so a `vercel.mjs` that builds the address from an environment variable gave an empty
destination: API calls failed with 502 `DNS_HOSTNAME_NOT_FOUND`, and later Vercel refused the
deployment outright (`rewrites[0] missing required property destination`).

The backend must list the site's exact address in `AVATAR_ALLOWED_ORIGINS` (and use it as
`AVATAR_APP_URL`), or every form post returns 403 `origin_refused`.

## Local frontend against the deployed backend

Put the same line in `frontend/.env` and restart `npm run dev`:

```
API_TARGET=https://api.example.com
```

The dev server forwards `/api` there. Leave it empty to use a backend on your own machine. This
talks to the real backend: accounts, videos and payments are real.

**Not verified:** Vercel's size limit for forwarded requests is not documented; test a photo of
about 10 MB on the deployed site.

## Voice choice and My voices (M5.6/M5.7)

1. **Deploy the backend first.** The new frontend must not reach production before the backend
   has these routes. The frontend hides the voice picker when `GET /config` has no `voice_options`,
   so an old backend keeps today's default voice. My voices calls `/api/v1/my-voices` only when
   `voice_options.clone` is set.
2. **Migrations:** `0015_add_jobs_voice_columns.py` (M5.6 job voice columns) and
   `0016_create_cloned_voices_table.py` (the `cloned_voices` table, `jobs.my_voice_id`, and the
   clone ledger kinds). The API runs `alembic upgrade head` at start (`backend/docker-entrypoint.sh`).
   Migration 0016 cannot be downgraded while clone ledger entries exist.
3. **`AVATAR_CLONING_ENABLED`** (new): `true` or `false`. Unset, it is on only when
   `AVATAR_PROVIDER` is `mock`. With `AVATAR_PROVIDER=fal` it is off until it is set to `true`,
   which the owner does after the live clone test (R-94). Any other value stops the backend from
   starting. When it is off, the My voices routes answer 404 and `voice_options.clone` is null.
   The name is not yet in `backend/.env.example`.
4. **ffmpeg and ffprobe on the server:** recording intake (the My voices sample) needs both. The
   backend image installs `ffmpeg` in `backend/Dockerfile`. Without them the sample upload answers
   503 `recording_unavailable`. A backend run outside that image must have them installed.
5. **Sample clips (owner only, once, paid):**
   `uv run python -m app.voice_presets.make_samples --confirm-paid-run`, run with the real provider.
   It makes about 30 short Gemini TTS sentences (10 voices in 3 languages, one call each). It refuses
   to run without `--confirm-paid-run`, and it refuses while clips already exist unless `--replace`
   is given, because mock clips are tones. Engineering does not run it (D-076).
6. **Website address:** the Vercel site's exact address must be in `AVATAR_ALLOWED_ORIGINS` (and
   `AVATAR_APP_URL`), as in the section above. Otherwise form posts return 403 `origin_refused`.
