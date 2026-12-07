[CmdletBinding()]
param(
    [ValidateSet('Quick','Full')][string]$Mode = 'Quick',
    [switch]$Provision,
    [ValidateSet(1,2,4,6)][int]$Threads = 2
)
$ErrorActionPreference = 'Stop'
$project = Split-Path $PSScriptRoot -Parent
$python = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    throw "Create the experiment environment from experiments/requirements.lock first. The release app does not use it."
}
function Invoke-Experiment([string[]]$arguments, [switch]$AllowFailure) {
    & $python @arguments
    if ($LASTEXITCODE -ne 0) {
        $message = "Experiment exited $LASTEXITCODE. Arguments: $arguments"
        if ($AllowFailure) { Write-Warning $message }
        else { throw $message }
    }
}
Push-Location -LiteralPath $project
try {
    $stamp = Get-Date -Format yyyyMMdd-HHmmss
    if ($Provision) {
        $artifactSet = if ($Mode -eq 'Full') { 'all' } else { 'core' }
        Invoke-Experiment @('experiments/provision.py',$artifactSet)
        if ($Mode -eq 'Full') { Invoke-Experiment @('experiments/provision_encoders.py') -AllowFailure }
    }
    Invoke-Experiment @('experiments/e5_parity.py','--threads',"$Threads",'--output',"experiments/results/e5-parity-$stamp.json")
    if ($Mode -eq 'Quick') {
        Invoke-Experiment @('experiments/benchmark_generation.py','--run',"generation-quick-$stamp",'--threads',"$Threads",'--models','qwen3-06b-q4','--repeats','1')
    }
    else {
        Invoke-Experiment @('experiments/benchmark_encoders.py','--run',"encoders-full-$stamp",'--threads',"$Threads")
        Invoke-Experiment @('experiments/benchmark_generation.py','--run',"generation-full-$stamp",'--threads',"$Threads") -AllowFailure
        Invoke-Experiment @('experiments/benchmark_genai.py','--run',"genai-cpu-win-$stamp",'--threads',"$Threads") -AllowFailure
        $passages = 'corpus/derived/passages.jsonl'
        $labels = 'corpus/labels.jsonl'
        if (-not (Test-Path -LiteralPath $passages)) {
            throw "Create actual source passages with corpus/extract_passages.py. See docs/corpus.md."
        }
        $synthetic = "corpus-dev-full-$stamp"
        $frozen = "corpus-granite-full-$stamp"
        $devFusion = "experiments/results/fusion-development-$stamp.json"
        Invoke-Experiment @('experiments/benchmark_encoders.py','--run',$synthetic,'--split','dev','--origin','synthetic','--passages',$passages,'--labels',$labels,'--backends','onnx-fp32','static-native','static-onnx','--threads',"$Threads",'--repeats','1')
        Invoke-Experiment @('experiments/tune_fusion.py','--ranks',"experiments/results/$synthetic.jsonl",'--output',$devFusion)
        Invoke-Experiment @('experiments/benchmark_encoders.py','--run',$frozen,'--split','all','--passages',$passages,'--labels',$labels,'--models','ibm-granite/granite-embedding-107m-multilingual','--backends','onnx-fp32','--threads',"$Threads",'--repeats','1')
        $ranks = "experiments/results/$frozen.jsonl"
        Invoke-Experiment @('experiments/tune_fusion.py','--ranks',$ranks,'--profile',$devFusion,'--split','test','--output',"experiments/results/fusion-held-out-$stamp.json")
        Invoke-Experiment @('experiments/benchmark_corpus_answers.py','reranking','--run',"corpus-rerank-$stamp",'--frozen',$ranks,'--freeze-model','ibm-granite/granite-embedding-107m-multilingual','--max-per-group','0','--threads',"$Threads")
        Invoke-Experiment @('experiments/benchmark_corpus_answers.py','qa','--run',"corpus-qa-$stamp",'--frozen',$ranks,'--freeze-model','ibm-granite/granite-embedding-107m-multilingual','--max-per-group','0','--threads',"$Threads")
        Invoke-Experiment @('experiments/benchmark_corpus_generation.py','--run',"generation-corpus-$stamp",'--frozen',$ranks,'--threads',"$Threads")
    }
    Invoke-Experiment @('experiments/report_models.py')
}
finally {
    Pop-Location
}
