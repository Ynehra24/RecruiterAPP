# RecruiterAPP
I made this desktop application in order to poll job websites and thus ensure that I always get a notification when specific ones show up

## Background Polling (macOS `launchd`)

- Start at login & run in the background: `./install_agent.sh`
- Stop the background agent: `./stop_agent.sh`
- Logs: `logs/poller.log` (and `logs/launchd.out.log` / `logs/launchd.err.log`)

### Sleep and Network

The poller runs only while the Mac is awake (no `caffeinate` is used). When the Mac sleeps, polling pauses; `launchd` and the poller resume on the next poll after wake.
