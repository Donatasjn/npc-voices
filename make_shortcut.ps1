# Creates the desktop icon. ASCII only: Windows PowerShell 5.1 misreads UTF-8 files without a BOM.
param([string]$Folder = [Environment]::GetFolderPath('Desktop'))
$ErrorActionPreference = 'Stop'
$app = $PSScriptRoot
$python = & py -3 -c "import sys; print(sys.base_prefix)"
# "Golosa NPC" in Russian
$name = -join (0x413, 0x43E, 0x43B, 0x43E, 0x441, 0x430 | ForEach-Object { [char]$_ }) + ' NPC'
$link = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $Folder "$name.lnk"))
$link.TargetPath = Join-Path $python 'pythonw.exe'
$link.Arguments = '"' + (Join-Path $app 'launcher.pyw') + '"'
$link.WorkingDirectory = $app
$link.IconLocation = (Join-Path $app 'static\icon.ico') + ',0'
$link.Save()
Write-Output $link.FullName
