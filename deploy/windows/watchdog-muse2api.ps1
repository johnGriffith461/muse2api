# muse2api watchdog: if port is not listening, start the service hidden (no browser popup).
$ErrorActionPreference = 'SilentlyContinue'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$envFile = Join-Path $Root '.env'
$Port = 18610
$ListenIp = '127.0.0.1'
if (Test-Path -LiteralPath $envFile) {
    foreach ($line in Get-Content -LiteralPath $envFile -Encoding UTF8) {
        if ($line -match '^\s*MUSE2API_PORT\s*=\s*(\d+)') { $Port = [int]$Matches[1] }
        if ($line -match '^\s*MUSE2API_HOST\s*=\s*([^\s#]+)') { $ListenIp = $Matches[1].Trim() }
    }
}
# Already listening? do nothing.
$client = New-Object System.Net.Sockets.TcpClient
try {
    $iar = $client.BeginConnect($ListenIp, $Port, $null, $null)
    if ($iar.AsyncWaitHandle.WaitOne(1500, $false) -and $client.Connected) { $client.Close(); exit 0 }
} catch { }
$client.Close()

$pyw = Join-Path $Root 'venv\Scripts\pythonw.exe'
$py  = Join-Path $Root 'venv\Scripts\python.exe'
$interpreter = if (Test-Path -LiteralPath $pyw) { $pyw } else { $py }
$log = Join-Path $Root 'server.log'
$inner = '""{0}" -m uvicorn app:app --host {1} --port {2} >> "{3}" 2>&1"' -f $interpreter, $ListenIp, $Port, $log
Start-Process -FilePath (Join-Path $env:SystemRoot 'System32\cmd.exe') `
              -ArgumentList ('/c ' + $inner) `
              -WorkingDirectory $Root `
              -WindowStyle Hidden | Out-Null
Add-Content -LiteralPath (Join-Path $Root 'watchdog.log') -Value ("{0} restarted muse2api on {1}:{2}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $ListenIp, $Port) -Encoding UTF8
exit 0
