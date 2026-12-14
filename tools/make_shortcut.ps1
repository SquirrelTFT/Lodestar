# Makes the Lodestar shortcuts (desktop and Start menu). Run by "Install Lodestar.bat".
param([Parameter(Mandatory = $true)][string]$Root)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path -LiteralPath $Root).Path
$python = Join-Path $Root ".venv\Scripts\pythonw.exe"
$script = Join-Path $Root "lodestar.pyw"
$icon = Join-Path $Root "app\static\brand\lodestar.ico"

foreach ($path in @($python, $script, $icon)) {
    if (-not (Test-Path -LiteralPath $path)) { throw "Missing file: $path" }
}

$shell = New-Object -ComObject WScript.Shell
$folders = @(
    [Environment]::GetFolderPath("Desktop"),
    [Environment]::GetFolderPath("Programs")
)
foreach ($folder in $folders) {
    if (-not $folder -or -not (Test-Path -LiteralPath $folder)) { continue }
    $link = $shell.CreateShortcut((Join-Path $folder "Lodestar.lnk"))
    $link.TargetPath = $python
    $link.Arguments = '"' + $script + '"'
    $link.WorkingDirectory = $Root
    $link.IconLocation = $icon + ",0"
    $link.Description = "Lodestar, your guide to a higher rank"
    $link.Save()
    Write-Host ("  Added " + $link.FullName)
}
