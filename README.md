# RecruiterAPP
I made this desktop application in order to poll job websites and thus ensure that I always get a notification when specific ones show up

## Background Polling (macOS `launchd`)

- Start at login & run in the background: `./scripts/install_agent.sh`
- Stop the background agent: `./scripts/stop_agent.sh`
- Logs: `logs/poller.log` (and `logs/launchd.out.log` / `logs/launchd.err.log`)

### Sleep and Network

The poller runs only while the Mac is awake (no `caffeinate` is used). When the Mac sleeps, polling pauses; `launchd` and the poller resume on the next poll after wake.

## Desktop App (Tauri v2 + Python Sidecar)

- Build the `.app` and `.dmg`: `./scripts/build.sh` (outputs under `src-tauri/target/release/bundle/`)
- Data folder: the app reads `jobs.db`, `jobs.xlsx`, and `.env` from `NOTICE_BOARD_DATA_DIR` if set, or `~/RecruiterAPP` by default.
- **Gatekeeper (unsigned builds):** On first launch of an unsigned `.app`, macOS Gatekeeper may warn that the developer cannot be verified. Right-click (or Control-click) `Job Notice Board.app` → **Open** → **Open** to allow it. To produce signed builds, set `APPLE_SIGNING_IDENTITY` in `build.sh`.
