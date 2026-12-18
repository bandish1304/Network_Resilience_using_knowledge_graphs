$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$neoHome = Join-Path $project '.local\neo4j-community-2026.10.2'
$javaHome = Join-Path $project '.local\zulu21.54.201-ca-jdk21.0.13.1-win_x64'
$credentialPath = Join-Path $project '.local\neo4j-credentials.env'
$schemaPath = Join-Path $PSScriptRoot 'schema.cypher'
$shell = Join-Path $neoHome 'bin\cypher-shell.bat'

if (-not (Test-Path -LiteralPath $shell) -or -not (Test-Path -LiteralPath $javaHome)) {
    throw 'The local Neo4j or Java installation is missing. See docs\neo4j_setup.md.'
}
if (-not (Test-Path -LiteralPath $credentialPath)) {
    throw 'The local Neo4j credentials file is missing. See docs\neo4j_setup.md.'
}

$passwordEntry = Get-Content -LiteralPath $credentialPath |
    Where-Object { $_ -like 'NEO4J_PASSWORD=*' } |
    Select-Object -First 1
if (-not $passwordEntry) {
    throw 'The local credentials file has no NEO4J_PASSWORD entry.'
}

$env:JAVA_HOME = $javaHome
$env:NEO4J_HOME = $neoHome
$env:PATH = (Join-Path $javaHome 'bin') + ';' + $env:PATH
$env:NEO4J_PASSWORD = $passwordEntry.Substring('NEO4J_PASSWORD='.Length)
try {
    & $shell -a 'bolt://localhost:7687' -u 'neo4j' --history 'disable' -f $schemaPath
    if ($LASTEXITCODE -ne 0) {
        throw "Schema application failed with exit code $LASTEXITCODE."
    }
    Write-Output 'Neo4j schema constraints and indexes applied.'
}
finally {
    Remove-Item Env:\NEO4J_PASSWORD -ErrorAction SilentlyContinue
}
