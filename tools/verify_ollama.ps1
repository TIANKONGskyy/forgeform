param([Parameter(Mandatory=$true)][string]$Path)
$ErrorActionPreference = 'Stop'
$sig = Get-AuthenticodeSignature -LiteralPath $Path
if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch '(^|, )O=Ollama Inc\.(,|$)') {
    Write-Error 'Ollama installer signature invalid or signer not recognized.'
    exit 1
}
Write-Output 'Ollama installer signature verified.'
