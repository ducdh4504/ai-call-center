$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$target = Join-Path $project '.env'
if (Test-Path -LiteralPath $target) {
    Write-Output 'Using existing .env.'
    exit 0
}
$template = [IO.File]::ReadAllText((Join-Path $project '.env.example'))
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
try {
    foreach ($setting in @('SIP_1001_PASSWORD', 'SIP_1002_PASSWORD', 'ARI_STATUS_PASSWORD', 'ARI_AVA_PASSWORD')) {
        $bytes = New-Object byte[] 24
        $rng.GetBytes($bytes)
        $secret = [BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant()
        $template = $template.Replace($setting + '=', $setting + '=' + $secret)
    }
    $stream = [IO.File]::Open($target, [IO.FileMode]::CreateNew)
    try {
        $writer = New-Object IO.StreamWriter($stream)
        $writer.Write($template)
        $writer.Dispose()
    } finally { $stream.Dispose() }
    Write-Output 'Created .env with local SIP and ARI credentials.'
} finally { $rng.Dispose() }
