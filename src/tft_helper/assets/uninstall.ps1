<#
云顶之弈助手 卸载脚本

只清理当前用户下属于本程序的东西，不需要管理员权限，不碰英雄联盟的任何文件：
  1. 关掉从这个文件夹运行的云顶之弈助手（TftHelper.exe）；
  2. 删除程序文件（TftHelper.exe、_internal 文件夹、卸载.bat、使用说明.txt，以及更新没弄完时留下的 _update），
     文件夹空了再把文件夹删掉；文件夹里不认识的文件一律不删；
  3. 删掉指向这个 TftHelper.exe 的桌面、开始菜单快捷方式，清理 Windows 记下的托盘图标设置、程序名称缓存、
     兼容性记录、运行次数记录（只限这个文件夹里的 TftHelper.exe：别的程序也可能叫这个名字）；
  4. 删掉设置和头像、装备图标缓存（%LOCALAPPDATA%\tft-helper 里的 settings.json、icons，识别海克斯时
     你自己点“保存识别截图”存下的 captures，以及开发者功能存的 dev），文件夹空了再把文件夹删掉。

一般不用手动运行：双击程序文件夹里的“卸载.bat”，或在小窗右上角 ⋯ 菜单里点“卸载…”。
手动运行：
  powershell -NoProfile -ExecutionPolicy Bypass -File uninstall.ps1 -AppDir <程序文件夹>

退出码：0 卸载完成；1 用户取消；2 这个文件夹不是本程序；3 卸载了，但有东西没删掉。
这个文件必须保存成带 BOM 的 UTF-8，Windows PowerShell 5.1 才能读对里面的中文。
中文引号“”只能写在单引号字符串或注释里：PowerShell 把它们当成英文双引号，写在双引号字符串里会把字符串提前截断。
#>
param(
    [Parameter(Mandatory = $true)][string]$AppDir,
    [int]$WaitPid = 0,          # 从程序里卸载时：先等这个进程（程序自己）退出
    [switch]$Yes,               # 不再问“确定吗”（程序里已经问过）
    [switch]$Silent,            # 不弹任何窗口，结果打印出来（自动测试用）
    [switch]$CleanupScript,     # 结束时删掉脚本自己（程序会先把脚本复制到临时文件夹再运行）
    [string]$DataDir = ''       # 设置和缓存的文件夹，默认 %LOCALAPPDATA%\tft-helper（自动测试用）
)

$ErrorActionPreference = 'Stop'

$ExeName = 'TftHelper.exe'
$ProcessName = 'TftHelper'
$AppTitle = '云顶之弈助手'
$BoxTitle = "$AppTitle - 卸载"
# 程序文件夹里属于本程序的东西（打包时生成，见 packaging/TftHelper.spec）
$OwnFiles = @($ExeName, '卸载.bat', '使用说明.txt')

$Removed = New-Object System.Collections.Generic.List[string]
$Cleaned = New-Object System.Collections.Generic.List[string]
$Problems = New-Object System.Collections.Generic.List[string]

function Show-Box([string]$Text, [string]$Buttons = 'OK', [string]$Icon = 'Information') {
    if ($Silent) {
        Write-Host $Text
        return 'Yes'
    }
    Add-Type -AssemblyName System.Windows.Forms
    $owner = New-Object System.Windows.Forms.Form
    $owner.TopMost = $true   # 没有控制台窗口时，对话框也要显示在最前面
    try {
        return [string][System.Windows.Forms.MessageBox]::Show($owner, $Text, $BoxTitle, $Buttons, $Icon)
    } finally {
        $owner.Dispose()
    }
}

# ---- 0. 确认是本程序的文件夹 ------------------------------------------------

try {
    $AppDir = [System.IO.Path]::GetFullPath($AppDir.Trim().Trim('"'))
} catch {
    Show-Box "文件夹路径不对，没有删除任何东西：`n$AppDir" 'OK' 'Warning' | Out-Null
    exit 2
}
if ($AppDir.Length -gt 3) { $AppDir = $AppDir.TrimEnd('\') }

$ExePath = Join-Path $AppDir $ExeName
$Internal = Join-Path $AppDir '_internal'
$HasExe = Test-Path -LiteralPath $ExePath -PathType Leaf
$HasInternal = Test-Path -LiteralPath (Join-Path $Internal 'tft_helper') -PathType Container
# 海克斯大乱斗助手的文件夹（v0.5.1 起一起打包过云顶之弈助手）要用它自己的“卸载.bat”
$IsAramFolder = Test-Path -LiteralPath (Join-Path $AppDir 'AramHexHelper.exe') -PathType Leaf
if ($IsAramFolder -or (-not $HasExe -and -not $HasInternal)) {
    if ($IsAramFolder) {
        $text = '这是海克斯大乱斗助手的文件夹，请用它自己的“卸载.bat”，没有删除任何东西：' + "`n$AppDir"
    } else {
        $text = "这个文件夹里没有找到$($AppTitle)，没有删除任何东西：`n$AppDir"
    }
    Show-Box $text 'OK' 'Warning' | Out-Null
    exit 2
}

# 文件夹被删掉之前，先离开它（当前目录在里面时删不掉）
try { [System.IO.Directory]::SetCurrentDirectory([System.IO.Path]::GetTempPath()) } catch { }
try { Set-Location -LiteralPath ([System.IO.Path]::GetTempPath()) } catch { }

if (-not $Yes -and -not $Silent) {
    $question = "要卸载$($AppTitle)吗？`n`n" +
        "· 关闭正在运行的云顶之弈助手`n" +
        "· 删除程序文件：$AppDir`n" +
        "· 删除设置、头像和装备图标缓存，以及它在这台电脑上记下的其他东西`n`n" +
        "不会动英雄联盟的任何文件。"
    if ((Show-Box $question 'YesNo' 'Question') -ne 'Yes') { exit 1 }
}

# ---- 1. 关掉正在运行的云顶之弈助手 ------------------------------------------

if ($WaitPid -gt 0) {
    try { Wait-Process -Id $WaitPid -Timeout 20 -ErrorAction Stop } catch { }
}
$running = @(Get-Process -Name $ProcessName -ErrorAction SilentlyContinue | Where-Object {
    $path = $null
    try { $path = [System.IO.Path]::GetFullPath($_.Path) } catch { }
    $path -and ($path -ieq $ExePath)
})
foreach ($proc in $running) {
    try {
        Stop-Process -Id $proc.Id -Force -ErrorAction Stop
        [void]$proc.WaitForExit(5000)
    } catch {
        $Problems.Add("没能关掉正在运行的云顶之弈助手（进程 $($proc.Id)）：$($_.Exception.Message)")
    }
}

# ---- 2. 删除程序文件 --------------------------------------------------------

function Remove-WithRetry([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return }
    $message = ''
    for ($i = 0; $i -lt 20; $i++) {
        try {
            Remove-Item -LiteralPath $Path -Recurse -Force -ErrorAction Stop
        } catch {
            $message = $_.Exception.Message
        }
        if (-not (Test-Path -LiteralPath $Path)) {
            $Removed.Add($Path)
            return
        }
        Start-Sleep -Milliseconds 500   # 程序刚退出时文件可能还被占用一小会儿
    }
    $Problems.Add("删不掉：$Path（$message）")
}

function Get-ProtectedFolders {
    $list = New-Object System.Collections.Generic.List[string]
    foreach ($name in 'UserProfile', 'Desktop', 'DesktopDirectory', 'MyDocuments', 'ApplicationData',
                      'LocalApplicationData', 'ProgramFiles', 'ProgramFilesX86', 'Windows', 'StartMenu',
                      'Programs', 'Startup', 'CommonDesktopDirectory') {
        try { $list.Add([Environment]::GetFolderPath($name)) } catch { }
    }
    if ($env:USERPROFILE) { $list.Add((Join-Path $env:USERPROFILE 'Downloads')) }
    $list.Add([System.IO.Path]::GetTempPath())
    @($list | Where-Object { $_ } | ForEach-Object { $_.TrimEnd('\') })
}

function Remove-IfEmpty([string]$Path) {
    if (-not $Path -or -not (Test-Path -LiteralPath $Path -PathType Container)) { return $false }
    $full = $Path.TrimEnd('\')
    if ($full -match '^[A-Za-z]:$') { return $false }                         # 整个磁盘
    if ((Get-ProtectedFolders) -contains $full) { return $false }             # 桌面、下载等
    if (@(Get-ChildItem -LiteralPath $Path -Force -ErrorAction SilentlyContinue).Count -gt 0) { return $false }
    try {
        Remove-Item -LiteralPath $Path -Force -ErrorAction Stop
        $Removed.Add($Path)
        return $true
    } catch {
        return $false
    }
}

Remove-WithRetry $ExePath
if ($HasInternal) {
    # _internal 是 PyInstaller 打包程序的公用名字。同一个文件夹里还有别的程序时，可能是它的，不删
    $otherExe = @(Get-ChildItem -LiteralPath $AppDir -Filter '*.exe' -File -Force -ErrorAction SilentlyContinue |
        Where-Object { $OwnFiles -notcontains $_.Name })
    if ($otherExe.Count -gt 0) {
        $Problems.Add("文件夹里还有别的程序（$($otherExe[0].Name)），为了不弄坏它，没有删 _internal 文件夹：$Internal")
    } else {
        Remove-WithRetry $Internal
    }
}
foreach ($name in $OwnFiles) {
    if ($name -notlike '*.exe') { Remove-WithRetry (Join-Path $AppDir $name) }
}
Remove-WithRetry (Join-Path $AppDir '_update')

$LeftInFolder = @()
if (Remove-IfEmpty $AppDir) {
    # 用 Windows 自带的“全部解压缩”时，外面还会多一层以压缩包命名的文件夹
    $parent = Split-Path -Parent $AppDir
    if ($parent -and (Split-Path -Leaf $parent) -like 'TftHelper*') { [void](Remove-IfEmpty $parent) }
} elseif (Test-Path -LiteralPath $AppDir) {
    $LeftInFolder = @(Get-ChildItem -LiteralPath $AppDir -Force -ErrorAction SilentlyContinue |
        Select-Object -First 5 -ExpandProperty Name)
}

# ---- 3. 快捷方式和 Windows 记下的记录（只限这个文件夹里的 TftHelper.exe） ------

function Test-OurExe([string]$Text) {
    return [bool]$Text -and ($Text.Trim('"') -ieq $ExePath)
}

# 桌面、开始菜单里指向它的快捷方式（你自己建的也算：程序删掉后它们只会打不开）。
# 用 Shell.Application 读快捷方式的目标：WScript.Shell 处理不了系统代码页以外的字符
# （比如英文系统上的中文路径），读出来会是 ? 或者直接报错。
try {
    $shellApp = New-Object -ComObject Shell.Application
    $places = @()
    foreach ($name in 'Desktop', 'Programs', 'StartMenu') {
        try { $places += [Environment]::GetFolderPath($name) } catch { }
    }
    foreach ($place in ($places | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -Unique)) {
        $links = @(Get-ChildItem -LiteralPath $place -Filter '*.lnk' -File -Recurse -Depth 2 -ErrorAction SilentlyContinue)
        foreach ($group in ($links | Group-Object DirectoryName)) {
            $folder = $null
            try { $folder = $shellApp.NameSpace($group.Name) } catch { }
            if (-not $folder) { continue }
            foreach ($link in $group.Group) {
                $target = $null
                try {
                    $item = $folder.ParseName($link.Name)
                    if ($item -and $item.IsLink) { $target = [string]$item.GetLink.Path }
                } catch { }
                if (Test-OurExe $target) { Remove-WithRetry $link.FullName }
            }
        }
    }
} catch { }

$HKCU = $null
try { $HKCU = [Microsoft.Win32.Registry]::CurrentUser } catch { }

function Remove-RegValues([string]$SubKey, [scriptblock]$Match, [string]$Label) {
    $key = $null
    try {
        $key = $HKCU.OpenSubKey($SubKey, $true)
        if ($null -eq $key) { return }
        foreach ($name in $key.GetValueNames()) {
            if (-not (& $Match $name $key)) { continue }
            try {
                $key.DeleteValue($name, $false)
                $Cleaned.Add($Label)
            } catch {
                $Problems.Add("没能清理$($Label)：$name（$($_.Exception.Message)）")
            }
        }
    } catch {
    } finally {
        if ($key) { $key.Close() }
    }
}

function ConvertFrom-Rot13([string]$Text) {
    $chars = $Text.ToCharArray()
    for ($i = 0; $i -lt $chars.Length; $i++) {
        $c = [int]$chars[$i]
        if ($c -ge 65 -and $c -le 90) { $chars[$i] = [char](65 + ($c - 65 + 13) % 26) }
        elseif ($c -ge 97 -and $c -le 122) { $chars[$i] = [char](97 + ($c - 97 + 13) % 26) }
    }
    return -join $chars
}

if ($HKCU) {
    # 托盘图标设置（Windows 11：设置 → 个性化 → 任务栏 → 其他系统托盘图标）
    $tray = $null
    try { $tray = $HKCU.OpenSubKey('Control Panel\NotifyIconSettings', $true) } catch { }
    if ($tray) {
        foreach ($child in $tray.GetSubKeyNames()) {
            $hit = $false
            try {
                $childKey = $tray.OpenSubKey($child)
                $hit = Test-OurExe ([string]$childKey.GetValue('ExecutablePath', ''))
                $childKey.Close()
            } catch { }
            if ($hit) {
                try { $tray.DeleteSubKeyTree($child, $false); $Cleaned.Add('托盘图标设置') } catch { }
            }
        }
        $tray.Close()
    }
    $byName = { param($name, $key) Test-OurExe (($name -split '\.FriendlyAppName|\.ApplicationCompany')[0]) }
    Remove-RegValues 'Software\Classes\Local Settings\Software\Microsoft\Windows\Shell\MuiCache' $byName '程序名称缓存'
    foreach ($sub in 'Compatibility Assistant\Store', 'Compatibility Assistant\Persisted', 'Layers') {
        Remove-RegValues "Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\$sub" $byName '兼容性记录'
    }
    foreach ($sub in 'AppSwitched', 'AppLaunch', 'ShowJumpView', 'AppBadgeUpdated', 'AppBadgeCleared') {
        Remove-RegValues "Software\Microsoft\Windows\CurrentVersion\Explorer\FeatureUsage\$sub" $byName '任务栏使用记录'
    }
    $userAssist = $null
    try { $userAssist = $HKCU.OpenSubKey('Software\Microsoft\Windows\CurrentVersion\Explorer\UserAssist') } catch { }
    if ($userAssist) {
        foreach ($guid in $userAssist.GetSubKeyNames()) {
            Remove-RegValues "Software\Microsoft\Windows\CurrentVersion\Explorer\UserAssist\$guid\Count" {
                param($name, $key) Test-OurExe (ConvertFrom-Rot13 $name)
            } '运行次数记录'
        }
        $userAssist.Close()
    }
}

# ---- 4. 设置和缓存 ----------------------------------------------------------

# 只删程序自己的这几样；文件夹里还有别的（比如从源码运行时存的 kit-cache、live）就把文件夹留着
if (-not $DataDir -and $env:LOCALAPPDATA) { $DataDir = Join-Path $env:LOCALAPPDATA 'tft-helper' }
if ($DataDir -and (Test-Path -LiteralPath $DataDir -PathType Container)) {
    foreach ($name in 'settings.json', 'settings.tmp', 'icons', 'captures', 'dev') { Remove-WithRetry (Join-Path $DataDir $name) }
    [void](Remove-IfEmpty $DataDir)
}

# ---- 5. 结果 ----------------------------------------------------------------

if ($CleanupScript) {
    try { Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction Stop } catch { }
}

$lines = @()
if ($Problems.Count -eq 0) {
    $lines += "$AppTitle 已卸载。"
} else {
    $lines += "$AppTitle 卸载了，但有些东西没删掉："
    $lines += ($Problems | Select-Object -First 8 | ForEach-Object { "· $_" })
}
if ($LeftInFolder.Count -gt 0) {
    $lines += ''
    $lines += "程序文件夹里还有你自己放的文件，所以文件夹留着：$AppDir"
    $lines += ($LeftInFolder | ForEach-Object { "· $_" })
}
$cleanedKinds = @($Cleaned | Select-Object -Unique)
if ($cleanedKinds.Count -gt 0) {
    $lines += ''
    $lines += '另外清理了 Windows 记下的：' + ($cleanedKinds -join '、')
}
if ($Problems.Count -eq 0) {
    Show-Box ($lines -join "`n") 'OK' 'Information' | Out-Null
    exit 0
}
Show-Box ($lines -join "`n") 'OK' 'Warning' | Out-Null
exit 3
