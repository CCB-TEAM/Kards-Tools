# Rebuild the private offline engine from the previously verified local checkout.
# No system-wide PATH change, downloads, services, account data or game installation.
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$base = Join-Path $root 'data\offline-core'
$env:CARGO_HOME = Join-Path $base 'cargo'
$env:RUSTUP_HOME = Join-Path $base 'rustup'
$env:CARGO_TARGET_DIR = Join-Path $base 'target'
$env:CARGO_PROFILE_RELEASE_OPT_LEVEL = '2'
$env:CARGO_PROFILE_TEST_DEBUG = '0'
$env:CARGO_PROFILE_DEV_DEBUG = '0'
$env:CARGO_BUILD_JOBS = '8'
$env:CARGO_TERM_COLOR = 'never'
$env:PATH = "$env:CARGO_HOME\bin;$env:PATH"
$manifest = Join-Path $PSScriptRoot 'Cargo.toml'
$cargo = Join-Path $env:CARGO_HOME 'bin\cargo.exe'
if (!(Test-Path -LiteralPath $cargo)) { throw 'Local Rust toolchain not found.' }
$upstream = Join-Path $base 'source\core\Cargo.toml'
Push-Location $root
try {
    & $cargo test --manifest-path $upstream --workspace --offline --locked
    if ($LASTEXITCODE) { throw 'Upstream tests failed.' }
    & $cargo test --manifest-path $manifest --release --offline --locked
    if ($LASTEXITCODE) { throw 'Adapter checks failed.' }
    & $cargo build --manifest-path $manifest --release --offline --locked
    if ($LASTEXITCODE) { throw 'Build failed.' }
    Get-FileHash -LiteralPath (Join-Path $env:CARGO_TARGET_DIR 'release\jj-local.exe')
} finally {
    Pop-Location
}
