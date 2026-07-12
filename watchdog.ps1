
# QuantumSurge Watchdog v2 - Cloudflare only, no ngrok
$ProjectDir = "c:\Users\saisu\Downloads\QuantumSurgeCode"
$FlaskLog   = "$ProjectDir\flask.log"
$CFLog      = "$ProjectDir\cloudflared.log"

Write-Host "=== QuantumSurge Watchdog v2 Started ===" -ForegroundColor Cyan

while ($true) {
    # --- 1. OLLAMA ---
    $ollama = Get-Process ollama -ErrorAction SilentlyContinue
    if (-not $ollama) {
        Write-Host "[WATCHDOG] Ollama down - restarting..." -ForegroundColor Yellow
        Start-Process "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe" -ArgumentList "serve" -NoNewWindow
        Start-Sleep -Seconds 5
    }

    # --- 2. FLASK ---
    $flaskUp = $false
    try {
        $r = Invoke-WebRequest -Uri "http://localhost:5000" -UseBasicParsing -TimeoutSec 3 -ErrorAction Stop
        if ($r.StatusCode -eq 200) { $flaskUp = $true }
    } catch {}

    if (-not $flaskUp) {
        Write-Host "[WATCHDOG] Flask down - restarting..." -ForegroundColor Yellow
        Get-Process python -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
        Start-Sleep -Seconds 2
        Start-Process "python" -ArgumentList "-m waitress --port=5000 --threads=8 server:app" -WorkingDirectory $ProjectDir -NoNewWindow -RedirectStandardOutput $FlaskLog
        Start-Sleep -Seconds 5
    }

    # --- 3. CLOUDFLARE TUNNEL ---
    $cf = Get-Process cloudflared -ErrorAction SilentlyContinue
    if (-not $cf) {
        Write-Host "[WATCHDOG] Cloudflare tunnel down - restarting..." -ForegroundColor Yellow
        Remove-Item $CFLog -ErrorAction SilentlyContinue
        Start-Process "$ProjectDir\cloudflared.exe" -ArgumentList "tunnel --url http://localhost:5000 --protocol http2 --origin-ca-pool $ProjectDir\cf-ca.pem --logfile $CFLog" -WorkingDirectory $ProjectDir -NoNewWindow
        Start-Sleep -Seconds 10
        $url = Select-String "trycloudflare.com" $CFLog | Select-Object -Last 1
        if ($url) { Write-Host "[WATCHDOG] NEW Cloudflare URL: $($url.Line)" -ForegroundColor Green }
    }

    Write-Host "[WATCHDOG] OK - $(Get-Date -Format 'HH:mm:ss')" -ForegroundColor Green
    Start-Sleep -Seconds 15
}
