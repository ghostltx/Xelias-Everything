param(
    [int]$AppPid, [string]$InstallDir, [string]$StageDir, [string]$Archive, [string]$Executable,
    [ValidatePattern('^[0-9a-f]{32}$')][string]$Token
)
$ErrorActionPreference = 'Stop'
$state = Split-Path -Parent $Archive
$started = Join-Path $state "started-$Token"
$ready = Join-Path $state "ready-$Token"
$marker = Join-Path $state 'installing.json'
$errorFile = Join-Path $state 'install-error.txt'
$env:PYINSTALLER_RESET_ENVIRONMENT = '1'
$backup = "$InstallDir.backup-$(Get-Date -Format 'yyyyMMdd-HHmmss')-$($Token.Substring(0,8))"
$oldFiles = @()
$newFiles = @()
$oldExited = $false
$newProcess = $null

# Only sibling staging directories created by the desktop updater may supply program files.
$InstallDir = (Get-Item -LiteralPath $InstallDir).FullName
$stage = Get-Item -LiteralPath $StageDir
if ($stage.Parent.FullName -ne (Split-Path -Parent $InstallDir) -or
    $stage.Name -notmatch '^\.xelias-update-[a-z0-9_-]+$' -or
    $stage.Attributes -band [IO.FileAttributes]::ReparsePoint -or
    $Executable -ne 'Xelias Everything.exe' -or (Split-Path -Leaf $Archive) -ne 'update.zip') {
    throw 'Unexpected update paths.'
}
$StageDir = $stage.FullName

function Move-ProgramItem($Source, $Destination) {
    for ($attempt = 0; $attempt -lt 10; $attempt++) {
        try {
            Move-Item -LiteralPath $Source -Destination $Destination
            return
        } catch {
            if ($attempt -eq 9) { throw }
            Start-Sleep -Milliseconds 250
        }
    }
}

function Show-UpdateError($Message) {
    Add-Type -AssemblyName PresentationFramework
    [System.Windows.MessageBox]::Show($Message, 'Xelias Everything Update') | Out-Null
}

try {
    [IO.File]::WriteAllText($started, '')
    $process = Get-Process -Id $AppPid -ErrorAction SilentlyContinue
    if ($process -and -not $process.WaitForExit(45000)) {
        throw 'The previous application is still running. Close it before retrying.'
    }
    $oldExited = $true

    if (-not (Test-Path -LiteralPath (Join-Path $StageDir $Executable) -PathType Leaf) -or
        -not (Test-Path -LiteralPath (Join-Path $StageDir '_internal') -PathType Container)) {
        throw 'The verified update is incomplete. Download it again.'
    }
    [IO.Directory]::CreateDirectory($backup) | Out-Null
    foreach ($name in @($Executable, '_internal')) {
        Move-ProgramItem (Join-Path $InstallDir $name) $backup
        $oldFiles += $name
    }
    foreach ($name in @('_internal', $Executable)) {
        Move-ProgramItem (Join-Path $StageDir $name) $InstallDir
        $newFiles += $name
    }
    $launch = @{
        FilePath = Join-Path $InstallDir $Executable
        WorkingDirectory = $InstallDir
        ArgumentList = "--update-restart=$Token"
        PassThru = $true
    }
    $newProcess = Start-Process @launch
    $deadline = [DateTime]::UtcNow.AddSeconds(45)
    while (-not (Test-Path -LiteralPath $ready -PathType Leaf)) {
        if ($newProcess.HasExited) { throw "The new application exited with code $($newProcess.ExitCode)." }
        if ([DateTime]::UtcNow -ge $deadline) { throw 'The new application did not finish starting.' }
        Start-Sleep -Milliseconds 200
    }
    Remove-Item -LiteralPath $Archive -ErrorAction SilentlyContinue
    if (-not (Get-ChildItem -LiteralPath $StageDir -Force | Select-Object -First 1)) {
        Remove-Item -LiteralPath $StageDir -ErrorAction SilentlyContinue
    }
} catch {
    $reason = $_.Exception.Message
    try {
        if ($newProcess -and -not $newProcess.HasExited) {
            if (-not $newProcess.CloseMainWindow() -or -not $newProcess.WaitForExit(3000)) {
                $newProcess.Kill()
                $newProcess.WaitForExit()
            }
        }
        foreach ($name in $newFiles) {
            Move-ProgramItem (Join-Path $InstallDir $name) $StageDir
        }
        foreach ($name in $oldFiles) {
            Move-ProgramItem (Join-Path $backup $name) $InstallDir
        }
        [IO.File]::WriteAllText($errorFile, $reason)
        Remove-Item -LiteralPath $marker -ErrorAction SilentlyContinue
        if ($oldExited) {
            Start-Process -FilePath (Join-Path $InstallDir $Executable) -WorkingDirectory $InstallDir
        } else {
            Show-UpdateError $reason
        }
    } catch {
        $recovery = @($reason, $_.Exception.Message, "Previous program backup: $backup") -join [Environment]::NewLine
        [IO.File]::WriteAllText($errorFile, $recovery)
        Show-UpdateError $recovery
    }
} finally {
    Remove-Item -LiteralPath $started, $ready -ErrorAction SilentlyContinue
    if ((Get-Content -LiteralPath $marker -Raw -ErrorAction SilentlyContinue) -like "*$Token*") {
        Remove-Item -LiteralPath $marker -ErrorAction SilentlyContinue
    }
}
