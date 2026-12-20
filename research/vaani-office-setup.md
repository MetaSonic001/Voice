# Vaani on the office laptop: one-time setup, then the tests

The Vaani folder runs beside today's code as a second Docker stack (project `vaani`, brain on 8100, UI on 3100,
database on 5434). It reuses today's images and models: nothing is built or downloaded. Only one stack runs at a time
(the laptop's Docker has 7.4 GB; one brain uses 3.3 GB).

Paths used below (change them if yours differ):

| | Path |
|---|---|
| Today's code (v1) | `D:\Projects\Voice-main\Voice-main` |
| Vaani (new) | `D:\Projects\Voice-vaani` |

## 1. Get the code (zip)

On GitHub, switch to the branch **`vaani`**, then Code → Download ZIP. Extract it into `D:\Projects`, so that
`D:\Projects\Voice-vaani\compose.yaml` exists (if Windows made `Voice-vaani\Voice-vaani`, move the inner folder up).

If you keep it in the office's own git: `git checkout -b vaani` in a clean copy, unzip over it, `git add -A`, commit.

## 2. Copy the files that are never in the zip

Open a normal PowerShell window and paste, one block at a time:

```powershell
$OLD = "D:\Projects\Voice-main\Voice-main"
$V   = "D:\Projects\Voice-vaani"
Copy-Item "$OLD\.env" "$V\.env"
Copy-Item "$OLD\brain\.env" "$V\brain\.env"
Copy-Item "$OLD\AU-Cert_ALL.pem" "$V\AU-Cert_ALL.pem"
robocopy "$OLD\brain\data" "$V\brain\data" /E /XD pg
```

(`robocopy` prints a table; exit codes 0–7 are fine. It copies the KB files, the recording key and the speech cache.)

Then give the Vaani stack its own name and ports, and turn the new engine on:

```powershell
Add-Content -Encoding ascii "$V\.env" "`nCOMPOSE_PROJECT_NAME=vaani`nBRAIN_PORT=8100`nUI_PORT=3100`nDB_PORT=5434`nBRAIN_IMAGE=au-voice-brain`nUI_IMAGE=au-voice-ui"
Add-Content -Encoding ascii "$V\brain\.env" "`nAGENT_ENGINE=vaani"
```

Check the images exist (both lines must show): `docker images au-voice-brain` and `docker images au-voice-ui`.

## 3. Copy the knowledge base into Vaani's database

Today's stack must be running for the first two lines (it is, if the demo is up):

```powershell
docker exec au-voice-db-1 pg_dump -U au -d au_voice -Fc -f /tmp/kb.dump
docker cp au-voice-db-1:/tmp/kb.dump "$V\kb.dump"
```

Stop today's stack (its data stays), start only Vaani's database, and restore:

```powershell
cd $OLD; docker compose stop
cd $V;   docker compose up -d --no-build db
docker cp "$V\kb.dump" vaani-db-1:/tmp/kb.dump
docker exec vaani-db-1 pg_restore -U au -d au_voice --clean --if-exists --no-owner /tmp/kb.dump
```

A few "does not exist, skipping" lines are normal.

## 4. Start Vaani

```powershell
cd $V; docker compose up -d --no-build
docker compose ps
```

Wait until `vaani-brain-1` says `healthy` (2–4 minutes), then check the engine:

```powershell
docker compose logs brain | Select-String "container ready"
```

It must show `engine=vaani`. The console is at http://localhost:3100 (optional for the tests).

## 5. The three tests (paste each whole output back)

Run in `$V`. Total: about 13 Bedrock calls.

| Id | Command | Cost |
|---|---|---|
| S4 | `docker compose stop brain`, then `Get-Content research\scripts\search_probe.py \| docker compose run --rm --no-deps -T brain python -`, then `docker compose start brain` (wait for healthy again) | free |
| A1 | `Get-Content research\scripts\agent_probe.py \| docker compose exec -T brain python -` | 5 calls |
| A2 | `Get-Content research\scripts\vaani_probe.py \| docker compose exec -T brain python -` | about 8 calls |

## Going back to today's code

```powershell
cd $V;   docker compose stop
cd $OLD; docker compose up -d
```

To turn Vaani off but keep its stack: set `AGENT_ENGINE=v1` in `$V\brain\.env`, then
`docker compose up -d --no-build --force-recreate brain`. Delete `$V\kb.dump` once step 3 worked.
