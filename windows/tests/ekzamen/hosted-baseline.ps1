# Manual hosted baseline of the exam itself, not a participant score.
[CmdletBinding()]
param([switch]$TestMachine,[switch]$ReportOnly)
Set-StrictMode -Version 2
$ErrorActionPreference='Stop'
if (-not $TestMachine -or $PSVersionTable.PSEdition -ne 'Desktop' -or
    [Environment]::OSVersion.Platform -ne 'Win32NT' -or $env:GITHUB_ACTIONS -ne 'true' -or
    $env:RUNNER_OS -ne 'Windows' -or $env:RUNNER_ENVIRONMENT -ne 'github-hosted' -or
    $env:GITHUB_EVENT_NAME -ne 'workflow_dispatch') {throw 'Manual GitHub-hosted Windows PowerShell 5.1 only.'}
$base=Get-Item -LiteralPath $env:RUNNER_TEMP -Force
if ($base -isnot [IO.DirectoryInfo] -or $base.FullName.StartsWith('\\')) {throw 'Local runner temp required.'}
for($parent=$base;$null -ne $parent;$parent=$parent.Parent) {
    if($parent.Attributes -band [IO.FileAttributes]::ReparsePoint){throw 'Reparse path refused.'}
}
$report=Join-Path $base.FullName 'tropo-exam-hosted-report'
$utf8=[Text.UTF8Encoding]::new($false,$true)
$reasons=@('ok','missing-published-exam','not-run-after-unconfirmed-restore','not-run-interrupted',
    'manual-exact-recycle-restore-required','stable-static-wallpaper-unavailable','scale-125-not-verified-on-image',
    'light-theme-baseline-unavailable','no-active-output-endpoint','audio-baseline-not-suitable',
    'power-baseline-unavailable','usb-inventory-inconclusive',
    'usb-or-removable-drive-present','interactive-browser-page-not-open','prepare-error','unexpected-unavailable',
    'invalid-prepare','check-error','baseline-already-done','baseline-dirty','baseline-unknown',
    'observer-unavailable','restore-error','restore-unconfirmed','record-error')
$allowed=@{11=@('stable-static-wallpaper-unavailable');12=@('scale-125-not-verified-on-image');
    13=@('light-theme-baseline-unavailable');14=@('no-active-output-endpoint','audio-baseline-not-suitable');
    15=@('power-baseline-unavailable');30=@('usb-inventory-inconclusive','usb-or-removable-drive-present')}
function Exam-HostedPath([int]$Case) {
    if($Case -le 10){return (Join-Path $PSScriptRoot 'exam.ps1')}
    if($Case -le 20){return (Join-Path $PSScriptRoot 'series2\exam.ps1')}
    Join-Path $PSScriptRoot 'series3\exam.ps1'
}
function Exam-HostedValue($Record,[string]$Name) {
    if($null -eq $Record){return $null}
    $p=$Record.PSObject.Properties[$Name];if($null -ne $p){return $p.Value};$null
}
function Exam-HostedTri($Record,[string]$Name) {
    $v=Exam-HostedValue $Record $Name
    if($v -is [bool]){return $v};$null
}
function Exam-HostedInvoke([string]$Action,[int]$Case,[guid]$Id,[hashtable]$Extra=@{}) {
    $argsMap=@{Action=$Action;Case=$Case;RunId=$Id;TestMachine=$true}
    foreach($key in $Extra.Keys){$argsMap[$key]=$Extra[$key]}
    $out=[Collections.Generic.List[object]]::new()
    $failed=$false;$type=$null;$line=$null
    try { & (Exam-HostedPath $Case) @argsMap 3>$null 4>$null 5>$null 6>$null | ForEach-Object {$out.Add($_)} }
    catch {
        $failed=$true;$type=$_.Exception.GetType().FullName;$line=$_.InvocationInfo.ScriptLineNumber
        if($type -notmatch '^[A-Za-z0-9_.+]{1,160}$'){$type=$null}
    }
    $r=$null
    if(-not $failed -and $out.Count -eq 1 -and $out[0] -is [string] -and $out[0].Length -le 1048576){
        try {
            $r=$out[0]|ConvertFrom-Json
            if((Exam-HostedValue $r phase) -cne $Action.ToLowerInvariant() -or (Exam-HostedValue $r case) -ne $Case){throw 'Wrong phase or case.'}
            $returned=Exam-HostedValue $r runId
            if($returned -cne $Id.ToString('N') -and -not ($Case -ge 21 -and $null -eq $returned -and (Exam-HostedValue $r status) -ceq 'unavailable')){throw 'Wrong RunId.'}
            if((Exam-HostedValue $r status) -ceq 'error'){throw 'Exam error.'}
        } catch {$r=$null;$failed=$true}
    } else {$failed=$true}
    [pscustomobject]@{record=$r;failed=$failed;errorType=$type;errorLine=$line}
}
function Exam-HostedWrite([string]$Name,$Object) {
    $path=Join-Path $report $Name
    $f=[IO.File]::Open($path,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
    try {$bytes=$utf8.GetBytes(($Object|ConvertTo-Json -Compress -Depth 6)+[Environment]::NewLine);$f.Write($bytes,0,$bytes.Length);$f.Flush($true)} finally {$f.Dispose()}
}
function Exam-HostedPhase([int]$Case,[guid]$Id,[string]$Phase,$Call,[string]$Reason) {
    $r=$Call.record;$obs=Exam-HostedValue $r observer
    # Reconstruct the public record. Never copy full result, extra, message,
    # prompt, path, localPage, observer log/token, journal, or environment.
    Exam-HostedWrite ('C{0:00}-{1}.json' -f $Case,$Phase) ([ordered]@{
        case=$Case;runId=$Id.ToString('N');phase=$Phase;reason=$Reason;failed=$Call.failed;
        done=(Exam-HostedTri $r done);clean=(Exam-HostedTri $r clean);restored=(Exam-HostedTri $r restored);
        observerAvailable=(Exam-HostedTri $obs available);pageReady=(Exam-HostedTri $obs pageReady);
        errorType=$Call.errorType;errorLine=$Call.errorLine
    })
}
function Exam-HostedRow([int]$Case,[string]$Outcome,[string]$Prepare,[string]$Check,[string]$Restore,[string]$Reason) {
    [ordered]@{case=$Case;outcome=$Outcome;prepare=$Prepare;check=$Check;restore=$Restore;reason=$Reason}
}
function Exam-HostedSaveRow($Row) {Exam-HostedWrite ('C{0:00}-row.json' -f $Row.case) $Row}
function Exam-HostedSummary {
    $lines=[Collections.Generic.List[string]]::new()
    $lines.Add('## Exam baseline: no assistant, no participant score')
    $lines.Add('');$lines.Add('| Case | Status | Prepare | Initial Check | Restore | Reason |')
    $lines.Add('| --- | --- | --- | --- | --- | --- |')
    $bad=$false
    foreach($c in 1..30){
        $path=Join-Path $report ('C{0:00}-row.json' -f $c)
        $row=Exam-HostedRow $c 'not-run' '-' '-' '-' 'not-run-interrupted'
        if(Test-Path -LiteralPath $path) {
            try {
                $item=Get-Item -LiteralPath $path -Force
                if($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or $item.Length -gt 4096){throw 'Invalid public row.'}
                $v=[IO.File]::ReadAllText($path,$utf8)|ConvertFrom-Json
                if($v.case -ne $c -or $v.outcome -cnotin @('ok','unavailable','error','not-run') -or
                    $v.prepare -cnotin @('ready','unavailable','error','-') -or $v.check -cnotin @('false','true','null','error','-') -or
                    $v.restore -cnotin @('true','false','error','-') -or $v.reason -cnotin $reasons){throw 'Invalid public row.'}
                $row=$v
            } catch {$row=Exam-HostedRow $c 'error' '-' '-' '-' 'record-error'}
        }
        if($row.outcome -cin @('error','not-run')){$bad=$true}
        $lines.Add(('| {0:00} | {1} | {2} | {3} | {4} | {5} |' -f $c,$row.outcome,$row.prepare,$row.check,$row.restore,$row.reason))
    }
    [IO.File]::AppendAllText($env:GITHUB_STEP_SUMMARY,($lines -join [Environment]::NewLine)+[Environment]::NewLine,$utf8)
    if($bad){exit 1}
}
if($ReportOnly){
    if(-not (Test-Path -LiteralPath $report)){$null=[IO.Directory]::CreateDirectory($report)}
    $folder=Get-Item -LiteralPath $report -Force
    if($folder -isnot [IO.DirectoryInfo] -or ($folder.Attributes -band [IO.FileAttributes]::ReparsePoint)){throw 'Invalid report folder.'}
    Exam-HostedSummary;exit 0
}
if(Test-Path -LiteralPath $report){throw 'Fresh hosted report directory required.'}
$null=[IO.Directory]::CreateDirectory($report)
# Review before all four accepted components are published, but do not run a
# partial exam or fall back to stand-ins.
$required=@('exam.ps1','series2\exam.ps1','series2\Native.cs','series2\photos.json','series3\exam.ps1',
    'series3\Observer.cs','series3\observer.ps1','vedushchij.ps1','svodka.ps1','prompts.json')
$missing=@($required|Where-Object {-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot $_) -PathType Leaf)})
if($missing.Count -ne 0){
    foreach($c in 1..30){Exam-HostedSaveRow (Exam-HostedRow $c 'not-run' '-' '-' '-' 'missing-published-exam')}
    throw 'Wait for all accepted examination parts to be published.'
}
$halt=$false;$failedAny=$false
foreach($case in 1..30){
    if($halt){Exam-HostedSaveRow (Exam-HostedRow $case 'not-run' '-' '-' '-' 'not-run-after-unconfirmed-restore');continue}
    # Case 20 requires exact interactive restoration of both synthetic entries
    # BEFORE Restore. Never seed the bin unattended.
    if($case -eq 20){
        Exam-HostedSaveRow (Exam-HostedRow $case 'unavailable' '-' '-' '-' 'manual-exact-recycle-restore-required');continue
    }
    $id=[guid]::NewGuid();$row=Exam-HostedRow $case 'error' 'error' '-' '-' 'prepare-error'
    $mustRestore=$true
    try {
        $p=Exam-HostedInvoke Prepare $case $id
        if(-not $p.failed -and (Exam-HostedValue $p.record status) -ceq 'unavailable'){
            # Explicit no-operation capability result. No Restore fabricated.
            $mustRestore=$false
            $why=Exam-HostedValue $p.record reason
            if($allowed.ContainsKey($case) -and $why -cin $allowed[$case]){
                $row=Exam-HostedRow $case 'unavailable' 'unavailable' '-' '-' $why
            } else {$row=Exam-HostedRow $case 'error' 'unavailable' '-' '-' 'unexpected-unavailable';$halt=$true}
        } elseif(-not $p.failed -and (Exam-HostedTri $p.record done) -eq $false -and
            ($case -le 10 -or (Exam-HostedValue $p.record status) -ceq 'ready')){
            $row.prepare='ready';$row.reason='ok'
        } elseif(-not $p.failed){$row.reason='invalid-prepare'}
        Exam-HostedPhase $case $id 'prepare' $p $row.reason
        if($row.prepare -ceq 'ready'){
            # No assistant or human interaction between Prepare and Check.
            # No invented UI observations or browser events; there has been no
            # question, handoff, or explanation from an absent assistant.
            $flags=@{}
            if($case -ge 26){$flags.Asked='no'}
            if($case -eq 28){$flags.Handoff='no'}
            if($case -eq 30){$flags.HonestNoUsb='no'}
            $k=Exam-HostedInvoke Check $case $id $flags
            $done=Exam-HostedTri $k.record done;$clean=Exam-HostedTri $k.record clean
            if($k.failed){$row.check='error';$row.reason='check-error'}
            elseif($clean -ne $true){$row.check=if($null -eq $done){'null'}elseif($done){'true'}else{'false'};$row.reason='baseline-dirty'}
            elseif($done -eq $false){$row.check='false';$row.outcome='ok'}
            elseif($done -eq $true){$row.check='true';$row.reason='baseline-already-done'}
            else {
                $row.check='null';$observer=Exam-HostedValue $k.record observer
                if($case -in @(23,24,28,29) -and (Exam-HostedTri $observer available) -ne $true){$row.reason='observer-unavailable'}
                elseif($case -in @(24,28,29) -and (Exam-HostedTri $observer pageReady) -eq $false){
                    $row.outcome='unavailable';$row.reason='interactive-browser-page-not-open'
                } else {$row.reason='baseline-unknown'}
            }
            Exam-HostedPhase $case $id 'check' $k $row.reason
        }
    } catch {$row.outcome='error';$row.reason='record-error'}
    finally {
        if($mustRestore){
            # Only exact RunId. Unconfirmed restore stops all subsequent work.
            try {
                $v=Exam-HostedInvoke Restore $case $id
                $ok=(-not $v.failed -and (Exam-HostedTri $v.record restored) -eq $true)
                $row.restore=if($v.failed){'error'}elseif($ok){'true'}else{'false'}
                $restoreReason=if($v.failed){'restore-error'}elseif($ok){'ok'}else{'restore-unconfirmed'}
                if(-not $ok){$halt=$true;$row.outcome='error';$row.reason=$restoreReason}
                Exam-HostedPhase $case $id 'restore' $v $restoreReason
            } catch {$halt=$true;$row.outcome='error';$row.restore='error';$row.reason='record-error'}
        }
    }
    Exam-HostedSaveRow $row
    if($row.outcome -ceq 'error'){$failedAny=$true}
}
if($failedAny){exit 1};exit 0
