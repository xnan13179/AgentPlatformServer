# Explicit maintenance only. Stop all three applications first.
# Without -Execute, this script only reports the directories it would clean.
param([switch]$Execute)
$ErrorActionPreference = 'Stop'
$taskServerRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$taskWorkspace = Split-Path $taskServerRoot -Parent
$taskNames = @('AgentPlatformAgent', 'AgentPlatformServer', 'AgentPlatformClient')

if ((Split-Path $taskServerRoot -Leaf) -ne 'AgentPlatformServer') { throw 'Unexpected server directory' }
if ($Execute) {
    $taskProcesses = Get-CimInstance Win32_Process | Where-Object {
        $_.Name -match '^(python|pythonw|electron)(\.exe)?$' -and
        $_.CommandLine -match '(AgentPlatform(Agent|Server|Client)|-m\s+tracegrid)'
    }
    if ($taskProcesses) { throw 'Close TraceGrid Client, Server and Agent before clearing their history.' }
}

foreach ($taskName in $taskNames) {
    $taskExpectedRoot = [IO.Path]::GetFullPath((Join-Path $taskWorkspace $taskName))
    if (-not (Test-Path -LiteralPath $taskExpectedRoot)) { continue }
    $taskRoot = (Resolve-Path -LiteralPath $taskExpectedRoot).Path
    if ($taskRoot -ne $taskExpectedRoot -or -not $taskRoot.StartsWith($taskWorkspace + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Project path escaped the expected workspace'
    }
    $taskLocal = Join-Path $taskRoot '.local'
    if (-not (Test-Path -LiteralPath $taskLocal)) { continue }
    if ((Get-Item -LiteralPath $taskLocal).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Runtime root is a link; inspect it manually' }
    $taskKeep = switch ($taskName) {
        'AgentPlatformAgent' { @('settings.json', 'client.json', 'worker.json', 'tools') }
        'AgentPlatformServer' { @('settings.json', 'client.json', 'provision') }
        default { @() }
    }
    $taskItems = @(Get-ChildItem -LiteralPath $taskLocal -Force | Where-Object { $_.Name -notin $taskKeep })
    Write-Output ($taskName + ': ' + $taskItems.Count + ' generated entries')
    foreach ($taskItem in $taskItems) {
        $taskTarget = [IO.Path]::GetFullPath($taskItem.FullName)
        if (-not $taskTarget.StartsWith($taskLocal + '\', [StringComparison]::OrdinalIgnoreCase)) { throw 'Unexpected cleanup target' }
        if ($taskItem.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Generated entry is a link; inspect it manually' }
        if ($Execute) { Remove-Item -LiteralPath $taskTarget -Recurse -Force }
    }
}

$taskBundle = [IO.Path]::GetFullPath((Join-Path $taskWorkspace 'AgentPlatformAgent\bundle'))
if ($taskBundle -ne (Join-Path $taskWorkspace 'AgentPlatformAgent\bundle')) { throw 'Unexpected migration output path' }
if (Test-Path -LiteralPath $taskBundle) {
    Write-Output 'AgentPlatformAgent: old generated migration bundles'
    if ((Get-Item -LiteralPath $taskBundle).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Bundle root is a link; inspect it manually' }
    if ($Execute) { Remove-Item -LiteralPath $taskBundle -Recurse -Force }
}
if (-not $Execute) { Write-Output 'Preview only. Pass -Execute to delete these generated entries.' }
else { Write-Output 'Generated files cleared. Connection profiles, built tools, source and virtual environments preserved.' }
