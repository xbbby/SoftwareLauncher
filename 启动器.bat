@echo off
rem Software Launcher - start main.py without leaving a console window behind.
rem This .bat hands over to the .vbs next to it (wscript starts Python hidden).
rem If the .vbs is gone, fall back to pythonw / pyw, and only then to python.
rem Note: Windows always flashes a console for a .bat. For a start with no
rem window at all, double-click the .vbs (or use a shortcut to it).
cd /d "%~dp0"
for %%f in ("%~dp0*.vbs") do (
    start "" wscript.exe //nologo "%%~ff"
    exit /b
)
where pythonw >nul 2>nul && start "" pythonw "%~dp0main.py" && exit /b
where pyw >nul 2>nul && start "" pyw "%~dp0main.py" && exit /b
start "" python "%~dp0main.py"
exit /b
