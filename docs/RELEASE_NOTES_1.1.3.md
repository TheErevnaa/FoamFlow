# FoamFlow 1.1.3

## New

- **CPU and RAM in the title bar.** Beside the minimise button, two small meters show the processor and memory load of
  where the solver runs: inside WSL while a job runs there, read from Windows at other times (FoamFlow never starts or
  wakes WSL just to measure it), or this computer in native mode. RAM turns amber below 10 % free and red at 95 % used.
  The tooltip gives the cores, the memory, FoamFlow's own memory and the free memory. View > Show resource usage turns
  them off; the local API reads them as `window.resource_usage`.

## Fixes

- **No terminal window opens while FoamFlow starts WSL.** Every background program FoamFlow starts (WSL checks, the
  solver, utilities, remeshing, ffmpeg) now runs without a console window; on Windows 11 each could appear as a
  Windows Terminal window outside FoamFlow. Menu > open terminal still opens the terminal you asked for.
- **A stopped WSL is started, not reported as missing.** Before a run, Parallel > Apply, the parallel-workspace
  preparation and the decomposition, FoamFlow starts a registered but stopped WSL distribution and waits up to
  60 s ("WSL is starting"). "Not ready" is shown only when the start fails, with the reason.
- **The WSL keep-alive no longer stops for good.** A ping that could not start left a flag set and no ping was sent
  again in that session, so WSL shut down when idle. A stale flag is now cleared and the next tick pings.
- Closing the window, opening the viewport tools menu and the end of a solver run no longer log Qt errors
  ("already deleted", "Timers cannot be stopped from another thread").

Without these, FoamFlow behaves as 1.1.2.
