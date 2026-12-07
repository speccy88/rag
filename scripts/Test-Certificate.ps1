param([Parameter(Mandatory)][string] $Output, [Parameter(Mandatory)][string] $Password)
$ErrorActionPreference = 'Stop'
$key = [Security.Cryptography.RSA]::Create(2048)
try {
    $request = [Security.Cryptography.X509Certificates.CertificateRequest]::new(
        'CN=localhost', $key, [Security.Cryptography.HashAlgorithmName]::SHA256,
        [Security.Cryptography.RSASignaturePadding]::Pkcs1)
    $names = [Security.Cryptography.X509Certificates.SubjectAlternativeNameBuilder]::new()
    $names.AddDnsName('localhost')
    $request.CertificateExtensions.Add($names.Build())
    $server = [Security.Cryptography.OidCollection]::new()
    [void] $server.Add([Security.Cryptography.Oid]::new('1.3.6.1.5.5.7.3.1'))
    $request.CertificateExtensions.Add([Security.Cryptography.X509Certificates.X509EnhancedKeyUsageExtension]::new($server,$false))
    $certificate = $request.CreateSelfSigned([DateTimeOffset]::UtcNow.AddMinutes(-5), [DateTimeOffset]::UtcNow.AddDays(1))
    try {
        [IO.File]::WriteAllBytes((Join-Path $Output 'localhost.pfx'), $certificate.Export('Pfx',$Password))
        [IO.File]::WriteAllText((Join-Path $Output 'localhost.pem'), $certificate.ExportCertificatePem())
    } finally { $certificate.Dispose() }
} finally { $key.Dispose() }
