Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
pythonw = dir & "\.venv\Scripts\pythonw.exe"

If fso.FileExists(pythonw) Then
    shell.CurrentDirectory = dir
    shell.Run """" & pythonw & """ -m cs2_clip_organizer.main --tray", 0, False
Else
    shell.Run "cmd /c """ & dir & "\start_tray.bat""", 1, False
End If
