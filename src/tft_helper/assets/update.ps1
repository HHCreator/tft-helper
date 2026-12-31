<#
云顶之弈助手 更新脚本

小窗里点“更新”时用，不要手动运行。程序已经把新版本下载好、核对过 SHA256、解压到程序文件夹里的 _update\new，
并让新版本跑过一遍自检，然后启动这个脚本、自己退出。脚本：
  1. 等程序退出（-WaitPid）；超时还没退出的、从这个文件夹打开的别的小窗关掉；
  2. 把程序文件夹里和新版本同名的东西（TftHelper.exe、_internal、卸载.bat、使用说明.txt）挪到 _update\old，
     再把 _update\new 里的挪进来。都在同一个磁盘里，只是改名，很快；
  3. 中间任何一步出错，就把挪过的全部挪回去，恢复成原来的版本；
  4. 打开新的（或恢复的）小窗，删掉 _update。
不需要管理员权限，不碰游戏的任何文件；程序文件夹里你自己放的文件不动。

退出码：0 更新完成；2 文件夹或新版本不对，什么都没动；3 程序一直没退出，什么都没动；
        4 更新失败，已经恢复原来的版本；5 更新失败，恢复时也出了问题（旧文件留在 _update\old）。
这个文件必须保存成带 BOM 的 UTF-8，Windows PowerShell 5.1 才能读对里面的中文。
中文引号“”只能写在单引号字符串或注释里：PowerShell 把它们当成英文双引号，写在双引号字符串里会把字符串提前截断。
#>
param(
    [Parameter(Mandatory = $true)][string]$AppDir,
    [int]$WaitPid = 0,          # 先等这个进程（程序自己）退出
    [string]$FromVersion = '',  # 更新前的版本号：成功后告诉新版本（环境变量 TFT_HELPER_UPDATED_FROM）
    [string]$ToVersion = '',
    [int]$WaitSeconds = 30,     # 等程序自己退出多久，之后把它关掉
    [int]$RetrySeconds = 15,    # 文件被占用（比如杀毒软件正在扫描新文件）时重试多久
    [switch]$Silent,            # 不弹任何窗口，结果打印出来（自动测试用）
    [switch]$NoLaunch,          # 完成后不打开程序（自动测试用）
    [switch]$CleanupScript      # 结束时删掉脚本自己（程序会先把脚本复制到临时文件夹再运行）
)

$ErrorActionPreference = 'Stop'

$ExeName = 'TftHelper.exe'
$ProcessName = 'TftHelper'
$AppTitle = '云顶之弈助手'
$ReleasesUrl = 'https://github.com/HHCreator/tft-helper/releases/latest'
$TryAgain = '可以在小窗的 ⋯ 菜单里再点一次“检查更新…”，或者到下载页手动下载：'

function Show-Box([string]$Text, [string]$Icon = 'Warning') {
    if ($Silent) {
        Write-Host $Text
        return
    }
    Add-Type -AssemblyName System.Windows.Forms
    $owner = New-Object System.Windows.Forms.Form
    $owner.TopMost = $true   # 没有控制台窗口时，对话框也要显示在最前面
    try {
        [void][System.Windows.Forms.MessageBox]::Show($owner, $Text, "$AppTitle - 更新", 'OK', $Icon)
    } finally {
        $owner.Dispose()
    }
}

function Finish([int]$Code) {
    if ($CleanupScript -and $PSCommandPath) {
        try { Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction SilentlyContinue } catch { }
    }
    exit $Code
}

function Get-ErrorText($ErrorRecord) {
    $exc = $ErrorRecord.Exception
    while ($exc.InnerException) { $exc = $exc.InnerException }
    return $exc.Message
}

# ---- 0. 确认是本程序的文件夹，新版本也在 ------------------------------------

try {
    $AppDir = [System.IO.Path]::GetFullPath($AppDir.Trim().Trim('"'))
} catch {
    Show-Box "文件夹路径不对，没有更新：`n$AppDir"
    Finish 2
}
if ($AppDir.Length -gt 3) { $AppDir = $AppDir.TrimEnd('\') }

$ExePath = Join-Path $AppDir $ExeName
$UpdateDir = Join-Path $AppDir '_update'
$NewDir = Join-Path $UpdateDir 'new'
$OldDir = Join-Path $UpdateDir 'old'
$Target = if ($ToVersion) { "$AppTitle $ToVersion" } else { '新版本' }

# 先离开程序文件夹（当前目录在里面时，里面的东西挪不动）
try { [System.IO.Directory]::SetCurrentDirectory([System.IO.Path]::GetTempPath()) } catch { }
try { Set-Location -LiteralPath ([System.IO.Path]::GetTempPath()) } catch { }

function Test-App([string]$Folder) {
    (Test-Path -LiteralPath (Join-Path $Folder $ExeName) -PathType Leaf) -and
    (Test-Path -LiteralPath (Join-Path $Folder '_internal\tft_helper') -PathType Container)
}
# 和大乱斗助手放在同一个文件夹里时 _internal 是两个程序共用的，不能换
$IsAramFolder = Test-Path -LiteralPath (Join-Path $AppDir 'AramHexHelper.exe') -PathType Leaf
if ($IsAramFolder -or -not (Test-App $AppDir) -or -not (Test-App $NewDir)) {
    Show-Box "没找到要更新的程序或者下载好的新版本，什么都没动：`n$AppDir`n`n$TryAgain`n$ReleasesUrl"
    Finish 2
}

# ---- 1. 等程序退出 ----------------------------------------------------------

if ($WaitPid -gt 0) {
    try { Wait-Process -Id $WaitPid -Timeout $WaitSeconds -ErrorAction Stop } catch { }
}

# 从这个文件夹（包括 _update 里的新版本）打开的
function Get-OurProcesses {
    $updatePrefix = $UpdateDir + '\'
    @(Get-Process -Name $ProcessName -ErrorAction SilentlyContinue | Where-Object {
        $path = $null
        try { $path = [System.IO.Path]::GetFullPath($_.Path) } catch { }
        $path -and (($path -ieq $ExePath) -or $path.StartsWith($updatePrefix, [System.StringComparison]::OrdinalIgnoreCase))
    })
}

foreach ($proc in (Get-OurProcesses)) {
    try {
        Stop-Process -Id $proc.Id -Force -ErrorAction Stop
        [void]$proc.WaitForExit(5000)
    } catch { }
}
if (@(Get-OurProcesses).Count -gt 0) {
    try { Remove-Item -LiteralPath $UpdateDir -Recurse -Force -ErrorAction SilentlyContinue } catch { }
    Show-Box ("$AppTitle 一直没有退出，没有更新，原来的版本照常能用。`n" + '可以先退出小窗，再打开它点一次“检查更新…”。')
    Finish 3
}

# ---- 2. 旧的挪走，新的挪进来 ------------------------------------------------

# 同一个磁盘里改名。文件刚被关掉、或者杀毒软件正在扫描时可能还被占用一小会儿，等一等再试
function Move-WithRetry([string]$From, [string]$To) {
    $deadline = (Get-Date).AddSeconds($RetrySeconds)
    while ($true) {
        try {
            if (Test-Path -LiteralPath $From -PathType Container) {
                [System.IO.Directory]::Move($From, $To)
            } else {
                [System.IO.File]::Move($From, $To)
            }
            return
        } catch {
            if ((Get-Date) -ge $deadline) { throw "挪不动 $From（$(Get-ErrorText $_)）" }
            Start-Sleep -Milliseconds 500
        }
    }
}

function Remove-WithRetry([string]$Path) {
    for ($i = 0; $i -lt 20; $i++) {
        if (-not (Test-Path -LiteralPath $Path)) { return $true }
        try { Remove-Item -LiteralPath $Path -Recurse -Force -ErrorAction Stop } catch { }
        if (-not (Test-Path -LiteralPath $Path)) { return $true }
        Start-Sleep -Milliseconds 500
    }
    return $false
}

function Start-App {
    if ($NoLaunch -or -not (Test-Path -LiteralPath $ExePath -PathType Leaf)) { return }
    try { Start-Process -FilePath $ExePath -WorkingDirectory $AppDir } catch { }
}

# 旧的先挪 exe（挪走以后就打不开半新半旧的程序），新的最后挪 exe（别的都到位了才能打开）
$Others = @(Get-ChildItem -LiteralPath $NewDir -Force | Select-Object -ExpandProperty Name |
    Where-Object { $_ -ine $ExeName -and $_ -ine '_update' } | Sort-Object)
$OldOrder = @($ExeName) + $Others
$NewOrder = $Others + @($ExeName)

$MovedOld = New-Object System.Collections.Generic.List[string]
$MovedNew = New-Object System.Collections.Generic.List[string]
$Failure = $null
try {
    if (Test-Path -LiteralPath $OldDir) { Remove-Item -LiteralPath $OldDir -Recurse -Force -ErrorAction Stop }
    New-Item -ItemType Directory -Path $OldDir -ErrorAction Stop | Out-Null
    foreach ($name in $OldOrder) {
        $current = Join-Path $AppDir $name
        if (Test-Path -LiteralPath $current) {
            Move-WithRetry $current (Join-Path $OldDir $name)
            $MovedOld.Add($name)
        }
    }
    foreach ($name in $NewOrder) {
        Move-WithRetry (Join-Path $NewDir $name) (Join-Path $AppDir $name)
        $MovedNew.Add($name)
    }
} catch {
    $Failure = Get-ErrorText $_
}

if (-not $Failure) {
    $env:TFT_HELPER_UPDATED_FROM = $FromVersion
    Start-App
    [void](Remove-WithRetry $UpdateDir)
    if ($Silent) { Write-Host "已更新到 $Target" }
    Finish 0
}

# ---- 3. 出错了：全部挪回去 --------------------------------------------------

$RollbackProblems = New-Object System.Collections.Generic.List[string]
for ($i = $MovedNew.Count - 1; $i -ge 0; $i--) {
    $name = $MovedNew[$i]
    $path = Join-Path $AppDir $name
    try {
        Move-WithRetry $path (Join-Path $NewDir $name)
    } catch {
        if (-not (Remove-WithRetry $path)) { $RollbackProblems.Add("新版本的 $name 拿不走") }
    }
}
for ($i = $MovedOld.Count - 1; $i -ge 0; $i--) {
    $name = $MovedOld[$i]
    try {
        Move-WithRetry (Join-Path $OldDir $name) (Join-Path $AppDir $name)
    } catch {
        $RollbackProblems.Add("原来的 $name 挪不回去（$(Get-ErrorText $_)）")
    }
}

if ($RollbackProblems.Count -eq 0) {
    [void](Remove-WithRetry $UpdateDir)
    Show-Box ("没能更新到 $Target，已经恢复成原来的版本，可以照常使用。`n`n原因：$Failure`n`n" +
        "可以重启电脑后再试一次。$TryAgain`n$ReleasesUrl")
    Start-App
    Finish 4
}

# 恢复也出了问题：旧文件还在 _update\old 里，不能删
$problemLines = ($RollbackProblems | ForEach-Object { "· $_" }) -join "`n"
Show-Box ("没能更新到 $Target，恢复原来的版本时也出了问题：`n$problemLines" +
    "`n`n更新失败的原因：$Failure`n`n原来的文件在：$OldDir`n" +
    "请到下载页重新下载，解压到新的文件夹：`n$ReleasesUrl") 'Error'
Finish 5
