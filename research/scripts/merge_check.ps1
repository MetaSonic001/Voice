# After copying the Vaani zip over the main folder (before git commit): a read-only report to paste back.
# It changes nothing, and never prints a secret's value (keys, tokens, passwords, URLs: only "set" or "empty").
#   powershell -ExecutionPolicy Bypass -File research\scripts\merge_check.ps1 -Main D:\Projects\Voice -Zip D:\Projects\zip\Voice-vaani
param([string]$Main = "D:\Projects\Voice", [string]$Zip = "D:\Projects\zip\Voice-vaani")

function Section($t) { Write-Output ""; Write-Output "===== $t =====" }
Set-Location $Main

Section "1. git (office repo)"
Write-Output ("branch: " + (git rev-parse --abbrev-ref HEAD) + " | last commit: " + (git log -1 --format="%h %ad %s" --date=short))
$status = @(git status --short)
Write-Output ("changed files (uncommitted): " + $status.Count)
$status | ForEach-Object { ($_.Substring(3) -split '[\\/]')[0] } | Group-Object | Sort-Object Name |
    ForEach-Object { Write-Output ("  {0,-12} {1}" -f $_.Name, $_.Count) }
Write-Output "diff against the last office commit (every changed file, + and - lines):"
git diff --stat=160 HEAD | ForEach-Object { "  $_" }
$new = @(git ls-files --others --exclude-standard)
Write-Output ("new files not yet in git: " + $new.Count)

Section "2. copy check (zip vs main, file by file)"
$zipFiles = Get-ChildItem $Zip -Recurse -File
$same = 0; $diff = @(); $missing = @()
foreach ($f in $zipFiles) {
    $rel = $f.FullName.Substring($Zip.Length).TrimStart('\')
    $target = Join-Path $Main $rel
    if (-not (Test-Path $target)) { $missing += $rel; continue }
    if ((Get-FileHash $f.FullName -Algorithm SHA256).Hash -eq (Get-FileHash $target -Algorithm SHA256).Hash) { $same++ }
    else { $diff += $rel }
}
Write-Output ("zip files: " + $zipFiles.Count + " | identical in main: " + $same + " | different: " + $diff.Count + " | missing: " + $missing.Count)
$diff | Select-Object -First 30 | ForEach-Object { "  DIFFERENT  $_" }
$missing | Select-Object -First 30 | ForEach-Object { "  MISSING    $_" }

Section "3. office-only files (in office git, not in the zip: kept by robocopy)"
$zipSet = @{}
foreach ($f in $zipFiles) { $zipSet[$f.FullName.Substring($Zip.Length).TrimStart('\').Replace('\', '/')] = 1 }
$only = @(git ls-files | Where-Object { -not $zipSet.ContainsKey($_) })
Write-Output ("count: " + $only.Count)
$only | Select-Object -First 40 | ForEach-Object { "  $_" }

Section "4. .env files (names; values only for plain settings)"
$plain = 'AGENT_ENGINE|AGENT_TOOLS|LOG_CONSOLE|LLM_PROVIDER|STT_PROVIDER|TTS_PROVIDER|RERANK|VOICE_ENGINE|PIPECAT_IN_BRAIN|' +
         'COMPOSE_PROJECT_NAME|BRAIN_PORT|UI_PORT|DB_PORT|BRAIN_IMAGE|UI_IMAGE|USE_SYSTEM_CERTS|ANSWER_MODEL|AGENT_MODEL|' +
         'AGENT_REASONING_EFFORT|LLM_REASONING_SUMMARY|SEARCH_PROVIDER|FILE_STORE|MOCK_BANK'
foreach ($e in ".env", "brain\.env", "gateway\.env") {
    if (-not (Test-Path $e)) { Write-Output "$e : not there"; continue }
    Write-Output ("$e : last changed " + (Get-Item $e).LastWriteTime.ToString("yyyy-MM-dd HH:mm"))
    foreach ($line in Get-Content $e) {
        if ($line -match '^\s*([A-Z0-9_]+)\s*=(.*)$') {
            $k = $Matches[1]; $v = $Matches[2].Trim()
            if ($k -match "^($plain)$") { Write-Output "  $k=$v" }
            elseif ($v) { Write-Output "  $k (set)" } else { Write-Output "  $k (empty)" }
        }
    }
}

Section "5. docker"
Write-Output ("services: " + ((docker compose config --services) -join ", "))
docker compose ps --format "table {{.Service}}`t{{.State}}`t{{.Ports}}" | ForEach-Object { "  $_" }
Write-Output "volumes:"
docker volume ls --format "{{.Name}}" | Where-Object { $_ -match 'au-voice|pgdata|models|pii' } | ForEach-Object { "  $_" }
Write-Output "images:"
docker images --format "{{.Repository}}:{{.Tag}} {{.CreatedSince}}" | Where-Object { $_ -match 'au-voice|brain|ui' } | ForEach-Object { "  $_" }

Section "6. brain"
$api = "http://127.0.0.1:8000/api/v1"
try { Write-Output ("ready: " + ((Invoke-RestMethod "$api/health/ready" -TimeoutSec 20) | ConvertTo-Json -Compress)) }
catch { Write-Output ("ready: no answer (" + $_.Exception.Message + ")") }
try {
    $p = Invoke-RestMethod "$api/agent/system-prompt" -TimeoutSec 20
    Write-Output ("vaani system message: " + $p.sha + " (" + $p.chars + " chars) | departments " + ($p.departments -join ",") + " | tools " + $p.tools)
} catch { Write-Output ("vaani system message: no answer (" + $_.Exception.Message + ")") }
Write-Output "last brain errors (10 min):"
docker compose logs brain --since 10m 2>&1 | Select-String -Pattern "ERROR|Traceback|CRITICAL" | Select-Object -Last 15 | ForEach-Object { "  $_" }

Section "done: paste everything above back"
