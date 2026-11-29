@echo off
REM The voice on this PC, for the lore site's voice clones: OmniVoice for
REM English, and VoiceTut-TTS (its Egyptian Arabic fine-tune) for phrases with
REM Arabic letters. Free, and nothing leaves the computer. Windows CMD. Uses uv.
REM
REM   scripts\setup_voice.cmd
REM   set CUDA=cu128 && scripts\setup_voice.cmd                      another wheel index
REM   set VOICE_MODELS=k2-fsa/OmniVoice && scripts\setup_voice.cmd   one model only
REM
REM Its own venv, .venv-voice, on purpose: OmniVoice needs transformers 5, and
REM the transcription venv's qwen-asr needs exactly 4.57.6. Run it again any
REM time: what's installed and downloaded is kept, and a half-made venv is
REM finished. The site starts the voice by itself when a phrase is asked for
REM (src\craig_transcriber\server\voice_worker.py), and lists "this PC" once
REM this script has finished with a model (.venv-voice\voice-ready.txt).
REM
REM Downloads, the first time: torch (about 2.5 GB), each model (about 2.5 GB)
REM and their audio tokenizer.

setlocal

REM Run from the project root, wherever the script is called from.
cd /d "%~dp0.."

if "%CUDA%"=="" set "CUDA=cu126"
if "%PYTAG%"=="" set "PYTAG=3.12"
REM OmniVoice is tested on torch 2.8; set TORCH=2.9.0 (say) to try another
if "%TORCH%"=="" set "TORCH=2.8.0"
REM local_model and local_arabic_model in config\rag.toml
if "%VOICE_MODELS%"=="" set "VOICE_MODELS=k2-fsa/OmniVoice mohammedaly22/VoiceTut-TTS"
set "VENV=.venv-voice"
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

REM Installed already (run again for another model): straight to the downloads
"%PY%" -c "import omnivoice, voicetut_tts" >nul 2>&1
if %errorlevel% equ 0 (
    echo ^>^> OmniVoice and VoiceTut-TTS are installed: on to the models
    goto :download
)

echo ^>^> installing torch %TORCH% (%CUDA%)
%UV_PIP% "torch==%TORCH%" "torchaudio==%TORCH%" --index-url "https://download.pytorch.org/whl/%CUDA%"
if %errorlevel% neq 0 goto :failed_torch

REM Held at that build while the rest comes in: torch from PyPI is CPU-only on Windows
> "%VENV%\torch-pin.txt" echo torch==%TORCH%
>> "%VENV%\torch-pin.txt" echo torchaudio==%TORCH%

echo ^>^> installing OmniVoice and VoiceTut-TTS
%UV_PIP% omnivoice -c "%VENV%\torch-pin.txt"
if %errorlevel% equ 0 goto :voicetut
echo ^>^> omnivoice isn't on PyPI: installing it from GitHub
%UV_PIP% "omnivoice @ git+https://github.com/k2-fsa/OmniVoice.git" -c "%VENV%\torch-pin.txt"
if %errorlevel% neq 0 goto :failed
:voicetut
%UV_PIP% voicetut-tts -c "%VENV%\torch-pin.txt"
if %errorlevel% neq 0 goto :failed

"%PY%" -c "import torch; print(f'  torch {torch.__version__} | CUDA build: {torch.version.cuda} | cuda.is_available: {torch.cuda.is_available()}')"

:download
for %%M in (%VOICE_MODELS%) do (
    call :fetch %%M
    if errorlevel 1 goto :failed
)
echo.
echo Done. Listen to the test lines: data\art\_local\voice-check-*.wav
echo The site uses them from now on, no restart needed: on a Picture and voice page,
echo type in what a short sample says (5 to 10 seconds), then Make the voice.
exit /b 0

:fetch
REM One model: downloaded the first time, loaded, and a test line said with it
findstr /x /c:"%~1" "%VENV%\voice-ready.txt" >nul 2>&1
if %errorlevel% equ 0 (
    echo ^>^> %~1 is downloaded already
    exit /b 0
)
set "NAME=%~1"
set "NAME=%NAME:/=-%"
echo.
echo ^>^> loading %~1 (downloading it the first time) and saying a test line
"%PY%" src\craig_transcriber\server\voice_worker.py --check --model %~1 --out "data\art\_local\voice-check-%NAME%.wav"
if %errorlevel% neq 0 exit /b 1
REM The site lists "this PC" once one of its models is here
>> "%VENV%\voice-ready.txt" echo %~1
exit /b 0

:failed_torch
echo.
echo torch install failed. Most likely that CUDA index has no torch %TORCH% for
echo Python %PYTAG%. Start over with another index or version:
echo     rmdir /s /q %VENV%
echo     set CUDA=cu128 ^&^& scripts\setup_voice.cmd
echo     set TORCH=2.9.0 ^&^& scripts\setup_voice.cmd
exit /b 1

:failed
echo.
echo Stopped: see the output above. Run it again to carry on, or start over with:
echo     rmdir /s /q %VENV%
exit /b 1
