$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$target = Join-Path $project '.env'
$existing = [IO.File]::Exists($target)
$source = if ($existing) { $target } else { Join-Path $project '.env.example' }
$original = [IO.File]::ReadAllText($source)
$contents = $original
$newline = if ($contents.Contains("`r`n")) { "`r`n" } else { [string][char]10 }
$extensions = if ($existing) { 1003..1008 } else { 1001..1008 }
$settings = @($extensions | ForEach-Object { "SIP_$($_)_PASSWORD" })
if (!$existing) { $settings += 'ARI_STATUS_PASSWORD', 'ARI_AVA_PASSWORD' }
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
try {
    foreach ($setting in $settings) {
        $assignment = [regex]::new("(?m)^[ \t]*(?:export[ \t]+)?$setting[ \t]*=([^\r\n]*)")
        $matches = $assignment.Matches($contents)
        if ($matches.Count -gt 1) { throw "Resolve duplicate $setting entries before running setup." }
        if ($matches.Count -eq 1 -and $matches[0].Groups[1].Value.Trim() -notin @('', '""', "''")) { continue }

        $bytes = New-Object byte[] 24
        $rng.GetBytes($bytes)
        $secret = [BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant()
        $line = "$setting=$secret"
        if ($matches.Count -eq 1) {
            $contents = $assignment.Replace($contents, $line, 1)
        } else {
            if ($contents.Length -gt 0 -and !$contents.EndsWith([string][char]10)) { $contents += $newline }
            $contents += $line + $newline
        }
    }

    if ($contents -ceq $original -and $existing) {
        Write-Output 'Using existing .env with all SIP accounts configured.'
        exit 0
    }

    $temporary = Join-Path $project ('.env.' + [guid]::NewGuid().ToString('N') + '.tmp')
    $backup = $temporary + '.backup'
    try {
        [IO.File]::WriteAllText($temporary, $contents)
        if ($existing) {
            if ([IO.File]::ReadAllText($target) -cne $original) { throw '.env changed during setup. Run setup again.' }
            [IO.File]::Replace($temporary, $target, $backup)
            [IO.File]::Delete($backup)
        } else {
            [IO.File]::Move($temporary, $target)
        }
    } finally { [IO.File]::Delete($temporary) }
    Write-Output 'Generated missing local credentials in .env.'
} finally { $rng.Dispose() }
