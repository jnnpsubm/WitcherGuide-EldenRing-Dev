<#
.SYNOPSIS
    女巫的指引（WitcherGuide）图形化向导核心功能配置器。
    绿色免安装，读取 manifest/features-and-mods.json，保存 user-config.json，
    动态生成离线不开启反作弊系统（EAC）的 ME3 Profile，并内置「一键清理缓存」按钮。
    本程序不包含任何其他 Mod；使用本向导必须通过本向导创建的快捷方式启动游戏。
#>
param(
    [switch]$HeadlessVerify,
    [switch]$ProfileOnly,
    [switch]$PureGuide
)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
. (Join-Path $root 'GuideRuntime.ps1')
$manifestPath = Join-Path $root 'manifest\features-and-mods.json'
$configPath = Join-Path $root 'user-config.json'
$runtimeDir = Join-Path $root 'runtime'
$me3OutPath = Join-Path $runtimeDir 'witcherguide.me3'

$rawCfg = $null
if (Test-Path -LiteralPath $configPath) {
    $rawCfg = Get-Content -LiteralPath $configPath -Raw -Encoding UTF8 | ConvertFrom-Json
}
$lang = Get-GuideLanguage $rawCfg
$manifestPathMissing = Select-GuideText $lang "未找到功能清单：$manifestPath" "Feature manifest not found: $manifestPath"
if (-not (Test-Path -LiteralPath $manifestPath)) {
    throw $manifestPathMissing
}
$manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
$saved = Get-GuideSelection $manifest $rawCfg.enabled
$collectionCategories = @(
    @{ Id = 'upgrade_stones'; Zh = '强化锻造石 / 墓地铃兰（约 1,043 项）'; En = 'Upgrade Stones & Gloveworts' },
    @{ Id = 'consumables_materials_runes'; Zh = '消耗品 / 制作材料 / 卢恩拾取（约 1,802 项）'; En = 'Consumables, Crafting Materials & Runes' },
    @{ Id = 'optional_bosses'; Zh = '可选支线头目与野外首领（含可跳分支）'; En = 'Optional Bosses & Field Encounters' },
    @{ Id = 'optional_graces'; Zh = '非主线必经可选赐福点'; En = 'Optional Sites of Grace' },
    @{ Id = 'weapons_armor_talismans'; Zh = '非主线武器 / 防具 / 护符'; En = 'Optional Weapons, Armor & Talismans' },
    @{ Id = 'spells_ashes_tears'; Zh = '非主线魔法 / 祷告 / 战灰 / 露滴'; En = 'Optional Spells, Ashes & Crystal Tears' }
)

function Get-DisabledCollectionCategories {
    $set = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)
    $payloadRoot = if (Test-Path -LiteralPath (Join-Path $root 'app')) { $root } else { Join-Path $root 'dist' }
    foreach ($cand in @(
        (Join-Path $runtimeDir 'collection-filter.json'),
        (Join-Path $payloadRoot 'app\hud-bin\collection-filter.json'),
        (Join-Path $payloadRoot 'app\collection-filter.json')
    )) {
        if (-not (Test-Path -LiteralPath $cand)) { continue }
        try {
            $parsed = Get-Content -LiteralPath $cand -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($parsed -and $parsed.disabledCategories) {
                foreach ($v in $parsed.disabledCategories) {
                    $s = [string]$v
                    if (-not [string]::IsNullOrWhiteSpace($s)) { $set.Add($s.Trim()) | Out-Null }
                }
                break
            }
        } catch {}
    }
    return ,$set
}

function Save-DisabledCollectionCategories([string[]]$disabledIds) {
    $payloadRoot = if (Test-Path -LiteralPath (Join-Path $root 'app')) { $root } else { Join-Path $root 'dist' }
    $clean = @($disabledIds | Where-Object { -not [string]::IsNullOrWhiteSpace($_) } | ForEach-Object { $_.Trim() } | Sort-Object -Unique)
    $obj = [ordered]@{ schemaVersion = 1; disabledCategories = $clean }
    $jsonText = $obj | ConvertTo-Json -Depth 4
    foreach ($dst in @(
        (Join-Path $runtimeDir 'collection-filter.json'),
        (Join-Path $payloadRoot 'app\hud-bin\collection-filter.json')
    )) {
        $dir = Split-Path -Parent $dst
        if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
        Write-GuideText $dst $jsonText
    }
}

function Save-Selection([hashtable]$selectedMap) {
    New-Item -ItemType Directory -Path $runtimeDir -Force | Out-Null
    $cfgLang = if ($rawCfg -and $rawCfg.PSObject.Properties['language'] -and -not [string]::IsNullOrWhiteSpace([string]$rawCfg.language)) {
        [string]$rawCfg.language
    } else {
        'auto'
    }
    $cleanMap = [ordered]@{}
    foreach ($item in $manifest.items) {
        if ($item.required) { $cleanMap[$item.id] = $true }
        elseif ($selectedMap.ContainsKey($item.id)) { $cleanMap[$item.id] = [bool]$selectedMap[$item.id] }
        else { $cleanMap[$item.id] = [bool]$item.defaultEnabled }
    }
    $cfgObj = [ordered]@{
        schemaVersion = 2
        updatedAt = (Get-Date).ToString('o')
        language = $cfgLang
        product = (Select-GuideText $lang $manifest.productName $(if ($manifest.productNameEn) { $manifest.productNameEn } else { $manifest.productName }))
        enabled = $cleanMap
    }
    if ($rawCfg -and $rawCfg.PSObject.Properties['auto_launch_hud_from_dll'] -and $rawCfg.auto_launch_hud_from_dll -is [bool]) {
        $cfgObj['auto_launch_hud_from_dll'] = [bool]$rawCfg.auto_launch_hud_from_dll
    }

    # 动态生成离线不开启反作弊系统（EAC）的 ME3 Profile（仅挂载向导核心所需的地面导引 DLL，不含其他 Mod）
    $lines = New-Object System.Collections.Generic.List[string]
    $lines.Add('# 自动生成：女巫的指引（WitcherGuide）离线 ME3 Profile')
    $lines.Add('# 使用本向导请务必通过本向导创建的快捷方式启动游戏；本启动不开启反作弊系统（start_online = false），仅限单机离线游玩。')
    $lines.Add('profileVersion = "v1"')
    $lines.Add('start_online = false')
    $lines.Add('disable_arxan = true')
    $lines.Add('debug_properties = {}')
    $lines.Add('')
    $lines.Add('[[supports]]')
    $lines.Add('game = "eldenring"')
    $lines.Add('')

    $payloadRoot = if (Test-Path -LiteralPath (Join-Path $root 'app')) { $root } else { Join-Path $root 'dist' }

    foreach ($item in $manifest.items) {
        if ($item.category -ne 'guide_core') { continue }
        if (-not $cleanMap[$item.id]) { continue }
        if ($item.me3Native) {
            $abs = [IO.Path]::GetFullPath((Join-Path $payloadRoot $item.me3Native))
            $lines.Add("# $($item.name)")
            $lines.Add('[[natives]]')
            $lines.Add("path = " + (ConvertTo-Json -InputObject $abs -Compress))
            $lines.Add('')
        }
    }
    Write-GuideText $me3OutPath ($lines -join "`r`n")
    if (-not $ProfileOnly) { Write-GuideText $configPath ($cfgObj | ConvertTo-Json -Depth 5) }
}

function Get-DefaultCoreSelection {
    $sel = @{}
    foreach ($item in $manifest.items) {
        if ($item.required) { $sel[$item.id] = $true }
        elseif ($item.category -eq 'guide_core') { $sel[$item.id] = [bool]$item.defaultEnabled }
    }
    return $sel
}

if ($PureGuide) {
    Save-Selection (Get-DefaultCoreSelection)
    Write-Host "PURE_GUIDE_OK profile=$me3OutPath"
    exit 0
}
if ($ProfileOnly) { Save-Selection $saved; return }
if ($HeadlessVerify) {
    Save-Selection $saved
    $written = Get-Content -LiteralPath $configPath -Raw -Encoding UTF8 | ConvertFrom-Json
    foreach ($id in $saved.Keys) {
        if ($written.enabled.$id -isnot [bool] -or $written.enabled.$id -ne $saved[$id]) {
            throw (Select-GuideText $lang "配置回读失败 ($id)" "Config readback mismatch ($id)")
        }
    }
    Write-Host "HEADLESS_VERIFY_OK lang=$lang items=$($manifest.items.Count) profile=$me3OutPath"
    exit 0
}

Add-Type -AssemblyName PresentationFramework, PresentationCore, WindowsBase

$win = New-Object System.Windows.Window
$win.Title = Select-GuideText $lang "女巫的指引（WitcherGuide）— 向导功能配置" "WitcherGuide — Guide Features Configuration"
$win.Width = 780
$win.Height = 720
$win.WindowStartupLocation = 'CenterScreen'
$win.Background = [Windows.Media.BrushConverter]::new().ConvertFromString('#182028')
$win.Foreground = [Windows.Media.Brushes]::White
$win.FontFamily = [Windows.Media.FontFamily]::new($(if ($lang -eq 'en') { 'Segoe UI' } else { 'Microsoft YaHei UI' }))

$dock = New-Object System.Windows.Controls.DockPanel
$dock.Margin = [Windows.Thickness]::new(16)
$win.Content = $dock

$header = New-Object System.Windows.Controls.StackPanel
[Windows.Controls.DockPanel]::SetDock($header, 'Top')
$titleTb = New-Object System.Windows.Controls.TextBlock
$titleTb.Text = Select-GuideText $lang "女巫的指引（WitcherGuide）— 向导核心功能设置" "WitcherGuide — Core Guide Features"
$titleTb.FontSize = 20
$titleTb.FontWeight = 'Bold'
$titleTb.Foreground = [Windows.Media.Brushes]::Khaki
$header.Children.Add($titleTb) | Out-Null

$launchNoticeText = if ($manifest.PSObject.Properties['launchNotice']) {
    Select-GuideText $lang ([string]$manifest.launchNotice) $(if ($manifest.PSObject.Properties['launchNoticeEn'] -and $manifest.launchNoticeEn) { [string]$manifest.launchNoticeEn } else { [string]$manifest.launchNotice })
} else {
    Select-GuideText $lang "重要提示：使用本向导必须通过本向导创建的快捷方式启动游戏，我们的启动是不开启反作弊系统（EAC）的，仅限单机离线游玩。" "Important: You MUST launch the game via the shortcut created by WitcherGuide. Our launcher runs without Easy Anti-Cheat (EAC), offline single-player only."
}
$warnTb = New-Object System.Windows.Controls.TextBlock
$warnTb.Text = $launchNoticeText
$warnTb.FontSize = 12
$warnTb.Foreground = [Windows.Media.Brushes]::LightSalmon
$warnTb.TextWrapping = 'Wrap'
$warnTb.Margin = [Windows.Thickness]::new(0, 4, 0, 8)
$header.Children.Add($warnTb) | Out-Null

$presetPanel = New-Object System.Windows.Controls.StackPanel
$presetPanel.Orientation = 'Horizontal'
$presetPanel.Margin = [Windows.Thickness]::new(0, 0, 0, 10)

$btnDefaultPreset = New-Object System.Windows.Controls.Button
$btnDefaultPreset.Content = Select-GuideText $lang "恢复默认推荐配置" "Restore Recommended Defaults"
$btnDefaultPreset.Padding = [Windows.Thickness]::new(12, 5, 12, 5)
$btnDefaultPreset.Margin = [Windows.Thickness]::new(0, 0, 8, 0)

$presetPanel.Children.Add($btnDefaultPreset) | Out-Null
$header.Children.Add($presetPanel) | Out-Null
$dock.Children.Add($header) | Out-Null

$footer = New-Object System.Windows.Controls.DockPanel
$footer.Margin = [Windows.Thickness]::new(0, 12, 0, 0)
[Windows.Controls.DockPanel]::SetDock($footer, 'Bottom')
$statusTb = New-Object System.Windows.Controls.TextBlock
$statusTb.Text = Select-GuideText $lang "勾选需要的功能并保存，请始终通过本向导快捷方式启动游戏（不开启反作弊系统）。" "Select desired features and click Save; always launch via the WitcherGuide shortcut (EAC disabled)."
$statusTb.Foreground = [Windows.Media.Brushes]::LightSteelBlue
$statusTb.VerticalAlignment = 'Center'
$statusTb.TextWrapping = 'Wrap'

$btnPanel = New-Object System.Windows.Controls.StackPanel
$btnPanel.Orientation = 'Horizontal'
[Windows.Controls.DockPanel]::SetDock($btnPanel, 'Right')

$btnCache = New-Object System.Windows.Controls.Button
$btnCache.Content = Select-GuideText $lang "一键清理缓存" "Clear Cache"
$btnCache.Padding = [Windows.Thickness]::new(12, 6, 12, 6)
$btnCache.Margin = [Windows.Thickness]::new(0, 0, 8, 0)

$btnSave = New-Object System.Windows.Controls.Button
$btnSave.Content = Select-GuideText $lang "保存配置并生成离线方案" "Save Config & Offline Profile"
$btnSave.Padding = [Windows.Thickness]::new(14, 6, 14, 6)

$btnPanel.Children.Add($btnCache) | Out-Null
$btnPanel.Children.Add($btnSave) | Out-Null
$footer.Children.Add($btnPanel) | Out-Null
$footer.Children.Add($statusTb) | Out-Null
$dock.Children.Add($footer) | Out-Null

$scroll = New-Object System.Windows.Controls.ScrollViewer
$scroll.VerticalScrollBarVisibility = 'Auto'
$listPanel = New-Object System.Windows.Controls.StackPanel
$scroll.Content = $listPanel
$dock.Children.Add($scroll) | Out-Null

$checks = @{}
foreach ($cat in $manifest.categories) {
    $catRow = New-Object System.Windows.Controls.DockPanel
    $catRow.Margin = [Windows.Thickness]::new(0, 10, 0, 6)

    $catTitle = Select-GuideText $lang $cat.title $(if ($cat.titleEn) { $cat.titleEn } else { $cat.title })
    $catHeader = New-Object System.Windows.Controls.TextBlock
    $catHeader.Text = "▌ " + $catTitle
    $catHeader.FontSize = 15
    $catHeader.FontWeight = 'Bold'
    $catHeader.Foreground = [Windows.Media.Brushes]::LightSkyBlue
    $catHeader.VerticalAlignment = 'Center'
    $catRow.Children.Add($catHeader) | Out-Null
    $listPanel.Children.Add($catRow) | Out-Null

    foreach ($item in ($manifest.items | Where-Object { $_.category -eq $cat.id })) {
        $card = New-Object System.Windows.Controls.Border
        $card.Background = [Windows.Media.BrushConverter]::new().ConvertFromString('#222D38')
        $card.BorderBrush = [Windows.Media.BrushConverter]::new().ConvertFromString('#3B4C5C')
        $card.BorderThickness = [Windows.Thickness]::new(1)
        $card.CornerRadius = [Windows.CornerRadius]::new(5)
        $card.Padding = [Windows.Thickness]::new(10, 8, 10, 8)
        $card.Margin = [Windows.Thickness]::new(0, 0, 0, 6)

        $itemName = Select-GuideText $lang $item.name $(if ($item.nameEn) { $item.nameEn } else { $item.name })
        $itemMods = Select-GuideText $lang $item.modifications $(if ($item.modificationsEn) { $item.modificationsEn } else { $item.modifications })
        $reqSuffix = Select-GuideText $lang '（核心必需）' ' (Required)'

        $sp = New-Object System.Windows.Controls.StackPanel
        $cb = New-Object System.Windows.Controls.CheckBox
        $cb.Content = $itemName + $(if ($item.required) { $reqSuffix } else { '' })
        $cb.Foreground = [Windows.Media.Brushes]::White
        $cb.FontWeight = 'SemiBold'
        $cb.FontSize = 13
        $cb.IsChecked = if ($item.required) { $true } elseif ($saved.ContainsKey($item.id)) { $saved[$item.id] } else { [bool]$item.defaultEnabled }
        if ($item.required) { $cb.IsEnabled = $false }
        $checks[$item.id] = $cb
        $sp.Children.Add($cb) | Out-Null

        $desc = New-Object System.Windows.Controls.TextBlock
        $desc.Text = $itemMods
        $desc.Foreground = [Windows.Media.Brushes]::LightGray
        $desc.FontSize = 11.5
        $desc.Margin = [Windows.Thickness]::new(20, 2, 0, 0)
        $desc.TextWrapping = 'Wrap'
        $sp.Children.Add($desc) | Out-Null

        $card.Child = $sp
        $listPanel.Children.Add($card) | Out-Null
    }
}

$disabledCats = Get-DisabledCollectionCategories
$catChecks = @{}
$filterCatRow = New-Object System.Windows.Controls.DockPanel
$filterCatRow.Margin = [Windows.Thickness]::new(0, 10, 0, 6)
$filterCatHeader = New-Object System.Windows.Controls.TextBlock
$filterCatHeader.Text = "▌ " + (Select-GuideText $lang "跳过部分收集（勾选的类别将在 HUD 中自动跳过，不影响已解锁主线）" "Skip Collection Categories (Checked items auto-skip in HUD)")
$filterCatHeader.FontSize = 15
$filterCatHeader.FontWeight = 'Bold'
$filterCatHeader.Foreground = [Windows.Media.Brushes]::LightSkyBlue
$filterCatRow.Children.Add($filterCatHeader) | Out-Null
$listPanel.Children.Add($filterCatRow) | Out-Null

$filterCard = New-Object System.Windows.Controls.Border
$filterCard.Background = [Windows.Media.BrushConverter]::new().ConvertFromString('#222D38')
$filterCard.BorderBrush = [Windows.Media.BrushConverter]::new().ConvertFromString('#3B4C5C')
$filterCard.BorderThickness = [Windows.Thickness]::new(1)
$filterCard.CornerRadius = [Windows.CornerRadius]::new(5)
$filterCard.Padding = [Windows.Thickness]::new(10, 8, 10, 8)
$filterCard.Margin = [Windows.Thickness]::new(0, 0, 0, 6)
$filterSp = New-Object System.Windows.Controls.StackPanel
foreach ($catInfo in $collectionCategories) {
    $fcb = New-Object System.Windows.Controls.CheckBox
    $fcb.Content = Select-GuideText $lang ("跳过：" + $catInfo.Zh) ("Skip: " + $catInfo.En)
    $fcb.Foreground = [Windows.Media.Brushes]::White
    $fcb.FontSize = 12.5
    $fcb.Margin = [Windows.Thickness]::new(0, 2, 0, 2)
    $fcb.IsChecked = $disabledCats.Contains($catInfo.Id)
    $catChecks[$catInfo.Id] = $fcb
    $filterSp.Children.Add($fcb) | Out-Null
}
$filterCard.Child = $filterSp
$listPanel.Children.Add($filterCard) | Out-Null

# 只读说明卡片：作者本地曾使用的其他 Mod（本程序不包含）
if ($manifest.PSObject.Properties['authorLocalModsNotice'] -and $manifest.authorLocalModsNotice) {
    $modNotice = $manifest.authorLocalModsNotice
    $noticeRow = New-Object System.Windows.Controls.DockPanel
    $noticeRow.Margin = [Windows.Thickness]::new(0, 10, 0, 6)
    $noticeHeader = New-Object System.Windows.Controls.TextBlock
    $noticeHeader.Text = "▌ " + (Select-GuideText $lang ([string]$modNotice.title) $(if ($modNotice.titleEn) { [string]$modNotice.titleEn } else { [string]$modNotice.title }))
    $noticeHeader.FontSize = 15
    $noticeHeader.FontWeight = 'Bold'
    $noticeHeader.Foreground = [Windows.Media.Brushes]::Khaki
    $noticeRow.Children.Add($noticeHeader) | Out-Null
    $listPanel.Children.Add($noticeRow) | Out-Null

    $noticeCard = New-Object System.Windows.Controls.Border
    $noticeCard.Background = [Windows.Media.BrushConverter]::new().ConvertFromString('#222A33')
    $noticeCard.BorderBrush = [Windows.Media.BrushConverter]::new().ConvertFromString('#5E5338')
    $noticeCard.BorderThickness = [Windows.Thickness]::new(1)
    $noticeCard.CornerRadius = [Windows.CornerRadius]::new(5)
    $noticeCard.Padding = [Windows.Thickness]::new(10, 8, 10, 8)
    $noticeCard.Margin = [Windows.Thickness]::new(0, 0, 0, 6)
    $noticeSp = New-Object System.Windows.Controls.StackPanel

    $noticeBody = New-Object System.Windows.Controls.TextBlock
    $noticeBody.Text = Select-GuideText $lang ([string]$modNotice.disclaimer) $(if ($modNotice.disclaimerEn) { [string]$modNotice.disclaimerEn } else { [string]$modNotice.disclaimer })
    $noticeBody.Foreground = [Windows.Media.Brushes]::LightGray
    $noticeBody.FontSize = 11.5
    $noticeBody.TextWrapping = 'Wrap'
    $noticeBody.Margin = [Windows.Thickness]::new(0, 0, 0, 6)
    $noticeSp.Children.Add($noticeBody) | Out-Null

    if ($modNotice.mods) {
        $modLines = foreach ($m in $modNotice.mods) {
            $mn = Select-GuideText $lang ([string]$m.name) $(if ($m.nameEn) { [string]$m.nameEn } else { [string]$m.name })
            $md = Select-GuideText $lang ([string]$m.note) $(if ($m.noteEn) { [string]$m.noteEn } else { [string]$m.note })
            "• $mn — $md"
        }
        $modsTb = New-Object System.Windows.Controls.TextBlock
        $modsTb.Text = ($modLines -join "`r`n")
        $modsTb.Foreground = [Windows.Media.Brushes]::LightSteelBlue
        $modsTb.FontSize = 11.5
        $modsTb.TextWrapping = 'Wrap'
        $noticeSp.Children.Add($modsTb) | Out-Null
    }
    $noticeCard.Child = $noticeSp
    $listPanel.Children.Add($noticeCard) | Out-Null
}

$plannerCheck = $checks['offline_nav_planner']
$ernavCheck = $checks['ernav_experimental']
$ernavCheck.ToolTip = Select-GuideText $lang "需同时启用离线寻路规划器。" "Requires Offline World Path Planner."
$ernavCheck.IsEnabled = [bool]$plannerCheck.IsChecked
$plannerCheck.Add_Checked({ $ernavCheck.IsEnabled = $true })
$plannerCheck.Add_Unchecked({ $ernavCheck.IsEnabled = $false })

function Apply-SelectionMap([hashtable]$targetMap) {
    foreach ($pass in @($false, $true)) {
        foreach ($item in $manifest.items) {
            $hasDep = ($item.id -eq 'ernav_experimental')
            if ($hasDep -ne $pass) { continue }
            if ($targetMap.ContainsKey($item.id)) {
                $checks[$item.id].IsChecked = if ($item.required) { $true } else { [bool]$targetMap[$item.id] }
            }
        }
    }
}

$btnDefaultPreset.Add_Click({
    Apply-SelectionMap (Get-DefaultCoreSelection)
    $statusTb.Text = Select-GuideText $lang "已恢复默认推荐配置，请点击「保存配置并生成离线方案」生效。" "Restored recommended defaults. Click Save to apply."
})

$btnCache.Add_Click({
    try {
        $out = & (Join-Path $root 'Clear-Cache.ps1') | Out-String
        $statusTb.Text = $out.Trim()
    } catch {
        $statusTb.Text = (Select-GuideText $lang "清理缓存失败：" "Clear cache failed: ") + $_.Exception.Message
    }
})

$btnSave.Add_Click({
    try {
        $sel = @{}
        foreach ($item in $manifest.items) {
            $sel[$item.id] = [bool]$checks[$item.id].IsChecked
        }
        Save-Selection $sel
        $disabledSel = @($collectionCategories | Where-Object { [bool]$catChecks[$_.Id].IsChecked } | ForEach-Object { $_.Id })
        Save-DisabledCollectionCategories $disabledSel
        $statusTb.Text = Select-GuideText $lang "已保存 user-config.json 与收集过滤，并生成离线 Profile：$me3OutPath" "Saved user-config.json, collection filter, and offline profile: $me3OutPath"
    } catch {
        $statusTb.Text = (Select-GuideText $lang "保存失败：" "Save failed: ") + $_.Exception.Message
    }
})

$win.ShowDialog() | Out-Null
