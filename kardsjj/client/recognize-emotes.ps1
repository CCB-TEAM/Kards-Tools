# Windows' on-device OCR. The caller supplies only the temporary PNG file path.
param([Parameter(Mandatory)][string]$ImagePath)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime]
$adapter = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetGenericArguments().Count -eq 1
} | Select-Object -First 1
function Wait-ImageResult($op, $type) {
    $task = $adapter.MakeGenericMethod($type).Invoke($null,@($op))
    $task.GetAwaiter().GetResult()
}
$file = Wait-ImageResult ([Windows.Storage.StorageFile]::GetFileFromPathAsync($ImagePath)) ([Windows.Storage.StorageFile])
$stream = Wait-ImageResult ($file.OpenReadAsync()) ([Windows.Storage.Streams.IRandomAccessStreamWithContentType])
try {
    $decoder = Wait-ImageResult ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bitmap = Wait-ImageResult ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $lang = [Windows.Globalization.Language]::new("zh-Hans-CN")
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
    $items = foreach ($size in @(0,1600,1920)) {
        if ($size) {
            $transform = [Windows.Graphics.Imaging.BitmapTransform]::new()
            $transform.ScaledWidth = $size
            $transform.ScaledHeight = $size*9/16
            $task = $decoder.GetSoftwareBitmapAsync([Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8,
                [Windows.Graphics.Imaging.BitmapAlphaMode]::Ignore,$transform,
                [Windows.Graphics.Imaging.ExifOrientationMode]::IgnoreExifOrientation,
                [Windows.Graphics.Imaging.ColorManagementMode]::DoNotColorManage)
            $bitmap = Wait-ImageResult $task ([Windows.Graphics.Imaging.SoftwareBitmap])
        }
        $result = Wait-ImageResult ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        foreach($line in $result.Lines) {
            foreach($word in $line.Words) {
                $r = $word.BoundingRect
                if($r.Y -gt $bitmap.PixelHeight*.19) {
                    @{"l"=$size; "t"=$word.Text; "x"=($r.X+$r.Width/2)/$bitmap.PixelWidth; "y"=($r.Y+$r.Height/2)/$bitmap.PixelHeight}
                }
            }
        }
    }
    [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
    ConvertTo-Json -InputObject @($items) -Compress
} finally {
    $stream.Dispose()
}
