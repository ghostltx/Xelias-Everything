$ErrorActionPreference = 'Stop'
$taskPython = (Get-Command pythonw.exe -ErrorAction Stop).Source
Start-Process -FilePath $taskPython -ArgumentList ('"{0}"' -f (Join-Path $PSScriptRoot 'desktop.py')) -WorkingDirectory $PSScriptRoot -WindowStyle Hidden
