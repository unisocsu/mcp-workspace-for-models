param(
  [Parameter(Mandatory = $true)]
  [ValidateSet('Restore', 'Save')]
  [string]$Mode
)

$ErrorActionPreference = 'Stop'
$archive = Join-Path $env:RUNNER_TEMP 'workspace-state.enc'
$plainArchive = Join-Path $env:RUNNER_TEMP 'workspace-state.tar.gz'
$stage = Join-Path $env:RUNNER_TEMP 'workspace-state'
$password = $env:WORKSPACE_STATE_KEY

function Get-StateKey([string]$Secret, [byte[]]$Salt) {
  if ([string]::IsNullOrWhiteSpace($Secret)) {
    throw 'WORKSPACE_STATE_KEY repository secret is missing.'
  }
  $kdf = [System.Security.Cryptography.Rfc2898DeriveBytes]::new(
    $Secret, $Salt, 600000, [System.Security.Cryptography.HashAlgorithmName]::SHA256
  )
  try { return $kdf.GetBytes(64) } finally { $kdf.Dispose() }
}

function Join-Bytes([byte[][]]$Parts) {
  $length = 0
  foreach ($part in $Parts) { $length += $part.Length }
  $result = [byte[]]::new($length)
  $offset = 0
  foreach ($part in $Parts) {
    [Array]::Copy($part, 0, $result, $offset, $part.Length)
    $offset += $part.Length
  }
  return ,$result
}

function Protect-Archive([string]$InputPath, [string]$OutputPath) {
  $salt = [byte[]]::new(16)
  $iv = [byte[]]::new(16)
  $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
  try { $rng.GetBytes($salt); $rng.GetBytes($iv) } finally { $rng.Dispose() }
  $keys = Get-StateKey $password $salt
  $aes = [System.Security.Cryptography.Aes]::Create()
  try {
    $aes.KeySize = 256
    $aes.Mode = [System.Security.Cryptography.CipherMode]::CBC
    $aes.Padding = [System.Security.Cryptography.PaddingMode]::PKCS7
    $aes.Key = $keys[0..31]
    $aes.IV = $iv
    $inputBytes = [System.IO.File]::ReadAllBytes($InputPath)
    $encryptor = $aes.CreateEncryptor()
    try { $cipher = $encryptor.TransformFinalBlock($inputBytes, 0, $inputBytes.Length) }
    finally { $encryptor.Dispose() }

    $magic = [System.Text.Encoding]::ASCII.GetBytes('WSP1')
    $authenticated = Join-Bytes @($magic, $salt, $iv, $cipher)
    $hmac = [System.Security.Cryptography.HMACSHA256]::new([byte[]]$keys[32..63])
    try { $tag = $hmac.ComputeHash($authenticated) } finally { $hmac.Dispose() }
    $fileBytes = Join-Bytes @($magic, $salt, $iv, $tag, $cipher)
    [System.IO.File]::WriteAllBytes($OutputPath, $fileBytes)
  }
  finally {
    $aes.Dispose()
    [Array]::Clear($keys, 0, $keys.Length)
  }
}

function Unprotect-Archive([string]$InputPath, [string]$OutputPath) {
  $bytes = [System.IO.File]::ReadAllBytes($InputPath)
  if ($bytes.Length -lt 69 -or [System.Text.Encoding]::ASCII.GetString($bytes, 0, 4) -ne 'WSP1') {
    throw 'Encrypted workspace archive has an invalid format.'
  }
  $salt = $bytes[4..19]
  $iv = $bytes[20..35]
  $tag = $bytes[36..67]
  $cipher = $bytes[68..($bytes.Length - 1)]
  $keys = Get-StateKey $password $salt
  try {
    $magic = [System.Text.Encoding]::ASCII.GetBytes('WSP1')
    $authenticated = Join-Bytes @($magic, $salt, $iv, $cipher)
    $hmac = [System.Security.Cryptography.HMACSHA256]::new([byte[]]$keys[32..63])
    try { $expected = $hmac.ComputeHash($authenticated) } finally { $hmac.Dispose() }

    $difference = 0
    for ($i = 0; $i -lt $expected.Length; $i++) { $difference = $difference -bor ($expected[$i] -bxor $tag[$i]) }
    if ($difference -ne 0) { throw 'Workspace archive authentication failed; check WORKSPACE_STATE_KEY.' }

    $aes = [System.Security.Cryptography.Aes]::Create()
    try {
      $aes.KeySize = 256
      $aes.Mode = [System.Security.Cryptography.CipherMode]::CBC
      $aes.Padding = [System.Security.Cryptography.PaddingMode]::PKCS7
      $aes.Key = $keys[0..31]
      $aes.IV = $iv
      $decryptor = $aes.CreateDecryptor()
      try { $plain = $decryptor.TransformFinalBlock($cipher, 0, $cipher.Length) }
      finally { $decryptor.Dispose() }
      [System.IO.File]::WriteAllBytes($OutputPath, $plain)
    }
    finally { $aes.Dispose() }
  }
  finally { [Array]::Clear($keys, 0, $keys.Length) }
}

if ($Mode -eq 'Restore') {
  if (!(Test-Path $archive)) {
    Write-Host 'No previous encrypted workspace state was found; this is the initial run.'
    [System.IO.File]::AppendAllText($env:GITHUB_OUTPUT, "crd_restored=false`n", [System.Text.UTF8Encoding]::new($false))
    exit 0
  }
  if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
  New-Item -ItemType Directory -Path $stage -Force | Out-Null
  Unprotect-Archive $archive $plainArchive
  & tar.exe -xzf $plainArchive -C $stage
  if ($LASTEXITCODE -ne 0) { throw 'Could not extract the decrypted workspace archive.' }

  $chromeSource = Join-Path $stage 'Chrome\User Data'
  if (Test-Path $chromeSource) {
    $chromeTarget = Join-Path $env:LOCALAPPDATA 'Google\Chrome\User Data'
    if (Test-Path $chromeTarget) { Remove-Item $chromeTarget -Recurse -Force }
    New-Item -ItemType Directory -Path (Split-Path $chromeTarget -Parent) -Force | Out-Null
    Move-Item $chromeSource $chromeTarget
    Write-Host 'Restored the Chrome user profile.'
  }

  # Restore the user's Windows language and regional preferences.
  $languageState = Join-Path $stage 'WindowsLanguage'
  $languageListFile = Join-Path $languageState 'user-language-list.xml'
  $settingsFile = Join-Path $languageState 'settings.json'
  if ((Test-Path $languageListFile) -and (Test-Path $settingsFile)) {
    $savedLanguages = Import-Clixml -LiteralPath $languageListFile
    $savedSettings = Get-Content -LiteralPath $settingsFile -Raw | ConvertFrom-Json
    if ($savedLanguages) { Set-WinUserLanguageList -LanguageList $savedLanguages -Force }
    if ($savedSettings.UILanguageOverride) {
      Set-WinUILanguageOverride -Language $savedSettings.UILanguageOverride
    }
    if ($savedSettings.Culture) { Set-Culture -CultureInfo $savedSettings.Culture }
    if ($savedSettings.SystemLocale) { Set-WinSystemLocale -SystemLocale $savedSettings.SystemLocale }
    if ($null -ne $savedSettings.GeoId) { Set-WinHomeLocation -GeoId ([int]$savedSettings.GeoId) }
    if ($savedSettings.InputTip) {
      Set-WinDefaultInputMethodOverride -InputTip $savedSettings.InputTip
    }
    Write-Host 'Restored saved Windows language, display, keyboard, and regional preferences.'
  }

  $crdSource = Join-Path $stage 'CRD'
  if (Test-Path (Join-Path $crdSource 'host.json')) {
    $crdTarget = Join-Path $env:ProgramData 'Google\Chrome Remote Desktop'
    New-Item -ItemType Directory -Path $crdTarget -Force | Out-Null
    Copy-Item (Join-Path $crdSource 'host.json') $crdTarget -Force
    if (Test-Path (Join-Path $crdSource 'host_unprivileged.json')) {
      Copy-Item (Join-Path $crdSource 'host_unprivileged.json') $crdTarget -Force
    }
    Write-Host 'Restored the saved Chrome Remote Desktop host identity.'
    [System.IO.File]::AppendAllText($env:GITHUB_OUTPUT, "crd_restored=true`n", [System.Text.UTF8Encoding]::new($false))
  }
  else {
    [System.IO.File]::AppendAllText($env:GITHUB_OUTPUT, "crd_restored=false`n", [System.Text.UTF8Encoding]::new($false))
    Write-Host 'No saved CRD host identity was found; first-time registration will be needed.'
  }

  Remove-Item $plainArchive -Force -ErrorAction SilentlyContinue
  Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue
  exit 0
}

# Save Windows language and regional preferences alongside the browser profile.
$languageTarget = Join-Path $stage 'WindowsLanguage'
New-Item -ItemType Directory -Path $languageTarget -Force | Out-Null
try {
  Get-WinUserLanguageList | Export-Clixml -LiteralPath (Join-Path $languageTarget 'user-language-list.xml')
  $uiOverride = Get-WinUILanguageOverride
  $inputOverride = Get-WinDefaultInputMethodOverride
  $languageSettings = [ordered]@{
    UILanguageOverride = if ($uiOverride) { [string]$uiOverride.LanguageTag } else { $null }
    Culture = (Get-Culture).Name
    SystemLocale = (Get-WinSystemLocale).Name
    GeoId = (Get-WinHomeLocation).GeoId
    InputTip = if ($inputOverride) { [string]$inputOverride.InputMethodTip } else { $null }
  }
  $languageSettings | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $languageTarget 'settings.json') -Encoding UTF8
  Write-Host 'Windows language and regional preferences staged for encrypted persistence.'
} catch {
  throw 'Could not capture Windows language and regional preferences.'
}

# Save current browser profile and CRD host identity into a temporary staging tree.
Get-Process chrome, msedge, firefox -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 3
if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
New-Item -ItemType Directory -Path $stage -Force | Out-Null

$chromeSource = Join-Path $env:LOCALAPPDATA 'Google\Chrome\User Data'
if (Test-Path $chromeSource) {
  $chromeTarget = Join-Path $stage 'Chrome\User Data'
  New-Item -ItemType Directory -Path $chromeTarget -Force | Out-Null
  $excludedDirs = @(
    'Cache', 'Code Cache', 'GPUCache', 'ShaderCache', 'GrShaderCache',
    'DawnCache', 'Media Cache', 'Service Worker\CacheStorage', 'Crashpad'
  )
  $robocopyArgs = @($chromeSource, $chromeTarget, '/E', '/R:1', '/W:1', '/NFL', '/NDL', '/NJH', '/NJS', '/NP', '/XD') + $excludedDirs + @('/XF', 'Singleton*', '*.lock')
  & robocopy.exe @robocopyArgs | Out-Null
  if ($LASTEXITCODE -gt 7) { throw "Chrome profile copy failed with robocopy exit code $LASTEXITCODE." }
  Write-Host 'Chrome profile staged (temporary caches and lock files excluded).'
}

$crdSource = Join-Path $env:ProgramData 'Google\Chrome Remote Desktop'
if (Test-Path (Join-Path $crdSource 'host.json')) {
  $crdTarget = Join-Path $stage 'CRD'
  New-Item -ItemType Directory -Path $crdTarget -Force | Out-Null
  Copy-Item (Join-Path $crdSource 'host.json') $crdTarget -Force
  if (Test-Path (Join-Path $crdSource 'host_unprivileged.json')) {
    Copy-Item (Join-Path $crdSource 'host_unprivileged.json') $crdTarget -Force
  }
  Write-Host 'CRD host identity staged for encrypted persistence.'
}

if (!(Get-ChildItem $stage -Recurse -File -ErrorAction SilentlyContinue | Select-Object -First 1)) {
  Write-Host 'No browser profile or CRD identity found; no state archive will be saved.'
  exit 0
}

if (Test-Path $plainArchive) { Remove-Item $plainArchive -Force }
& tar.exe -czf $plainArchive -C $stage .
if ($LASTEXITCODE -ne 0) { throw 'Could not create the workspace state archive.' }
Protect-Archive $plainArchive $archive
Write-Host "Encrypted workspace state created ($([math]::Round((Get-Item $archive).Length / 1MB, 1)) MB)."
Remove-Item $plainArchive -Force -ErrorAction SilentlyContinue
Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue
