Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
WshShell.CurrentDirectory = baseDir

' Resolve real pythonw.exe from .venv\pyvenv.cfg (avoids venv shim double Taskbar icon on any PC)
pyw = baseDir & "\.venv\Scripts\pythonw.exe"
cfgPath = baseDir & "\.venv\pyvenv.cfg"
If fso.FileExists(cfgPath) Then
  Set ts = fso.OpenTextFile(cfgPath, 1)
  Do Until ts.AtEndOfStream
    line = Trim(ts.ReadLine)
    If LCase(Left(line, 4)) = "home" Then
      eqPos = InStr(line, "=")
      If eqPos > 0 Then
        homeDir = Trim(Mid(line, eqPos + 1))
        cand = homeDir & "\pythonw.exe"
        If fso.FileExists(cand) Then
          pyw = cand
        End If
      End If
      Exit Do
    End If
  Loop
  ts.Close
End If

appScript = baseDir & "\app.py"
' 1 = SW_SHOWNORMAL (pythonw.exe nunca abre consola y mantiene un solo icono en la barra de tareas)
WshShell.Run """" & pyw & """ """ & appScript & """", 1, False
