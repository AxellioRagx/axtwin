# dc-baseline-ad -- ws-win01: trust the web tier's self-signed certificates.
#
# web01/web02 serve self-signed certs (serve-web.sh); the Windows `command`
# table's https row (Invoke-WebRequest, as SYSTEM) refuses them -- "Could not
# establish trust relationship" on every firing (measured on the first deploy,
# 2026-12-02). This fetches each server's certificate over TLS and adds it to
# LocalMachine\Root, so the handshake COMPLETES and the HTTP exchange inside it
# happens. Polls, because web01/02 may still be provisioning when this runs.
$ErrorActionPreference = 'Stop'
$servers = @('10.200.0.11', '10.200.0.12')
$store = New-Object System.Security.Cryptography.X509Certificates.X509Store('Root', 'LocalMachine')
$store.Open('ReadWrite')
foreach ($ip in $servers) {
    $cert = $null
    $deadline = (Get-Date).AddSeconds(900)
    while (-not $cert -and (Get-Date) -lt $deadline) {
        try {
            $tcp = New-Object System.Net.Sockets.TcpClient($ip, 443)
            $ssl = New-Object System.Net.Security.SslStream($tcp.GetStream(), $false, ({ $true }))
            $ssl.AuthenticateAsClient($ip)
            $cert = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2($ssl.RemoteCertificate)
            $ssl.Dispose(); $tcp.Close()
        } catch { Start-Sleep -Seconds 15 }
    }
    if (-not $cert) { throw "trust-web-certs: no certificate from ${ip}:443 within 900 s" }
    if (-not ($store.Certificates | Where-Object { $_.Thumbprint -eq $cert.Thumbprint })) { $store.Add($cert) }
    Write-Output "trust-web-certs: trusted $($cert.Subject) ($($cert.Thumbprint)) from $ip"
}
$store.Close()
