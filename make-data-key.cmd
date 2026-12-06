@echo off
rem Makes the data key, the one that signs the safety notes file
rem (data/catalog.json), the same way make-update-key.cmd makes the update key:
rem the private half becomes the GitHub secret MCSC_DATA_SIGNING_KEY and the
rem public half goes into agent\notes.py for you to commit (docs/releases.md).
setlocal
call "%~dp0make-update-key.cmd" --data
set "CODE=%ERRORLEVEL%"
rem When double-clicked, keep the window open so the result can be read.
if not defined CI echo %CMDCMDLINE% | findstr /i /c:"%~nx0" >nul && (echo. & pause)
exit /b %CODE%
