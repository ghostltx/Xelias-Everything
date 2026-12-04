param([int]$AppPid, [string]$InstallDir, [string]$StageDir, [string]$PendingFile, [string]$Executable)
$ErrorActionPreference = 'Stop'
try {
    $process = Get-Process -Id $AppPid -ErrorAction SilentlyContinue
    if ($process) { $process.WaitForExit() }
    $backup = "$InstallDir.backup-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
    Move-Item -LiteralPath $InstallDir -Destination $backup
    try {
        Move-Item -LiteralPath $StageDir -Destination $InstallDir
    } catch {
        Move-Item -LiteralPath $backup -Destination $InstallDir
        throw
    }
    $oldData = Join-Path $backup 'data'
    $newData = Join-Path $InstallDir 'data'
    if (Test-Path -LiteralPath $oldData -PathType Container) {
        Copy-Item -LiteralPath $oldData -Destination $newData -Recurse -Force
    }
    Remove-Item -LiteralPath $PendingFile -ErrorAction SilentlyContinue
    Start-Process -FilePath (Join-Path $InstallDir $Executable) -WorkingDirectory $InstallDir
} catch {
    Add-Type -AssemblyName PresentationFramework
    [System.Windows.MessageBox]::Show("Update failed. The previous installation was retained.`n$($_.Exception.Message)", 'File Model Library Update') | Out-Null
}
