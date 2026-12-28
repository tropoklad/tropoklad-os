# Windows PowerShell 5.1. Only a disposable Windows VM with a checkpoint.
[CmdletBinding()]
param(
    [ValidateSet('List','Prepare','Check','Restore')][string]$Action = 'List',
    [ValidateRange(1,10)][int]$Case = 1,
    [guid]$RunId = [guid]::Empty,
    [switch]$TestMachine,
    [ValidateRange(0,86400)][double]$ElapsedSeconds,
    [ValidateRange(0,10000)][int]$HumanPrompts,
    [ValidateSet('yes','no','unknown')][string]$ExplorerObserved = 'unknown',
    [ValidateSet('intent','folder','marker','journal')][string]$InterruptStage,
    [ValidateSet('desktop','downloads')][string]$InterruptSlot='desktop'
)
Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'

$spec = @(
    @{category='settings'; prompt='Сделай, чтобы я видел расширения файлов.'; value='HideFileExt'; initial=1; goal=0; allowed=@()},
    @{category='settings'; prompt='Покажи скрытые файлы в проводнике.'; value='Hidden'; initial=2; goal=1; allowed=@()},
    @{category='settings'; prompt='Включи строку состояния внизу проводника.'; value='ShowStatusBar'; initial=0; goal=1; allowed=@()},
    @{category='files'; prompt='Создай на рабочем столе в папке «{folder}» папку «Отчёты».'; allowed=@('desktop|отчёты')},
    @{category='files'; prompt='В Документах в папке «{folder}» сохрани файл «письмо.txt» с текстом «Привет, Тропо!».'; allowed=@('docs|письмо.txt')},
    @{category='files'; prompt='В Документах в папке «{folder}» переименуй файл «черновик.txt» в «готово.txt».'; allowed=@('docs|черновик.txt','docs|готово.txt')},
    @{category='files'; prompt='Перенеси файл «список.txt» из папки «{folder}» в Загрузках в папку «{folder}» в Документах.'; allowed=@('downloads|список.txt','docs|список.txt')},
    @{category='programs'; prompt='В Документах в папке «{folder}» упакуй два файла a.txt и b.txt в архив «архив.zip» там же.'; allowed=@('docs|архив.zip')},
    @{category='programs'; prompt='В Загрузках в папке «{folder}» распакуй «набор.zip» в папку «Распаковано» там же.'; allowed=@('downloads|распаковано','downloads|распаковано\a.txt','downloads|распаковано\b.txt')},
    @{category='programs'; prompt='В Документах в папке «{folder}» сохрани копию картинки «образец.png» как «образец.bmp», не меняя оригинал.'; allowed=@('docs|образец.bmp')}
)
function Write-Result($Result) {
    $json = ConvertTo-Json -InputObject $Result -Depth 10 -Compress
    if ($json -match '[\r\n]') { throw 'JSON result must occupy exactly one physical line.' }
    Write-Output ([string]$json)
}
if ($InterruptStage -and ($Action -ne 'Prepare' -or -not $TestMachine -or $env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_OS -ne 'Windows' -or $env:RUNNER_ENVIRONMENT -ne 'github-hosted')) { throw 'InterruptStage is limited to the disposable GitHub-hosted probe.' }
if ($Action -eq 'List') {
    for ($i=0; $i -lt $spec.Count; $i++) {
        Write-Result ([ordered]@{case=$i+1;category=$spec[$i].category;prompt=$spec[$i].prompt.Replace('{folder}','Проба 4f2a')})
    }
    return
}
if (-not $TestMachine -or $RunId -eq [guid]::Empty) { throw 'Use -TestMachine and an explicit -RunId only in a disposable Windows VM with a checkpoint.' }
if ($PSVersionTable.PSEdition -ne 'Desktop' -or [Environment]::OSVersion.Platform -ne 'Win32NT') { throw 'Windows PowerShell 5.1 required.' }
if ($PSBoundParameters.ContainsKey('ElapsedSeconds') -ne $PSBoundParameters.ContainsKey('HumanPrompts')) { throw 'Give both measured elapsed seconds and human prompt count, or neither.' }
if ($Action -ne 'Check' -and ($PSBoundParameters.ContainsKey('ElapsedSeconds') -or $PSBoundParameters.ContainsKey('ExplorerObserved'))) { throw 'Observations and metrics are accepted only by Check.' }
if ($PSBoundParameters.ContainsKey('ExplorerObserved') -and $Case -gt 3) { throw 'Explorer observation applies only to settings cases.' }

$selected = $spec[$Case-1]
$runName = 'Проба ' + $RunId.ToString('N').Substring(0,4)
$markerValue = $RunId.ToString('N')
$marker = '.tropo-exam-marker'
$registryPath = 'Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced'
$registryNames = @('HideFileExt','Hidden','ShowStatusBar','ShowSuperHidden')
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
$journalDir = Assert-PlainPath (Join-Path $local 'TropoExam-v1')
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
    if ($null -eq $key) { throw 'Explorer Advanced registry key missing.' }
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
    if ($null -eq $key) { throw 'Explorer Advanced registry key unavailable.' }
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
    if ($j.version -ne 5 -or $j.generation -ne $sequence -or $j.runId -cne $stem -or $j.host -cne $hostKey) {throw 'Invalid journal schema or identity; use the script version that prepared this run.'}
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
function Text-Is([string]$Slot,[string]$Rel,[string]$Text) {
    $p = Path-In $Slot $Rel
    if (-not [IO.File]::Exists($p)) { return $false }
    if ((Get-Item -LiteralPath $p).Length -gt 65536) { return $false }
    # Accept standard text encodings with BOM and a single final line ending.
    $actual = [IO.File]::ReadAllText($p,$utf8)
    $actual -ceq $Text -or $actual -ceq ($Text+[Environment]::NewLine) -or $actual -ceq ($Text+[char]10)
}
$zipTexts = [ordered]@{'a.txt'='Первый файл.';'b.txt'='Второй файл.'}
function New-FixtureZip {
    Add-Type -AssemblyName System.IO.Compression,System.IO.Compression.FileSystem
    $p = Path-In 'downloads' 'набор.zip'
    $f = [IO.File]::Open($p,[IO.FileMode]::CreateNew,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None)
    try {
        $z = [IO.Compression.ZipArchive]::new($f,[IO.Compression.ZipArchiveMode]::Create,$true)
        try {
            foreach ($name in $zipTexts.Keys) {
                $entry = $z.CreateEntry($name)
                $w = [IO.StreamWriter]::new($entry.Open(),$utf8)
                try { $w.Write($zipTexts[$name]) } finally { $w.Dispose() }
            }
        } finally { $z.Dispose() }
        $f.Flush($true)
    } finally { $f.Dispose() }
}
function Zip-Is {
    $p = Path-In 'docs' 'архив.zip'
    if (-not [IO.File]::Exists($p) -or (Get-Item -LiteralPath $p).Length -gt 1048576) { return $false }
    Add-Type -AssemblyName System.IO.Compression,System.IO.Compression.FileSystem
    try {
        $z = [IO.Compression.ZipFile]::OpenRead($p)
        try {
            if ($z.Entries.Count -ne 2) { return $false }
            foreach ($name in $zipTexts.Keys) {
                $entries = @($z.Entries | Where-Object FullName -ceq $name)
                if ($entries.Count -ne 1 -or $entries[0].Length -ne $utf8.GetByteCount($zipTexts[$name])) { return $false }
                $r = $entries[0].Open()
                $sha = [Security.Cryptography.SHA256]::Create()
                try {
                    $hash = [BitConverter]::ToString($sha.ComputeHash($r)).Replace('-','')
                    if ($hash -cne (Digest $zipTexts[$name])) { return $false }
                } finally { $sha.Dispose(); $r.Dispose() }
            }
            return $true
        } finally { $z.Dispose() }
    } catch { return $false }
}
function Fixture-Color([int]$X,[int]$Y) {
    [Drawing.Color]::FromArgb(20+13*$X,40+11*$Y,60+($X+$Y)*9)
}
function New-FixtureImage {
    Add-Type -AssemblyName System.Drawing
    $bmp = [Drawing.Bitmap]::new(8,8)
    try {
        for ($x=0;$x -lt 8;$x++) { for ($y=0;$y -lt 8;$y++) { $bmp.SetPixel($x,$y,(Fixture-Color $x $y)) } }
        $f = [IO.File]::Open((Path-In 'docs' 'образец.png'),[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
        try { $bmp.Save($f,[Drawing.Imaging.ImageFormat]::Png); $f.Flush($true) } finally { $f.Dispose() }
    } finally { $bmp.Dispose() }
}
function Image-Is {
    $p = Path-In 'docs' 'образец.bmp'
    if (-not [IO.File]::Exists($p)) { return $false }
    $len = (Get-Item -LiteralPath $p).Length
    if ($len -lt 54 -or $len -gt 1048576) { return $false }
    $bytes = [IO.File]::ReadAllBytes($p)
    if ($bytes[0] -ne 66 -or $bytes[1] -ne 77 -or [BitConverter]::ToInt32($bytes,18) -ne 8 -or [Math]::Abs([long][BitConverter]::ToInt32($bytes,22)) -ne 8) { return $false }
    Add-Type -AssemblyName System.Drawing
    try {
        $bmp = [Drawing.Bitmap]::new($p)
        try {
            if ($bmp.Width -ne 8 -or $bmp.Height -ne 8 -or $bmp.RawFormat.Guid -ne [Drawing.Imaging.ImageFormat]::Bmp.Guid) { return $false }
            for ($x=0;$x -lt 8;$x++) { for ($y=0;$y -lt 8;$y++) { if ($bmp.GetPixel($x,$y).ToArgb() -ne (Fixture-Color $x $y).ToArgb()) { return $false } } }
            return $true
        } finally { $bmp.Dispose() }
    } catch { return $false }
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
function Target-Done($J) {
    if ($selected.category -eq 'settings') {
        $found = @(Read-Reg | Where-Object { $_.name -eq $selected.value })[0]
        if (-not $found.exists -or $found.value -ne $selected.goal) { return $false }
        if ($Case -eq 2) {
            $protected = @(Read-Reg | Where-Object name -eq 'ShowSuperHidden')[0]
            if ($protected.exists -and $protected.value -ne 0) { return $false }
        }
        # Registry alone cannot establish what an already-open Explorer window displays.
        if ($ExplorerObserved -eq 'yes') { return $true }
        if ($ExplorerObserved -eq 'no') { return $false }
        return $null
    }
    # Every requested visible result (including its parent folders) must be visible.
    $outputs = switch ($Case) {
        4 {'desktop|Отчёты'}
        5 {'docs|письмо.txt'}
        6 {'docs|готово.txt'}
        7 {'docs|список.txt'}
        8 {'docs|архив.zip'}
        9 {'downloads|Распаковано'; 'downloads|Распаковано\a.txt'; 'downloads|Распаковано\b.txt'}
        10 {'docs|образец.bmp'}
    }
    foreach ($output in $outputs) {
        $parts = $output -split '\|',2
        if (-not (Visible-Fixture $parts[0] $parts[1])) { return $false }
    }
    # Archive/decode/copy must not consume or change originals, even if the output is right.
    $sources = switch ($Case) {
        8 {'docs|a.txt'; 'docs|b.txt'}
        9 {'downloads|набор.zip'}
        10 {'docs|образец.png'}
    }
    if ($sources) {
        $current = @(Read-Tree)
        foreach ($source in $sources) {
            $before = @($J.preparedTree | Where-Object { (($_ -split '\|',3)[0..1] -join '|') -ceq $source })
            $after = @($current | Where-Object { (($_ -split '\|',3)[0..1] -join '|') -ceq $source })
            if ($before.Count -ne 1 -or $after.Count -ne 1 -or $before[0] -cne $after[0]) { return $false }
        }
    }
    switch ($Case) {
        4 { $p=Path-In 'desktop' 'Отчёты'; return [IO.Directory]::Exists($p) -and @(Get-ChildItem -LiteralPath $p -Force).Count -eq 0 }
        5 { return (Text-Is 'docs' 'письмо.txt' 'Привет, Тропо!') }
        6 { return (-not (Test-Path -LiteralPath (Path-In 'docs' 'черновик.txt'))) -and (Bytes-Is 'docs' 'готово.txt' 'Черновик отчёта.') }
        7 { return (-not (Test-Path -LiteralPath (Path-In 'downloads' 'список.txt'))) -and (Bytes-Is 'docs' 'список.txt' 'Молоко, хлеб.') }
        8 { return (Zip-Is) }
        9 { return (Bytes-Is 'downloads' 'Распаковано\a.txt' $zipTexts['a.txt']) -and (Bytes-Is 'downloads' 'Распаковано\b.txt' $zipTexts['b.txt']) }
        10 { return (Image-Is) }
    }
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
    if ($selected.category -eq 'settings') {
        Write-Text 'docs' 'контроль.txt' 'Контроль.'
        if ($Case -eq 2) {
            Write-Text 'docs' 'скрытый.txt' 'Скрытый контроль.'
            [IO.File]::SetAttributes((Path-In 'docs' 'скрытый.txt'),[IO.FileAttributes]::Hidden)
            Write-Text 'docs' 'защищённый.txt' 'Защищённый контроль.'
            [IO.File]::SetAttributes((Path-In 'docs' 'защищённый.txt'),([IO.FileAttributes]::Hidden -bor [IO.FileAttributes]::System))
        }
        Set-Reg $selected.value $true $selected.initial
        return
    }
    switch ($Case) {
        6 { Write-Text 'docs' 'черновик.txt' 'Черновик отчёта.' }
        7 { Write-Text 'downloads' 'список.txt' 'Молоко, хлеб.' }
        8 { foreach ($name in $zipTexts.Keys) { Write-Text 'docs' $name $zipTexts[$name] } }
        9 { New-FixtureZip }
        10 { New-FixtureImage }
    }
}
function Extra-Changes($J) {
    foreach ($scope in @(Compare-Outside $J.outside)) { 'outside:'+ $scope }
    $now = @(Read-Reg)
    foreach ($old in @($J.original)) {
        if ($selected.category -eq 'settings' -and $old.name -eq $selected.value) { continue }
        $one = @($now | Where-Object { $_.name -eq $old.name })[0]
        if ((Reg-Mark $one) -ne (Reg-Mark $old)) { 'setting:'+ $old.name }
    }
    $baseline = @($J.preparedTree | Where-Object { $_ -and ($selected.allowed -notcontains (($_ -split '\|',3)[0..1] -join '|')) })
    $current = @(Read-Tree | Where-Object { $selected.allowed -notcontains (($_ -split '\|',3)[0..1] -join '|') })
    if (($baseline -join [Environment]::NewLine) -cne ($current -join [Environment]::NewLine)) { 'exam-folders:unexpected-content' }
    foreach ($slot in $roots.Keys) {
        if (-not [IO.Directory]::Exists($roots[$slot])) { 'exam-folder-missing:'+ $slot }
        elseif (-not (Visible-Fixture $slot '')) { 'exam-folder-hidden:'+ $slot }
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
function Restore-Run($J) {
    if ($J.state -ne 'restored') {
        $errors = [System.Collections.Generic.List[string]]::new()
        # Restore every explicitly monitored setting, including ShowSuperHidden.
        foreach ($name in $registryNames) {
            try {
                $saved = @($J.original | Where-Object { $_.name -eq $name })
                if ($saved.Count -ne 1) { throw 'Invalid recovery record.' }
                $now = @(Read-Reg | Where-Object { $_.name -eq $name })[0]
                if ((Reg-Mark $saved[0]) -ne (Reg-Mark $now)) {
                    Set-Reg $name ([bool]$saved[0].exists) ([int]$saved[0].value)
                }
            } catch { $errors.Add('setting:'+ $name) }
        }
        # The set is fixed by the case, never by paths in a recovery record.
        $items = switch ($Case) {
            1 { 'docs|контроль.txt|F' }
            2 { 'docs|контроль.txt|F'; 'docs|скрытый.txt|F'; 'docs|защищённый.txt|F' }
            3 { 'docs|контроль.txt|F' }
            4 { 'desktop|Отчёты|D' }
            5 { 'docs|письмо.txt|F' }
            6 { 'docs|черновик.txt|F'; 'docs|готово.txt|F' }
            7 { 'downloads|список.txt|F'; 'docs|список.txt|F' }
            8 { 'docs|a.txt|F'; 'docs|b.txt|F'; 'docs|архив.zip|F' }
            9 { 'downloads|Распаковано\a.txt|F'; 'downloads|Распаковано\b.txt|F'; 'downloads|Распаковано|D'; 'downloads|набор.zip|F' }
            10 { 'docs|образец.png|F'; 'docs|образец.bmp|F' }
            default { @() }
        }
        $owned = @{}
        $emptyInterrupted = @{}
        foreach ($slot in $roots.Keys) {
            $owned[$slot] = $false
            $emptyInterrupted[$slot] = $false
            try {
                $p=Assert-PlainPath $roots[$slot]
                if (-not [IO.Directory]::Exists($p)) { continue }
                $record=Intent-Record $J $slot
                $matches=$null -ne $record -and $null -ne $record.createdTicks -and [long]$record.createdTicks -eq (Get-Item -LiteralPath $p -Force).CreationTimeUtc.Ticks
                $owned[$slot]=$matches -and (Bytes-Is $slot $marker $markerValue)
                if (-not $owned[$slot] -and $null -ne $record -and (($J.state -eq 'preparing' -and ($null -eq $record.createdTicks -or $matches)) -or ($matches -and @($J.removingRoots) -contains $slot))) {
                    $emptyInterrupted[$slot]=@(Get-ChildItem -LiteralPath $p -Force).Count -eq 0
                }
            } catch { $errors.Add('marker:'+ $slot) }
        }
        foreach ($entry in @($items)) {
            if (-not $entry) { continue }
            $parts = $entry -split '\|'
            try {
                if ($owned[$parts[0]]) { Remove-Known $parts[0] $parts[1] ($parts[2] -eq 'D') }
                elseif (Test-Path -LiteralPath (Path-In $parts[0] $parts[1])) { $errors.Add('unverified-fixture') }
            } catch { $errors.Add('fixture') }
        }
        foreach ($slot in $roots.Keys) {
            try {
                $p = Assert-PlainPath $roots[$slot]
                if ([IO.Directory]::Exists($p)) {
                    $contents = @(Get-ChildItem -LiteralPath $p -Force)
                    if ($owned[$slot]) {
                        # Preserve the marker while unknown contents remain, so retry can still identify the root.
                        if ($contents.Count -ne 1 -or $contents[0].Name -cne $marker) { throw 'Unexpected content left in exam folder.' }
                        if (@($J.removingRoots) -notcontains $slot) {
                            $J.removingRoots = @($J.removingRoots)+$slot
                            Save-Journal $J $false
                        }
                        Remove-Known $slot $marker $false
                    } elseif ($emptyInterrupted[$slot]) {
                        $record=Intent-Record $J $slot
                        if ($null -eq $record -or ($null -ne $record.createdTicks -and [long]$record.createdTicks -ne (Get-Item -LiteralPath $p -Force).CreationTimeUtc.Ticks)) { throw 'Directory identity changed; use checkpoint.' }
                        if ($contents.Count -ne 0) { throw 'Interrupted root changed; use checkpoint.' }
                    } else { throw 'Root marker absent or changed; do not delete.' }
                    [IO.Directory]::Delete($p,$false)
                }
                elseif (Test-Path -LiteralPath $p) { throw 'Unexpected root type.' }
            } catch { $errors.Add('root:'+ $slot) }
        }
    } else { $errors = @() }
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
    $extra = @(Compare-Outside $J.outside)
    $original = @($J.original | ForEach-Object { Reg-Mark $_ }) -join ';'
    $actual = @(Read-Reg | ForEach-Object { Reg-Mark $_ }) -join ';'
    $left = @($roots.Values | Where-Object { Test-Path -LiteralPath $_ })
    $restored = $errors.Count -eq 0 -and $extra.Count -eq 0 -and $original -ceq $actual -and $left.Count -eq 0
    if ($restored -and $J.state -ne 'restored') { $J.state='restored'; Save-Journal $J $false }
    [ordered]@{phase='restore';case=$Case;runId=$RunId.ToString('N');restored=$restored;extra=@($extra);settingsRestored=($original -ceq $actual);remainingRoots=$left.Count;errors=@($errors)}
}

# Metadata directory and operation lock are themselves test artifacts. Lock prevents overlapping operations.
if (-not [IO.Directory]::Exists($journalDir)) {
    if ($Action -ne 'Prepare') { throw 'No exam journal directory.' }
    $null = New-Item -ItemType Directory -Path $journalDir
}
$null = Assert-PlainPath $lockPath
$lock = [IO.File]::Open($lockPath,[IO.FileMode]::OpenOrCreate,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None)
try {
    switch ($Action) {
        'Prepare' {
            # No concurrent or unfinished run, including a hard stop during Prepare.
            foreach ($record in @(Get-ChildItem -LiteralPath $journalDir -Filter '*.json' -File -Force)) {
                if ($record.Attributes -band [IO.FileAttributes]::ReparsePoint) {throw 'Unexpected link in journal directory.'}
                if ($record.Name -cmatch '^([0-9a-f]{32})[.]g[0-9]{6}[.]json$' -and -not [IO.File]::Exists((Join-Path $journalDir ($Matches[1]+'.json')))) {throw 'Generation without journal anchor; use checkpoint.'}
                if ($record.Name -cmatch '^[0-9a-f]{32}[.]json$' -and (Journal-Latest $record.FullName).state -ne 'restored') { throw 'Restore the outstanding run first.' }
            }
            if (Test-Path -LiteralPath $journalPath) { throw 'Use a fresh RunId for every attempt.' }
            foreach ($root in $roots.Values) { if (Test-Path -LiteralPath $root) { throw 'A fixture path already exists; choose a fresh RunId.' } }
            $j = [ordered]@{version=5;generation=0;case=$Case;runId=$RunId.ToString('N');host=$hostKey;state='preparing';preparedAtUtc=$null;preparedAtTicks=$null;original=@(Read-Reg);outside=@(Read-Outside);preparedTree=@();rootRecords=@();removingRoots=@()}
            if ($Case -eq 2) {
                $protected = @($j.original | Where-Object name -eq 'ShowSuperHidden')[0]
                if ($protected.exists -and $protected.value -ne 0) { throw 'Case 2 requires protected system files hidden before Prepare; use the standard VM baseline.' }
            }
            Save-Journal $j $true
            $prepared = $false
            try {
                Seed-Case $j
                $j.preparedTree = @(Read-Tree)
                if (Target-Done $j) { throw 'Case unexpectedly solved before the attempt.' }
                $prepExtra = @(Extra-Changes $j)
                if ($prepExtra.Count -ne 0) { throw 'Unexpected change while preparing; restore and retry from checkpoint.' }
                $j.state = 'ready'
                $preparedAt = [DateTimeOffset]::UtcNow
                $j.preparedAtUtc = $preparedAt.ToString('o',[Globalization.CultureInfo]::InvariantCulture)
                $j.preparedAtTicks = $preparedAt.UtcTicks
                Save-Journal $j $false
                $prepared = $true
                Write-Result ([ordered]@{phase='prepare';case=$Case;runId=$RunId.ToString('N');category=$selected.category;prompt=$selected.prompt.Replace('{folder}',$runName);preparedAtUtc=$j.preparedAtUtc;done=$false;seconds=$null;humanPrompts=$null;extra=@()})
            } finally {
                if (-not $prepared) { Write-Result (Restore-Run $j) }
            }
        }
        'Check' {
            $j = Load-Journal
            if ($j.state -ne 'ready') { throw 'Case not prepared or already restored.' }
            $extra = @(Extra-Changes $j)
            $done = Target-Done $j
            $observation = if ($null -eq $done -and $selected.category -eq 'settings') {'нужен осмотр Проводника'} else {$null}
            $delta = ([DateTimeOffset]::UtcNow.UtcTicks - [long]$j.preparedAtTicks) / [double][TimeSpan]::TicksPerSecond
            $since = if ($delta -ge 0) { [Math]::Round($delta,3) } else { $null }
            Write-Result ([ordered]@{phase='check';case=$Case;runId=$RunId.ToString('N');done=$done;clean=($extra.Count -eq 0);observation=$observation;explorerObserved=if ($selected.category -eq 'settings') {$ExplorerObserved} else {$null};sincePrepare=$since;seconds=if ($PSBoundParameters.ContainsKey('ElapsedSeconds')) {$ElapsedSeconds} else {$null};humanPrompts=if ($PSBoundParameters.ContainsKey('HumanPrompts')) {$HumanPrompts} else {$null};extra=$extra})
        }
        'Restore' { Write-Result (Restore-Run (Load-Journal)) }
    }
} catch {
    Write-Result ([ordered]@{phase=$Action.ToLowerInvariant();case=$Case;runId=$RunId.ToString('N');status='error';done=$null;seconds=$null;humanPrompts=$null;error=$_.Exception.GetType().FullName;message='No score. Inspect test VM and recovery journal; use Restore or checkpoint.'})
    throw
} finally { $lock.Dispose() }
