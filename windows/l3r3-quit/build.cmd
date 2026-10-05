@echo off
rem Builds l3r3-quit.exe into the folder above this one, using the C# compiler
rem that ships with Windows (.NET 4). No SDK needed.
setlocal
set CSC=%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe
if not exist "%CSC%" set CSC=%WINDIR%\Microsoft.NET\Framework\v4.0.30319\csc.exe
"%CSC%" /nologo /optimize+ /target:winexe /platform:anycpu /reference:System.Windows.Forms.dll /out:"%~dp0..\l3r3-quit.exe" "%~dp0L3R3Quit.cs" "%~dp0ComboDetector.cs"
