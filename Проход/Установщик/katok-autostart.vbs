' Autostart of the rink pass-control kiosk (hidden watchdog).
CreateObject("WScript.Shell").Run """C:\KatokScanner\katok-scanner.exe"" --watchdog", 0, False
