<#
.SYNOPSIS
    女巫的指引（WitcherGuide）— 绿色便携离线启动器（Steam 2.7.2.0 / 启动时不开启反作弊系统 EAC）。
.DESCRIPTION
    1. 使用本向导请务必通过本向导创建的快捷方式（女巫的指引 / WitcherGuide.exe 或本脚本）启动游戏，启动时不开启反作弊系统（EAC）；
    2. 自动定位本机 Steam《艾尔登法环》安装目录并校验 eldenring.exe SHA256（Steam 2.7.2.0）；
    3. 读取 user-config.json（如缺失则自动生成默认核心配置与 runtime/witcherguide.me3，不含任何其他 Mod）；
    4. 支持 -DryRun 离线自检，不拉起任何进程、不触碰已运行的游戏或 HUD。
#>
[CmdletBinding()]
param(
    [string]$GameDir = '',
    [switch]$DryRun,
    [switch]$SkipVersionCheck
)

$ErrorActionPreference = 'Stop'
$ScriptRoot = $PSScriptRoot
. (Join-Path $ScriptRoot 'GuideRuntime.ps1')

# Support running both from the workspace release folder (using .\dist) and from an extracted standalone dist\ folder.
$PayloadRoot = if (Test-Path -LiteralPath (Join-Path $ScriptRoot 'app\hud-bin')) {
    $ScriptRoot
} elseif (Test-Path -LiteralPath (Join-Path $ScriptRoot 'dist\app\hud-bin')) {
    Join-Path $ScriptRoot 'dist'
} else {
    Join-Path $ScriptRoot 'dist'
}

$ManifestPath = Join-Path $ScriptRoot 'manifest\features-and-mods.json'
$ConfigPath   = Join-Path $ScriptRoot 'user-config.json'
$ProfilePath  = Join-Path $ScriptRoot 'runtime\witcherguide.me3'

$RawPreCfg = if (Test-Path -LiteralPath $ConfigPath) { Get-Content -LiteralPath $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json } else { $null }
$Lang = Get-GuideLanguage $RawPreCfg

if (-not (Test-Path -LiteralPath $ManifestPath)) {
    throw (Select-GuideText $Lang "缺少清单文件: $ManifestPath" "Missing manifest file: $ManifestPath")
}
$Manifest = Get-Content -LiteralPath $ManifestPath -Raw -Encoding UTF8 | ConvertFrom-Json

function Find-EldenRingGameDir {
    param([string]$ExplicitDir)
    if ($ExplicitDir -and (Test-Path -LiteralPath (Join-Path $ExplicitDir 'eldenring.exe'))) {
        return (Resolve-Path -LiteralPath $ExplicitDir).Path
    }
    $candidates = New-Object System.Collections.Generic.List[string]
    try {
        $steamPath = (Get-ItemProperty -Path 'HKCU:\Software\Valve\Steam' -Name 'SteamPath' -ErrorAction SilentlyContinue).SteamPath
        if ($steamPath) {
            $steamNorm = $steamPath -replace '/', '\'
            $candidates.Add((Join-Path $steamNorm 'steamapps\common\ELDEN RING\Game'))
            $vdf = Join-Path $steamNorm 'steamapps\libraryfolders.vdf'
            if (Test-Path -LiteralPath $vdf) {
                $vdfText = Get-Content -LiteralPath $vdf -Raw -Encoding UTF8
                foreach ($m in [regex]::Matches($vdfText, '"path"\s+"([^"]+)"')) {
                    $lib = $m.Groups[1].Value -replace '\\\\', '\'
                    $candidates.Add((Join-Path $lib 'steamapps\common\ELDEN RING\Game'))
                }
            }
        }
    } catch {}

    foreach ($drv in @('C', 'D', 'E', 'F', 'G', 'H')) {
        $candidates.Add("${drv}:\Program Files (x86)\Steam\steamapps\common\ELDEN RING\Game")
        $candidates.Add("${drv}:\SteamLibrary\steamapps\common\ELDEN RING\Game")
        $candidates.Add("${drv}:\Steam\steamapps\common\ELDEN RING\Game")
    }
    foreach ($c in ($candidates | Select-Object -Unique)) {
        if (Test-Path -LiteralPath (Join-Path $c 'eldenring.exe')) {
            return (Resolve-Path -LiteralPath $c).Path
        }
    }
    return $null
}

# Regenerate file references for the current portable folder while retaining the user's saved choices.
$cfgScript = Join-Path $ScriptRoot 'Configure-WitcherGuide.ps1'
if (Test-Path -LiteralPath $ConfigPath) {
    & $cfgScript -ProfileOnly
} else {
    & $cfgScript -HeadlessVerify | Out-Null
}
$UserConfig = Get-Content -LiteralPath $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
$Lang = Get-GuideLanguage $UserConfig
$Selection = Get-GuideSelection $Manifest $UserConfig.enabled
$GuidePlan = Get-GuideRuntimePlan $Selection
function Is-Enabled([string]$id) {
    return [bool]$Selection[$id]
}

# 2. Locate Steam Elden Ring & verify 2.7.2.0 SHA256
$DetectedGameDir = Find-EldenRingGameDir -ExplicitDir $GameDir
if (-not $DetectedGameDir) {
    throw (Select-GuideText $Lang "未自动找到《艾尔登法环》安装目录。请通过 -GameDir '...\ELDEN RING\Game' 手动指定。" "Could not auto-locate ELDEN RING installation directory. Please pass -GameDir '...\ELDEN RING\Game'.")
}
$ExePath = Join-Path $DetectedGameDir 'eldenring.exe'
$sha = [Security.Cryptography.SHA256]::Create()
$stream = [IO.File]::OpenRead($ExePath)
try { $ActualHash = [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '') }
finally { $stream.Dispose(); $sha.Dispose() }
$MatchedBuild = $Manifest.supportedSteamBuilds | Where-Object { $_.sha256.ToUpperInvariant() -eq $ActualHash } | Select-Object -First 1
$HashMatched = ($null -ne $MatchedBuild)
$MatchedVersion = if ($HashMatched) { $MatchedBuild.version } else { 'unknown' }

$prodDisplay = Select-GuideText $Lang $Manifest.productName $(if ($Manifest.productNameEn) { $Manifest.productNameEn } else { $Manifest.productName })
Write-Host (Select-GuideText $Lang "产品: $prodDisplay" "Product: $prodDisplay")
Write-Host (Select-GuideText $Lang "游戏目录: $DetectedGameDir" "Game Directory: $DetectedGameDir")
Write-Host (Select-GuideText $Lang "版本校验: $MatchedVersion SHA256匹配=$HashMatched ($($ActualHash.Substring(0,16))...)" "Build Check: $MatchedVersion SHA256Match=$HashMatched ($($ActualHash.Substring(0,16))...)")
if (-not $HashMatched -and -not $SkipVersionCheck) {
    $supported = ($Manifest.supportedSteamBuilds | ForEach-Object { $_.version }) -join ', '
    throw (Select-GuideText $Lang "eldenring.exe SHA256 与已验证版本 ($supported) 不一致。若确认要强行尝试，请加 -SkipVersionCheck。" "eldenring.exe SHA256 does not match verified versions ($supported). Pass -SkipVersionCheck to override.")
}

# 3. Build launch plan from checked features
$Me3Exe = Join-Path $PayloadRoot 'mods\me3-0.13.0\bin\me3.exe'
$HudExe = Join-Path $PayloadRoot 'app\hud-bin\GuideTestHud.exe'
$HotkeysExe = Join-Path $PayloadRoot 'app\save-hotkeys\EldenSaveHotkeys.exe'

function Format-Win32Argument {
    param([string]$Value)
    if ($null -eq $Value -or $Value.Length -eq 0) { return '""' }
    if ($Value -notmatch '[\s"]') { return $Value }
    $escaped = [regex]::Replace($Value, '(\\*)"', '$1$1\"')
    $escaped = [regex]::Replace($escaped, '(\\+)$', '$1$1')
    return '"' + $escaped + '"'
}

function Build-Me3LaunchArguments {
    param(
        [Parameter(Mandatory)][string]$ProfilePath,
        [Parameter(Mandatory)][string]$GameExePath
    )
    return @(
        'launch',
        '--profile',
        (Format-Win32Argument $ProfilePath),
        '--exe',
        (Format-Win32Argument $GameExePath)
    )
}

$EnabledList = @($Selection.Keys | Where-Object { $Selection[$_] } | Sort-Object)
$Me3LaunchArgs = Build-Me3LaunchArguments -ProfilePath $ProfilePath -GameExePath $ExePath
$Plan = [ordered]@{
    language        = $Lang
    offlineOnly     = $true
    eacBypassed     = $true
    gameDir         = $DetectedGameDir
    gameExe         = $ExePath
    payloadRoot     = $PayloadRoot
    steamBuildMatch = $HashMatched
    me3Exe          = $Me3Exe
    me3Present      = (Test-Path -LiteralPath $Me3Exe)
    me3Profile      = $ProfilePath
    me3LaunchArgs   = $Me3LaunchArgs
    hudExe          = $HudExe
    hudEnabled      = $GuidePlan.runHud
    guideFeatures   = $GuidePlan
    desktopRuntimePresent = (Test-Path -LiteralPath (Join-Path $PayloadRoot 'app\dotnet\dotnet.exe'))
    hudPresent      = (Test-Path -LiteralPath $HudExe)
    hotkeysEnabled  = (Is-Enabled 'save_hotkeys')
    hotkeysPresent  = (Test-Path -LiteralPath $HotkeysExe)
    enabledCount    = $EnabledList.Count
    enabledIds      = $EnabledList
}

if ($DryRun) {
    Write-Host ($Plan | ConvertTo-Json -Depth 4)
    Write-Host "LAUNCH_DRY_RUN_OK"
    exit 0
}

# 4. Logging helper & pre-launch guards (duplicate game / EAC / missing native heartbeat)
$LogsDir = Join-Path $ScriptRoot 'runtime\logs'
$LauncherLog = Join-Path $LogsDir 'launcher.log'
function Write-LauncherLog([string]$Message) {
    try {
        if (-not (Test-Path -LiteralPath $LogsDir)) { New-Item -ItemType Directory -Path $LogsDir -Force | Out-Null }
        if ((Test-Path -LiteralPath $LauncherLog) -and ((Get-Item -LiteralPath $LauncherLog).Length -ge 2097152)) {
            for ($i = 3; $i -ge 1; $i--) {
                $src = if ($i -eq 1) { $LauncherLog } else { "$LauncherLog.$($i - 1)" }
                $dst = "$LauncherLog.$i"
                if (Test-Path -LiteralPath $src) { Move-Item -LiteralPath $src -Destination $dst -Force -ErrorAction SilentlyContinue }
            }
        }
        $clean = [regex]::Replace($Message, '\x1B\[[0-9;]*[A-Za-z]', '')
        if ($env:USERPROFILE -and $env:USERPROFILE.Length -ge 4) {
            $clean = [regex]::Replace($clean, [regex]::Escape($env:USERPROFILE), '<USER_DIR>', [Text.RegularExpressions.RegexOptions]::IgnoreCase)
            $clean = [regex]::Replace($clean, [regex]::Escape(($env:USERPROFILE -replace '\\', '/')), '<USER_DIR>', [Text.RegularExpressions.RegexOptions]::IgnoreCase)
        }
        $clean = [regex]::Replace($clean, '\b76561(?:19|20)\d{10}\b', '<REDACTED_STEAM_ID>')
        $clean = [regex]::Replace($clean, '(?i)[A-Za-z]:(?:\\+|/)Users(?:\\+|/)(?:[^\\/''"\r\n,;]+?(?=(?:\\+|/))|[^\\/''"\s,;]+)', '<USER_DIR>')
        $clean = [regex]::Replace($clean, '(?i)\b[A-Za-z0-9_.-]+\.(?:sl2|co2)\b', '<REDACTED_SAVE>')
        $line = "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')] [ps1] $clean`r`n"
        [IO.File]::AppendAllText($LauncherLog, $line, [Text.UTF8Encoding]::new($false))
    } catch {}
}

function Test-NativeRendererHeartbeat {
    param(
        [string]$StatusPath,
        [int]$MaxAgeSeconds = 10
    )
    for ($attempt = 0; $attempt -lt 2; $attempt++) {
        try {
            if (-not (Test-Path -LiteralPath $StatusPath)) { return $false }
            $item = Get-Item -LiteralPath $StatusPath -ErrorAction Stop
            $mtimeAgeSec = ([DateTime]::UtcNow - $item.LastWriteTimeUtc).TotalSeconds
            if ($mtimeAgeSec -gt $MaxAgeSeconds -or $mtimeAgeSec -lt -60) { return $false }
            $raw = Get-Content -LiteralPath $StatusPath -Raw -Encoding UTF8 -ErrorAction Stop
            if ([string]::IsNullOrWhiteSpace($raw)) {
                if ($attempt -eq 0) { Start-Sleep -Milliseconds 100; continue }
                return $false
            }
            $doc = $raw | ConvertFrom-Json -ErrorAction Stop
            if (-not $doc -or -not $doc.PSObject.Properties['atMs'] -or $null -eq $doc.atMs) {
                return $false
            }
            $atMs = [int64]$doc.atMs
            if ($atMs -le 0) { return $false }
            $nowMs = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
            $ageMs = $nowMs - $atMs
            if ($ageMs -gt ($MaxAgeSeconds * 1000) -or $ageMs -lt -60000) { return $false }
            return $true
        } catch {
            if ($attempt -eq 0) { Start-Sleep -Milliseconds 100; continue }
            return $false
        }
    }
    return $false
}

foreach ($eacName in @('start_protected_game', 'EasyAntiCheat', 'EasyAntiCheat_EOS')) {
    if (Get-Process -Name $eacName -ErrorAction SilentlyContinue) {
        Write-LauncherLog "BLOCKED eac_process_running name=$eacName"
        throw (Select-GuideText $Lang "检测到反作弊进程 $eacName 正在运行：本向导仅限单机离线使用，已阻止启动。" "Easy Anti-Cheat process ($eacName) is active: WitcherGuide is strictly offline-only. Launch blocked.")
    }
}
if (-not ((Get-Content -LiteralPath $ProfilePath -Raw -Encoding UTF8) -match 'start_online\s*=\s*false')) {
    Write-LauncherLog "BLOCKED profile_missing_start_online_false path=$ProfilePath"
    throw (Select-GuideText $Lang "安全校验失败：me3 配置文件缺少 start_online = false，已阻止启动。" "Safety check failed: me3 profile missing start_online = false. Launch blocked.")
}
$runningGame = Get-Process -Name 'eldenring' -ErrorAction SilentlyContinue
if ($runningGame) {
    $pids = ($runningGame.Id -join ',')
    $nativeStatusPath = Join-Path $PayloadRoot 'app\ground-guide\native-status.json'
    $heartbeatFresh = Test-NativeRendererHeartbeat -StatusPath $nativeStatusPath -MaxAgeSeconds 10
    if (-not $heartbeatFresh) {
        Write-LauncherLog "BLOCKED eldenring_already_running_no_native_heartbeat pids=$pids nativeStatus=$nativeStatusPath heartbeatFresh=false"
        throw (Select-GuideText $Lang `
            "检测到 eldenring.exe 已在运行 (PID=$pids)，且近 10 秒内未收到地面绘制组件心跳（native-status.json）。`r`n原因：游戏可能是先从 Steam 或其他启动器打开的，ME3 无法向已运行的进程注入 elden_ground_guide.dll（继续等待向导只会长时间卡在“等待绘制组件连接”）。`r`n解决方法（二选一）：`r`n  1. 先彻底关闭游戏，再通过 WitcherGuide.exe（或本启动脚本）重新启动；`r`n  2. 若使用自定义 ME3 / Mod Engine 2 / Mod 管理器启动，请将本目录下的 app\ground-guide\elden_ground_guide.dll 添加到您自己的 .me3 / config_eldenring.toml 配置中（参考根目录 witcherguide-mod.me3），进游戏后会自动拉起向导 HUD。" `
            "eldenring.exe is already running (PID=$pids) with no native renderer heartbeat in native-status.json within the last 10 seconds.`r`nCause: The game was likely started from Steam or another launcher first; ME3 cannot inject elden_ground_guide.dll into an already-running process (otherwise the HUD hangs waiting for the renderer).`r`nHow to fix (choose one):`r`n  1. Completely exit ELDEN RING, then relaunch via WitcherGuide.exe (or this script);`r`n  2. If using your own ME3 / Mod Engine 2 / Mod Manager setup, add app\ground-guide\elden_ground_guide.dll to your own .me3 / config_eldenring.toml profile (see witcherguide-mod.me3 in the root folder) — the DLL will auto-launch the Guide HUD in-game.")
    }
    Write-LauncherLog "BLOCKED eldenring_already_running_with_native_heartbeat pids=$pids nativeStatus=$nativeStatusPath heartbeatFresh=true"
    throw (Select-GuideText $Lang "检测到 eldenring.exe 已在运行 (PID=$pids) 且地面绘制组件已有心跳。请勿重复启动；如需重新启动，请先正常退出游戏。" "eldenring.exe is already running (PID=$pids) with an active native renderer heartbeat. Please exit the game first if you want a fresh launch.")
}
if (-not (Test-Path -LiteralPath $Me3Exe)) {
    throw (Select-GuideText $Lang "未找到便携版 me3.exe ($Me3Exe)。请先运行 tools\extract_release.py 完成打包抽离。" "Portable me3.exe not found ($Me3Exe). Please run tools\extract_release.py first.")
}
$privateRuntime = Join-Path $PayloadRoot 'app\dotnet'
if (Test-Path -LiteralPath (Join-Path $privateRuntime 'dotnet.exe')) {
    $env:DOTNET_ROOT_X64 = $privateRuntime
    $env:DOTNET_ROOT = $privateRuntime
    $env:DOTNET_MULTILEVEL_LOOKUP = '0'
}

# 5. Launch checked companion helpers & log diagnostics to runtime\logs\launcher.log

Write-LauncherLog "LAUNCH START ver=$MatchedVersion shaMatched=$HashMatched gameDir=$DetectedGameDir"
if ($GuidePlan.runHud -and (Test-Path -LiteralPath $HudExe)) {
    if (-not (Get-Process -Name 'GuideTestHud' -ErrorAction SilentlyContinue)) {
        Write-GuideRuntimeSettings (Join-Path $PayloadRoot 'app') $GuidePlan
        $env:WITCHERGUIDE_CONFIG = $ConfigPath
        $env:WITCHERGUIDE_AUTO_BAKE_NAV = '1'
        $env:ELDEN_RING_GAME_DIR = $DetectedGameDir
        $hp = Start-Process -FilePath $HudExe -WorkingDirectory (Split-Path -Parent $HudExe) -PassThru
        Write-LauncherLog "Started GuideTestHud.exe pid=$($hp.Id)"
        Write-Host (Select-GuideText $Lang "已启动向导 HUD: $HudExe" "Started Guide HUD: $HudExe")
    }
}
if ((Is-Enabled 'save_hotkeys') -and (Test-Path -LiteralPath $HotkeysExe)) {
    if (-not (Get-Process -Name 'EldenSaveHotkeys' -ErrorAction SilentlyContinue)) {
        $env:WITCHERGUIDE_CONFIG = $ConfigPath
        $hkp = Start-Process -FilePath $HotkeysExe -WorkingDirectory (Split-Path -Parent $HotkeysExe) -PassThru
        Write-LauncherLog "Started EldenSaveHotkeys.exe pid=$($hkp.Id)"
        Write-Host (Select-GuideText $Lang "已启动快捷存档热键: $HotkeysExe" "Started Save Hotkeys: $HotkeysExe")
    }
}

# 6. Pre-validate profile & launch Elden Ring offline via ME3 with OS file-backed logs (never breaks pipes on exit)
Write-Host (Select-GuideText $Lang "正在通过 ME3 离线启动《艾尔登法环》（已自动禁用 EAC）..." "Launching ELDEN RING offline via ME3 (EAC disabled)...")
$checkPsi = [Diagnostics.ProcessStartInfo]::new($Me3Exe, ('profile show --file ' + (Format-Win32Argument $ProfilePath)))
$checkPsi.WorkingDirectory = $DetectedGameDir
$checkPsi.UseShellExecute = $false
$checkPsi.CreateNoWindow = $true
$checkPsi.RedirectStandardOutput = $true
$checkPsi.RedirectStandardError = $true
$checkProc = [Diagnostics.Process]::Start($checkPsi)
$cErrTask = $checkProc.StandardError.ReadToEndAsync()
$cOut = $checkProc.StandardOutput.ReadToEnd()
$checkProc.WaitForExit(5000) | Out-Null
$cErr = if ($cErrTask.Wait(2000)) { $cErrTask.Result } else { '' }
if ($checkProc.HasExited -and $checkProc.ExitCode -ne 0) {
    Write-LauncherLog "ERROR me3 profile show failed code=$($checkProc.ExitCode) stderr=$cErr stdout=$cOut"
    throw (Select-GuideText $Lang "ME3 配置文件校验失败 (exit=$($checkProc.ExitCode))，详情见 $LauncherLog" "ME3 profile validation failed (exit=$($checkProc.ExitCode)), see $LauncherLog")
}

if (-not (Test-Path -LiteralPath $LogsDir)) { New-Item -ItemType Directory -Path $LogsDir -Force | Out-Null }
$me3OutLog = Join-Path $LogsDir 'me3-stdout.log'
$me3ErrLog = Join-Path $LogsDir 'me3-stderr.log'
$me3Proc = Start-Process -FilePath $Me3Exe -ArgumentList $Me3LaunchArgs -WorkingDirectory $DetectedGameDir -RedirectStandardOutput $me3OutLog -RedirectStandardError $me3ErrLog -NoNewWindow -PassThru
Write-LauncherLog "Started me3.exe pid=$($me3Proc.Id) args=$($Me3LaunchArgs -join ' ') stdoutLog=$me3OutLog stderrLog=$me3ErrLog"
function Read-SharedLogTail([string]$Path) {
    try {
        if (-not (Test-Path -LiteralPath $Path)) { return '' }
        $fs = [IO.FileStream]::new($Path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
        try {
            $sr = [IO.StreamReader]::new($fs, [Text.Encoding]::UTF8)
            return $sr.ReadToEnd()
        } finally { $fs.Dispose() }
    } catch { return '' }
}
if ($me3Proc.WaitForExit(3000)) {
    $mOut = Read-SharedLogTail $me3OutLog
    $mErr = Read-SharedLogTail $me3ErrLog
    if ($me3Proc.ExitCode -ne 0) {
        Write-LauncherLog "ERROR me3 launch exited early code=$($me3Proc.ExitCode) stderr=$mErr stdout=$mOut"
        throw (Select-GuideText $Lang "ME3 启动失败 (exit=$($me3Proc.ExitCode))，详情见 $LauncherLog" "ME3 launch failed (exit=$($me3Proc.ExitCode)), see $LauncherLog")
    }
    Write-LauncherLog "me3 exited 0 within 3s stdout=$mOut stderr=$mErr"
} else {
    $mOut = Read-SharedLogTail $me3OutLog
    $mErr = Read-SharedLogTail $me3ErrLog
    Write-LauncherLog "me3 running after 3s pid=$($me3Proc.Id) initialStdout=$mOut initialStderr=$mErr"
}
Write-LauncherLog "LAUNCH_OK"
Write-Host "LAUNCH_OK"
