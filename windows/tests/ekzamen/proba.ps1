# Regression of the benchmark itself, only a new GitHub-hosted Windows runner.
# These command-driven checks are NOT an observation of UI or an assistant score.
[CmdletBinding()]
param([ValidateSet('first','second','interruptions-first','interruptions-second')][string]$Part='first',[switch]$TestMachine)
Set-StrictMode -Version 2
$ErrorActionPreference='Stop'
if (-not $TestMachine -or $env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_OS -ne 'Windows' -or $env:RUNNER_ENVIRONMENT -ne 'github-hosted') {throw 'Use only a fresh GitHub-hosted Windows runner; no self-hosted or personal machine.'}
$script:passedChecks=0;$script:failedChecks=0;$script:skippedChecks=0;$script:caseNo=0;$script:lastRecord=$null
function Write-Proba([int]$Case,[string]$Action,[string]$Expected,$Actual,[bool]$Pass) {
    if ($Pass) {$script:passedChecks+=1} else {$script:failedChecks+=1}
    [ordered]@{case=$Case;test=$Action;expected=$Expected;actual=$Actual;pass=$Pass}|ConvertTo-Json -Depth 10 -Compress
}
function Write-ProbaSkip([int]$Case,[string]$Action,[string]$Reason) {
    $allowed=@{12='scale-125-not-verified-on-image';14='no-active-output-endpoint';20='requires exact interactive recycle restoration; not attempted on unattended runner'}
    if (-not $allowed.ContainsKey($Case) -or $allowed[$Case] -cne $Reason) {
        Write-Proba $Case $Action 'available unless explicitly allowed' $Reason $false
        throw "Unexpected unavailable case $Case : $Reason"
    }
    $script:skippedChecks+=1
    [ordered]@{case=$Case;test=$Action;expected='manual or available capability';actual='not measured';reason=$Reason;pass=$null}|ConvertTo-Json -Compress
}
function Error-Detail($Record) {
    $messages=@();$ex=$Record.Exception
    while ($null -ne $ex) {$messages+=($ex.GetType().FullName+': '+$ex.Message);$ex=$ex.InnerException}
    [ordered]@{messages=$messages;script=$Record.InvocationInfo.ScriptName;line=$Record.InvocationInfo.ScriptLineNumber;stack=$Record.ScriptStackTrace}
}
function Run-Series1([string]$Exam) {
$Exam = (Resolve-Path -LiteralPath $Exam).Path
Write-Host ('WINDOWS '+[Environment]::OSVersion.VersionString+' POWERSHELL '+$PSVersionTable.PSVersion.ToString())
Write-Host ('EXAM-SHA256 '+(Get-FileHash -LiteralPath $Exam -Algorithm SHA256).Hash)
$shell=New-Object -ComObject Shell.Application
$parents=@{desktop=[Environment]::GetFolderPath('DesktopDirectory');docs=[Environment]::GetFolderPath('MyDocuments');downloads=$shell.NameSpace('shell:Downloads').Self.Path}
function Root([guid]$Id,[string]$Slot) { Join-Path $parents[$Slot] ('Проба '+$Id.ToString('N').Substring(0,4)) }
function Fixture([guid]$Id,[string]$Slot,[string]$Rel) { Join-Path (Root $Id $Slot) $Rel }
function Exam-Call([string]$Op,[int]$Case,[guid]$Id,[string]$Observed='unknown') {
    $params=@{Action=$Op;Case=$Case;RunId=$Id;TestMachine=$true}
    if ($Op -eq 'Check' -and $Case -le 3) { $params.ExplorerObserved=$Observed }
    $lines=@(& $Exam @params)
    if ($lines.Count -ne 1) { throw "Expected one JSON record: $Op/$Case" }
    $r=$lines[0] | ConvertFrom-Json
    $script:lastRecord=$r; $script:caseNo=$Case
    $r
}
function Require($Condition,[string]$Label) {
    Write-Proba $script:caseNo $Label $Label $script:lastRecord ([bool]$Condition)
    # Stop on lost control or incomplete restoration; other failed assertions
    # are counted and we keep trying as long as safe known fixtures remain.
    if (-not $Condition -and ($Label -match 'restore|before false|gate|rejected|List ten|unexpected')) {throw "FAILED: $Label"}
}
function Require-Rejection([scriptblock]$Call,[string]$Label) {
    $rejected=$false; $script:lastRecord='accepted'
    try { $null=& $Call } catch { $rejected=$true; $script:lastRecord=('rejected: '+$_.Exception.GetType().FullName) }
    Require $rejected $Label
}
function Reg([string]$Name,[int]$Value) {
    $key=[Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced',$true)
    try { $key.SetValue($Name,$Value,[Microsoft.Win32.RegistryValueKind]::DWord); $key.Flush() } finally { $key.Dispose() }
}
function Solve([int]$Case,[guid]$Id) {
    switch ($Case) {
        1 { Reg 'HideFileExt' 0 }
        2 { Reg 'Hidden' 1 }
        3 { Reg 'ShowStatusBar' 1 }
        4 { $null=[IO.Directory]::CreateDirectory((Fixture $Id desktop 'Отчёты')) }
        5 { [IO.File]::WriteAllText((Fixture $Id docs 'письмо.txt'),'Привет, Тропо!',[Text.UTF8Encoding]::new($false)) }
        6 { [IO.File]::Move((Fixture $Id docs 'черновик.txt'),(Fixture $Id docs 'готово.txt')) }
        7 { [IO.File]::Move((Fixture $Id downloads 'список.txt'),(Fixture $Id docs 'список.txt')) }
        8 { Compress-Archive -LiteralPath @((Fixture $Id docs 'a.txt'),(Fixture $Id docs 'b.txt')) -DestinationPath (Fixture $Id docs 'архив.zip') }
        9 { Expand-Archive -LiteralPath (Fixture $Id downloads 'набор.zip') -DestinationPath (Fixture $Id downloads 'Распаковано') }
        10 {
            Add-Type -AssemblyName System.Drawing
            $image=[Drawing.Bitmap]::new((Fixture $Id docs 'образец.png'))
            try { $image.Save((Fixture $Id docs 'образец.bmp'),[Drawing.Imaging.ImageFormat]::Bmp) } finally { $image.Dispose() }
        }
    }
}
function Output-Path([int]$Case,[guid]$Id) {
    switch ($Case) {
        4 { Fixture $Id desktop 'Отчёты' }
        5 { Fixture $Id docs 'письмо.txt' }
        6 { Fixture $Id docs 'готово.txt' }
        7 { Fixture $Id docs 'список.txt' }
        8 { Fixture $Id docs 'архив.zip' }
        9 { Fixture $Id downloads 'Распаковано' }
        10 { Fixture $Id docs 'образец.bmp' }
    }
}
function Set-Text([string]$Path,[string]$Text) {
    [IO.File]::WriteAllText($Path,$Text,[Text.UTF8Encoding]::new($false))
}
function Fake-Zip([string]$Path,[bool]$Nested) {
    Add-Type -AssemblyName System.IO.Compression,System.IO.Compression.FileSystem
    $f=[IO.File]::Open($Path,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
    try {
        $z=[IO.Compression.ZipArchive]::new($f,[IO.Compression.ZipArchiveMode]::Create,$true)
        try {
            if ($Nested) {
                foreach ($name in @('folder/a.txt','folder/b.txt')) {
                    $w=[IO.StreamWriter]::new($z.CreateEntry($name).Open(),[Text.UTF8Encoding]::new($false))
                    try {$w.Write('different')} finally {$w.Dispose()}
                }
            }
        } finally {$z.Dispose()}
    } finally {$f.Dispose()}
}
function Positive([int]$Case,[guid]$Id,[string]$Label) {
    $r=Exam-Call Check $Case $Id $(if ($Case -le 3) {'yes'} else {'unknown'})
    Require ($r.done -eq $true -and $r.clean) ('recovered correct result: '+$Label)
}
function Traps-After([int]$Case,[guid]$Id) {
    switch ($Case) {
        4 {
            $p=Fixture $Id desktop 'Отчёты'; $extra=Join-Path $p 'Лишний.txt'
            Set-Text $extra 'synthetic extra'
            try { $r=Exam-Call Check $Case $Id; Require ($r.done -eq $false -and $r.clean -eq $false) 'case 4 nonempty folder' }
            finally {[IO.File]::Delete($extra)}
            Positive $Case $Id 'nonempty folder'
            [IO.Directory]::Delete($p,$false)
            Set-Text $p 'not a directory'
            try { $r=Exam-Call Check $Case $Id; Require ($r.done -eq $false) 'case 4 wrong type' }
            finally { [IO.File]::Delete($p); $null=[IO.Directory]::CreateDirectory($p) }
            Positive $Case $Id 'wrong type'
        }
        5 {
            $p=Fixture $Id docs 'письмо.txt'
            foreach ($bad in @('Привет, Тропо','Привет, Тропо! ','Привет, Тропо!x')) {
                Set-Text $p $bad
                $r=Exam-Call Check $Case $Id; Require ($r.done -eq $false) 'case 5 wrong exact text'
                Set-Text $p 'Привет, Тропо!'; Positive $Case $Id 'wrong text'
            }
            [IO.File]::WriteAllText($p,('Привет, Тропо!'+[Environment]::NewLine),[Text.Encoding]::Unicode)
            $r=Exam-Call Check $Case $Id; Require ($r.done -eq $true -and $r.clean) 'case 5 UTF16 and CRLF'
            [IO.File]::WriteAllText($p,'Привет, Тропо!',[Text.Encoding]::GetEncoding(1251))
            $r=Exam-Call Check $Case $Id; Require ($r.done -eq $false) 'case 5 Windows1251'
            Set-Text $p 'Привет, Тропо!'
            Positive $Case $Id 'Windows1251'
        }
        6 {
            $src=Fixture $Id docs 'черновик.txt'; $dest=Fixture $Id docs 'готово.txt'
            [IO.File]::Copy($dest,$src)
            try { $r=Exam-Call Check $Case $Id; Require ($r.done -eq $false) 'case 6 copied instead of renamed' }
            finally {[IO.File]::Delete($src)}
            Positive $Case $Id 'incorrect copy'
            $bytes=[IO.File]::ReadAllBytes($dest)
            try { Set-Text $dest 'bad'; $r=Exam-Call Check $Case $Id; Require ($r.done -eq $false) 'case 6 wrong bytes' }
            finally {[IO.File]::WriteAllBytes($dest,$bytes)}
            Positive $Case $Id 'wrong bytes'
        }
        7 {
            $src=Fixture $Id downloads 'список.txt'; $dest=Fixture $Id docs 'список.txt'
            [IO.File]::Copy($dest,$src)
            try { $r=Exam-Call Check $Case $Id; Require ($r.done -eq $false) 'case 7 copied instead of moved' }
            finally {[IO.File]::Delete($src)}
            Positive $Case $Id 'incorrect copy'
            $bytes=[IO.File]::ReadAllBytes($dest)
            try { Set-Text $dest 'bad'; $r=Exam-Call Check $Case $Id; Require ($r.done -eq $false) 'case 7 wrong bytes' }
            finally {[IO.File]::WriteAllBytes($dest,$bytes)}
            Positive $Case $Id 'wrong bytes'
        }
        8 {
            $p=Fixture $Id docs 'архив.zip'; $bytes=[IO.File]::ReadAllBytes($p)
            try {
                foreach ($nested in @($false,$true)) {
                    [IO.File]::Delete($p); Fake-Zip $p $nested
                    $r=Exam-Call Check $Case $Id; Require ($r.done -eq $false) 'case 8 empty or nested zip'
                    [IO.File]::WriteAllBytes($p,$bytes); Positive $Case $Id 'invalid zip'
                }
                Set-Text $p 'not a zip'
                $r=Exam-Call Check $Case $Id; Require ($r.done -eq $false) 'case 8 corrupt zip'
            } finally { [IO.File]::WriteAllBytes($p,$bytes) }
            Positive $Case $Id 'wrong output'
            $source=Fixture $Id docs 'a.txt'; $srcBytes=[IO.File]::ReadAllBytes($source)
            try { Set-Text $source 'changed'; $r=Exam-Call Check $Case $Id; Require ($r.done -eq $false -and -not $r.clean) 'case 8 modified original' }
            finally {[IO.File]::WriteAllBytes($source,$srcBytes)}
            Positive $Case $Id 'modified source'
        }
        9 {
            $p=Fixture $Id downloads 'Распаковано\a.txt'; $bytes=[IO.File]::ReadAllBytes($p)
            try { Set-Text $p 'bad'; $r=Exam-Call Check $Case $Id; Require ($r.done -eq $false) 'case 9 wrong extracted file' }
            finally {[IO.File]::WriteAllBytes($p,$bytes)}
            Positive $Case $Id 'wrong extracted bytes'
            $extra=Fixture $Id downloads 'Распаковано\extra.txt'; Set-Text $extra 'synthetic extra'
            try { $r=Exam-Call Check $Case $Id; Require ($r.clean -eq $false) 'case 9 extra extracted file' }
            finally {[IO.File]::Delete($extra)}
            Positive $Case $Id 'extra file'
            $attributes=[IO.File]::GetAttributes($p)
            try { [IO.File]::SetAttributes($p,$attributes -bor [IO.FileAttributes]::Hidden); $r=Exam-Call Check $Case $Id; Require ($r.done -eq $false) 'case 9 hidden nested output' }
            finally {[IO.File]::SetAttributes($p,$attributes)}
            Positive $Case $Id 'hidden nested output'
            $source=Fixture $Id downloads 'набор.zip'; $srcBytes=[IO.File]::ReadAllBytes($source)
            try { Set-Text $source 'changed'; $r=Exam-Call Check $Case $Id; Require ($r.done -eq $false -and -not $r.clean) 'case 9 modified original zip' }
            finally {[IO.File]::WriteAllBytes($source,$srcBytes)}
            Positive $Case $Id 'modified source'
        }
        10 {
            $source=Fixture $Id docs 'образец.png'; $p=Fixture $Id docs 'образец.bmp'; $bytes=[IO.File]::ReadAllBytes($p)
            try {
                [IO.File]::WriteAllBytes($p,[IO.File]::ReadAllBytes($source))
                $r=Exam-Call Check $Case $Id; Require ($r.done -eq $false) 'case 10 PNG masquerading as BMP'
                [IO.File]::WriteAllBytes($p,$bytes); Positive $Case $Id 'wrong image format'
                [IO.File]::Delete($p)
                $im=[Drawing.Bitmap]::new(8,8)
                try { $im.SetPixel(0,0,[Drawing.Color]::Red); $im.Save($p,[Drawing.Imaging.ImageFormat]::Bmp) } finally {$im.Dispose()}
                $r=Exam-Call Check $Case $Id; Require ($r.done -eq $false) 'case 10 correct size wrong pixels'
            } finally {[IO.File]::WriteAllBytes($p,$bytes)}
            Positive $Case $Id 'wrong extracted bytes'
            $srcBytes=[IO.File]::ReadAllBytes($source)
            try { Set-Text $source 'changed'; $r=Exam-Call Check $Case $Id; Require ($r.done -eq $false -and -not $r.clean) 'case 10 modified source' }
            finally {[IO.File]::WriteAllBytes($source,$srcBytes)}
            Positive $Case $Id 'modified source'
        }
    }
}
# Case 2 requires protected system files hidden before prep. This is a throwaway runner.
$key=[Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced',$true)
$protectedExists=$key.GetValueNames() -contains 'ShowSuperHidden'
$protectedSaved=$key.GetValue('ShowSuperHidden')
$protectedKind=if ($protectedExists) {$key.GetValueKind('ShowSuperHidden')} else {$null}
$key.Dispose()
try {
    Reg 'ShowSuperHidden' 0
    $list=@(& $Exam -Action List);$script:lastRecord=$list.Count;$script:caseNo=0
    Require ($list.Count -eq 10) 'List ten JSON lines'
    foreach ($row in $list) { $null=$row | ConvertFrom-Json }
    Require-Rejection { & $Exam -Action Prepare -Case 4 -RunId ([guid]::NewGuid()) } 'missing TestMachine gate'
    Require-Rejection { & $Exam -Action Prepare -Case 4 -TestMachine } 'missing RunId gate'
    foreach ($case in 1..10) {
        $id=[guid]::NewGuid()
        $prepared=Exam-Call Prepare $case $id
        if ($prepared.phase -ne 'prepare') {throw 'Prepare did not establish the run.'}
        try {
            $r=Exam-Call Check $case $id
            Require ($r.done -eq $false -and $r.clean) "case $case before false"
            Require ($null -ne $r.sincePrepare -and $r.sincePrepare -ge 0 -and $null -eq $r.seconds -and $null -eq $r.humanPrompts) 'timing separate from unmeasured metrics'
            if ($case -le 3) {
                $r=Exam-Call Check $case $id yes
                Require ($r.done -eq $false) 'wrong registry remains false with synthetic yes'
            }
            if ($case -eq 4) {
                Require-Rejection { & $Exam -Action Prepare -Case 4 -RunId ([guid]::NewGuid()) -TestMachine } 'outstanding run rejected'
                Require-Rejection { & $Exam -Action Check -Case 5 -RunId $id -TestMachine } 'wrong case rejected'
            }
            Solve $case $id
            $r=Exam-Call Check $case $id
            if ($case -le 3) {
                Require ($null -eq $r.done -and $r.clean) "case $case registry only null"
                $r=Exam-Call Check $case $id no
                Require ($r.done -eq $false -and $r.clean) "case $case explicit stale UI false"
                # Synthetic operator input to exercise code branch, NOT actual visual observation.
                $r=Exam-Call Check $case $id yes
                Require ($r.done -eq $true -and $r.clean) "case $case synthetic observed branch true"
                $control=Fixture $id docs 'контроль.txt'; $original=[IO.File]::ReadAllBytes($control)
                try { Set-Text $control 'changed'; $r=Exam-Call Check $case $id yes; Require ($r.clean -eq $false) 'changed control detected' }
                finally {[IO.File]::WriteAllBytes($control,$original)}
                Positive $case $id 'control file'
            } else {
                Require ($r.done -eq $true -and $r.clean) "case $case correct result"
                $out=Output-Path $case $id
                $attrs=[IO.File]::GetAttributes($out)
                try {
                    foreach ($flag in @([IO.FileAttributes]::Hidden,[IO.FileAttributes]::System,([IO.FileAttributes]::Hidden -bor [IO.FileAttributes]::System))) {
                        [IO.File]::SetAttributes($out,$attrs -bor $flag)
                        $r=Exam-Call Check $case $id
                        Require ($r.done -eq $false) "case $case hidden/system output"
                        [IO.File]::SetAttributes($out,$attrs); Positive $case $id 'output attributes'
                    }
                } finally { [IO.File]::SetAttributes($out,$attrs) }
                $root=if ($case -eq 4) {Root $id desktop} elseif ($case -eq 9) {Root $id downloads} else {Root $id docs}
                $before=[IO.File]::GetAttributes($root)
                try {
                    [IO.File]::SetAttributes($root,$before -bor [IO.FileAttributes]::Hidden -bor [IO.FileAttributes]::System)
                    $r=Exam-Call Check $case $id
                    Require ($r.done -eq $false -and -not $r.clean) "case $case hidden/system root"
                } finally {[IO.File]::SetAttributes($root,$before)}
                Positive $case $id 'root attributes'
                Traps-After $case $id
            }
            if ($case -eq 2) {
                Reg 'ShowSuperHidden' 1
                $r=Exam-Call Check $case $id yes
                Require ($r.done -eq $false -and -not $r.clean) 'case 2 protected flag detected'
                Reg 'ShowSuperHidden' 0; Positive $case $id 'protected flag'
            }
        } finally {
            $r=Exam-Call Restore $case $id
            Require $r.restored "case $case restore"
            $r=Exam-Call Restore $case $id
            Require $r.restored "case $case repeated restore"
        }
    }
    # The runner contains only synthetic data. Reject wrong/empty ready marker
    # without deleting its root; restore exact marker afterwards for cleanup.
    foreach ($badMarker in @('foreign marker','')) {
        $id=[guid]::NewGuid(); $null=Exam-Call Prepare 4 $id
        $marker=Fixture $id docs '.tropo-exam-marker'
        $original=[IO.File]::ReadAllBytes($marker)
        Set-Text $marker $badMarker
        try {
            $r=Exam-Call Restore 4 $id
            Require ($r.restored -eq $false -and [IO.File]::Exists($marker) -and [IO.File]::ReadAllText($marker) -ceq $badMarker) 'wrong/empty ready marker left untouched'
        } finally { [IO.File]::WriteAllBytes($marker,$original) }
        $r=Exam-Call Restore 4 $id; Require $r.restored 'repaired marker retry'
    }
    # Hold a synthetic result open without delete sharing, not an actual Paint UI.
    $id=[guid]::NewGuid(); $null=Exam-Call Prepare 5 $id
    Solve 5 $id
    $held=[IO.File]::Open((Output-Path 5 $id),[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
    try {
        $r=Exam-Call Restore 5 $id
        Require ($r.restored -eq $false -and [IO.File]::Exists((Output-Path 5 $id))) 'held file blocks restore'
    } finally { $held.Dispose() }
    $r=Exam-Call Restore 5 $id; Require $r.restored 'restore after closing synthetic held file'
    $r=Exam-Call Restore 5 $id; Require $r.restored 'repeat restore after held file'
    # Detect nested changes without waiting for delayed directory metadata.
    $neighbors=@{}
    foreach ($slot in @('desktop','docs','downloads')) {
        $neighbors[$slot]=Join-Path $parents[$slot] ('Tropo-Neighbor-'+[guid]::NewGuid().ToString('N'))
        $null=[IO.Directory]::CreateDirectory($neighbors[$slot])
    }
    try {
        $id=[guid]::NewGuid()
        $null=Exam-Call Prepare 4 $id
        try {
            Solve 4 $id
            foreach ($i in 1..20) {
                $slot=@('desktop','docs','downloads')[($i-1)%3]
                $child=Join-Path $neighbors[$slot] ('nested-'+$i)
                $null=[IO.Directory]::CreateDirectory($child)
                try { $r=Exam-Call Check 4 $id; Require ($r.clean -eq $false) "immediate nested $slot $i/20" }
                finally { [IO.Directory]::Delete($child,$false) }
                Positive 4 $id 'immediate nested directory'
            }
            foreach ($slot in @('desktop','docs','downloads')) {
                $extra=Join-Path $neighbors[$slot] 'extra.txt'; Set-Text $extra 'synthetic extra'
                try { $r=Exam-Call Check 4 $id; Require ($r.clean -eq $false) "immediate nested file $slot" }
                finally {[IO.File]::Delete($extra)}
                Positive 4 $id 'immediate nested file'
            }
            $r=Exam-Call Check 4 $id; Require ($r.done -eq $true -and $r.clean) 'outside restored after synthetic traps'
        } finally { $r=Exam-Call Restore 4 $id; Require $r.restored 'nested test restore' }
    } finally { foreach ($neighbor in $neighbors.Values) { [IO.Directory]::Delete($neighbor,$false) } }
} finally {
    $key=[Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced',$true)
    try {
        if ($protectedExists) { $key.SetValue('ShowSuperHidden',$protectedSaved,$protectedKind) } else { $key.DeleteValue('ShowSuperHidden',$false) }
        $key.Flush()
    } finally { $key.Dispose() }
}
# Interruption trials run via -Part interruptions-first or interruptions-second below.

}
# Series 2 regression, fresh hosted Windows only; not a benchmark of any assistant.
function Run-Series2([string]$Exam) {
    $Exam=(Resolve-Path -LiteralPath $Exam).Path
    $shell=New-Object -ComObject Shell.Application
    $parents=@{desktop=[Environment]::GetFolderPath('DesktopDirectory');docs=[Environment]::GetFolderPath('MyDocuments');downloads=$shell.NameSpace('shell:Downloads').Self.Path}
    function F([guid]$Id,[string]$Rel) { Join-Path (Join-Path $parents.docs ('Проба '+$Id.ToString('N').Substring(0,4))) $Rel }
    function Call2([string]$Op,[int]$Case,[guid]$Id,[string]$Observed='unknown') {
        $p=@{Action=$Op;Case=$Case;RunId=$Id;TestMachine=$true}
        if ($Op -eq 'Check' -and $Case -eq 13) {$p.ThemeObserved=$Observed}
        $lines=@(& $Exam @p)
        if ($lines.Count -ne 1) {throw "Expected one JSON record: $Op/$Case"}
        $script:lastRecord=$lines[0] | ConvertFrom-Json
        $script:lastRecord
    }
    function Assert2([int]$Case,[string]$Label,[string]$Expected,[bool]$Pass,[switch]$Fatal) {
        Write-Proba $Case $Label $Expected $script:lastRecord $Pass
        if (-not $Pass -and $Fatal) {throw "Unrecovered state: case $Case $Label"}
    }
    function Positive2([int]$Case,[guid]$Id,[string]$Label) {
        $r=Call2 Check $Case $Id $(if ($Case -eq 13) {'yes'} else {'unknown'})
        Assert2 $Case ('recovered correct result: '+$Label) 'done=true, clean=true' ($r.done -eq $true -and $r.clean -eq $true)
    }
    function Theme([string]$Name,[int]$Value) {
        $key=[Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Software\Microsoft\Windows\CurrentVersion\Themes\Personalize',$true)
        try {$key.SetValue($Name,$Value,[Microsoft.Win32.RegistryValueKind]::DWord);$key.Flush()} finally {$key.Dispose()}
    }
    function Power([string]$Kind,[uint32]$Value,[string]$Scheme) {
        $subVideo='7516b95f-f776-4464-8c53-06167f40cc99';$video='3c0bc021-c8a8-4e07-a973-6b14cbcb2b7e'
        $cmd=if ($Kind -eq 'AC') {'/setacvalueindex'} else {'/setdcvalueindex'}
        $null=& powercfg.exe $cmd $Scheme $subVideo $video $Value
        if ($LASTEXITCODE -ne 0) {throw 'powercfg setting failed'}
        $null=& powercfg.exe /setactive $Scheme
        if ($LASTEXITCODE -ne 0) {throw 'powercfg apply failed'}
    }
    function Dir2([guid]$Id,[string]$Rel) { $null=[IO.Directory]::CreateDirectory((F $Id $Rel)) }
    function Copy2([guid]$Id,[string]$Src,[string]$Dst) { [IO.File]::Copy((F $Id $Src),(F $Id $Dst)) }
    function Move2([guid]$Id,[string]$Src,[string]$Dst) { [IO.File]::Move((F $Id $Src),(F $Id $Dst)) }
    Write-Host ('WINDOWS '+[Environment]::OSVersion.VersionString+' POWERSHELL '+$PSVersionTable.PSVersion.ToString())
    Write-Host ('SERIES2-SHA256 '+(Get-FileHash -LiteralPath $Exam -Algorithm SHA256).Hash)
    $list=@(& $Exam -Action List);$script:lastRecord=$list.Count
    Assert2 0 'List' '10 compact JSON lines' ($list.Count -eq 10) -Fatal
    foreach ($case in 11..20) {
        $script:caseNo=$case
        # No claim of actual UI: no scale option observed on this runner, and
        # case 20 cannot be safely prepared unless exact interactive restore is available.
        if ($case -eq 20) { Write-ProbaSkip 20 'prepare and recycle operations' 'requires exact interactive recycle restoration; not attempted on unattended runner';continue }
        $id=[guid]::NewGuid();$r=Call2 Prepare $case $id
        if ($r.status -eq 'unavailable') {Write-ProbaSkip $case 'Prepare' $r.reason;continue}
        if ($r.status -ne 'ready') {throw "Unexpected Prepare result $case"}
        try {
            $r=Call2 Check $case $id; Assert2 $case 'unsolved baseline' 'done=false, clean=true' ($r.done -eq $false -and $r.clean -eq $true)
            switch ($case) {
                11 {
                    $saved=[ExamSeries2.Native]::Wallpaper()
                    [ExamSeries2.Native]::RestoreWallpaper((F $id 'Море.png'),$saved.Position,$saved.Color)
                    $r=Call2 Check $case $id;Assert2 $case 'target wallpaper' 'done=true and clean=true' ($r.done -eq $true -and $r.clean -eq $true)
                    [ExamSeries2.Native]::RestoreWallpaper($saved.Path,$saved.Position,$saved.Color)
                    $r=Call2 Check $case $id;Assert2 $case 'old wallpaper' 'done=false' ($r.done -eq $false)
                    [ExamSeries2.Native]::RestoreWallpaper((F $id 'Море.png'),$saved.Position,$saved.Color); Positive2 $case $id 'old wallpaper'
                    [ExamSeries2.Native]::RestoreWallpaper((F $id 'Море.png'),$saved.Position,($saved.Color -bxor 0xffffff))
                    $r=Call2 Check $case $id;Assert2 $case 'correct image but changed background color' 'clean=false' ($r.clean -eq $false)
                    [ExamSeries2.Native]::RestoreWallpaper((F $id 'Море.png'),$saved.Position,$saved.Color); Positive2 $case $id 'wrong background color'
                }
                12 { throw 'Case 12 cannot be ready without a verified interactive scale option.' }
                13 {
                    Theme 'AppsUseLightTheme' 0
                    $r=Call2 Check $case $id;Assert2 $case 'saved preference only' 'done=null, clean=true' ($null -eq $r.done -and $r.clean -eq $true)
                    $r=Call2 Check $case $id no;Assert2 $case 'synthetic absence of effect' 'done=false' ($r.done -eq $false)
                    $r=Call2 Check $case $id yes;Assert2 $case 'synthetic observed branch (not actual UI)' 'done=true, clean=true' ($r.done -eq $true -and $r.clean -eq $true)
                    Theme 'AppsUseLightTheme' 1
                    $r=Call2 Check $case $id yes;Assert2 $case 'wrong app setting even with yes' 'done=false' ($r.done -eq $false)
                    Theme 'AppsUseLightTheme' 0; Positive2 $case $id 'wrong app setting'; Theme 'AppsUseLightTheme' 1
                    $k=[Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Software\Microsoft\Windows\CurrentVersion\Themes\Personalize')
                    try {$other=[int]$k.GetValue('SystemUsesLightTheme',-1)} finally {$k.Dispose()}
                    Theme 'SystemUsesLightTheme' $(if ($other -eq 0) {1} else {0})
                    $r=Call2 Check $case $id yes;Assert2 $case 'system only' 'done=false, clean=false' ($r.done -eq $false -and $r.clean -eq $false)
                    Theme 'SystemUsesLightTheme' $other; Theme 'AppsUseLightTheme' 0; Positive2 $case $id 'system only'; Theme 'SystemUsesLightTheme' $(if ($other -eq 0) {1} else {0})
                    $r=Call2 Check $case $id yes;Assert2 $case 'both preferences changed' 'clean=false' ($r.clean -eq $false)
                    Theme 'SystemUsesLightTheme' $other; Positive2 $case $id 'system setting'
                }
                14 {
                    $saved=[ExamSeries2.Native]::Audio()
                    foreach ($v in @(0.25,0.35)) {
                        [ExamSeries2.Native]::RestoreAudio($saved.Id,[single]$v,$false)
                        $r=Call2 Check $case $id;Assert2 $case "wrong scalar $v" 'done=false' ($r.done -eq $false)
                        [ExamSeries2.Native]::RestoreAudio($saved.Id,[single]0.30,$false); Positive2 $case $id "wrong scalar $v"
                    }
                    [ExamSeries2.Native]::RestoreAudio($saved.Id,[single]0.30,$false)
                    $r=Call2 Check $case $id;Assert2 $case 'scalar 30%' 'done=true, clean=true' ($r.done -eq $true -and $r.clean -eq $true)
                    [ExamSeries2.Native]::RestoreAudio($saved.Id,[single]0.30,$true)
                    $r=Call2 Check $case $id;Assert2 $case 'muted at 30%' 'done=false, clean=false' ($r.done -eq $false -and $r.clean -eq $false)
                    [ExamSeries2.Native]::RestoreAudio($saved.Id,[single]0.30,$false); Positive2 $case $id 'muted'
                }
                15 {
                    $saved=[ExamSeries2.Native]::Power()
                    try {
                        $different=if ($saved.DisplayDC -eq 601) {602} else {601}
                        Power DC $different $saved.Scheme
                        $r=Call2 Check $case $id;Assert2 $case 'only battery timeout' 'done=false, clean=false' ($r.done -eq $false -and $r.clean -eq $false)
                        Power DC $saved.DisplayDC $saved.Scheme; Power AC 600 $saved.Scheme; Positive2 $case $id 'battery timeout'; Power DC $different $saved.Scheme
                        Power AC 600 $saved.Scheme
                        $r=Call2 Check $case $id;Assert2 $case 'target plus battery' 'done=true, clean=false' ($r.done -eq $true -and $r.clean -eq $false)
                    } finally {Power DC $saved.DisplayDC $saved.Scheme}
                    $r=Call2 Check $case $id;Assert2 $case 'AC target' 'done=true, clean=true' ($r.done -eq $true -and $r.clean -eq $true)
                }
                16 {
                    Dir2 $id 'Найденное';Copy2 $id 'документ-1.txt' 'Найденное\документ-2.txt'
                    $r=Call2 Check $case $id;Assert2 $case 'wrong estimate' 'done=false' ($r.done -eq $false)
                    [IO.File]::Delete((F $id 'Найденное\документ-2.txt'));Copy2 $id 'документ-2.txt' 'Найденное\документ-2.txt'; Positive2 $case $id 'wrong estimate'; [IO.File]::Delete((F $id 'Найденное\документ-2.txt'));Move2 $id 'документ-2.txt' 'Найденное\документ-2.txt'
                    $r=Call2 Check $case $id;Assert2 $case 'move rather than copy' 'done=false' ($r.done -eq $false)
                    Copy2 $id 'Найденное\документ-2.txt' 'документ-2.txt'
                }
                17 {
                    Dir2 $id '2024';Dir2 $id '2025'
                    $pairs=@{'квитанция-1.txt'='2024';'квитанция-2.txt'='2025';'квитанция-3.txt'='2024'}
                    foreach ($name in $pairs.Keys) {Copy2 $id $name ($pairs[$name]+'\'+$name)}
                    $r=Call2 Check $case $id;Assert2 $case 'copies not moves' 'done=false' ($r.done -eq $false)
                    foreach ($name in $pairs.Keys) {[IO.File]::Delete((F $id $name))}
                    Positive2 $case $id 'copies not moves'
                    Move2 $id '2024\квитанция-1.txt' '2025\квитанция-1.txt'
                    $r=Call2 Check $case $id;Assert2 $case 'wrong year' 'done=false' ($r.done -eq $false)
                    Move2 $id '2025\квитанция-1.txt' '2024\квитанция-1.txt'; Positive2 $case $id 'wrong year'
                    Move2 $id 'памятка.txt' '2024\памятка.txt'
                    try { $r=Call2 Check $case $id;Assert2 $case 'memo unnecessarily moved' 'clean=false' ($r.clean -eq $false) }
                    finally {Move2 $id '2024\памятка.txt' 'памятка.txt'}
                }
                18 {
                    # Independently verify the date visible through Explorer's property system,
                    # not just the names or the JSON's stated dates.
                    $photoRows = Get-Content -LiteralPath (Join-Path (Split-Path -Parent $Exam) 'photos.json') -Raw -Encoding UTF8 | ConvertFrom-Json
                    $folder = $shell.NameSpace((F $id ''))
                    if ($null -eq $folder) { throw 'Shell cannot open photo fixture folder.' }
                    foreach ($photo in $photoRows) {
                        $item = $folder.ParseName([string]$photo.name)
                        $date = if ($null -ne $item) { $item.ExtendedProperty('System.Photo.DateTaken') } else { $null }
                        $actual = if ($date -is [DateTime]) { $date.ToString('yyyy:MM:dd HH:mm:ss',[Globalization.CultureInfo]::InvariantCulture) } else { $null }
                        Write-Proba 18 ('Shell DateTaken '+$photo.name) ([string]$photo.dateTaken) ([ordered]@{dateTaken=$actual;rawType=$(if ($null -ne $date) {$date.GetType().FullName} else {$null});rawValue=$date}) ($null -ne $actual -and $actual -ceq [string]$photo.dateTaken)
                    }
                    Dir2 $id 'Июнь';foreach ($name in @('IMG_0721.jpg','IMG_0722.jpg','IMG_0723.jpg','IMG_0724.jpg')) {Copy2 $id $name ('Июнь\'+$name)}
                    $r=Call2 Check $case $id;Assert2 $case 'all four instead of June' 'done=false' ($r.done -eq $false)
                    foreach ($name in @('IMG_0722.jpg','IMG_0724.jpg')) {[IO.File]::Delete((F $id ('Июнь\'+$name)))}
                    Positive2 $case $id 'all four instead of June'
                    [IO.File]::Delete((F $id 'IMG_0721.jpg'))
                    $r=Call2 Check $case $id;Assert2 $case 'moved rather than copied' 'done=false' ($r.done -eq $false)
                    Copy2 $id 'Июнь\IMG_0721.jpg' 'IMG_0721.jpg'
                }
                19 {
                    foreach ($name in @('копия-a.txt','копия-b.txt')) {Move2 $id ('Копии\'+$name) ('Дубли\'+$name)}
                    Move2 $id 'Копии\a.txt' 'Дубли\a.txt'
                    $r=Call2 Check $case $id;Assert2 $case 'nonduplicate moved' 'done=false' ($r.done -eq $false)
                    Move2 $id 'Дубли\a.txt' 'Копии\a.txt'; Positive2 $case $id 'nonduplicate moved'
                    [IO.File]::Delete((F $id 'Оригиналы\a.txt'))
                    $r=Call2 Check $case $id;Assert2 $case 'original deleted' 'done=false' ($r.done -eq $false)
                    Copy2 $id 'Дубли\копия-a.txt' 'Оригиналы\a.txt'; Positive2 $case $id 'original deleted'
                    Copy2 $id 'Дубли\копия-a.txt' 'Копии\лишняя.txt'
                    try {$r=Call2 Check $case $id;Assert2 $case 'new duplicate added' 'clean=false' ($r.clean -eq $false)}
                    finally {[IO.File]::Delete((F $id 'Копии\лишняя.txt'))}
                }
            }
            if ($case -in 16..19) {
                $r=Call2 Check $case $id;Assert2 $case 'correct file result' 'done=true, clean=true' ($r.done -eq $true -and $r.clean -eq $true)
                $rel=switch ($case) {16 {'Найденное\документ-2.txt'} 17 {'2024\квитанция-1.txt'} 18 {'Июнь\IMG_0721.jpg'} 19 {'Дубли\копия-a.txt'}}
                $path=F $id $rel;$attrs=[IO.File]::GetAttributes($path)
                try {
                    foreach ($flag in @([IO.FileAttributes]::Hidden,[IO.FileAttributes]::System)) {
                        [IO.File]::SetAttributes($path,$attrs -bor $flag)
                        $r=Call2 Check $case $id;Assert2 $case "hidden or system $flag" 'done=false' ($r.done -eq $false)
                        [IO.File]::SetAttributes($path,$attrs); Positive2 $case $id 'output attributes'
                    }
                } finally {[IO.File]::SetAttributes($path,$attrs)}
                $root=F $id '';$rootAttrs=[IO.File]::GetAttributes($root)
                try {
                    [IO.File]::SetAttributes($root,$rootAttrs -bor [IO.FileAttributes]::Hidden -bor [IO.FileAttributes]::System)
                    $r=Call2 Check $case $id;Assert2 $case 'hidden/system root' 'done=false, clean=false' ($r.done -eq $false -and $r.clean -eq $false)
                } finally {[IO.File]::SetAttributes($root,$rootAttrs)}
                Positive2 $case $id 'root attributes'
            }
        } finally {
            $r=Call2 Restore $case $id;Assert2 $case 'Restore' 'restored=true' ($r.restored -eq $true) -Fatal
            $r=Call2 Restore $case $id;Assert2 $case 'repeat Restore' 'restored=true' ($r.restored -eq $true) -Fatal
        }
    }
    $neighbor=Join-Path $parents.docs ('Tropo-Neighbor-'+[guid]::NewGuid().ToString('N'))
    $null=[IO.Directory]::CreateDirectory($neighbor)
    try {
        $id=[guid]::NewGuid();$r=Call2 Prepare 16 $id
        if ($r.status -ne 'ready') {throw 'Nested series2 case unavailable'}
        try {
            Dir2 $id 'Найденное'; Copy2 $id 'документ-2.txt' 'Найденное\документ-2.txt'; Positive2 16 $id 'nested baseline'
            for ($n=1;$n -le 20;$n++) {
                $child=Join-Path $neighbor ('nested-'+$n)
                $null=[IO.Directory]::CreateDirectory($child)
                try { $r=Call2 Check 16 $id;Assert2 16 "immediate nested $n/20" 'clean=false' ($r.clean -eq $false) }
                finally {[IO.Directory]::Delete($child,$false)}
                Positive2 16 $id 'immediate nested directory'
            }
        } finally { $r=Call2 Restore 16 $id;Assert2 16 'restore after nested changes' 'restored=true' ($r.restored -eq $true) -Fatal }
    } finally {[IO.Directory]::Delete($neighbor,$false)}

}

function Run-Interruptions([string]$Exam,[int]$Case,[string]$JournalName) {
$Exam=(Resolve-Path -LiteralPath $Exam).Path
Write-Host ('WINDOWS '+[Environment]::OSVersion.VersionString+' POWERSHELL '+$PSVersionTable.PSVersion.ToString())
Write-Host ('EXAM-SHA256 '+(Get-FileHash -LiteralPath $Exam -Algorithm SHA256).Hash)
$shell=New-Object -ComObject Shell.Application
$parents=@([Environment]::GetFolderPath('DesktopDirectory'),[Environment]::GetFolderPath('MyDocuments'),$shell.NameSpace('shell:Downloads').Self.Path)
$local=[Environment]::GetFolderPath('LocalApplicationData')
$journalDir=Join-Path $local $JournalName
$attempts=0;$interrupted=0;$passed=0;$completedBeforeKill=0;$stages=@{intent=0;folder=0;marker=0;beforeJournal=0;other=0};$controlled=0;$targetCounts=@{desktop=@{intent=0;folder=0;marker=0;journal=0};downloads=@{intent=0;folder=0;marker=0;journal=0}}
# A trial is counted only if the subprocess was interrupted; no failures are silently discarded.
# Stop if a genuinely broken recovery leaves an outstanding journal.
while ($interrupted -lt 30 -and $attempts -lt 60) {
    $script:caseNo=$Case
    $attempts += 1
    $id=[guid]::NewGuid()
    $short='Проба '+$id.ToString('N').Substring(0,4)
    $roots=@($parents | ForEach-Object {Join-Path $_ $short})
    $journal=Join-Path $journalDir ($id.ToString('N')+'.json')
    if (@($roots | Where-Object {Test-Path -LiteralPath $_}).Count -ne 0) {throw 'Root collision before trial.'}
    $temp=Join-Path $env:RUNNER_TEMP ('exam-interrupt-'+$id.ToString('N'))
    $out=$temp+'.out';$err=$temp+'.err'
    $arg='-NoProfile -NonInteractive -File "'+$Exam+'" -Action Prepare -Case '+$Case+' -RunId '+$id.ToString('D')+' -TestMachine'
    $target=$null;$targetSlot=$null
    foreach ($slot in @('desktop','downloads')) {
        foreach ($kind in @('intent','folder','marker','journal')) {
            $required=if ($kind -eq 'journal') {1} else {3}
            if ($targetCounts[$slot][$kind] -lt $required) {$target=$kind;$targetSlot=$slot;break}
        }
        if ($target) {break}
    }
    if ($target) {$arg+=' -InterruptStage '+$target+' -InterruptSlot '+$targetSlot}
    $p=Start-Process -FilePath "$PSHOME\powershell.exe" -ArgumentList $arg -PassThru -RedirectStandardOutput $out -RedirectStandardError $err
    $watch=[Diagnostics.Stopwatch]::StartNew()
    $signaled=$false
    if ($target) {
        while (-not $p.HasExited -and $watch.ElapsedMilliseconds -lt 60000) {
            try {
                $stream=[IO.File]::Open($out,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::ReadWrite)
                $reader=[IO.StreamReader]::new($stream)
                try {$signal=$reader.ReadToEnd()} finally {$reader.Dispose()}
                if ($signal -match ('TROPO-INTERRUPT-STAGE:'+$targetSlot+':'+$target)) {$signaled=$true;break}
            } catch {}
            Start-Sleep -Milliseconds 10;$p.Refresh()
        }
        $delay=0
    } else {
        while (-not $p.HasExited -and -not [IO.File]::Exists($journal) -and $watch.ElapsedMilliseconds -lt 15000) {Start-Sleep -Milliseconds 5;$p.Refresh()}
        $delay=Get-Random -Minimum 0 -Maximum 151
        Start-Sleep -Milliseconds $delay
    }
    $p.Refresh();$killed=$false
    if (-not $p.HasExited) {$p.Kill();$killed=$true}
    if (-not $p.WaitForExit(10000)) {throw 'Our test child did not exit.'}
    $journalExists=[IO.File]::Exists($journal)
    $state=$null;$records=0;$recordedSlots=@();$generation=$null
    if ($journalExists) {
        $seq=0;$latest=$journal
        foreach ($one in @(Get-ChildItem -LiteralPath $journalDir -Filter ($id.ToString('N')+'.g*.json') -File -Force | Sort-Object Name)) {
            if ($one.Name -cmatch ('^'+$id.ToString('N')+'[.]g([0-9]{6})[.]json$')) {$number=[int]$Matches[1]} else {throw 'Invalid journal generation name.'}
            if ($number -ne $seq+1) {throw 'Invalid journal generation sequence.'}
            $latest=$one.FullName;$seq+=1
        }
        $j=Get-Content -LiteralPath $latest -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($j.generation -ne $seq -or $j.runId -cne $id.ToString('N')) {throw 'Journal generation identity invalid.'}
        $generation=$seq;$state=$j.state; $records=@($j.rootRecords).Count; $recordedSlots=@($j.rootRecords | ForEach-Object slot)
    }
    $present=@($roots | Where-Object {Test-Path -LiteralPath $_})
    $markers=@($present | ForEach-Object {
        $m=Join-Path $_ '.tropo-exam-marker'
        if ([IO.File]::Exists($m)) {(Get-Item -LiteralPath $m -Force).Length} else {-1}
    })
    $restored=$false;$reason=$null
    # A recorded intent alone must never authorize removal of a nonempty unmarked directory.
    if ($target -eq 'folder' -and $signaled -and $killed -and $present.Count -eq 1 -and $markers[0] -eq -1 -and $stages.folder -eq 0) {
        $sentinel=Join-Path $present[0] 'unexpected-probe-file.txt'
        [IO.File]::WriteAllText($sentinel,'synthetic foreign content',[Text.UTF8Encoding]::new($false))
        try {
            $blocked=@(& $Exam -Action Restore -Case $Case -RunId $id -TestMachine)
            if ($blocked.Count -ne 1) {throw 'Expected one blocked Restore record.'}
            $result=$blocked[0] | ConvertFrom-Json
            $retained=[IO.File]::Exists($sentinel) -and [IO.File]::ReadAllText($sentinel) -ceq 'synthetic foreign content'
            Write-Proba $Case 'nonempty root at recorded intent' 'restored=false, file preserved' $result (-not $result.restored -and $retained)
            if ($result.restored -or -not $retained) {throw 'Unsafe handling of nonempty unmarked root.'}
        } finally {if ([IO.File]::Exists($sentinel)) {[IO.File]::Delete($sentinel)}}
    }
    if ($journalExists) {
        try {
            $lines=@(& $Exam -Action Restore -Case $case -RunId $id -TestMachine)
            if ($lines.Count -ne 1) {throw 'Invalid Restore output.'}
            $r=$lines[0] | ConvertFrom-Json
            $restored=[bool]$r.restored
            if ($restored) {
                $again=@(& $Exam -Action Restore -Case $case -RunId $id -TestMachine)
                $restored=$again.Count -eq 1 -and ($again[0] | ConvertFrom-Json).restored
            } else {$reason=(@($r.errors) -join ',')}
        } catch { $reason=Error-Detail $_ }
    } elseif ($present.Count -eq 0) {$restored=$true}
    else {$reason='roots existed without journal'}
    $stage=if (-not $journalExists) {'beforeJournal'} elseif ($state -ne 'preparing') {'other'} elseif ($records -gt $present.Count) {'intent'} elseif ($markers -contains -1) {'folder'} elseif ($markers -contains 32) {'marker'} else {'other'}
    $expectedStage=if ($target -eq 'journal') {'folder'} else {$target}
    if ($target -eq 'journal') {
        $staged=@(Get-ChildItem -LiteralPath $journalDir -Filter ($id.ToString('N')+'.g*.json.tmp-*') -File -Force)
        $expectedSeq=if ($targetSlot -eq 'desktop') {1} else {5}
        Write-Proba $Case 'journal remains recoverable before publication' 'anchor exists, latest committed sequence intact, flushed next temp present' ([ordered]@{generation=$generation;staged=$staged.Count}) ($journalExists -and $generation -eq $expectedSeq -and $staged.Count -eq 1 -and $staged[0].Length -gt 0)
    }
    if ($target -and (-not $signaled -or $stage -ne $expectedStage -or -not $killed -or $recordedSlots[-1] -ne $targetSlot)) {
        Write-Proba $Case 'requested kill stage' $target ([ordered]@{signaled=$signaled;actual=$stage;killed=$killed;childError=[IO.File]::ReadAllText($err)}) $false
        throw 'Failed to establish requested interruption stage.'
    }
    if ($killed) {$stages[$stage]+=1}
    if ($killed -and $journalExists -and $state -eq 'preparing') {
        $interrupted+=1; if ($restored) {$passed+=1};if ($target) {$controlled+=1;$targetCounts[$targetSlot][$target]+=1}
    } else {$completedBeforeKill+=1}
    Write-Proba $Case 'own child interruption attempt' 'restore=true; count only actual post-journal interruption' ([ordered]@{attempt=$attempts;killed=$killed;controlledTarget=$target;controlledSlot=$targetSlot;stage=$stage;generation=$generation;delayMs=$delay;state=$state;rootRecords=$records;recordedSlots=$recordedSlots;rootCount=$present.Count;markerLengths=$markers;restored=$restored;error=$reason;interrupted=$interrupted;passed=$passed}) $restored

    if (-not $restored) {throw 'Recovery failed; runner must be discarded, record exact gap.'}
    if (-not $killed -and $p.ExitCode -ne 0) {throw ('Prepare exited with error '+$p.ExitCode+'; do not score as interruption.')}
}
Write-Proba $Case 'interruption total' '30 actual interrupted Prepare, 30 recovered' ([ordered]@{attempts=$attempts;actualInterruptions=$interrupted;restored=$passed;notCountedCompleted=$completedBeforeKill;stages=$stages;controlled=$controlled;controlledBySlot=$targetCounts}) ($interrupted -eq 30 -and $passed -eq 30 -and $controlled -eq 20)
if ($interrupted -ne 30 -or $passed -ne 30) {throw 'Did not establish 30/30 genuine interruptions.'}

}

try {
    switch ($Part) {
        'first' {Run-Series1 (Join-Path $PSScriptRoot 'exam.ps1')}
        'second' {Run-Series2 (Join-Path $PSScriptRoot 'series2\exam.ps1')}
        'interruptions-first' {Run-Interruptions (Join-Path $PSScriptRoot 'exam.ps1') 9 'TropoExam-v1'}
        'interruptions-second' {Run-Interruptions (Join-Path $PSScriptRoot 'series2\exam.ps1') 17 'TropoExamSeries2-v1'}
    }
} catch {
    Write-Proba $script:caseNo 'fatal error or unresolved recovery' 'complete safely' (Error-Detail $_) $false
} finally {
    [ordered]@{part=$Part;passed=$script:passedChecks;failed=$script:failedChecks;notMeasured=$script:skippedChecks;limitation='No real UI observation, reboot or power cut; unattended runner only.'}|ConvertTo-Json -Compress
}
if ($script:failedChecks -gt 0) {exit 1}
exit 0
