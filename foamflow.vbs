' Launch the FoamFlow GUI silently (no console window). Location-independent.
' Interpreter resolution order:
'   1. %FOAMFLOW_PYTHON%  (set this to a pythonw.exe if auto-detection fails)
'   2. pyw.exe            (the Python launcher, shipped with python.org installs)
'   3. pythonw.exe        (whatever is first on PATH)
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("Wscript.Shell")
shell.CurrentDirectory = fso.GetParentFolderName(WScript.ScriptFullName)

override = shell.ExpandEnvironmentStrings("%FOAMFLOW_PYTHON%")
If override <> "%FOAMFLOW_PYTHON%" And override <> "" Then
    shell.Run """" & override & """ -m foamflow.main", 0, False
    WScript.Quit 0
End If

On Error Resume Next
shell.Run "pyw.exe -3 -m foamflow.main", 0, False
If Err.Number = 0 Then WScript.Quit 0
Err.Clear

shell.Run "pythonw.exe -m foamflow.main", 0, False
If Err.Number = 0 Then WScript.Quit 0
Err.Clear
On Error GoTo 0

MsgBox "FoamFlow could not find a Python interpreter." & vbCrLf & vbCrLf & _
       "Install Python 3, or set the FOAMFLOW_PYTHON environment variable" & vbCrLf & _
       "to the full path of your pythonw.exe.", 16, "FoamFlow"
