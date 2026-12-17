# deputy reset script: run on a shared Windows computer through its Windows Tools host when another user takes the
# computer after it was released (its user disconnected it, left it idle, or ran out of time), as the signed-in Windows
# user, before the next user connects or their task acts. A user who takes it back keeps their files. Copy it to runtime/data/reset.ps1 and set CU_RESET_SCRIPT=/app/data/reset.ps1; the runtime reads it at
# each run, so an edit needs no restart.
# It only touches this Windows user's own profile, and never a folder kept in OneDrive (folder backup): emptying one
# there would delete the files from the cloud and every other machine of that account too. Every step goes on when one fails; a log of what it did is kept in
# %LOCALAPPDATA%\deputy-reset.log (the last 200 lines).

$ErrorActionPreference = 'SilentlyContinue'
$log = Join-Path $env:LOCALAPPDATA 'deputy-reset.log'
function Note($text) { Add-Content -Path $log -Value ("{0:yyyy-MM-dd HH:mm:ss} {1}" -f (Get-Date), $text) }
Note 'reset started'

# 1. Close the browsers and Office, so their files are not in use.
$apps = 'chrome', 'msedge', 'firefox', 'WINWORD', 'EXCEL', 'POWERPNT', 'OUTLOOK', 'notepad', 'AcroRd32', 'Acrobat'
Get-Process -Name $apps | Stop-Process -Force
Start-Sleep -Seconds 2

# 2. Empty the folders a user's files land in. Only their contents go; the folders stay. One in OneDrive is left.
$synced = @($env:OneDrive, $env:OneDriveCommercial, $env:OneDriveConsumer) | Where-Object { $_ }
$folders = @(
    [Environment]::GetFolderPath('Desktop'),
    (Join-Path $env:USERPROFILE 'Downloads'),
    [Environment]::GetFolderPath('MyDocuments'),
    [Environment]::GetFolderPath('MyPictures'),
    $env:TEMP
)
foreach ($folder in $folders) {
    if ($folder -and ($synced | Where-Object { $folder.StartsWith($_, 'OrdinalIgnoreCase') })) {
        Note "left $folder (in OneDrive)"
        continue
    }
    if ($folder -and (Test-Path $folder) -and $folder.StartsWith($env:USERPROFILE, 'OrdinalIgnoreCase')) {
        Get-ChildItem -LiteralPath $folder -Force | Remove-Item -Recurse -Force
        Note "emptied $folder"
    }
}

# 3. Browser history, cookies, sign-ins, saved form data and cache, in every Chrome and Edge profile. The profiles
#    themselves, their settings and extensions stay, so the Windows Tools browser setup keeps working.
$browsers = @(
    (Join-Path $env:LOCALAPPDATA 'Google\Chrome\User Data'),
    (Join-Path $env:LOCALAPPDATA 'Microsoft\Edge\User Data')
)
$items = 'History', 'History-journal', 'Cookies', 'Cookies-journal', 'Network\Cookies', 'Network\Cookies-journal',
         'Login Data', 'Login Data-journal', 'Web Data', 'Web Data-journal', 'Top Sites', 'Visited Links',
         'Sessions', 'Session Storage', 'Local Storage', 'IndexedDB', 'Cache', 'Code Cache', 'GPUCache',
         'Service Worker'
foreach ($root in $browsers) {
    if (-not (Test-Path $root)) { continue }
    Get-ChildItem -LiteralPath $root -Directory | Where-Object { $_.Name -eq 'Default' -or $_.Name -like 'Profile *' } |
        ForEach-Object {
            foreach ($item in $items) { Remove-Item -LiteralPath (Join-Path $_.FullName $item) -Recurse -Force }
        }
    Note "cleared browser data in $root"
}

# 4. Recently used files, the Recycle Bin and the clipboard.
Remove-Item -Path (Join-Path $env:APPDATA 'Microsoft\Windows\Recent\*') -Recurse -Force
Clear-RecycleBin -Force
Set-Clipboard -Value $null
Note 'cleared recent files, recycle bin and clipboard'

# Keep the log short.
if (Test-Path $log) { Get-Content $log -Tail 200 | Set-Content "$log.tmp"; Move-Item "$log.tmp" $log -Force }
Note 'reset done'
