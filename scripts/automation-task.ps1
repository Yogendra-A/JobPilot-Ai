param(
    [ValidateSet('Preview','Register','Inspect','Disable','Remove','Run')]
    [string]$Action = 'Preview',
    [switch]$Approved
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$name = 'JobPilot-Local-Automation'
$python = Join-Path $root '.venv\Scripts\python.exe'
if ($Action -eq 'Preview') {
    [pscustomobject]@{ Name=$name; Command=$python; Arguments='-m backend.scripts.automation tick';
        Directory=$root; Cadence='Every five minutes, while the current user is logged on'; WakeComputer=$false }
    return
}
if ($Action -eq 'Register') {
    if (-not $Approved) { throw 'Review Preview and approve registration before passing -Approved.' }
    if ($env:JOBPILOT_SCHEDULER -eq 'inapp') { throw 'Disable the in-app scheduler before using Windows Task Scheduler.' }
    $taskAction = New-ScheduledTaskAction -Execute $python -Argument '-m backend.scripts.automation tick' -WorkingDirectory $root
    $trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 20)
    $principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $name -Action $taskAction -Trigger $trigger -Settings $settings -Principal $principal
    return
}
switch ($Action) {
    'Inspect' { Get-ScheduledTask -TaskName $name }
    'Disable' { Disable-ScheduledTask -TaskName $name }
    'Remove' { Unregister-ScheduledTask -TaskName $name }
    'Run' { Start-ScheduledTask -TaskName $name }
}

