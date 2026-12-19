# FoamFlow 1.1.5

Start-up fixes.

- **No more "Not Responding" while FoamFlow starts.** The main window was built in one long step that kept the window from
  answering Windows for 6-9 s. The longest pause is now about 3 s: the data schema is compiled on the background warm-up
  thread, the first window is built in its own step, the 3D view and the saved panel layout are set up just after the window
  shows, and on Windows the 3D view skips VTK's slow graphics-driver probe. Creating the 3D view itself still takes about 3 s
  on some graphics drivers; that part cannot be split.
- **The WSL user check is quicker.** The start-up `id -u` check and the case-folder write check no longer load the OpenFOAM
  environment, which walked every Windows PATH folder. `id -u` takes about 2 s instead of 4-6 s, the write check about 0.3 s
  instead of 2.6 s. The OpenFOAM version and solver checks still load the environment, as they need it.
