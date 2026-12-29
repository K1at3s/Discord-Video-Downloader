param(
  [Parameter(Mandatory = $true)]
  [string]$BackupDir,
  [string]$DataDir = "data"
)

$ErrorActionPreference = "Stop"

$backup = Resolve-Path $BackupDir
$data = Resolve-Path $DataDir

$files = Get-ChildItem -Path $backup -Filter *.sqlite3 -File
if (-not $files) {
  throw "Backup klasöründe .sqlite3 dosyası bulunamadı: $backup"
}

Write-Host "Geri yüklenecek yedek: $backup"
Write-Host "Hedef data klasörü: $data"
Write-Host "Botun kapalı olduğundan emin olun."
$confirm = Read-Host "Devam etmek için 'EVET' yazın"
if ($confirm -ne "EVET") {
  Write-Host "İptal edildi."
  exit 1
}

# Keep the current databases aside. Their -wal/-shm files must move too: SQLite
# would otherwise replay the old write-ahead log onto the restored database.
$aside = Join-Path $data ("before-restore-" + (Get-Date -Format "yyyyMMdd-HHmmss"))
New-Item -ItemType Directory -Path $aside | Out-Null

foreach ($file in $files) {
  $target = Join-Path $data $file.Name
  foreach ($suffix in @("", "-wal", "-shm")) {
    if (Test-Path -LiteralPath "$target$suffix") {
      Move-Item -LiteralPath "$target$suffix" -Destination $aside
    }
  }
  Copy-Item -Path $file.FullName -Destination $target -Force
  Write-Host "Geri yüklendi: $($file.Name)"
}

Write-Host "Önceki veritabanları: $aside"
Write-Host "Tamamlandı. Botu yeniden başlatmadan önce dosyaları kontrol edin."
