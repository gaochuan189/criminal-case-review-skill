# Windows.Media.Ocr 批量识别（中文）
# 自适应缩放：窄图放大以提升识别率，宽图保持原样以免拖慢
param(
  [Parameter(Mandatory=$true)][string]$InDir,
  [Parameter(Mandatory=$true)][string]$OutDir,
  [int]$TargetWidth = 2000,
  [int]$MaxWidth = 3200,
  [string]$Only = ''
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
Add-Type -AssemblyName System.Drawing
[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime] | Out-Null
[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime] | Out-Null
[Windows.Globalization.Language,Windows.Foundation,ContentType=WindowsRuntime] | Out-Null

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
function Await($op, $type) {
  $t = $asTaskGeneric.MakeGenericMethod($type).Invoke($null, @($op))
  $t.Wait(-1) | Out-Null
  $t.Result
}

$engine = $null
foreach ($tag in @('zh-Hans-CN','zh-CN')) {
  try {
    $lang = [Windows.Globalization.Language]::new($tag)
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
  } catch { $engine = $null }
  if ($engine) { break }
}
if (-not $engine) { $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages() }
if (-not $engine) { throw '系统未安装中文 OCR 语言包（设置→时间和语言→语言→中文→可选功能）' }

if (-not (Test-Path $OutDir)) { New-Item -ItemType Directory -Path $OutDir -Force | Out-Null }
$tmp = Join-Path $env:TEMP ("ocr_" + [guid]::NewGuid().ToString('N') + ".png")

$files = Get-ChildItem -Path $InDir -File | Where-Object { $_.Extension -match '^\.(jpg|jpeg|png|bmp|tif|tiff)$' } | Sort-Object Name
if ($Only) {
  $keep = $Only -split ',' | ForEach-Object { $_.Trim() }
  $files = $files | Where-Object { $keep -contains $_.BaseName }
}
$i = 0; $ok = 0; $fail = 0
foreach ($f in $files) {
  $i++
  $out = Join-Path $OutDir ($f.BaseName + '.txt')
  if ((Test-Path $out) -and ((Get-Item $out).Length -gt 0)) { $ok++; continue }
  try {
    $img = [System.Drawing.Image]::FromFile($f.FullName)
    $scale = 1.0
    if ($img.Width -lt $TargetWidth) { $scale = [Math]::Min(2.5, $TargetWidth / $img.Width) }
    $w = [int]($img.Width * $scale); $h = [int]($img.Height * $scale)
    if ($w -gt $MaxWidth) { $r = $MaxWidth / $w; $w = $MaxWidth; $h = [int]($h * $r) }
    $bmp2 = New-Object System.Drawing.Bitmap $w, $h
    $g = [System.Drawing.Graphics]::FromImage($bmp2)
    $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
    $g.DrawImage($img, 0, 0, $w, $h)
    $g.Dispose(); $img.Dispose()
    $bmp2.Save($tmp, [System.Drawing.Imaging.ImageFormat]::Png)
    $bmp2.Dispose()

    $sf = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($tmp)) ([Windows.Storage.StorageFile])
    $stream = Await ($sf.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bmp = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $res = Await ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
    $sb = New-Object System.Text.StringBuilder
    foreach ($line in $res.Lines) { [void]$sb.AppendLine($line.Text) }
    [System.IO.File]::WriteAllText($out, $sb.ToString(), [System.Text.Encoding]::UTF8)
    $bmp.Dispose(); $stream.Dispose()
    $ok++
    if ($i % 20 -eq 0) { Write-Output ("... {0}/{1}" -f $i, $files.Count) }
  } catch {
    $fail++
    Write-Output ("{0} 失败: {1}" -f $f.Name, $_.Exception.Message)
  }
}
if (Test-Path $tmp) { Remove-Item $tmp -Force }
Write-Output ("OCR 结束：成功 {0}，失败 {1}，共 {2}" -f $ok, $fail, $i)
