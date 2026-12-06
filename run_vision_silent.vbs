Dim fso, scriptDir, WshShell, pythonwExe, visionPy, env, logPath, logFile
Set fso = CreateObject("Scripting.FileSystemObject")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = scriptDir

If Not fso.FolderExists(fso.BuildPath(scriptDir, "data\logs")) Then
    On Error Resume Next
    fso.CreateFolder fso.BuildPath(scriptDir, "data\logs")
    On Error GoTo 0
End If
logPath = fso.BuildPath(scriptDir, "data\logs\launcher.log")

Set env = WshShell.Environment("PROCESS")
env("VIRTUAL_ENV") = fso.BuildPath(scriptDir, ".venv")
env("PATH") = fso.BuildPath(scriptDir, ".venv\Scripts") & ";" & env("PATH")

pythonwExe = fso.BuildPath(scriptDir, ".venv\Scripts\pythonw.exe")
If Not fso.FileExists(pythonwExe) Then
    pythonwExe = fso.BuildPath(scriptDir, ".venv\pythonw.exe")
End If
If Not fso.FileExists(pythonwExe) Then
    Set logFile = fso.OpenTextFile(logPath, 8, True)
    logFile.WriteLine Now & " ERROR: project virtual environment pythonw.exe was not found."
    logFile.Close
    WScript.Quit 1
End If

visionPy = fso.BuildPath(scriptDir, "vision.py")
If fso.FileExists(visionPy) Then
    Set logFile = fso.OpenTextFile(logPath, 8, True)
    logFile.WriteLine Now & " Launching " & pythonwExe & " " & visionPy
    logFile.Close
    On Error Resume Next
    WshShell.Run """" & pythonwExe & """ """ & visionPy & """", 0, False
    If Err.Number <> 0 Then
        Set logFile = fso.OpenTextFile(logPath, 8, True)
        logFile.WriteLine Now & " ERROR " & Err.Number & ": " & Err.Description
        logFile.Close
    End If
    On Error GoTo 0
Else
    Set logFile = fso.OpenTextFile(logPath, 8, True)
    logFile.WriteLine Now & " ERROR: vision.py was not found at " & visionPy
    logFile.Close
End If

Set WshShell = Nothing
Set fso = Nothing
