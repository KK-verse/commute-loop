# Run in a dedicated PowerShell terminal. See routing/README.md for graph inputs.
param(
    [Parameter(Mandatory)][string]$DataDirectory,
    [switch]$Build
)
$ErrorActionPreference = "Stop"
Push-Location -LiteralPath $DataDirectory
try {
    $bin = Join-Path (Get-Location) "binding_napi_v8"
    $profile = "osrm-backend-26.11.0/profiles/car.lua"
    if ($Build) {
        if (-not (Test-Path -LiteralPath "noida.osm.pbf") -or -not (Test-Path -LiteralPath $profile)) {
            throw "Missing noida.osm.pbf or the matching OSRM car profile."
        }
        if (Get-ChildItem -Filter "noida.osrm*") {
            throw "Use a fresh data directory to build a graph without overwriting existing data."
        }
        & (Join-Path $bin "osrm-extract.exe") noida.osm.pbf -t 3 -p $profile
        if ($LASTEXITCODE) { throw "OSRM extract failed." }
        & (Join-Path $bin "osrm-partition.exe") noida.osrm -t 3
        if ($LASTEXITCODE) { throw "OSRM partition failed." }
        & (Join-Path $bin "osrm-customize.exe") noida.osrm -t 3
        if ($LASTEXITCODE) { throw "OSRM customize failed." }
    }
    & (Join-Path $bin "osrm-routed.exe") --algorithm mld --ip 127.0.0.1 --port 5005 --threads 2 --verbosity WARNING noida.osrm
    if ($LASTEXITCODE) { throw "OSRM server exited with an error." }
} finally {
    Pop-Location
}
