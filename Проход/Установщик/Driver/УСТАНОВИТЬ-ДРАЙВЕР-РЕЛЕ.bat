@echo off
rem Driver for the USB relay (CH340 chip): installs from Windows Update.
rem Double-click and confirm the UAC prompt ("Yes").
powershell -NoProfile -Command "Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File','%~dp0install-ch340.ps1'"
