<#
在 GitHub Actions 的 Windows 上把换文件的脚本（update.ps1）实际跑一遍（build.yml 调用，不要在自己电脑上运行）。

把打包好的程序复制到带中文、空格和括号的路径里当作“已安装的旧版本”（_internal 里多放一个旧版本标记），
再复制一份到 _update\new 当作“下载好的新版本”（使用说明.txt 末尾加一行标记，再多一个新文件），然后：
  A. 旧版本在运行、不会自己退出，像小窗里点“更新”那样运行脚本（-WaitPid）：
     旧版本被关掉，新文件换进来，用户自己的文件留着，_update 删掉，新版本被打开；
  B. 旧版本的使用说明.txt 被别的程序独占打开（挪不动）：已经挪走的 exe、_internal 要挪回来，退出码 4，
     恢复后的程序还能通过自检；
  C. 新版本的使用说明.txt 被独占打开（新文件挪进来一半时出错）：挪进来的新文件拿走、旧文件挪回来，退出码 4；
  D. 下载好的新版本不完整（没有 _internal）：什么都不动，退出码 2；
  E. 不是本程序的文件夹、和大乱斗助手放在一起的：什么都不动，退出码 2。
从小窗里点“更新”一直到新版本打开，整个走一遍的是 tests/test_tft_exe_update.py。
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
$root = Join-Path $tempBase '更新 测试 (云顶)'
if (Test-Path -LiteralPath $root) { Remove-Item -LiteralPath $root -Recurse -Force }
New-Item -ItemType Directory -Force -Path $root | Out-Null
$env:TFT_HELPER_HOME = Join-Path $root 'home'      # 打开的小窗别用这台机器上真的设置
$script = Join-Path $Dist '_internal\tft_helper\assets\update.ps1'
$Marker = 'NEW-VERSION-MARKER'
$OldMark = '_internal\旧版本标记.txt'

$failures = New-Object System.Collections.Generic.List[string]
function Check([bool]$Ok, [string]$What) {
    if ($Ok) { Write-Host "OK    $What" } else { Write-Host "FAIL  $What"; $failures.Add($What) }
}

Check (Test-Path -LiteralPath $script) '打包结果里有 update.ps1'
$bytes = [System.IO.File]::ReadAllBytes($script)
Check ($bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF) 'update.ps1 带 BOM'

# 一份“已安装的旧版本”，_update\new 里是“下载好的新版本”
function New-Install([string]$Name) {
    $app = Join-Path $root $Name
    Copy-Item -LiteralPath $Dist -Destination $app -Recurse
    Set-Content -LiteralPath (Join-Path $app '我的笔记.txt') -Value 'keep me' -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $app $OldMark) -Value 'old' -Encoding UTF8
    New-Item -ItemType Directory -Force -Path (Join-Path $app '_update') | Out-Null
    $new = Join-Path $app '_update\new'
    Copy-Item -LiteralPath $Dist -Destination $new -Recurse
    Add-Content -LiteralPath (Join-Path $new '使用说明.txt') -Value $Marker -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $new '新版本才有.txt') -Value 'new' -Encoding UTF8
    return $app
}

function Test-NewReadme([string]$App) {
    $path = Join-Path $App '使用说明.txt'
    if (-not (Test-Path -LiteralPath $path)) { return $false }
    return ([System.IO.File]::ReadAllText($path)).Contains($Marker)
}

function Test-In([string]$App, [string]$Name) { Test-Path -LiteralPath (Join-Path $App $Name) }

# 和程序里一样：先把脚本复制到临时文件夹再运行；-Silent 不弹窗
function Invoke-Update([string]$App, [string[]]$Extra) {
    $temp = Join-Path ([System.IO.Path]::GetTempPath()) "tft-helper-update-test-$([guid]::NewGuid().ToString('N')).ps1"
    Copy-Item -LiteralPath $script -Destination $temp
    $started = Get-Date
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $temp -AppDir $App -FromVersion '0.0.1' -ToVersion '9.9.9' -Silent -CleanupScript @Extra | Out-Host
    $code = $LASTEXITCODE
    Write-Host ("脚本用时 {0:N1} 秒" -f ((Get-Date) - $started).TotalSeconds)
    Check (-not (Test-Path -LiteralPath $temp)) '临时更新脚本删掉了自己'
    return $code
}

function Get-ProcessesFrom([string]$Exe) {
    @(Get-Process -Name 'TftHelper' -ErrorAction SilentlyContinue | Where-Object {
        $path = $null
        try { $path = $_.Path } catch { }
        $path -and ($path -ieq $Exe)
    })
}

# ---- A：旧版本在运行，正常更新 ----
$appA = New-Install 'A 程序 (旧版本)'
$exeA = Join-Path $appA 'TftHelper.exe'
$procA = Start-Process -FilePath $exeA -WorkingDirectory $appA -PassThru
Start-Sleep -Seconds 4
Check (-not $procA.HasExited) "A 的旧版本打开了（进程 $($procA.Id)）"
$codeA = Invoke-Update $appA @('-WaitPid', "$($procA.Id)", '-WaitSeconds', '2')
Check ($codeA -eq 0) "A 更新的退出码是 0（实际 $codeA）"
Check $procA.HasExited 'A 正在运行的旧版本被关掉了'
Check (Test-NewReadme $appA) 'A 的使用说明.txt 换成了新版本的'
Check (Test-In $appA '新版本才有.txt') 'A 新版本多出来的文件放进来了'
Check (Test-In $appA 'TftHelper.exe') 'A 的 exe 在'
Check (Test-In $appA '_internal\tft_helper\assets\update.ps1') 'A 的 _internal 在'
Check (-not (Test-In $appA $OldMark)) 'A 的 _internal 是新版本的'
Check (Test-In $appA '我的笔记.txt') 'A 用户自己的文件留着'
Check (-not (Test-In $appA '_update')) 'A 的 _update 删掉了'
$deadline = (Get-Date).AddSeconds(30)
$launched = @()
while ((Get-Date) -lt $deadline) {
    $launched = @(Get-ProcessesFrom $exeA | Where-Object { $_.Id -ne $procA.Id })   # 不算被关掉的旧版本
    if ($launched.Count -gt 0) { break }
    Start-Sleep -Milliseconds 500
}
Check ($launched.Count -gt 0) 'A 更新完打开了新版本'
$launched | ForEach-Object { Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue }

# ---- B：旧版本的文件被占用，挪到一半出错，恢复原来的版本 ----
$appB = New-Install 'B 旧文件被占用'
$lock = [System.IO.File]::Open((Join-Path $appB '使用说明.txt'), 'Open', 'Read', 'None')
try {
    $codeB = Invoke-Update $appB @('-RetrySeconds', '2', '-NoLaunch')
} finally {
    $lock.Close()
}
Check ($codeB -eq 4) "B 旧文件被占用时退出码是 4（实际 $codeB）"
Check (-not (Test-NewReadme $appB)) 'B 还是原来的使用说明.txt'
Check (Test-In $appB 'TftHelper.exe') 'B 挪走的 exe 挪回来了'
Check (Test-In $appB $OldMark) 'B 挪走的旧 _internal 挪回来了'
Check (-not (Test-In $appB '新版本才有.txt')) 'B 没留下新版本的文件'
Check (Test-In $appB '我的笔记.txt') 'B 用户自己的文件留着'
Check (-not (Test-In $appB '_update')) 'B 的 _update 删掉了'
$selfTest = Start-Process -FilePath (Join-Path $appB 'TftHelper.exe') -ArgumentList '--self-test' -Wait -PassThru
Check ($selfTest.ExitCode -eq 0) "B 恢复后的程序自检通过（退出码 $($selfTest.ExitCode)）"

# ---- C：新版本的文件被占用，新文件挪进来一半时出错，恢复原来的版本 ----
$appC = New-Install 'C 新文件被占用'
$lock = [System.IO.File]::Open((Join-Path $appC '_update\new\使用说明.txt'), 'Open', 'Read', 'None')
try {
    $codeC = Invoke-Update $appC @('-RetrySeconds', '2', '-NoLaunch')
} finally {
    $lock.Close()
}
Check ($codeC -eq 4) "C 新文件被占用时退出码是 4（实际 $codeC）"
Check (-not (Test-NewReadme $appC)) 'C 还是原来的使用说明.txt'
Check (Test-In $appC 'TftHelper.exe') 'C 的 exe 在'
Check (Test-In $appC $OldMark) 'C 的 _internal 是原来的'
Check (-not (Test-In $appC '新版本才有.txt')) 'C 挪进来的新文件拿走了'
Check (Test-In $appC '我的笔记.txt') 'C 用户自己的文件留着'

# ---- D：新版本不完整：什么都不动 ----
$appD = New-Install 'D 新版本不完整'
Remove-Item -LiteralPath (Join-Path $appD '_update\new\_internal') -Recurse -Force
$codeD = Invoke-Update $appD @('-NoLaunch')
Check ($codeD -eq 2) "D 新版本不完整时退出码是 2（实际 $codeD）"
Check (-not (Test-NewReadme $appD)) 'D 的使用说明.txt 没动'
Check (Test-In $appD $OldMark) 'D 的 _internal 没动'
Check (Test-In $appD 'TftHelper.exe') 'D 的 exe 没动'

# ---- E：不是本程序的文件夹、和大乱斗助手放在一起的：什么都不动 ----
Remove-Item -LiteralPath (Join-Path $appD '_update') -Recurse -Force
Copy-Item -LiteralPath $Dist -Destination (New-Item -ItemType Directory -Path (Join-Path $appD '_update')).FullName -Recurse
Rename-Item -LiteralPath (Join-Path $appD "_update\$(Split-Path -Leaf $Dist)") -NewName 'new'
Set-Content -LiteralPath (Join-Path $appD 'AramHexHelper.exe') -Value 'x'
$codeE = Invoke-Update $appD @('-NoLaunch')
Check ($codeE -eq 2 -and (Test-In $appD $OldMark)) "E 和大乱斗助手放在一起时退出码是 2，什么都没动（实际 $codeE）"
$stranger = Join-Path $root 'E 别的文件夹'
New-Item -ItemType Directory -Force -Path $stranger | Out-Null
Set-Content -LiteralPath (Join-Path $stranger 'keep.txt') -Value 'x'
Move-Item -LiteralPath (Join-Path $appD '_update') -Destination $stranger
$codeE = Invoke-Update $stranger @('-NoLaunch')
Check ($codeE -eq 2) "E 不是本程序的文件夹时退出码是 2（实际 $codeE）"
Check (Test-In $stranger 'keep.txt') 'E 里的文件没被动'
Check (-not (Test-In $stranger 'TftHelper.exe')) 'E 里没有放进程序文件'

# ---- 收拾 ----
Get-ProcessesFrom $exeA | ForEach-Object { Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 1
Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue

if ($failures.Count -gt 0) {
    Write-Host "`n更新测试失败 $($failures.Count) 项："
    $failures | ForEach-Object { Write-Host "  $_" }
    exit 1
}
Write-Host "`n更新测试全部通过"
# 上面故意跑过退出码不是 0 的更新脚本，$LASTEXITCODE 还留着；明确返回 0，不然 Actions 会当成失败
exit 0
