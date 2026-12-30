@echo off
cd /d "%~dp0"
powershell -NoProfile -Command "$ErrorActionPreference='Stop'; $py=(& py -c 'import sys; print(sys.executable)'); if(!$py) { throw 'Python not found' }; $pythonw=Join-Path (Split-Path $py) 'pythonw.exe'; if(!(Test-Path $pythonw)) { throw 'pythonw.exe was not found' }; $dest=Join-Path $env:LOCALAPPDATA 'DeepFieldLive'; New-Item -Type Directory -Force $dest | Out-Null; Copy-Item -Force '.\bridge.py' (Join-Path $dest 'bridge.py'); $w=New-Object -ComObject WScript.Shell; $desktop=[Environment]::GetFolderPath('Desktop'); $s=$w.CreateShortcut((Join-Path $desktop 'DeepField Live.lnk')); $s.TargetPath=$pythonw; $s.Arguments=([string][char]34)+(Join-Path $dest 'bridge.py')+([string][char]34); $s.WorkingDirectory=$dest; $s.Description='Start DeepField on the current Windows playback device'; $s.Save(); Write-Host 'DeepField Live desktop shortcut created.'"
if errorlevel 1 (echo Setup failed. Please send the above error.)
pause
