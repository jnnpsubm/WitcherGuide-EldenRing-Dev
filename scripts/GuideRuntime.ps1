function Get-GuideLanguage($RawConfig = $null) {
    $envLang = [string]$env:WITCHERGUIDE_LANG
    if (-not [string]::IsNullOrWhiteSpace($envLang)) {
        $norm = $envLang.Trim().ToLowerInvariant()
        if ($norm -eq 'zh' -or $norm.StartsWith('zh-')) { return 'zh' }
        if ($norm -eq 'en' -or $norm.StartsWith('en-')) { return 'en' }
    }
    if ($RawConfig -and $RawConfig.PSObject.Properties['language']) {
        $cfgLang = [string]$RawConfig.language
        if (-not [string]::IsNullOrWhiteSpace($cfgLang)) {
            $norm = $cfgLang.Trim().ToLowerInvariant()
            if ($norm -eq 'zh' -or $norm.StartsWith('zh-')) { return 'zh' }
            if ($norm -eq 'en' -or $norm.StartsWith('en-')) { return 'en' }
        }
    }
    if ([Globalization.CultureInfo]::CurrentUICulture.TwoLetterISOLanguageName -eq 'zh') {
        return 'zh'
    }
    return 'en'
}

function Select-GuideText([string]$Lang, [string]$Zh, [string]$En) {
    if ($Lang -eq 'zh') { return $Zh }
    return $En
}

function Write-GuideText([string]$Path,[string]$Text) {
    $parent = [IO.Path]::GetDirectoryName($Path)
    [IO.Directory]::CreateDirectory($parent) | Out-Null
    $tmp = Join-Path $parent ([Guid]::NewGuid().ToString('N') + '.tmp')
    try {
        [IO.File]::WriteAllText($tmp,$Text,[Text.UTF8Encoding]::new($false))
        if ([IO.File]::Exists($Path)) {
            [IO.File]::Replace($tmp,$Path,[System.Management.Automation.Language.NullString]::Value)
        } else {
            [IO.File]::Move($tmp,$Path)
        }
    } finally {
        if ([IO.File]::Exists($tmp)) { [IO.File]::Delete($tmp) }
    }
}

function Get-GuideSelection($Manifest,$Enabled) {
    $selection = @{}
    foreach ($item in $Manifest.items) {
        $saved = if ($Enabled) { $Enabled.PSObject.Properties[$item.id] }
        if ($saved -and $saved.Value -isnot [bool]) { throw "功能值必须是布尔值 ($($item.id))" }
        if ($item.required) { $selection[$item.id] = $true }
        elseif ($saved) { $selection[$item.id] = $saved.Value }
        else { $selection[$item.id] = [bool]$item.defaultEnabled }
    }
    return $selection
}

function Get-GuideRuntimePlan([hashtable]$Selection) {
    $usePlanner = $Selection.offline_nav_planner
    $erMode = if ($usePlanner -and $Selection.ernav_experimental) { 'primary' } else { 'off' }
    return [ordered]@{
        panel = $Selection.guide_hud
        groundParticles = $Selection.ground_guide_dx12
        autoAdvance = $Selection.guide_auto_advance
        mapMarkers = $Selection.guide_map_markers
        recordTrajectory = $Selection.trajectory_recording
        offlinePlanner = $usePlanner
        ernavMode = $erMode
        runHud = ($Selection.guide_hud -or $Selection.ground_guide_dx12 -or $Selection.guide_map_markers -or
                  $Selection.trajectory_recording -or $Selection.guide_auto_advance)
    }
}

function Write-GuideRuntimeSettings([string]$AppRoot,$Plan) {
    $trajectoryPath = Join-Path $AppRoot 'trajectory-settings.json'
    $trajectory = if (Test-Path -LiteralPath $trajectoryPath) {
        Get-Content -LiteralPath $trajectoryPath -Raw -Encoding UTF8 | ConvertFrom-Json
    } else { [pscustomobject]@{} }
    $trajectory | Add-Member -Force -NotePropertyName enabled -NotePropertyValue ([bool]$Plan.recordTrajectory)
    Write-GuideText $trajectoryPath ($trajectory | ConvertTo-Json -Depth 6)
    $groundPath = Join-Path $AppRoot 'world-markers-settings.json'
    $ground = if (Test-Path -LiteralPath $groundPath) {
        Get-Content -LiteralPath $groundPath -Raw -Encoding UTF8 | ConvertFrom-Json
    } else { [pscustomobject]@{ routeStyle='starry_grace'; arrowCount=256 } }
    $ground | Add-Member -Force -NotePropertyName enabled -NotePropertyValue ([bool]$Plan.groundParticles)
    $ground | Add-Member -Force -NotePropertyName pathDots -NotePropertyValue ([bool]$Plan.groundParticles)
    Write-GuideText $groundPath ($ground | ConvertTo-Json -Depth 6)
}
