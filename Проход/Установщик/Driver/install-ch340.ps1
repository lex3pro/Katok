# Installs the official WCH CH340/CH341 driver from Windows Update.
# Needs admin: launched elevated from the .bat next to this file.
$s = New-Object -ComObject Microsoft.Update.Session
$searcher = $s.CreateUpdateSearcher()
Write-Output "Searching Windows Update for WCH CH340 driver..."
$result = $searcher.Search("IsInstalled=0 and Type='Driver' and IsHidden=0")
$target = $null
foreach ($u in $result.Updates) {
    if ($u.Title -match 'wch\.cn') { $target = $u; break }
}
if (-not $target) {
    Write-Output "NOT FOUND: WCH driver is not offered for this PC."
    Write-Output "Press Enter to close"
    Read-Host | Out-Null
    exit 1
}
Write-Output ("Found: " + $target.Title)
$coll = New-Object -ComObject Microsoft.Update.UpdateColl
try { $target.AcceptEula() | Out-Null } catch {}
$coll.Add($target) | Out-Null
Write-Output "Downloading..."
$dl = $s.CreateUpdateDownloader()
$dl.Updates = $coll
$dl.Download()
Write-Output "Installing..."
$inst = $s.CreateUpdateInstaller()
$inst.Updates = $coll
$res = $inst.Install()
Write-Output ("Install result: " + $res.ResultCode + " (2 = success, 3 = success with warnings)")
if ($res.ResultCode -eq 2 -or $res.ResultCode -eq 3) {
    pnputil /scan-devices | Out-Null
    Start-Sleep -Seconds 3
    $found = Get-CimInstance Win32_PnPEntity |
        Where-Object { $_.DeviceID -match 'VID_1A86' -and $_.Name -match 'COM\d+' }
    if ($found) {
        foreach ($f in $found) { Write-Output ("RELAY PORT: " + $f.Name) }
    } else {
        Write-Output "Driver installed, but COM port not visible yet: unplug and replug the relay USB."
    }
} else {
    Write-Output "Install failed - try again or unplug/replug the relay."
}
Write-Output "Press Enter to close"
Read-Host | Out-Null
