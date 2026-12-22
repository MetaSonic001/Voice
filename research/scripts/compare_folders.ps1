# What Voice-main has that Voice-vaani doesn't. Read-only: copies nothing, and prints only the NAMES of settings.
#   powershell -ExecutionPolicy Bypass -File research\scripts\compare_folders.ps1 -Main D:\Projects\Voice-main\Voice-main -Vaani D:\Projects\Voice-vaani
param([string]$Main = "D:\Projects\Voice-main\Voice-main", [string]$Vaani = "D:\Projects\Voice-vaani")
$Main = (Resolve-Path $Main).Path.TrimEnd('\'); $Vaani = (Resolve-Path $Vaani).Path.TrimEnd('\')
$skip = "node_modules", ".git", ".next", ".venv", "__pycache__", ".pytest_cache", "pg", "tts-cache", "out"
$text = ".py", ".md", ".sql", ".json", ".yaml", ".yml", ".ts", ".tsx", ".css", ".ps1", ".sh", ".txt", ".toml", ".drawio", ".conf", ".js", ".mjs", ""

function Get-Tree($root) {   # walks by hand so the big folders are never entered
    $out = @{}; $todo = New-Object System.Collections.Stack; $todo.Push((Get-Item -LiteralPath $root -Force))
    while ($todo.Count) {
        foreach ($i in Get-ChildItem -LiteralPath $todo.Pop().FullName -Force -ErrorAction SilentlyContinue) {
            if ($i.PSIsContainer) { if ($skip -notcontains $i.Name) { $todo.Push($i) } }
            else { $out[$i.FullName.Substring($root.Length + 1)] = $i }
        }
    }
    $out
}
function Get-Words($file) { ([IO.File]::ReadAllText($file.FullName) -replace '\s+', ' ').Trim() }   # ignores spaces and line endings
function Get-Keys($path) { @(Get-Content -LiteralPath $path | ForEach-Object { if ($_ -match '^\s*([A-Za-z0-9_]+)\s*=') { $Matches[1] } } | Sort-Object -Unique) }

$a = Get-Tree $Main; $b = Get-Tree $Vaani
$missing = @(); $differ = @()
foreach ($rel in $a.Keys) {
    if (-not $b.ContainsKey($rel)) { $missing += $rel; continue }
    $x = $a[$rel]; $y = $b[$rel]
    if ($x.Name -like ".env*" -and $x.Name -ne ".env.example") { continue }   # compared by name below
    if ($text -contains $x.Extension -and $x.Length -lt 5MB) { if ((Get-Words $x) -cne (Get-Words $y)) { $differ += $rel } }
    elseif ($x.Length -ne $y.Length) { $differ += $rel }   # models, audio, documents: by size
}
Write-Output "===== 1. only in main ($($missing.Count) files) ====="
$missing | Group-Object { Split-Path $_ } | Sort-Object Name | ForEach-Object {
    if ($_.Count -gt 8) { "  {0}\  ({1} files)" -f $_.Name, $_.Count } else { $_.Group | Sort-Object | ForEach-Object { "  $_" } }
}
Write-Output "===== 2. in both, but different ($($differ.Count) files; * = main's copy is newer) ====="
$differ | Sort-Object | ForEach-Object { "  {0} {1}" -f $(if ($a[$_].LastWriteTime -gt $b[$_].LastWriteTime) { "*" } else { " " }), $_ }
Write-Output "===== 3. settings main has and Vaani doesn't (names only) ====="
foreach ($rel in ".env", "brain\.env", "gateway\.env", "ui\.env") {
    if (-not (Test-Path "$Main\$rel")) { "  ${rel}: not in main"; continue }
    if (-not (Test-Path "$Vaani\$rel")) { "  ${rel}: NOT IN VAANI"; continue }
    $have = Get-Keys "$Vaani\$rel"; $lost = @(Get-Keys "$Main\$rel" | Where-Object { $have -notcontains $_ })
    "  {0}: {1}" -f $rel, $(if ($lost) { $lost -join ", " } else { "nothing missing" })
}
