# FoamFlow 1.1.4

For FoamFlow shown in an Erevnaa.AI tab (the host sets `EREVNAA_HOSTED`). Started on its own, FoamFlow behaves as 1.1.3.

- **Inside a tab only maximise stays.** The title bar hides minimise and close: the tab has its own close button, and
  minimise means nothing inside a tab. Maximise and restore work as before. The system menu greys Minimize and Close, and a
  minimise from the keyboard or from elsewhere is ignored. File > Exit still asks to save and then closes FoamFlow and its tab.
- **FoamFlow starts in the tab.** Under a host it opens neither minimised nor maximised, on the tab's rectangle
  (`EREVNAA_HOST_RECT`), and it neither restores nor saves its window position, so the standalone layout stays as you left
  it. The splash screen opens centred on the tab.
- View > Show resource usage now runs through the same `window.resource_usage` operation the local API uses.
