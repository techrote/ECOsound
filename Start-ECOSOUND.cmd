@echo off
setlocal DisableDelayedExpansion
set "ECOSOUND_ROOT=%~dp0"
if not exist "%ECOSOUND_ROOT%scripts\bootstrap.py" goto missing_files
if defined ECOSOUND_PYTHON goto explicit_python
if exist "%ECOSOUND_ROOT%.venv\Scripts\python.exe" goto existing_venv
py -3.12 -c "import sys; sys.exit(sys.version_info.major != 3 or sys.version_info.minor not in range(11,15))" >nul 2>&1
if not errorlevel 1 goto py312
py -3.11 -c "import sys; sys.exit(sys.version_info.major != 3 or sys.version_info.minor not in range(11,15))" >nul 2>&1
if not errorlevel 1 goto py311
python -c "import sys; sys.exit(sys.version_info.major != 3 or sys.version_info.minor not in range(11,15))" >nul 2>&1
if not errorlevel 1 goto python_command
python3 -c "import sys; sys.exit(sys.version_info.major != 3 or sys.version_info.minor not in range(11,15))" >nul 2>&1
if not errorlevel 1 goto python3_command
echo ECOSOUND could not find Python 3.11-3.14. Install 64-bit Python 3.12 from python.org and include the Python launcher, then run this file again. 1>&2
set "ECOSOUND_EXIT=3"
goto finish

:explicit_python
if not exist "%ECOSOUND_PYTHON%" goto invalid_python
"%ECOSOUND_PYTHON%" "%ECOSOUND_ROOT%scripts\bootstrap.py" %*
set "ECOSOUND_EXIT=%ERRORLEVEL%"
goto finish

:existing_venv
"%ECOSOUND_ROOT%.venv\Scripts\python.exe" "%ECOSOUND_ROOT%scripts\bootstrap.py" %*
set "ECOSOUND_EXIT=%ERRORLEVEL%"
goto finish

:py312
py -3.12 "%ECOSOUND_ROOT%scripts\bootstrap.py" %*
set "ECOSOUND_EXIT=%ERRORLEVEL%"
goto finish

:py311
py -3.11 "%ECOSOUND_ROOT%scripts\bootstrap.py" %*
set "ECOSOUND_EXIT=%ERRORLEVEL%"
goto finish

:python_command
python "%ECOSOUND_ROOT%scripts\bootstrap.py" %*
set "ECOSOUND_EXIT=%ERRORLEVEL%"
goto finish

:python3_command
python3 "%ECOSOUND_ROOT%scripts\bootstrap.py" %*
set "ECOSOUND_EXIT=%ERRORLEVEL%"
goto finish

:missing_files
echo ECOSOUND is incomplete: scripts\bootstrap.py is missing. Extract the complete owner ZIP into a new folder and try again. 1>&2
set "ECOSOUND_EXIT=2"
goto finish

:invalid_python
echo ECOSOUND_PYTHON does not name an existing Python executable: "%ECOSOUND_PYTHON%". 1>&2
set "ECOSOUND_EXIT=3"

:finish
if not "%ECOSOUND_EXIT%"=="0" echo ECOSOUND stopped with exit status %ECOSOUND_EXIT%. 1>&2
if not "%ECOSOUND_EXIT%"=="0" if not defined CI if not defined ECOSOUND_NO_PAUSE pause
exit /b %ECOSOUND_EXIT%
