@echo off
REM Chatterbox (Resemble AI), a second free voice model on this PC, to compare
REM with OmniVoice: once it's here, Say it on a Voices page can choose it under
REM "Said by". English only. Free, and nothing leaves the computer. Windows CMD.
REM Uses uv.
REM
REM   scripts\setup_chatterbox.cmd
REM   set CUDA=cu126 && scripts\setup_chatterbox.cmd                    another wheel index
REM   set CHATTERBOX=chatterbox-tts==0.1.2 && scripts\setup_chatterbox.cmd   another version
REM
REM Its own venv, .venv-chatterbox, on purpose: Chatterbox pins torch 2.6 and
REM transformers 4.46, and OmniVoice (.venv-voice) needs transformers 5. Run it
REM again any time: what's installed and downloaded is kept. The site lists it
REM once this script has finished (.venv-chatterbox\voice-ready.txt), no restart
REM needed; it runs with the same worker (src\craig_transcriber\server\voice_worker.py),
REM and takes turns with OmniVoice on the GPU.
REM
REM Downloads, the first time: torch (about 2.5 GB) and the model (about 3 GB).

setlocal

REM Run from the project root, wherever the script is called from.
cd /d "%~dp0.."

if "%CUDA%"=="" set "CUDA=cu124"
REM Chatterbox's numpy pin has no wheels for newer Pythons
if "%PYTAG%"=="" set "PYTAG=3.11"
if "%TORCH%"=="" set "TORCH=2.6.0"
if "%CHATTERBOX%"=="" set "CHATTERBOX=chatterbox-tts"
REM chatterbox_model in config\rag.toml
set "MODEL=ResembleAI/chatterbox"
set "VENV=.venv-chatterbox"
set "PY=%VENV%\Scripts\python.exe"
set "UV_PIP=uv pip install --python %PY%"

REM ---- refuse to run inside an active venv --------------------------------
if defined VIRTUAL_ENV (
    echo ERROR: a virtual environment is already active:
    echo          %VIRTUAL_ENV%
    echo.
    echo        Run  deactivate  first, then re-run this script.
    exit /b 1
)

REM ---- ffmpeg: the site turns samples into WAV, and phrases into MP3 --------
where ffmpeg >nul 2>&1
if errorlevel 1 (
    echo ERROR: ffmpeg not found on PATH. The voice on this PC needs it.
    echo        Install it with:  winget install Gyan.FFmpeg
    echo        Then open a NEW cmd window so PATH refreshes.
    exit /b 1
)

REM ---- uv must be installed -----------------------------------------------
where uv >nul 2>&1
if errorlevel 1 (
    echo ERROR: uv not found on PATH.
    echo.
    echo Install it with one of:
    echo   winget install --id=astral-sh.uv -e
    echo   pip install uv
    exit /b 1
)

REM From here "%errorlevel% neq 0", not "if errorlevel 1": Ctrl+C leaves a negative code
if exist "%PY%" goto :have_venv
echo ^>^> creating %VENV% (Python %PYTAG%)
uv venv "%VENV%" --python %PYTAG%
if %errorlevel% neq 0 goto :failed
:have_venv

REM Installed already: straight to the download
"%PY%" -c "import chatterbox.tts" >nul 2>&1
if %errorlevel% equ 0 (
    echo ^>^> Chatterbox is installed: on to the model
    goto :download
)

echo ^>^> installing torch %TORCH% (%CUDA%)
%UV_PIP% "torch==%TORCH%" "torchaudio==%TORCH%" --index-url "https://download.pytorch.org/whl/%CUDA%"
if %errorlevel% neq 0 goto :failed_torch

REM Held at that build while the rest comes in: torch from PyPI is CPU-only on Windows
> "%VENV%\torch-pin.txt" echo torch==%TORCH%
>> "%VENV%\torch-pin.txt" echo torchaudio==%TORCH%

echo ^>^> installing %CHATTERBOX%
%UV_PIP% %CHATTERBOX% soundfile "setuptools<80" -c "%VENV%\torch-pin.txt"
if %errorlevel% equ 0 goto :installed
echo ^>^> that didn't install: trying chatterbox-tts 0.1.2, the English-only release
%UV_PIP% chatterbox-tts==0.1.2 soundfile "setuptools<80" -c "%VENV%\torch-pin.txt"
if %errorlevel% neq 0 goto :failed
:installed

"%PY%" -c "import torch; print(f'  torch {torch.__version__} | CUDA build: {torch.version.cuda} | cuda.is_available: {torch.cuda.is_available()}')"

:download
REM Its watermark (resemble-perth) imports pkg_resources, which newer setuptools dropped
"%PY%" -c "import pkg_resources" >nul 2>&1
if %errorlevel% equ 0 goto :have_pkg_resources
echo ^>^> installing setuptools 79 (Chatterbox's watermark needs its pkg_resources)
%UV_PIP% "setuptools<80"
if %errorlevel% neq 0 goto :failed
:have_pkg_resources

findstr /x /c:"%MODEL%" "%VENV%\voice-ready.txt" >nul 2>&1
if %errorlevel% equ 0 (
    echo ^>^> %MODEL% is downloaded already
    goto :done
)
echo.
echo ^>^> loading %MODEL% (downloading it the first time) and saying a test line
"%PY%" src\craig_transcriber\server\voice_worker.py --check --model %MODEL% --out "data\art\_local\voice-check-chatterbox.wav"
if %errorlevel% neq 0 goto :failed
REM The site offers it once the model is here
>> "%VENV%\voice-ready.txt" echo %MODEL%

:done
echo.
echo Done. Listen to the test line: data\art\_local\voice-check-chatterbox.wav
echo The site offers it from now on, no restart needed: on a Picture and voice page
echo with a voice made, choose Chatterbox under "Said by", then Say it.
exit /b 0

:failed_torch
echo.
echo torch install failed. Most likely that CUDA index has no torch %TORCH% for
echo Python %PYTAG%. Start over with another index:
echo     rmdir /s /q %VENV%
echo     set CUDA=cu126 ^&^& scripts\setup_chatterbox.cmd
exit /b 1

:failed
echo.
echo Stopped: see the output above. Run it again to carry on, or start over with:
echo     rmdir /s /q %VENV%
exit /b 1
