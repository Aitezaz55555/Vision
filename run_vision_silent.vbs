Dim fso, scriptDir, WshShell, pythonwExe, visionPy, env, logPath, i, extraArgs
Set fso = CreateObject("Scripting.FileSystemObject")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = scriptDir

If Not fso.FolderExists(fso.BuildPath(scriptDir, "data\logs")) Then
    On Error Resume Next
    If Not fso.FolderExists(fso.BuildPath(scriptDir, "data")) Then
        fso.CreateFolder fso.BuildPath(scriptDir, "data")
    End If
    fso.CreateFolder fso.BuildPath(scriptDir, "data\logs")
    On Error GoTo 0
End If
logPath = fso.BuildPath(scriptDir, "data\logs\launcher.log")

Sub WriteLog(msg)
    On Error Resume Next
    Dim lf
    Set lf = fso.OpenTextFile(logPath, 8, True)
    lf.WriteLine Now & " " & msg
    lf.Close
    On Error GoTo 0
End Sub

Set env = WshShell.Environment("PROCESS")
env("VIRTUAL_ENV") = fso.BuildPath(scriptDir, ".venv")
env("PATH") = fso.BuildPath(scriptDir, ".venv\Scripts") & ";" & env("PATH")

pythonwExe = fso.BuildPath(scriptDir, ".venv\Scripts\pythonw.exe")
If Not fso.FileExists(pythonwExe) Then
    pythonwExe = fso.BuildPath(scriptDir, ".venv\pythonw.exe")
End If
If Not fso.FileExists(pythonwExe) Then
    WriteLog "ERROR: project virtual environment pythonw.exe was not found in " & scriptDir
    WScript.Quit 1
End If

visionPy = fso.BuildPath(scriptDir, "vision.py")
If Not fso.FileExists(visionPy) Then
    WriteLog "ERROR: vision.py was not found at " & visionPy
    WScript.Quit 1
End If

extraArgs = ""
For i = 0 To WScript.Arguments.Count - 1
    extraArgs = extraArgs & " """ & WScript.Arguments(i) & """"
Next

WriteLog "Launching " & pythonwExe & " """ & visionPy & """" & extraArgs & " (WorkDir=" & scriptDir & ")"
On Error Resume Next
WshShell.Run """" & pythonwExe & """ """ & visionPy & """" & extraArgs, 0, False
If Err.Number <> 0 Then
    WriteLog "ERROR " & Err.Number & ": " & Err.Description
    On Error GoTo 0
    WScript.Quit 1
End If
On Error GoTo 0

Set WshShell = Nothing
Set fso = Nothing
