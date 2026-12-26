# Install the optional local video runtime and verified weights inside the project.
param([string]$InstallDir = (Join-Path (Split-Path -Parent $PSScriptRoot) 'local-output/video-vision'))

$ErrorActionPreference = 'Stop'
$installRoot = [IO.Path]::GetFullPath($InstallDir)
$models = Join-Path $installRoot 'models'
New-Item -ItemType Directory -Path $models -Force | Out-Null

function Get-VerifiedDownload([string]$Url, [string]$Path, [string]$Sha256, [long]$ByteCount = 0) {
    if ((Test-Path -LiteralPath $Path -PathType Leaf) -and
        (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash -eq $Sha256) {
        return
    }
    $download = "$Path.part"
    Write-Host ('Downloading {0}' -f (Split-Path -Leaf $Path))
    if ($ByteCount -gt 0) {
        $chunkPath = "$Path.chunk"
        $destination = [IO.File]::Create($download)
        try {
            $chunkSize = 32MB
            for ([long]$offset = 0; $offset -lt $ByteCount; $offset += $chunkSize) {
                $lastByte = [Math]::Min($offset + $chunkSize, $ByteCount) - 1
                $range = '{0}-{1}' -f $offset, $lastByte
                $httpCode = & curl.exe --silent --show-error --fail --location --retry 2 --connect-timeout 15 --speed-limit 65536 --speed-time 30 --max-time 180 --range $range --output $chunkPath --write-out '%{http_code}' $Url
                if ($LASTEXITCODE -ne 0 -or $httpCode -ne '206' -or
                    (Get-Item -LiteralPath $chunkPath).Length -ne ($lastByte - $offset + 1)) {
                    throw ('Incomplete download range {0}.' -f $range)
                }
                $source = [IO.File]::OpenRead($chunkPath)
                try { $source.CopyTo($destination) } finally { $source.Dispose() }
                Write-Progress -Activity 'Downloading video model' -PercentComplete (($lastByte + 1) * 100 / $ByteCount)
            }
        } finally {
            $destination.Dispose()
            if (Test-Path -LiteralPath $chunkPath) { Remove-Item -LiteralPath $chunkPath }
            Write-Progress -Activity 'Downloading video model' -Completed
        }
    } else {
        & curl.exe --fail --location --retry 2 --connect-timeout 15 --speed-limit 65536 --speed-time 45 --max-time 900 --output $download $Url
        if ($LASTEXITCODE -ne 0) { throw ('Download failed with curl exit code {0}.' -f $LASTEXITCODE) }
    }
    if ((Get-FileHash -LiteralPath $download -Algorithm SHA256).Hash -ne $Sha256) {
        throw ('SHA256 verification failed for {0}.' -f (Split-Path -Leaf $Path))
    }
    Move-Item -LiteralPath $download -Destination $Path -Force
}

$archive = Join-Path $installRoot 'runtime-b12986.zip'
Get-VerifiedDownload 'https://github.com/ggml-org/llama.cpp/releases/download/b12986/llama-b12986-bin-win-vulkan-x64.zip' $archive '2ed5c3ed6c322f96a9e928b1967301f48673348005474dffde32c9e6e52f96e7'
$runtime = Join-Path $installRoot 'runtime'
Expand-Archive -LiteralPath $archive -DestinationPath $runtime -Force
$release = 'https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct-GGUF/resolve/52d6c8ffea26cc873ac5ad116f8631268d7eb503'
Get-VerifiedDownload 'https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct-GGUF/resolve/main/Qwen3VL-2B-Instruct-Q4_K_M.gguf?download=true' (Join-Path $models 'Qwen3VL-2B-Instruct-Q4_K_M.gguf') '089d75c52f4b7ffc56ba998ffc50aae89fcafc755f9e7208aacca281dca6c2ae' 1107409952
Get-VerifiedDownload "$release/mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf?download=true" (Join-Path $models 'mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf') 'f9a68fabba69c3b81e153367b2c7521030b0fa8bb0de400c9599c8e6725f9c82'
Write-Host 'Local video model is ready.'
