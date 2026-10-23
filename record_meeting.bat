@echo off
cd /d "%~dp0"

rem set /p leaves the variable unchanged on empty input, so preset the default.
rem The summary runs locally (Ollama, gemma4:31b); nothing leaves the PC.
set "ANSWER=Y"
set /p "ANSWER=Summarize the meeting locally afterwards? [Y/n] "
set "SUMMARIZE="
if /i not "%ANSWER%"=="n" if /i not "%ANSWER%"=="no" set "SUMMARIZE=--summarize"

rem Devices are matched by name; see `python meeting_notes.py --list-devices`.
python meeting_notes.py --mic "Sonar - Microphone" --loopback "Sonar - Chat" %SUMMARIZE% %*
echo.
pause
