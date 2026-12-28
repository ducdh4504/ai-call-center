$ErrorActionPreference = 'Stop'

Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem

$root = Split-Path -Parent $PSScriptRoot
$cache = Join-Path $root '.cache'
$rootFiles = @(
    '.dockerignore', '.env.example', '.gitattributes', '.gitignore', 'Dockerfile', 'README.md',
    'docker-compose.yml', 'docker-compose.ava.yml', 'go.mod', 'go.sum',
    'infrastructure/asterisk/Dockerfile', 'infrastructure/ava/Dockerfile',
    'infrastructure/ava/LICENSE', 'infrastructure/ava/ai-agent.yaml',
    'web/index.html', 'web/package.json', 'web/package-lock.json', 'web/tsconfig.json'
)

function Test-SourcePath([string]$file) {
    if ($file -match '(^|/)(?:\.git|\.cache|node_modules|dist|bin|data|recordings|uploads|private|secrets|__pycache__)(?:/|$)' -or
        $file -match '(^|/)\.{1,2}(?:/|$)' -or
        ($file -match '(^|/)\.env(?:$|\.)' -and $file -cne '.env.example')) {
        return $false
    }
    if ($file -cin $rootFiles) { return $true }
    return $file -cmatch '^(?:cmd|internal)/(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\.go$' -or
        $file -cmatch '^docs/(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\.md$' -or
        $file -cmatch '^web/(?:src/(?:[A-Za-z0-9_.-]+/)*|)[A-Za-z0-9_.-]+\.(?:ts|svelte|css)$' -or
        $file -cmatch '^scripts/[A-Za-z0-9_.-]+\.ps1$' -or
        $file -cmatch '^infrastructure/ava/[A-Za-z0-9_.-]+\.py$' -or
        $file -cmatch '^infrastructure/asterisk/[A-Za-z0-9_.-]+\.sh$' -or
        $file -cmatch '^infrastructure/asterisk/config/(?:ari|asterisk|cdr|cel|demo-pjsip|extensions|http|manager|modules|pjsip|rtp)\.conf$'
}

function Test-RegularSource([string]$file) {
    $current = $root
    foreach ($component in $file.Split('/')) {
        $current = Join-Path $current $component
        if (!(Test-Path -LiteralPath $current)) { return $false }
        $item = Get-Item -LiteralPath $current -Force
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { return $false }
    }
    return !$item.PSIsContainer
}

$files = @(git -C $root -c core.quotepath=false ls-files --cached --others --exclude-standard)
if ($LASTEXITCODE -ne 0) { throw 'Could not list source files.' }
$selected = @($files | Sort-Object -Unique | Where-Object { (Test-SourcePath $_) -and (Test-RegularSource $_) })
if ($selected.Count -eq 0 -or 'go.mod' -cnotin $selected) { throw 'Source manifest is empty or incomplete.' }
if ('.env.example' -cin $selected) {
    foreach ($line in [IO.File]::ReadAllLines((Join-Path $root '.env.example'))) {
        if ($line -match '^\s*(?:export\s+)?[A-Z0-9_]+_(?:PASSWORD|API_KEY|TOKEN|SECRET)\s*=(.*)$' -and
            $Matches[1].Trim() -notin @('', '""', "''")) {
            throw 'The environment template contains a populated credential field.'
        }
    }
}

[void][IO.Directory]::CreateDirectory($cache)
if ((Get-Item -LiteralPath $cache -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw 'The local archive directory is a reparse point.'
}
$name = 'ai-call-center-source-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0, 8)
$temporary = Join-Path $cache ($name + '.tmp')
$output = Join-Path $cache ($name + '.zip')
try {
    $stream = [IO.File]::Open($temporary, [IO.FileMode]::CreateNew)
    try {
        $archive = New-Object IO.Compression.ZipArchive($stream, [IO.Compression.ZipArchiveMode]::Create, $true)
        try {
            foreach ($file in $selected) {
                if (!(Test-RegularSource $file)) { throw 'A source file changed while packaging.' }
                $entryName = 'ai-call-center/' + $file
                [void][IO.Compression.ZipFileExtensions]::CreateEntryFromFile($archive, (Join-Path $root $file), $entryName)
            }
        } finally { $archive.Dispose() }
    } finally { $stream.Dispose() }

    $archive = [IO.Compression.ZipFile]::OpenRead($temporary)
    try {
        $entries = @($archive.Entries | ForEach-Object { $_.FullName })
        $expected = @($selected | ForEach-Object { 'ai-call-center/' + $_ })
        if ($entries.Count -ne $expected.Count -or (Compare-Object $expected $entries -CaseSensitive)) {
            throw 'Archive entry list does not match the source manifest.'
        }
        foreach ($entry in $entries) {
            if (!$entry.StartsWith('ai-call-center/', [StringComparison]::Ordinal) -or
                !(Test-SourcePath $entry.Substring('ai-call-center/'.Length))) {
                throw 'Archive entry falls outside the source allowlist.'
            }
        }
    } finally { $archive.Dispose() }

    [IO.File]::Move($temporary, $output)
    Write-Output ("Verified {0} source entries in {1}" -f $selected.Count, $output)
} finally {
    if ([IO.File]::Exists($temporary)) { [IO.File]::Delete($temporary) }
}
