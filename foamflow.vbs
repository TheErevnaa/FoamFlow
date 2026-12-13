' Launch the FoamFlow GUI silently (no console window). Location-independent.
' Delegates to launch_gui.bat, which picks the interpreter
' (FOAMFLOW_PYTHON, then the Pixi env, then "pixi run gui", then Anaconda).
Set fso = CreateObject("Scripting.FileSystemObject")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
Set shell = CreateObject("Wscript.Shell")
shell.CurrentDirectory = scriptDir
shell.Run "cmd.exe /c """ & scriptDir & "\launch_gui.bat""", 0, False
