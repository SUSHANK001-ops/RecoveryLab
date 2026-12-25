# Optional Windows Task Scheduler entry point. Run manually before scheduling.
# Uses only disposable data. Retains archives and reports; monitor disk space.
param(
    [int[]]$SizesMiB = @(10),
    [double]$RtoSeconds = 120,
    [double]$RpoSeconds = 180
)
$ErrorActionPreference = "Stop"
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    docker compose -p recoverylab-scale -f compose.scale.yaml up -d --wait
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    python -m recoverylab scale-benchmark --sizes-mib $SizesMiB --runs 1 --rto-seconds $RtoSeconds --rpo-seconds $RpoSeconds
    $code = $LASTEXITCODE
    exit $code
} finally {
    Pop-Location
}
