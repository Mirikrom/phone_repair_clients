Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
agentDir = fso.GetParentFolderName(WScript.ScriptFullName)
pythonExe = agentDir & "\.venv\Scripts\pythonw.exe"
If Not fso.FileExists(pythonExe) Then pythonExe = agentDir & "\.venv\Scripts\python.exe"
sh.CurrentDirectory = agentDir
sh.Run """" & pythonExe & """ """ & agentDir & "\print_agent.py""", 0, False
