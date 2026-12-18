# Office laptop: the Phase 1 baseline in one command (research/office-tests.md, tests L1 and B1a).
#
#   powershell -ExecutionPolicy Bypass -File research\scripts\run-office-tests.ps1
#
# What it does, in order:
#   1. rebuilds and starts the brain (the demo brain on :8000 restarts), waits until it is ready
#   2. L1  hedging probe: 8 product questions, about 16 Bedrock requests
#   3. B1a smoke pack on Bedrock, live, capped at 60 LLM requests
# Results are printed and saved under research\results\ (one file per test). Paste the two SUMMARY parts back.
# Paid: at most ~76 Bedrock requests in total. Nothing else.
#
# Temporary: delete this file once the plan's Phase 2 has its numbers (research/plan.md, rule 2).

$ErrorActionPreference = "Continue"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $root
$stamp = Get-Date -Format "yyyy-MM-dd_HHmm"
$results = Join-Path $root "research\results"
New-Item -ItemType Directory -Force $results | Out-Null

Write-Host "== 1/3 rebuilding the brain (about 1-2 min)" -ForegroundColor Cyan
docker compose up -d --build brain
$ready = $false
for ($i = 0; $i -lt 60; $i++) {
    try {
        Invoke-WebRequest -UseBasicParsing -TimeoutSec 4 "http://127.0.0.1:8000/health/ready" | Out-Null
        $ready = $true
        break
    } catch { Start-Sleep -Seconds 5 }
}
if (-not $ready) { Write-Host "Brain not ready after 5 min. Check: docker compose logs brain --tail 50" -ForegroundColor Red; exit 1 }
Write-Host "brain ready; waiting 60 s for the models to warm up"
Start-Sleep -Seconds 60

Write-Host "`n== 2/3 L1 hedging probe (~16 Bedrock requests)" -ForegroundColor Cyan
$l1 = Join-Path $results "L1-hedge-$stamp.txt"
Get-Content (Join-Path $PSScriptRoot "hedge_probe.py") | docker compose exec -T brain python - | Tee-Object -Variable l1out
$l1out | Out-File -Encoding utf8 $l1

Write-Host "`n== 3/3 B1a smoke pack on Bedrock (24 conversations, max 60 LLM requests; several minutes)" -ForegroundColor Cyan
$b1 = Join-Path $results "B1a-smoke-$stamp.txt"
docker compose --profile test run --rm tester python -m tests run conversation --set pack=smoke --set mode=live --set max_live_calls=60 | Tee-Object -Variable b1out
$b1out | Out-File -Encoding utf8 $b1

Write-Host "`n== done" -ForegroundColor Green
Write-Host "Saved: $l1"
Write-Host "Saved: $b1"
Write-Host "Paste both files' contents (or at least the SUMMARY of L1 and the last 30 lines of B1a) into the chat."
