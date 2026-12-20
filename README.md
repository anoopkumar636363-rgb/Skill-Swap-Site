# Skill Swap

A shared skill-swapping prototype with accounts, listings, and swap requests. Swap requests include private chat while pending or accepted, an inbox for unread messages, and meetup scheduling after acceptance with confirmation by the other participant. The local server uses Python's standard library; the Render deployment uses Flask.

## Run locally

1. Install Python 3.10 or newer.
2. Double-click `run.bat`, or run `python server.py` in PowerShell from this folder.
3. Open <http://localhost:8000>. Create an account, or use the local demo account: `demo@skillswap.com` / `swap123`.

The local server creates `skillswap.sqlite3` on first run. For a friend on the same trusted Wi-Fi, keep the server running, find your computer's IPv4 address with `ipconfig`, and have your friend open `http://YOUR-IP-ADDRESS:8000`.

## Free public hosting on Render

`render.yaml` configures a free public web service. To deploy:

1. Push the project source to a Git repository connected to your Render account. The local database is excluded by `.gitignore`; don't commit or upload `skillswap.sqlite3`.
2. In Render, choose **New → Blueprint**, connect that repository, and deploy using `render.yaml`.
3. Open the public `onrender.com` URL Render provides. Anyone with the URL can register.

The Render free plan spins down after inactivity, and its filesystem is temporary. **Accounts, listings, and requests stored in SQLite can be lost when the service sleeps, restarts, or redeploys.** The app wakes on the next visit, which may take about a minute. See [Render's free-service limits](https://render.com/docs/free) before using it for anything important.

## Safety

The local server uses plain HTTP; don't expose port 8000 to the public internet. The hosted app uses HTTPS cookies, but it is still a prototype with open registration and no moderation or production-grade abuse controls. Avoid storing sensitive personal information or reusing an important password.
