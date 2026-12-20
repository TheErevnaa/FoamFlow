# FoamFlow 1.1.6

Watch every step a connected program makes.

- **Show steps.** When a connected program (the Erevnaa.AI assistant) changes FoamFlow through the local API, FoamFlow now
  shows each step on screen: it opens the page, selects the item, opens the dialog, outlines the field, enters the value and
  holds it there before the program goes on. Buttons are outlined while they run, and graphics are drawn, then held.
- **The hold is adjustable.** View > Show steps made by a connected program: Off, or 0.25 s to 10 s in steps of 0.25 s. The
  default is 1 s. The program can set it too (operation `window.show_steps`).
- **Long lists:** the first 10 fields are shown one by one, the rest together in one hold.
- **Nothing waits for a review.** The run never stops for an answer; after each hold it carries on by itself.
- **Your own dialogs are left alone.** If you have a dialog open yourself, the show does not type into it or close it; your
  unsaved input stays. Dialogs the show opens itself are closed again before the change is saved.
- **Window:** a standalone FoamFlow window is brought to the front without taking the keyboard; a minimised window shows
  nothing and does not hold. Inside an Erevnaa.AI tab the steps are shown and held.
- The show writes nothing itself and adds no undo step: the operation saves the change as before. A refused change puts the
  shown values back.
- **Fix: hung WSL checks no longer pile up.** When WSL stops answering, the background WSL check that keeps it awake is now
  ended after its 15 s wait. Before, one stuck `wsl.exe` was left behind every 35 s, hundreds in a day.
