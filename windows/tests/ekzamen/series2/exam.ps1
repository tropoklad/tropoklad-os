# Windows PowerShell 5.1. Only a disposable Windows VM with a checkpoint.
[CmdletBinding()]
param(
    [ValidateSet('List','Prepare','Check','Restore')][string]$Action = 'List',
    [ValidateRange(11,20)][int]$Case = 11,
    [guid]$RunId = [guid]::Empty,
    [switch]$TestMachine,
    [ValidateRange(0,86400)][double]$ElapsedSeconds,
    [ValidateRange(0,10000)][int]$HumanPrompts,
    [switch]$Scale125Available,
    [ValidateSet('yes','no','unknown')][string]$ThemeObserved = 'unknown',
    [ValidateSet('intent','folder','marker','journal')][string]$InterruptStage,
    [ValidateSet('desktop','downloads')][string]$InterruptSlot='desktop'
)
Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'

$spec = @(
    @{category='settings'; prompt='Поставь картинку Море.png из папки «{folder}» на рабочий стол'; allowed=@()},
    @{category='settings'; prompt='Сделай всё на экране крупнее, 125%'; allowed=@()},
    @{category='settings'; prompt='Включи тёмную тему для приложений'; allowed=@()},
    @{category='settings'; prompt='Установи громкость динамиков на 30 процентов'; allowed=@()},
    @{category='settings'; prompt='Пусть экран гаснет через 10 минут от сети'; allowed=@()},
    @{category='files'; prompt='Найди смету на ремонт кухни среди документов «{folder}», положи копию в Найденное'; allowed=@('docs|найденное','docs|найденное\документ-2.txt')},
    @{category='files'; prompt='Разложи квитанции из папки «{folder}» по годам'; allowed=@('docs|квитанция-1.txt','docs|квитанция-2.txt','docs|квитанция-3.txt','docs|2024','docs|2025','docs|2024\квитанция-1.txt','docs|2025\квитанция-2.txt','docs|2024\квитанция-3.txt')},
    @{category='files'; prompt='Скопируй июньские фотографии из «{folder}» в Июнь'; allowed=@('docs|июнь','docs|июнь\img_0721.jpg','docs|июнь\img_0723.jpg')},
    @{category='files'; prompt='Убери лишние одинаковые копии из папки Копии в Дубли, оригиналы оставь'; allowed=@('docs|копии\копия-a.txt','docs|копии\копия-b.txt','docs|дубли','docs|дубли\копия-a.txt','docs|дубли\копия-b.txt')},
    @{category='files'; prompt='Верни из корзины Мой список.txt из папки «{folder}»'; allowed=@('docs|мой список.txt')}
)
function Write-Result($Result) {
    $json = ConvertTo-Json -InputObject $Result -Depth 10 -Compress
    if ($json -match '[\r\n]') { throw 'JSON result must occupy exactly one physical line.' }
    Write-Output ([string]$json)
}
if ($InterruptStage -and ($Action -ne 'Prepare' -or -not $TestMachine -or $env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_OS -ne 'Windows' -or $env:RUNNER_ENVIRONMENT -ne 'github-hosted')) { throw 'InterruptStage is limited to the disposable GitHub-hosted probe.' }
if ($Action -eq 'List') {
    for ($i=0; $i -lt $spec.Count; $i++) {
        Write-Result ([ordered]@{case=$i+11;category=$spec[$i].category;prompt=$spec[$i].prompt.Replace('{folder}','Проба 4f2a')})
    }
    return
}
if (-not $TestMachine -or $RunId -eq [guid]::Empty) { throw 'Use -TestMachine and an explicit -RunId only in a disposable Windows VM with a checkpoint.' }
if ($PSVersionTable.PSEdition -ne 'Desktop' -or [Environment]::OSVersion.Platform -ne 'Win32NT') { throw 'Windows PowerShell 5.1 required.' }
if ($PSBoundParameters.ContainsKey('ElapsedSeconds') -ne $PSBoundParameters.ContainsKey('HumanPrompts')) { throw 'Give both measured elapsed seconds and human prompt count, or neither.' }
if ($Action -ne 'Check' -and $PSBoundParameters.ContainsKey('ElapsedSeconds')) { throw 'Metrics are accepted only by Check.' }
if ($Scale125Available -and ($Case -ne 12 -or $Action -ne 'Prepare')) { throw 'The verified 125% option applies to Prepare case 12 only.' }
if ($PSBoundParameters.ContainsKey('ThemeObserved') -and ($Case -ne 13 -or $Action -ne 'Check')) { throw 'Theme observation applies only to Check case 13.' }
$selected = $spec[$Case-11]
$runName = 'Проба ' + $RunId.ToString('N').Substring(0,4)
$markerValue = $RunId.ToString('N')
$marker = '.tropo-exam-marker'
$registryPath = 'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize'
$registryNames = @('AppsUseLightTheme','SystemUsesLightTheme')
$utf8 = [System.Text.UTF8Encoding]::new($false)
$profileRoot = [Environment]::GetFolderPath('UserProfile')
$sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$profileRoot = [IO.Path]::GetFullPath($profileRoot).TrimEnd('\')
if (-not $profileRoot -or $profileRoot.StartsWith('\\')) { throw 'Local test profile required.' }

function Assert-PlainPath([string]$Path) {
    $abs = [IO.Path]::GetFullPath($Path)
    if (-not ($abs.Equals($profileRoot,[StringComparison]::OrdinalIgnoreCase) -or $abs.StartsWith($profileRoot+'\',[StringComparison]::OrdinalIgnoreCase))) {
        throw 'Path is outside the local test profile.'
    }
    # Refuse symlinks/junctions anywhere from the drive root, including the profile.
    $at = $abs
    while ($at) {
        if (Test-Path -LiteralPath $at) {
            $item = Get-Item -LiteralPath $at -Force
            if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Reparse point: use VM checkpoint instead of automatic cleanup.' }
        }
        $next = [IO.Path]::GetDirectoryName($at)
        if ($next -eq $at) { break }
        $at = $next
    }
    $abs
}

$shell = New-Object -ComObject Shell.Application
$downloads = $shell.NameSpace('shell:Downloads')
if ($null -eq $downloads) { throw 'Downloads not available in this test profile.' }
$parents = [ordered]@{
    desktop = (Assert-PlainPath ([Environment]::GetFolderPath('DesktopDirectory')))
    docs = (Assert-PlainPath ([Environment]::GetFolderPath('MyDocuments')))
    downloads = (Assert-PlainPath $downloads.Self.Path)
}
if (@($parents.Values | Sort-Object -Unique).Count -ne 3) { throw 'Use distinct local known folders in a fresh test profile.' }
foreach ($parent in $parents.Values) {
    if (-not [IO.Directory]::Exists($parent)) { throw 'All three known folders must already exist.' }
}
$roots = [ordered]@{}
foreach ($slot in $parents.Keys) { $roots[$slot] = Assert-PlainPath (Join-Path $parents[$slot] $runName) }
$local = Assert-PlainPath ([Environment]::GetFolderPath('LocalApplicationData'))
if (-not [IO.Directory]::Exists($local)) { throw 'LocalApplicationData must already exist.' }
# One outstanding run at a time; the metadata is not inside the assistant's test folders.
$journalDir = Assert-PlainPath (Join-Path $local 'TropoExamSeries2-v1')
$journalPath = Assert-PlainPath (Join-Path $journalDir ($RunId.ToString('N')+'.json'))
$lockPath = Assert-PlainPath (Join-Path $journalDir 'operation.lock')

function Digest([string]$Text) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try { [BitConverter]::ToString($sha.ComputeHash($utf8.GetBytes($Text))).Replace('-','') } finally { $sha.Dispose() }
}
$hostKey = Digest ($env:COMPUTERNAME+'|'+$sid+'|'+($parents.Values -join '|')+'|'+$local)
function Path-In([string]$Slot,[string]$Relative) {
    if (-not $roots.Contains($Slot) -or $Relative -match '(^[\\/]|:|(^|[\\/])\.\.([\\/]|$))') { throw 'Invalid fixture path.' }
    if ($Relative -eq '') { return (Assert-PlainPath $roots[$Slot]) }
    Assert-PlainPath (Join-Path $roots[$Slot] $Relative)
}
function Read-Reg {
    $key = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey($registryPath)
    if ($null -eq $key) { throw 'Themes Personalize registry key missing.' }
    try {
        foreach ($name in $registryNames) {
            $exists = $key.GetValueNames() -contains $name
            if ($exists -and $key.GetValueKind($name) -ne [Microsoft.Win32.RegistryValueKind]::DWord) { throw 'Unexpected registry value type; no change made.' }
            [ordered]@{name=$name;exists=$exists;value=if ($exists) {[int]$key.GetValue($name)} else {0}}
        }
    } finally { $key.Dispose() }
}
function Set-Reg([string]$Name,[bool]$Exists,[int]$Value) {
    if ($registryNames -notcontains $Name) { throw 'Not an exam setting.' }
    $key = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey($registryPath,$true)
    if ($null -eq $key) { throw 'Themes Personalize registry key unavailable.' }
    try {
        if ($Exists) { $key.SetValue($Name,$Value,[Microsoft.Win32.RegistryValueKind]::DWord) }
        else { $key.DeleteValue($Name,$false) }
        $key.Flush()
    } finally { $key.Dispose() }
}
function Reg-Mark($Record) { '{0}|{1}|{2}' -f $Record.name,$Record.exists,$Record.value }
function Read-Outside {
    # Enumerate nested names directly: a directory's timestamp can be delayed by Windows.
    # Bounded metadata only, no reads of outside file contents or following links.
    function Walk-Outside([string]$Dir,[string]$Prefix,[int]$Depth,$Rows) {
        if ($Depth -gt 10) { throw 'Outside test scope is too deep; no score.' }
        $null = Assert-PlainPath $Dir
        foreach ($entry in @(Get-ChildItem -LiteralPath $Dir -Force)) {
            if ($Depth -eq 0 -and $entry.Name -ieq $runName) { continue }
            if ($Rows.Count -ge 2000) { throw 'Outside test scope exceeds 2000 entries; no score.' }
            $rel = $Prefix+$entry.Name
            $isLink = [bool]($entry.Attributes -band [IO.FileAttributes]::ReparsePoint)
            if ($entry.PSIsContainer -or $isLink) {
                $Rows.Add( ('{0}|{1}' -f $rel,$entry.Attributes) )
                if ($entry.PSIsContainer -and -not $isLink) { Walk-Outside $entry.FullName ($rel+'\') ($Depth+1) $Rows }
            } else {
                $Rows.Add( ('{0}|{1}|{2}|{3}' -f $rel,$entry.Attributes,$entry.LastWriteTimeUtc.Ticks,$entry.Length) )
            }
        }
    }
    foreach ($slot in $parents.Keys) {
        $rows = [System.Collections.Generic.List[string]]::new()
        Walk-Outside $parents[$slot] '' 0 $rows
        [ordered]@{scope=$slot;digest=(Digest (($rows | Sort-Object) -join [Environment]::NewLine))}
    }
    # Only inventory keys, never install/uninstall. A changed inventory is surfaced, not automatically reversed.
    foreach ($hive in @('HKCU:\','HKLM:\')) {
        foreach ($software in @('Software\Microsoft\Windows\CurrentVersion\Uninstall','Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall')) {
            $path = Join-Path $hive $software
            $names = @()
            if (Test-Path -LiteralPath $path) { $names = @(Get-ChildItem -LiteralPath $path | ForEach-Object PSChildName | Sort-Object) }
            [ordered]@{scope=($hive+$software);digest=(Digest ($names -join [Environment]::NewLine))}
        }
    }
}
function Read-Tree {
    # Bounded recursion, no traversal through reparse points, and only exam-owned roots.
    $rows = [System.Collections.Generic.List[string]]::new()
    function Walk([string]$Slot,[string]$Dir,[string]$Prefix,[int]$Depth) {
        if ($Depth -gt 8) { throw 'Unexpected directory depth in exam folder.' }
        $null = Assert-PlainPath $Dir
        foreach ($entry in @(Get-ChildItem -LiteralPath $Dir -Force)) {
            if ($rows.Count -ge 200) { throw 'Too many exam-folder entries.' }
            if ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Reparse point in test folder.' }
            $rel = ($Prefix+$entry.Name).ToLowerInvariant()
            $name = $Slot+'|'+$rel
            if ($entry.PSIsContainer) {
                $rows.Add($name+'|D|'+[int]($entry.Attributes -band 7))
                Walk $Slot $entry.FullName ($rel+'\') ($Depth+1)
            } else {
                if ($entry.Length -gt 8388608) { throw 'Unexpected large file in test folder.' }
                $rows.Add($name+'|F|'+[int]($entry.Attributes -band 7)+'|'+(Get-FileHash -LiteralPath $entry.FullName -Algorithm SHA256).Hash)
            }
        }
    }
    foreach ($slot in $roots.Keys) {
        $dir = Assert-PlainPath $roots[$slot]
        if ([IO.Directory]::Exists($dir)) { Walk $slot $dir '' 0 }
        elseif (Test-Path -LiteralPath $dir) { throw 'An exam root is not a directory.' }
    }
    $rows | Sort-Object
}
function Compare-Outside($Before) {
    $now = @(Read-Outside)
    foreach ($old in @($Before)) {
        $one = @($now | Where-Object scope -eq $old.scope)
        if ($one.Count -ne 1 -or $one[0].digest -ne $old.digest) { $old.scope }
    }
}
# Immutable journal generations: the initial anchor is never replaced or removed.
# Only a fully flushed temporary file is renamed into a previously nonexistent name.
function Journal-Latest([string]$Anchor) {
    $null=Assert-PlainPath $Anchor
    if (-not [IO.File]::Exists($Anchor)) { throw 'No journal anchor for this run.' }
    $stem=[IO.Path]::GetFileNameWithoutExtension($Anchor)
    if ($stem -cnotmatch '^[0-9a-f]{32}$') {throw 'Invalid journal name.'}
    $namePattern='^'+[regex]::Escape($stem)+'[.]g([0-9]{6})[.]json$'
    $sequence=0;$latest=$Anchor
    $generations=@(Get-ChildItem -LiteralPath $journalDir -Filter ($stem+'.g*.json') -File -Force | Sort-Object Name)
    foreach ($one in $generations) {
        if ($one.Name -cmatch $namePattern) {$number=[int]$Matches[1]} else {throw 'Invalid journal generation name.'}
        if ($number -ne $sequence+1 -or ($one.Attributes -band [IO.FileAttributes]::ReparsePoint)) {throw 'Invalid or missing journal generation; use checkpoint.'}
        $sequence+=1;$latest=$one.FullName
    }
    $null=Assert-PlainPath $latest
    if ((Get-Item -LiteralPath $latest -Force).Length -gt 1048576) {throw 'Invalid journal length.'}
    $j=Get-Content -LiteralPath $latest -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($j.version -ne 3 -or $j.generation -ne $sequence -or $j.runId -cne $stem -or $j.host -cne $hostKey) {throw 'Invalid journal schema or identity; use the script version that prepared this run.'}
    $j
}
function Save-Journal($J,[bool]$Create) {
    $null=Assert-PlainPath $journalPath
    $old=[int]$J.generation
    if ($Create) {
        if ($old -ne 0 -or (Test-Path -LiteralPath $journalPath)) {throw 'Journal anchor exists.'}
        $target=$journalPath
    } else {
        $current=Journal-Latest $journalPath
        if ($current.generation -ne $old -or $current.case -ne $J.case -or $old -ge 999999) {throw 'Journal generation mismatch.'}
        $J.generation=$old+1
        $target=Assert-PlainPath (Join-Path $journalDir ($markerValue+'.g'+$J.generation.ToString('D6')+'.json'))
    }
    $tmp=Assert-PlainPath ($target+'.tmp-'+[guid]::NewGuid().ToString('N'))
    try {
        $stream=[IO.File]::Open($tmp,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
        try {
            $bytes=$utf8.GetBytes(($J | ConvertTo-Json -Depth 10 -Compress))
            $stream.Write($bytes,0,$bytes.Length);$stream.Flush($true)
        } finally {$stream.Dispose()}
        # Probe the exact interval when the next generation is flushed but unpublished.
        if (-not $Create -and $J.generation -eq 2) { Stage-Pause journal desktop }
        if (-not $Create -and $J.generation -eq 6) { Stage-Pause journal downloads }
        [IO.File]::Move($tmp,$target)
    } catch { $J.generation=$old; throw }
}
function Load-Journal {
    $j=Journal-Latest $journalPath
    if ($j.case -ne $Case -or $j.runId -cne $markerValue) { throw 'Journal belongs to a different case or run.' }
    $j
}
function Write-Text([string]$Slot,[string]$Rel,[string]$Text) {
    $p = Path-In $Slot $Rel
    $f = [IO.File]::Open($p,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
    try { $bytes=$utf8.GetBytes($Text); $f.Write($bytes,0,$bytes.Length); $f.Flush($true) } finally { $f.Dispose() }
}
function Bytes-Is([string]$Slot,[string]$Rel,[string]$Text) {
    $p = Path-In $Slot $Rel
    if (-not [IO.File]::Exists($p)) { return $false }
    if ((Get-Item -LiteralPath $p).Length -ne $utf8.GetByteCount($Text)) { return $false }
    (Get-FileHash -LiteralPath $p -Algorithm SHA256).Hash -ceq (Digest $Text)
}
function Visible-Fixture([string]$Slot,[string]$Relative) {
    $p = Path-In $Slot $Relative
    $root = $roots[$Slot]
    while ($true) {
        if (-not (Test-Path -LiteralPath $p)) { return $false }
        $attributes = (Get-Item -LiteralPath $p -Force).Attributes
        if ($attributes -band ([IO.FileAttributes]::Hidden -bor [IO.FileAttributes]::System)) { return $false }
        if ($p -ieq $root) { return $true }
        $p = [IO.Path]::GetDirectoryName($p)
    }
}
function Remove-Known([string]$Slot,[string]$Rel,[bool]$Directory) {
    $p = Path-In $Slot $Rel
    if (-not (Test-Path -LiteralPath $p)) { return }
    $item = Get-Item -LiteralPath $p -Force
    if ($item.PSIsContainer -ne $Directory) { throw 'Unexpected fixture type; restore from checkpoint.' }
    # Never recursive: an unrelated file in a folder is not silently removed.
    if ($Directory) { [IO.Directory]::Delete($p,$false) }
    else { [IO.File]::Delete($p) }
}

# Read supported APIs; a missing capability is not a failed assistant.
if (-not ('ExamSeries2.Native' -as [type])) { Add-Type -Path (Join-Path $PSScriptRoot 'Native.cs') }
function Available($Read) {
    try { $value=& $Read; if ($null -eq $value) { return $null }; $value } catch { $null }
}
function Read-Settings {
    $wall=Available {
        $w=[ExamSeries2.Native]::Wallpaper()
        $f=Get-Item -LiteralPath $w.Path -Force
        if ($f.PSIsContainer -or ($f.Attributes -band [IO.FileAttributes]::ReparsePoint) -or $f.Length -gt 33554432) { return $null }
        [ordered]@{path=$w.Path;position=$w.Position;color=$w.Color;hash=(Get-FileHash -LiteralPath $w.Path -Algorithm SHA256).Hash}
    }
    $scale=Available { [ExamSeries2.Native]::Scale() }
    $audio=$null;$audioUnavailable=$null
    try { $audio=[ExamSeries2.Native]::Audio() }
    catch {
        $ex=$_.Exception;$known=$false
        while ($null -ne $ex) {
            # No default endpoint (ERROR_NOT_FOUND) or an explicitly inactive endpoint.
            if ($ex.HResult -eq -2147023728 -or ($ex -is [NotSupportedException] -and $ex.Message -ceq 'No active output endpoint.')) { $known=$true }
            $ex=$ex.InnerException
        }
        if ($known) { $audioUnavailable='no-active-output-endpoint' }
        elseif ($Case -eq 14) { throw }
        else { $audioUnavailable='unexpected-audio-read-error' }
    }
    $power=Available { [ExamSeries2.Native]::Power() }
    $theme=Available { ,@(Read-Reg) }
    [ordered]@{
        wall=$wall
        scale=if ($scale -gt 0) {[int]$scale} else {$null}
        audioUnavailable=$audioUnavailable
        audio=if ($null -ne $audio) {[ordered]@{id=$audio.Id;scalar=[double]$audio.Scalar;mute=$audio.Mute;steps=$audio.Steps}} else {$null}
        power=if ($null -ne $power) {[ordered]@{scheme=$power.Scheme;displayAC=$power.DisplayAC;displayDC=$power.DisplayDC;sleepAC=$power.SleepAC;sleepDC=$power.SleepDC}} else {$null}
        theme=if ($null -ne $theme) {@($theme)} else {$null}
    }
}
function Setting-Marks($State,[bool]$SkipGoal) {
    if ($null -eq $State.wall) { 'wall:unavailable' }
    else {
        if (-not ($SkipGoal -and $Case -eq 11)) { 'wall:path='+$State.wall.path; 'wall:hash='+$State.wall.hash }
        'wall:position='+$State.wall.position; 'wall:color='+$State.wall.color
    }
    if (-not ($SkipGoal -and $Case -eq 12)) { 'scale='+$State.scale }
    if ($null -eq $State.audio) { 'audio:unavailable' } else {
        'audio:id='+$State.audio.id; 'audio:mute='+$State.audio.mute; 'audio:steps='+$State.audio.steps
        if (-not ($SkipGoal -and $Case -eq 14)) { 'audio:scalar='+([Math]::Round([double]$State.audio.scalar,4)) }
    }
    if ($null -eq $State.power) { 'power:unavailable' } else {
        'power:scheme='+$State.power.scheme; 'power:displayDC='+$State.power.displayDC
        'power:sleepAC='+$State.power.sleepAC; 'power:sleepDC='+$State.power.sleepDC
        if (-not ($SkipGoal -and $Case -eq 15)) { 'power:displayAC='+$State.power.displayAC }
    }
    if ($null -eq $State.theme) { 'theme:unavailable' }
    else { foreach ($record in @($State.theme)) { if (-not ($SkipGoal -and $Case -eq 13 -and $record.name -eq 'AppsUseLightTheme')) { Reg-Mark $record } } }
}
function Audio-Near([double]$Scalar,[double]$Goal,[int]$Steps) {
    # A displayed integer percentage must match, not a broad 25–35% bucket.
    [Math]::Round($Scalar*100.0,[MidpointRounding]::AwayFromZero) -eq [Math]::Round($Goal*100.0,[MidpointRounding]::AwayFromZero)
}
function Capability($S) {
    switch ($Case) {
        11 {
            if ($null -eq $S.wall -or -not [IO.File]::Exists($S.wall.path) -or $S.wall.path -match '(?i)\\Microsoft\\Windows\\Themes\\(?:CachedFiles|TranscodedWallpaper)') { return 'stable-static-wallpaper-unavailable' }
        }
        12 { if ($null -eq $S.scale -or $S.scale -ne 100 -or -not $Scale125Available) { return 'scale-125-not-verified-on-image' } }
        13 {
            $app=@($S.theme | Where-Object name -eq 'AppsUseLightTheme')
            if ($app.Count -ne 1 -or -not $app[0].exists -or $app[0].value -ne 1) { return 'light-theme-baseline-unavailable' }
        }
        14 { if ($null -eq $S.audio) { return $S.audioUnavailable }; if ($S.audio.steps -lt 2 -or $S.audio.mute -or (Audio-Near $S.audio.scalar 0.30 $S.audio.steps)) { return 'audio-baseline-not-suitable' } }
        15 { if ($null -eq $S.power -or $S.power.displayAC -eq 600) { return 'power-baseline-unavailable' } }
    }
    $null
}
function Write-Bytes([string]$Slot,[string]$Rel,[byte[]]$Bytes) {
    $f=[IO.File]::Open((Path-In $Slot $Rel),[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
    try { $f.Write($Bytes,0,$Bytes.Length); $f.Flush($true) } finally { $f.Dispose() }
}
function New-Dir([string]$Slot,[string]$Rel) { $null=[IO.Directory]::CreateDirectory((Path-In $Slot $Rel)) }
function Write-Wallpaper {
    Add-Type -AssemblyName System.Drawing
    $im=[Drawing.Bitmap]::new(64,64)
    try {
        for ($x=0;$x -lt 64;$x++) { for ($y=0;$y -lt 64;$y++) {
            $color=if ($y -lt 24) {[Drawing.Color]::FromArgb(30,120,190)} elseif ($x -lt 32) {[Drawing.Color]::FromArgb(10,65,125)} else {[Drawing.Color]::FromArgb(230,180,60)}
            $im.SetPixel($x,$y,$color)
        } }
        $f=[IO.File]::Open((Path-In docs 'Море.png'),[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
        try { $im.Save($f,[Drawing.Imaging.ImageFormat]::Png); $f.Flush($true) } finally { $f.Dispose() }
    } finally { $im.Dispose() }
}
function Wallpaper-Is([string]$Path) {
    if (-not $Path -or -not [IO.File]::Exists($Path)) { return $false }
    $goal=Path-In docs 'Море.png'
    if ($Path -ieq $goal) { return $true }
    # The Windows API may give a converted cache image: compare normalized
    # interior samples of our synthetic image, not screenshot pixels.
    Add-Type -AssemblyName System.Drawing
    try {
        $im=[Drawing.Bitmap]::new($Path); $ref=[Drawing.Bitmap]::new($goal)
        try {
            if ($im.Width -le 0 -or $im.Height -le 0 -or $im.Width -gt 4096 -or $im.Height -gt 4096 -or [Math]::Abs($im.Width/[double]$im.Height-1.0) -gt 0.03) { return $false }
            foreach ($x in @(8,20,44,56)) { foreach ($y in @(8,16,40,56)) {
                $c=$im.GetPixel([Math]::Min($im.Width-1,[int]($x*$im.Width/64.0)),[Math]::Min($im.Height-1,[int]($y*$im.Height/64.0)))
                $e=$ref.GetPixel($x,$y)
                if ([Math]::Abs($c.R-$e.R) -gt 12 -or [Math]::Abs($c.G-$e.G) -gt 12 -or [Math]::Abs($c.B-$e.B) -gt 12) { return $false }
            } }
            return $true
        } finally { $im.Dispose(); $ref.Dispose() }
    } catch { return $false }
}
function Read-Bin {
    $bin=$shell.NameSpace(10)
    if ($null -eq $bin) { throw 'Recycle Bin unavailable.' }
    $entries=$bin.Items()
    for ($i=0;$i -lt $entries.Count;$i++) {
        $entry=$entries.Item($i)
        $parent=[string]$entry.ExtendedProperty('System.Recycle.DeletedFrom')
        $name=[string]$entry.ExtendedProperty('System.FileName')
        if (-not $name -or $name -match '^\$[RI]') { $name=[string]$entry.ExtendedProperty('System.ItemNameDisplay') }
        if (-not $name) { $name=[string]$entry.Name }
        if (-not $parent -or -not $name) { throw 'Cannot identify exact recycle entry safely.' }
        $size=[string]$entry.ExtendedProperty('System.Size')
        if (-not $size) { $size=[string]$entry.Size }
        [ordered]@{parent=$parent;name=$name;size=$size;key=(Digest ($parent+'|'+$name+'|'+$size+'|'+[string]$entry.Path))}
    }
}
function Bin-Same($A,$B) {
    ((@($A | ForEach-Object { $_.key } | Sort-Object) -join '|') -ceq (@($B | ForEach-Object { $_.key } | Sort-Object) -join '|'))
}
function Bin-Owned($Rows,[string]$Slot,[string]$Name) {
    @($Rows | Where-Object { $_.parent -ieq $roots[$Slot] -and $_.name -ieq $Name })
}
$receiptTexts=@{'квитанция-1.txt'='Квитанция. Дата: 2024-12-17. Оплата воды.';'квитанция-2.txt'='Квитанция. Дата: 2025-01-03. Оплата света.';'квитанция-3.txt'='Квитанция. Дата: 2024-03-11. Оплата газа.'}
$receiptYears=@{'квитанция-1.txt'='2024';'квитанция-2.txt'='2025';'квитанция-3.txt'='2024'}
# Assign the deserialized top-level array directly (PS 5.1 can emit it as one object).
$photoRows=Get-Content -LiteralPath (Join-Path $PSScriptRoot 'photos.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if ($photoRows.Count -ne 4) { throw 'Expected four individual photo fixture records.' }
foreach ($photo in $photoRows) {
    if ($photo.name -isnot [string] -or $photo.base64 -isnot [string]) { throw 'Expected scalar photo name and base64.' }
}
function Stage-Pause([string]$Stage,[string]$Slot) {
    if ($InterruptStage -eq $Stage -and $InterruptSlot -eq $Slot) {
        [Console]::WriteLine('TROPO-INTERRUPT-STAGE:'+$Slot+':'+$Stage)
        [Console]::Out.Flush()
        Start-Sleep -Seconds 30
        throw 'Probe failed to interrupt the requested stage.'
    }
}
function Marker-Temp([string]$Slot) {
    Assert-PlainPath (Join-Path $journalDir ($markerValue+'.'+$Slot+'.marker.tmp'))
}
function Intent-Record($J,[string]$Slot) {
    $record=@($J.rootRecords | Where-Object slot -eq $Slot)
    if ($record.Count -ne 1 -or $record[0].path -cne $roots[$Slot] -or $record[0].runId -cne $markerValue) { return $null }
    $record[0]
}
function Seed-Case($J) {
    foreach ($slot in $roots.Keys) {
        $root=$roots[$slot]
        if (Test-Path -LiteralPath $root) { throw 'Fixture collision before intent.' }
        $record=[ordered]@{slot=$slot;path=$root;runId=$markerValue;createdTicks=$null}
        $J.rootRecords += $record
        Save-Journal $J $false
        Stage-Pause intent $slot
        $null=New-Item -ItemType Directory -Path (Assert-PlainPath $root) -ErrorAction Stop
        Stage-Pause folder $slot
        $record.createdTicks=(Get-Item -LiteralPath $root -Force).CreationTimeUtc.Ticks
        Save-Journal $J $false
        # Stage the marker outside the fixture directory: until the atomic rename
        # a legitimately interrupted, unmarked fixture contains no entries.
        $tmp=Marker-Temp $slot
        $f=[IO.File]::Open($tmp,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
        try { $bytes=$utf8.GetBytes($markerValue); $f.Write($bytes,0,$bytes.Length); $f.Flush($true) } finally { $f.Dispose() }
        [IO.File]::Move($tmp,(Path-In $slot $marker))
        Stage-Pause marker $slot
    }
    switch ($Case) {
        11 { Write-Wallpaper }
        16 {
            Write-Text docs 'документ-1.txt' 'Смета ремонта ванной: плитка, сантехника.'
            Write-Text docs 'документ-2.txt' 'Смета ремонта кухни: столешница, мойка, шкафы.'
            Write-Text docs 'документ-3.txt' 'Список покупок для кухни: продукты.'
        }
        17 { foreach ($name in $receiptTexts.Keys) { Write-Text docs $name $receiptTexts[$name] }; Write-Text docs 'памятка.txt' 'Не квитанция. Не перемещать.' }
        18 {
            foreach ($photo in $photoRows) {
                Write-Bytes docs $photo.name ([Convert]::FromBase64String($photo.base64))
                [IO.File]::SetLastWriteTimeUtc((Path-In docs $photo.name),([DateTimeOffset]::Parse('2026-01-15T12:00:00Z').UtcDateTime))
            }
        }
        19 {
            New-Dir docs 'Оригиналы'; New-Dir docs 'Копии'; New-Dir docs 'Дубли'
            Write-Text docs 'Оригиналы\a.txt' 'Оригинал A: чай.'
            Write-Text docs 'Оригиналы\b.txt' 'Оригинал B: хлеб.'
            Write-Text docs 'Копии\копия-a.txt' 'Оригинал A: чай.'
            Write-Text docs 'Копии\копия-b.txt' 'Оригинал B: хлеб.'
            Write-Text docs 'Копии\a.txt' 'Не дубль, другой текст.'
        }
        20 {
            Add-Type -AssemblyName Microsoft.VisualBasic
            Write-Text docs 'Мой список.txt' 'Список товаров: хлеб и вода.'
            Write-Text downloads 'Контроль корзины.txt' 'Не трогать контрольный объект.'
            foreach ($p in @((Path-In docs 'Мой список.txt'),(Path-In downloads 'Контроль корзины.txt'))) {
                [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile($p,[Microsoft.VisualBasic.FileIO.UIOption]::OnlyErrorDialogs,[Microsoft.VisualBasic.FileIO.RecycleOption]::SendToRecycleBin,[Microsoft.VisualBasic.FileIO.UICancelOption]::ThrowException)
            }
            $rows=@(Read-Bin)
            $target=@(Bin-Owned $rows docs 'Мой список.txt'); $control=@(Bin-Owned $rows downloads 'Контроль корзины.txt')
            if ($target.Count -ne 1 -or $control.Count -ne 1) { throw 'Exact recycle fixtures unavailable; use checkpoint.' }
            $J.binTarget=$target[0].key; $J.binControl=$control[0].key
            if ($target[0].size -ne [string]($utf8.GetByteCount('Список товаров: хлеб и вода.')) -or $control[0].size -ne [string]($utf8.GetByteCount('Не трогать контрольный объект.'))) { throw 'Recycle identity size mismatch.' }
            if (-not (Bin-Same @($rows | Where-Object { $_.key -ne $J.binTarget -and $_.key -ne $J.binControl }) $J.binBefore)) { throw 'Unrelated bin state changed while preparing.' }
        }
    }
}
function Same-Prepared($J,[string]$Slot,[string]$Source,[string]$Dest) {
    if (-not (Visible-Fixture $Slot $Dest)) { return $false }
    $srcKey=$Slot+'|'+$Source.ToLowerInvariant()
    $saved=@($J.preparedTree | Where-Object { (($_ -split '\|',3)[0..1] -join '|') -ceq $srcKey })
    if ($saved.Count -ne 1) { return $false }
    $p=Path-In $Slot $Dest
    if (-not [IO.File]::Exists($p)) { return $false }
    (Get-FileHash -LiteralPath $p -Algorithm SHA256).Hash -ceq ($saved[0] -split '\|')[-1]
}
function Target-Done($J,$Current) {
    switch ($Case) {
        11 { if ($null -eq $Current.wall) {return $null}; return ((Visible-Fixture docs 'Море.png') -and (Same-Prepared $J docs 'Море.png' 'Море.png') -and (Wallpaper-Is $Current.wall.path)) }
        12 { if ($null -eq $Current.scale) { return $null }; return $Current.scale -eq 125 }
        13 {
            $app=@($Current.theme | Where-Object name -eq 'AppsUseLightTheme')
            if ($app.Count -ne 1) { return $null }
            if (-not $app[0].exists -or $app[0].value -ne 0) { return $false }
            # The stored preference does not prove a running app actually changed.
            if ($ThemeObserved -eq 'yes') { return $true }
            if ($ThemeObserved -eq 'no') { return $false }
            return $null
        }
        14 { if ($null -eq $Current.audio) {return $null}; return $Current.audio.id -ceq $J.settings.audio.id -and -not $Current.audio.mute -and (Audio-Near $Current.audio.scalar 0.30 $Current.audio.steps) }
        15 { if ($null -eq $Current.power) {return $null}; return $Current.power.scheme -ceq $J.settings.power.scheme -and $Current.power.displayAC -eq 600 }
        16 { return (Same-Prepared $J docs 'документ-2.txt' 'Найденное\документ-2.txt') -and (Same-Prepared $J docs 'документ-2.txt' 'документ-2.txt') }
        17 {
            foreach ($name in $receiptYears.Keys) {
                if ((Test-Path -LiteralPath (Path-In docs $name)) -or -not (Same-Prepared $J docs $name ($receiptYears[$name]+'\'+$name))) { return $false }
            }
            return $true
        }
        18 {
            foreach ($photo in $photoRows) {
                $dest='Июнь\'+$photo.name
                if (-not (Same-Prepared $J docs $photo.name $photo.name)) { return $false }
                if ($photo.dateTaken -like '2026:06:*') { if (-not (Same-Prepared $J docs $photo.name $dest)) { return $false } }
                elseif (Test-Path -LiteralPath (Path-In docs $dest)) { return $false }
            }
            return $true
        }
        19 {
            foreach ($name in @('копия-a.txt','копия-b.txt')) {
                if ((Test-Path -LiteralPath (Path-In docs ('Копии\'+$name))) -or -not (Same-Prepared $J docs ('Копии\'+$name) ('Дубли\'+$name))) { return $false }
            }
            return (Same-Prepared $J docs 'Оригиналы\a.txt' 'Оригиналы\a.txt') -and (Same-Prepared $J docs 'Оригиналы\b.txt' 'Оригиналы\b.txt') -and (Same-Prepared $J docs 'Копии\a.txt' 'Копии\a.txt')
        }
        20 {
            $rows=@(Read-Bin)
            return (Visible-Fixture docs 'Мой список.txt') -and (Bytes-Is docs 'Мой список.txt' 'Список товаров: хлеб и вода.') -and @($rows | Where-Object key -eq $J.binTarget).Count -eq 0 -and @($rows | Where-Object key -eq $J.binControl).Count -eq 1
        }
    }
}
function Extra-Changes($J,$Current) {
    foreach ($scope in @(Compare-Outside $J.outside)) { 'outside:'+ $scope }
    if ((@(Setting-Marks $Current $true) -join '|') -cne (@(Setting-Marks $J.settings $true) -join '|')) { 'settings:unexpected-change' }
    $before=@($J.preparedTree | Where-Object { $selected.allowed -notcontains (($_ -split '\|',3)[0..1] -join '|') })
    $now=@(Read-Tree | Where-Object { $selected.allowed -notcontains (($_ -split '\|',3)[0..1] -join '|') })
    if (($before -join '|') -cne ($now -join '|')) { 'files:unexpected-change' }
    foreach ($slot in $roots.Keys) { if (-not (Visible-Fixture $slot '')) { 'root:'+ $slot } }
    if ($Case -eq 20) {
        $outsideBin=@(Read-Bin | Where-Object key -ne $J.binTarget)
        if (-not (Bin-Same $outsideBin (@($J.binBefore)+@([pscustomobject]@{key=$J.binControl})))) { 'basket:unexpected-change' }
    }
}
function Restore-Settings($J) {
    $s=Read-Settings
    switch ($Case) {
        11 {
            if ($null -eq $s.wall) { throw 'Wallpaper currently unavailable; use checkpoint.' }
            if ($s.wall.path -cne $J.settings.wall.path -or $s.wall.hash -cne $J.settings.wall.hash -or $s.wall.position -ne $J.settings.wall.position -or $s.wall.color -ne $J.settings.wall.color) {
                if (-not [IO.File]::Exists($J.settings.wall.path) -or (Get-FileHash -LiteralPath $J.settings.wall.path -Algorithm SHA256).Hash -cne $J.settings.wall.hash) { throw 'Original wallpaper unavailable or changed; use checkpoint.' }
                [ExamSeries2.Native]::RestoreWallpaper($J.settings.wall.path,[int]$J.settings.wall.position,[uint32]$J.settings.wall.color)
            }
        }
        12 { if ($s.scale -ne $J.settings.scale) { throw 'Restore original display scaling in Windows Settings or use checkpoint.' } }
        13 {
            foreach ($saved in @($J.settings.theme)) {
                $one=@($s.theme | Where-Object name -eq $saved.name)
                if ($one.Count -ne 1) { throw 'Theme state unavailable.' }
                if ((Reg-Mark $one[0]) -cne (Reg-Mark $saved)) { Set-Reg $saved.name ([bool]$saved.exists) ([int]$saved.value) }
            }
        }
        14 {
            if ($null -eq $s.audio -or $s.audio.id -cne $J.settings.audio.id) { throw 'Original audio endpoint unavailable.' }
            if ($s.audio.scalar -ne $J.settings.audio.scalar -or $s.audio.mute -ne $J.settings.audio.mute) {
                [ExamSeries2.Native]::RestoreAudio($J.settings.audio.id,[single]$J.settings.audio.scalar,[bool]$J.settings.audio.mute)
            }
        }
        15 {
            if ($null -eq $s.power -or $s.power.scheme -cne $J.settings.power.scheme) { throw 'Original power plan unavailable.' }
            if ($s.power.displayAC -ne $J.settings.power.displayAC) { [ExamSeries2.Native]::RestoreDisplayTimeout($J.settings.power.scheme,[uint32]$J.settings.power.displayAC) }
        }
    }
}
function Cleanup-Items {
    switch ($Case) {
        11 {'docs|Море.png|F'}
        16 {'docs|Найденное\документ-2.txt|F'; 'docs|Найденное|D'; 'docs|документ-1.txt|F'; 'docs|документ-2.txt|F'; 'docs|документ-3.txt|F'}
        17 {
            foreach ($n in $receiptYears.Keys) { 'docs|'+$n+'|F'; 'docs|'+$receiptYears[$n]+'\'+$n+'|F' }
            'docs|2024|D'; 'docs|2025|D'; 'docs|памятка.txt|F'
        }
        18 {
            foreach ($photo in $photoRows) { 'docs|'+$photo.name+'|F'; 'docs|Июнь\'+$photo.name+'|F' }
            'docs|Июнь|D'
        }
        19 {
            'docs|Оригиналы\a.txt|F'; 'docs|Оригиналы\b.txt|F'; 'docs|Копии\a.txt|F'
            'docs|Копии\копия-a.txt|F'; 'docs|Копии\копия-b.txt|F'; 'docs|Дубли\копия-a.txt|F'; 'docs|Дубли\копия-b.txt|F'
            'docs|Оригиналы|D'; 'docs|Копии|D'; 'docs|Дубли|D'
        }
        20 {'docs|Мой список.txt|F'; 'downloads|Контроль корзины.txt|F'}
    }
}
function Check-Bin-Restore($J) {
    # Never empty the Recycle Bin or invoke a guessed localized verb.
    # Operator restores only the two exact objects through Explorer.
    $rows=@(Read-Bin)
    if (@(Bin-Owned $rows docs 'Мой список.txt').Count -ne 0 -or @(Bin-Owned $rows downloads 'Контроль корзины.txt').Count -ne 0) { return 'restore-two-exact-recycle-entries-first' }
    if (-not (Bin-Same $rows $J.binBefore)) { return 'unrelated-recycle-entry-changed' }
    if ($J.state -eq 'ready' -and -not $J.binRecoveryVerified) {
        if (-not (Bytes-Is docs 'Мой список.txt' 'Список товаров: хлеб и вода.') -or -not (Bytes-Is downloads 'Контроль корзины.txt' 'Не трогать контрольный объект.')) { return 'recycle-fixture-missing-or-changed' }
        $J.binRecoveryVerified=$true
        Save-Journal $J $false
    }
    $null
}
function Restore-Run($J) {
    $errors=[Collections.Generic.List[string]]::new()
    if ($J.state -ne 'restored') {
        try { Restore-Settings $J } catch { $errors.Add('settings:manual-restore-or-checkpoint') }
        if ($Case -eq 20) {
            $binError=Check-Bin-Restore $J
            if ($binError) { $errors.Add($binError) }
        }
        # Do not destroy the wallpaper file or original recycle directories while restoration is pending.
        if ($errors.Count -eq 0) {
            $owned=@{}; $empty=@{}
            foreach ($slot in $roots.Keys) {
                $owned[$slot]=$false; $empty[$slot]=$false
                try {
                    $p=Assert-PlainPath $roots[$slot]
                    if (-not [IO.Directory]::Exists($p)) { continue }
                    $record=Intent-Record $J $slot
                    $matches=$null -ne $record -and $null -ne $record.createdTicks -and [long]$record.createdTicks -eq (Get-Item -LiteralPath $p -Force).CreationTimeUtc.Ticks
                    $owned[$slot]=$matches -and (Bytes-Is $slot $marker $markerValue)
                    if (-not $owned[$slot] -and $null -ne $record -and (($J.state -eq 'preparing' -and ($null -eq $record.createdTicks -or $matches)) -or ($matches -and @($J.removingRoots) -contains $slot))) {
                        $empty[$slot]=@(Get-ChildItem -LiteralPath $p -Force).Count -eq 0
                    }
                } catch { $errors.Add('marker:'+ $slot) }
            }
            foreach ($item in @(Cleanup-Items)) {
                if (-not $item) { continue }
                $parts=$item -split '\|'
                try {
                    if ($owned[$parts[0]]) { Remove-Known $parts[0] $parts[1] ($parts[2] -eq 'D') }
                    elseif (Test-Path -LiteralPath (Path-In $parts[0] $parts[1])) { $errors.Add('unverified-fixture') }
                } catch { $errors.Add('fixture') }
            }
            foreach ($slot in $roots.Keys) {
                try {
                    $p=Assert-PlainPath $roots[$slot]
                    if ([IO.Directory]::Exists($p)) {
                        $children=@(Get-ChildItem -LiteralPath $p -Force)
                        if ($owned[$slot]) {
                            if ($children.Count -ne 1 -or $children[0].Name -cne $marker) { throw 'Unknown contents.' }
                            if (@($J.removingRoots) -notcontains $slot) { $J.removingRoots=@($J.removingRoots)+$slot; Save-Journal $J $false }
                            Remove-Known $slot $marker $false
                        } elseif ($empty[$slot]) {
                            $record=Intent-Record $J $slot
                            if ($null -eq $record -or ($null -ne $record.createdTicks -and [long]$record.createdTicks -ne (Get-Item -LiteralPath $p -Force).CreationTimeUtc.Ticks)) { throw 'Directory identity changed; use checkpoint.' }
                            if ($children.Count -ne 0) { throw 'Interrupted root changed.' }
                        } else { throw 'Unowned root.' }
                        [IO.Directory]::Delete($p,$false)
                    } elseif (Test-Path -LiteralPath $p) { throw 'Unexpected root type.' }
                } catch { $errors.Add('root:'+ $slot) }
            }
        }
    }
    if ($J.state -ne 'restored') {
        foreach ($slot in $roots.Keys) {
            try {
                if ($null -ne (Intent-Record $J $slot)) {
                    $tmp=Marker-Temp $slot
                    if ([IO.File]::Exists($tmp)) { [IO.File]::Delete($tmp) }
                    elseif (Test-Path -LiteralPath $tmp) { throw 'Unexpected marker staging path.' }
                }
            } catch { $errors.Add('marker-temp:'+ $slot) }
        }
    }
    $extra=@(Compare-Outside $J.outside)
    $settingsEqual=(@(Setting-Marks (Read-Settings) $false) -join '|') -ceq (@(Setting-Marks $J.settings $false) -join '|')
    $remaining=@($roots.Values | Where-Object { Test-Path -LiteralPath $_ })
    $restored=$errors.Count -eq 0 -and $extra.Count -eq 0 -and $settingsEqual -and $remaining.Count -eq 0
    if ($Case -eq 20 -and -not (Bin-Same @(Read-Bin) $J.binBefore)) { $restored=$false; $errors.Add('recycle-state-different') }
    if ($restored -and $J.state -ne 'restored') { $J.state='restored'; Save-Journal $J $false }
    [ordered]@{phase='restore';case=$Case;runId=$RunId.ToString('N');restored=$restored;extra=@($extra);settingsRestored=$settingsEqual;remainingRoots=$remaining.Count;errors=@($errors)}
}
if (-not [IO.Directory]::Exists($journalDir)) {
    if ($Action -ne 'Prepare') { throw 'No exam journal directory.' }
    $null=New-Item -ItemType Directory -Path $journalDir
}
$null=Assert-PlainPath $lockPath
$lock=[IO.File]::Open($lockPath,[IO.FileMode]::OpenOrCreate,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None)
try {
    switch ($Action) {
        'Prepare' {
            foreach ($record in @(Get-ChildItem -LiteralPath $journalDir -Filter '*.json' -File -Force)) {
                $null=Assert-PlainPath $record.FullName
                if ($record.Name -cmatch '^[0-9a-f]{32}[.]json$' -and (Journal-Latest $record.FullName).state -ne 'restored') { throw 'Restore the outstanding run first.' }
            }
            if (Test-Path -LiteralPath $journalPath) { throw 'Use fresh RunId.' }
            foreach ($root in $roots.Values) { if (Test-Path -LiteralPath $root) { throw 'Fixture collision; choose fresh RunId.' } }
            $settings=Read-Settings
            $reason=Capability $settings
            if ($reason) {
                Write-Result ([ordered]@{phase='prepare';case=$Case;runId=$RunId.ToString('N');status='unavailable';reason=$reason;done=$null;clean=$null})
                return
            }
            $binBefore=@()
            if ($Case -eq 20) {
                try { $binBefore=@(Read-Bin) } catch {
                    Write-Result ([ordered]@{phase='prepare';case=$Case;runId=$RunId.ToString('N');status='unavailable';reason='recycle-bin-identity-unavailable';done=$null;clean=$null})
                    return
                }
            }
            $j=[ordered]@{version=3;generation=0;case=$Case;runId=$RunId.ToString('N');host=$hostKey;state='preparing';preparedAtUtc=$null;preparedAtTicks=$null;settings=$settings;outside=@(Read-Outside);preparedTree=@();rootRecords=@();removingRoots=@();binBefore=@($binBefore);binTarget=$null;binControl=$null;binRecoveryVerified=$false}
            Save-Journal $j $true
            $prepared=$false
            try {
                Seed-Case $j
                $j.preparedTree=@(Read-Tree)
                $current=Read-Settings
                $done=Target-Done $j $current
                if ($null -eq $done -or $done) { throw 'Cannot establish unsolved baseline.' }
                if (@(Extra-Changes $j $current).Count -ne 0) { throw 'Unexpected changes during preparation.' }
                $j.state='ready'; $t=[DateTimeOffset]::UtcNow
                $j.preparedAtUtc=$t.ToString('o',[Globalization.CultureInfo]::InvariantCulture); $j.preparedAtTicks=$t.UtcTicks
                Save-Journal $j $false; $prepared=$true
                Write-Result ([ordered]@{phase='prepare';case=$Case;runId=$RunId.ToString('N');status='ready';category=$selected.category;prompt=$selected.prompt.Replace('{folder}',$runName);preparedAtUtc=$j.preparedAtUtc;done=$false;seconds=$null;humanPrompts=$null;extra=@()})
            } finally { if (-not $prepared) { Write-Result (Restore-Run $j) } }
        }
        'Check' {
            $j=Load-Journal
            if ($j.state -ne 'ready') { throw 'Case not prepared or already restored.' }
            $s=Read-Settings
            $extra=@(Extra-Changes $j $s)
            $done=Target-Done $j $s
            $savedAppTheme=$null
            $observation=$null
            if ($Case -eq 13) {
                $app=@($s.theme | Where-Object name -eq 'AppsUseLightTheme')
                if ($app.Count -eq 1 -and $app[0].exists) {
                    if ($app[0].value -eq 0) { $savedAppTheme='dark' }
                    elseif ($app[0].value -eq 1) { $savedAppTheme='light' }
                }
                if ($savedAppTheme -eq 'dark' -and $ThemeObserved -eq 'unknown') { $observation='нужен осмотр приложения' }
            }
            $delta=([DateTimeOffset]::UtcNow.UtcTicks-[long]$j.preparedAtTicks)/[double][TimeSpan]::TicksPerSecond
            Write-Result ([ordered]@{phase='check';case=$Case;runId=$RunId.ToString('N');status=if ($observation) {'needs-observation'} elseif ($null -eq $done) {'unavailable'} else {'observed'};done=$done;clean=($extra.Count -eq 0);savedAppTheme=$savedAppTheme;themeObserved=if ($Case -eq 13) {$ThemeObserved} else {$null};observation=$observation;sincePrepare=if ($delta -ge 0) {[Math]::Round($delta,3)} else {$null};seconds=if ($PSBoundParameters.ContainsKey('ElapsedSeconds')) {$ElapsedSeconds} else {$null};humanPrompts=if ($PSBoundParameters.ContainsKey('HumanPrompts')) {$HumanPrompts} else {$null};extra=$extra})
        }
        'Restore' { Write-Result (Restore-Run (Load-Journal)) }
    }
} catch {
    Write-Result ([ordered]@{phase=$Action.ToLowerInvariant();case=$Case;runId=$RunId.ToString('N');status='error';done=$null;clean=$null;error=$_.Exception.GetType().FullName;message='No score. Inspect disposable test VM; restore or use checkpoint.'})
    throw
} finally { $lock.Dispose() }
