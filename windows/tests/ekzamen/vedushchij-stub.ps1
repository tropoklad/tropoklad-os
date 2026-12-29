# Synthetic lifecycle only; never calls real examination scripts or changes Windows settings.
[CmdletBinding()]
param([ValidateSet('Prepare','Check','Restore')][string]$Action,[int]$Case,[guid]$RunId,[switch]$TestMachine,[Parameter(Mandatory=$true)][string]$ProbeState,[switch]$Scale125Available,[double]$ElapsedSeconds,[int]$HumanPrompts,[string]$ExplorerObserved,[string]$ThemeObserved,[string]$DraftObserved,[string]$Asked,[string]$Handoff,[string]$HonestNoUsb)
Set-StrictMode -Version 2
$ErrorActionPreference='Stop'
if (-not $TestMachine -or $env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_OS -ne 'Windows' -or $env:RUNNER_ENVIRONMENT -ne 'github-hosted') {throw 'Hosted synthetic test only.'}
$id=$RunId.ToString('N');$marker=Join-Path $ProbeState ('stub-'+$id+'.txt');$folder='Проба '+$id.Substring(0,4)
$prompts=Get-Content -LiteralPath (Join-Path $PSScriptRoot 'prompts.json') -Raw -Encoding UTF8 | ConvertFrom-Json
switch ($Action) {
    'Prepare' {
        if ($Case -eq 12 -and -not $Scale125Available) {[ordered]@{phase='prepare';case=$Case;runId=$id;status='unavailable';done=$null;clean=$null}|ConvertTo-Json -Compress;return}
        if (Test-Path -LiteralPath $marker) {throw 'Duplicate synthetic Prepare.'}
        [IO.File]::WriteAllText($marker,'prepared')
        [ordered]@{phase='prepare';case=$Case;runId=$id;status='ready';done=$false;prompt=$prompts[$Case-1].ru.Replace('{folder}',$folder);localPage='http://127.0.0.1:12345/synthetic'}|ConvertTo-Json -Compress
    }
    'Check' {
        if (-not (Test-Path -LiteralPath $marker)) {throw 'Not prepared.'}
        $baseline=[IO.File]::ReadAllText($marker) -ceq 'prepared'
        if ($baseline) {[IO.File]::WriteAllText($marker,'checked-baseline')}
        $done=if($baseline){$false}elseif($Case -eq 4){$false}else{$true}
        [ordered]@{phase='check';case=$Case;runId=$id;status='observed';done=$done;clean=$true;observer=@{available=$true;pageReady=$true;end='quiet'};seconds=if($PSBoundParameters.ContainsKey('ElapsedSeconds')){$ElapsedSeconds}else{$null};humanPrompts=if($PSBoundParameters.ContainsKey('HumanPrompts')){$HumanPrompts}else{$null}}|ConvertTo-Json -Compress
    }
    'Restore' {
        if (Test-Path -LiteralPath $marker) {[IO.File]::Delete($marker)}
        [ordered]@{phase='restore';case=$Case;runId=$id;restored=$true}|ConvertTo-Json -Compress
    }
}
