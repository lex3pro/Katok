param([string]$Dest = "C:\KatokScanner")
# Auto-detect Newland FM430 virtual COM port (USB VID_1EAB) and write it into config.ini.
# ASCII-only on purpose: PowerShell 5.1 reads .ps1 without BOM as ANSI.
$cfg = Join-Path $Dest 'config.ini'
$dev = Get-CimInstance Win32_PnPEntity |
    Where-Object { $_.DeviceID -match 'VID_1EAB' -and $_.Name -match '\(COM\d+\)' }
if ($dev -and ($dev.Name -match '\(COM(\d+)\)')) {
    $port = 'COM' + $Matches[1]
    $text = [System.IO.File]::ReadAllText($cfg)
    $text = $text -replace '(?m)^port\s*=\s*COM\d+\s*$', ('port = ' + $port)
    [System.IO.File]::WriteAllText($cfg, $text, (New-Object System.Text.UTF8Encoding($false)))
    Write-Output ('SCANNER_OK ' + $port)
} else {
    Write-Output 'SCANNER_NOT_FOUND'
}
