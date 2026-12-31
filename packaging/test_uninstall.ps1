<#
在 GitHub Actions 的 Windows 上把卸载实际跑一遍（build.yml 调用，不要在自己电脑上运行）。

把打包好的程序复制两份到带中文、空格和括号的路径里，造一些 Windows 会记下的痕迹（同时造一些别的程序的
痕迹作对照），然后：
  A. 启动程序，像用户一样双击“卸载.bat”：程序要被关掉，文件夹（连同外面以压缩包命名的那层）要被删掉，
     指向它的桌面快捷方式、设置、图标缓存、识别截图、开发者功能存的 dev 也要删掉（从源码运行时存的 kit-cache、live 留着）；
  B. 文件夹里多放一个用户自己的文件，像程序里点“卸载…”那样（脚本复制到临时文件夹，-WaitPid 等程序退出）运行：
     程序文件删掉，用户文件和文件夹留着，临时脚本删掉。
最后检查只有本程序的痕迹被清理，别的程序（包括别处同样叫 TftHelper.exe 的）的都还在。
另外：不是本程序的文件夹、海克斯大乱斗助手的文件夹（v0.5.1 起里面也有 TftHelper.exe）都要拒绝，什么都不删。
#>
param([Parameter(Mandatory = $true)][string]$Dist)

$ErrorActionPreference = 'Stop'
trap {
    Write-Host "测试脚本本身出错：$($_.Exception.Message)"
    Write-Host $_.InvocationInfo.PositionMessage
    Write-Host $_.ScriptStackTrace
    exit 1
}
$Dist = (Resolve-Path -LiteralPath $Dist).Path
$tempBase = if ($env:RUNNER_TEMP) { $env:RUNNER_TEMP } else { [System.IO.Path]::GetTempPath() }
$root = Join-Path $tempBase '卸载 测试 (云顶)'
$parentA = Join-Path $root 'TftHelper-v0.0.0-win64'
$appA = Join-Path $parentA 'TftHelper'
$appB = Join-Path $root '我的 云顶助手'
if (Test-Path -LiteralPath $root) { Remove-Item -LiteralPath $root -Recurse -Force }
New-Item -ItemType Directory -Force -Path $parentA | Out-Null
Copy-Item -LiteralPath $Dist -Destination $appA -Recurse
Copy-Item -LiteralPath $Dist -Destination $appB -Recurse
New-Item -ItemType Directory -Force -Path (Join-Path $appA '_update\old') | Out-Null      # 更新没弄完时留下的，要一起删掉
Set-Content -LiteralPath (Join-Path $appA '_update\old\x.txt') -Value 'x'
$exeA = Join-Path $appA 'TftHelper.exe'
$exeB = Join-Path $appB 'TftHelper.exe'
$otherTft = 'C:\keep\TftHelper.exe'
$otherMui = "$env:SystemRoot\System32\notepad.exe"
# 程序的设置和缓存：每份程序用自己的文件夹（-DataDir），不碰这台机器上真的 %LOCALAPPDATA%\tft-helper
$dataA = Join-Path $root 'data A'
$dataB = Join-Path $root 'data B'
foreach ($data in $dataA, $dataB) {
    New-Item -ItemType Directory -Force -Path (Join-Path $data 'icons\items'), (Join-Path $data 'captures'), (Join-Path $data 'kit-cache'),
        (Join-Path $data 'live'), (Join-Path $data 'dev\live'), (Join-Path $data 'dev\cache\icons') | Out-Null
    Set-Content -LiteralPath (Join-Path $data 'settings.json') -Value '{"ranks": "MASTER"}'
    Set-Content -LiteralPath (Join-Path $data 'icons\items\da_test.png') -Value 'x'
    Set-Content -LiteralPath (Join-Path $data 'captures\tft-1.png') -Value 'x'
    foreach ($name in 'kit-cache\comps.json', 'live\game.json', 'dev\live\game.json', 'dev\cache\comps.json', 'dev\cache\icons\da_test.png') {
        Set-Content -LiteralPath (Join-Path $data $name) -Value 'x'
    }
}

$failures = New-Object System.Collections.Generic.List[string]
function Check([bool]$Ok, [string]$What) {
    if ($Ok) { Write-Host "OK    $What" } else { Write-Host "FAIL  $What"; $failures.Add($What) }
}

$HKCU = [Microsoft.Win32.Registry]::CurrentUser
function Set-Value([string]$Sub, [string]$Name, $Value, [Microsoft.Win32.RegistryValueKind]$Kind = 'String') {
    $k = $HKCU.CreateSubKey($Sub); $k.SetValue($Name, $Value, $Kind); $k.Close()
}
function Test-Value([string]$Sub, [string]$Name) {
    $k = $HKCU.OpenSubKey($Sub)
    if (-not $k) { return $false }
    try { return [bool]($k.GetValueNames() -contains $Name) } finally { $k.Close() }
}
function Test-Key([string]$Sub) {
    $k = $HKCU.OpenSubKey($Sub)
    if ($k) { $k.Close(); return $true }
    return $false
}
function ConvertTo-Rot13([string]$Text) {
    -join ($Text.ToCharArray() | ForEach-Object {
        $c = [int]$_
        if ($c -ge 65 -and $c -le 90) { [char](65 + ($c - 65 + 13) % 26) }
        elseif ($c -ge 97 -and $c -le 122) { [char](97 + ($c - 97 + 13) % 26) }
        else { $_ }
    })
}
function Wait-Until([scriptblock]$Condition, [int]$Seconds = 90) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        if (& $Condition) { return $true }
        Start-Sleep -Milliseconds 500
    }
    return [bool](& $Condition)
}

# ---- 打包结果里该有的文件 ----
foreach ($name in 'TftHelper.exe', '卸载.bat', '使用说明.txt',
                  '_internal\tft_helper\assets\uninstall.ps1', '_internal\tft_helper\assets\update.ps1',
                  '_internal\tft_helper\assets\icon.png') {
    Check (Test-Path -LiteralPath (Join-Path $appA $name)) "打包结果里有 $name"
}
$switch = @(Get-Content -LiteralPath (Join-Path $appA '_internal\dev.txt') -Encoding utf8)[0]
Check ($switch -eq '开发者功能=0') "开发者功能默认关着（$switch）"
$batBytes = [System.IO.File]::ReadAllBytes((Join-Path $appA '卸载.bat'))
Check (-not ($batBytes | Where-Object { $_ -gt 127 })) '卸载.bat 只有 ASCII'
Check ([System.Text.Encoding]::ASCII.GetString($batBytes).Contains("`r`n")) '卸载.bat 是 CRLF 换行'
$ps1A = Join-Path $appA '_internal\tft_helper\assets\uninstall.ps1'
foreach ($file in $ps1A, (Join-Path $appA '使用说明.txt')) {
    $bytes = [System.IO.File]::ReadAllBytes($file)
    Check ($bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF) "$(Split-Path -Leaf $file) 带 BOM"
}

# ---- 不是本程序的文件夹、大乱斗助手的文件夹：拒绝，什么都不删 ----
$stranger = Join-Path $root '别的文件夹'
New-Item -ItemType Directory -Force -Path $stranger | Out-Null
Set-Content -LiteralPath (Join-Path $stranger 'keep.txt') -Value 'x'
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $ps1A -AppDir $stranger -Silent
Check ($LASTEXITCODE -eq 2) "不是本程序的文件夹时退出码是 2（实际 $LASTEXITCODE）"
Check (Test-Path -LiteralPath (Join-Path $stranger 'keep.txt')) '不是本程序的文件夹里的文件没被删'
$aram = Join-Path $root '海克斯 大乱斗助手'
Copy-Item -LiteralPath $Dist -Destination $aram -Recurse
Set-Content -LiteralPath (Join-Path $aram 'AramHexHelper.exe') -Value 'x'
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $ps1A -AppDir $aram -Silent -Yes
Check ($LASTEXITCODE -eq 2) "大乱斗助手的文件夹时退出码是 2（实际 $LASTEXITCODE）"
Check ((Test-Path -LiteralPath (Join-Path $aram 'TftHelper.exe')) -and (Test-Path -LiteralPath (Join-Path $aram 'AramHexHelper.exe'))) '大乱斗助手的文件夹里什么都没删'

# ---- 造痕迹：本程序的（应该被清理）和别的程序的（应该留着） ----
Start-Process -FilePath "$env:SystemRoot\System32\cmd.exe" -ArgumentList '/c', 'exit' -WindowStyle Hidden -Wait
$mui = 'Software\Classes\Local Settings\Software\Microsoft\Windows\Shell\MuiCache'
Set-Value $mui "$exeA.FriendlyAppName" '云顶之弈助手'
Set-Value $mui "$exeB.FriendlyAppName" '云顶之弈助手'
Set-Value $mui "$otherMui.FriendlyAppName" 'Other'
$store = 'Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Compatibility Assistant\Store'
Set-Value $store $exeA ([byte[]](1, 2, 3)) 'Binary'
Set-Value $store $otherTft ([byte[]](1, 2, 3)) 'Binary'
$tray = 'Control Panel\NotifyIconSettings'
Set-Value "$tray\9991001" 'ExecutablePath' $exeA
Set-Value "$tray\9991002" 'ExecutablePath' $otherTft
$ua = 'Software\Microsoft\Windows\CurrentVersion\Explorer\UserAssist\{CEBFF5CD-ACE2-4F4F-9178-9926F41749EA}\Count'
foreach ($path in $exeA, $exeB, $otherTft) { Set-Value $ua (ConvertTo-Rot13 $path) (New-Object byte[] 72) 'Binary' }
$desktop = [Environment]::GetFolderPath('Desktop')
New-Item -ItemType Directory -Force -Path $desktop | Out-Null
$shellApp = New-Object -ComObject Shell.Application
$wsh = New-Object -ComObject WScript.Shell
$linkWork = Join-Path $tempBase 'tft-link-work'
New-Item -ItemType Directory -Force -Path $linkWork | Out-Null
$script:linkCount = 0
# WScript.Shell 处理不了系统代码页以外的字符（Actions 的英文系统上的中文路径），只用它在纯英文路径里建一个空壳，
# 再用 Shell.Application 改成中文目标，最后挪到中文名字下面（和卸载脚本一样用 Shell.Application 读目标）。
function New-Link([string]$Path, [string]$Target) {
    $script:linkCount++
    $name = "link$($script:linkCount).lnk"
    $tmp = Join-Path $linkWork $name
    $l = $wsh.CreateShortcut($tmp); $l.TargetPath = "$env:SystemRoot\System32\notepad.exe"; $l.Save()
    $link = $shellApp.NameSpace($linkWork).ParseName($name).GetLink
    $link.Path = $Target
    $link.Save()
    Move-Item -LiteralPath $tmp -Destination $Path -Force
    $check = $shellApp.NameSpace((Split-Path -Parent $Path)).ParseName((Split-Path -Leaf $Path)).GetLink.Path
    if ($check -ne $Target) { throw "快捷方式的目标没写对：$check" }
}
$linkA = Join-Path $desktop '云顶之弈助手 测试A.lnk'
$linkOther = Join-Path $desktop '别的程序 测试.lnk'
New-Link $linkA $exeA
New-Link $linkOther $otherMui

# ---- A：程序开着，双击“卸载.bat” ----
$procA = Start-Process -FilePath $exeA -WorkingDirectory $appA -PassThru
Start-Sleep -Seconds 4
Check (-not $procA.HasExited) "A 的程序打开了（进程 $($procA.Id)）"
# cmd /c 后面有两对以上引号时会去掉第一个和最后一个引号，所以用 /s 再在整条命令外面多套一对引号
Start-Process -FilePath "$env:SystemRoot\System32\cmd.exe" -WorkingDirectory $appA -WindowStyle Hidden `
    -ArgumentList '/s', '/c', "`"`"$(Join-Path $appA '卸载.bat')`" -Yes -Silent -DataDir `"$dataA`"`""
# .bat 用 start 另开 PowerShell 后马上退出；找到那个 PowerShell，等它做完再检查
# （它先删程序文件夹，再清理设置和 Windows 的记录，只等文件夹消失会检查得太早）
$deadline = (Get-Date).AddSeconds(120)
$seen = $false
while ((Get-Date) -lt $deadline) {
    $workers = @(Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" |
        Where-Object { $_.CommandLine -and $_.CommandLine.Contains($appA) })
    if ($workers.Count -gt 0) { $seen = $true }
    elseif ($seen -or -not (Test-Path -LiteralPath $parentA)) { break }
    Start-Sleep -Milliseconds 300
}
Start-Sleep -Seconds 1
Check ($seen -or -not (Test-Path -LiteralPath $exeA)) '卸载.bat 启动了卸载脚本'
Check (-not (Test-Path -LiteralPath $parentA)) 'A 的文件夹（连同外面以压缩包命名的那层）删掉了'
Check ($procA.HasExited -or (Wait-Until { $procA.HasExited } 10)) 'A 的程序被关掉了'
Check (-not (Test-Path -LiteralPath $linkA)) '指向 A 的桌面快捷方式删掉了'
Check (Test-Path -LiteralPath $linkOther) '别的程序的桌面快捷方式还在'
foreach ($name in 'settings.json', 'icons', 'captures', 'dev') {
    Check (-not (Test-Path -LiteralPath (Join-Path $dataA $name))) "A 的 $name 删掉了"
}
foreach ($name in 'kit-cache\comps.json', 'live\game.json') {
    Check (Test-Path -LiteralPath (Join-Path $dataA $name)) "从源码运行时存的 $name 留着（文件夹也就留着）"
}
Check (-not (Test-Value $mui "$exeA.FriendlyAppName")) 'A 的程序名称缓存清掉了'
Check (Test-Value $mui "$exeB.FriendlyAppName") 'B 的程序名称缓存还在（A 卸载时不动 B）'
Check (Test-Value $mui "$otherMui.FriendlyAppName") '别的程序的名称缓存还在'
Check (-not (Test-Value $store $exeA)) 'A 的兼容性记录清掉了'
Check (Test-Value $store $otherTft) '别处同名 TftHelper.exe 的兼容性记录还在'
Check (-not (Test-Key "$tray\9991001")) 'A 的托盘图标设置清掉了'
Check (Test-Key "$tray\9991002") '别处同名 TftHelper.exe 的托盘图标设置还在'
Check (-not (Test-Value $ua (ConvertTo-Rot13 $exeA))) 'A 的运行次数记录清掉了'
Check (Test-Value $ua (ConvertTo-Rot13 $exeB)) 'B 的运行次数记录还在'
Check (Test-Value $ua (ConvertTo-Rot13 $otherTft)) '别处同名 TftHelper.exe 的运行次数记录还在'

# ---- B：像程序里点“卸载…”那样：脚本复制到临时文件夹，等程序退出 ----
Set-Content -LiteralPath (Join-Path $appB '我的笔记.txt') -Value '用户自己的文件'
$procB = Start-Process -FilePath $exeB -WorkingDirectory $appB -PassThru
Start-Sleep -Seconds 4
Check (-not $procB.HasExited) "B 的程序打开了（进程 $($procB.Id)）"
$tempScript = Join-Path ([System.IO.Path]::GetTempPath()) "tft-helper-uninstall-$($procB.Id).ps1"
Copy-Item -LiteralPath (Join-Path $appB '_internal\tft_helper\assets\uninstall.ps1') -Destination $tempScript
$uninstaller = Start-Process -FilePath powershell.exe -WorkingDirectory ([System.IO.Path]::GetTempPath()) -PassThru -WindowStyle Hidden `
    -ArgumentList '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$tempScript`"", '-AppDir', "`"$appB`"",
                  '-WaitPid', $procB.Id, '-Yes', '-Silent', '-CleanupScript', '-DataDir', "`"$dataB`""
Start-Sleep -Seconds 1
Stop-Process -Id $procB.Id -Force -ErrorAction SilentlyContinue   # 程序启动卸载脚本后马上退出
Check ($uninstaller.WaitForExit(120000)) 'B 的卸载脚本跑完了'
Check ($uninstaller.ExitCode -eq 0) "B 的卸载脚本退出码是 0（实际 $($uninstaller.ExitCode)）"
Check (-not (Test-Path -LiteralPath $exeB)) 'B 的 TftHelper.exe 删掉了'
Check (-not (Test-Path -LiteralPath (Join-Path $appB '_internal'))) 'B 的 _internal 删掉了'
Check (-not (Test-Path -LiteralPath (Join-Path $appB '卸载.bat'))) 'B 的 卸载.bat 删掉了'
Check (Test-Path -LiteralPath (Join-Path $appB '我的笔记.txt')) 'B 文件夹里用户自己的文件留着'
Check (-not (Test-Path -LiteralPath $tempScript)) '临时文件夹里的卸载脚本删掉了'
Check (-not (Test-Path -LiteralPath (Join-Path $dataB 'settings.json'))) 'B 的设置删掉了'
Check (-not (Test-Value $mui "$exeB.FriendlyAppName")) 'B 的程序名称缓存清掉了'
Check (-not (Test-Value $ua (ConvertTo-Rot13 $exeB))) 'B 的运行次数记录清掉了'
Check (Test-Value $ua (ConvertTo-Rot13 $otherTft)) '别处同名 TftHelper.exe 的运行次数记录还在'

# ---- 收尾：删掉测试造的别的程序的痕迹 ----
Remove-Item -LiteralPath $linkOther -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath $linkWork -Recurse -Force -ErrorAction SilentlyContinue
foreach ($pair in @(@($mui, "$otherMui.FriendlyAppName"), @($store, $otherTft), @($ua, (ConvertTo-Rot13 $otherTft)))) {
    $k = $HKCU.OpenSubKey($pair[0], $true); if ($k) { $k.DeleteValue($pair[1], $false); $k.Close() }
}
$k = $HKCU.OpenSubKey($tray, $true); if ($k) { $k.DeleteSubKeyTree('9991002', $false); $k.Close() }

if ($failures.Count -gt 0) {
    Write-Host ""
    Write-Host "$($failures.Count) 项没通过："
    $failures | ForEach-Object { Write-Host "  $_" }
    exit 1
}
Write-Host ""
Write-Host '卸载测试全部通过'
# 明确用 0 退出：不然 Actions 会拿最后一个外部命令的退出码（上面故意让卸载脚本拒绝时的 2）当结果
exit 0
