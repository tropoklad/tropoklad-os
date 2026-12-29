# Fallback only for the hosted leader probe before the accepted svodka is published.
param([Parameter(Mandatory=$true)][string]$InputFolder)
Set-StrictMode -Version 2
$ErrorActionPreference='Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_OS -ne 'Windows' -or $env:RUNNER_ENVIRONMENT -ne 'github-hosted') {throw 'Hosted synthetic test only.'}
& { foreach($dir in @(Get-ChildItem -LiteralPath $InputFolder -Directory)) {
    $done=0;$measured=0;$unknown=0;$count=0
    foreach($f in @(Get-ChildItem -LiteralPath $dir.FullName -File -Filter '*.jsonl')) {
        $rows=@(Get-Content -LiteralPath $f.FullName -Encoding UTF8 | ForEach-Object {$_ | ConvertFrom-Json})
        $r=$rows[0];$count++
        if ($null -eq $r.done) {$unknown++} else {$measured++;if ($r.done) {$done++}}
    }
    [pscustomobject][ordered]@{Subject=$dir.Name;Scope='total';Done=$done;Attempts=$count;Measured=$measured;NotMeasured=$unknown;CleanDone=$done;RestoreUnknown=0}
} } | ConvertTo-Csv -NoTypeInformation
