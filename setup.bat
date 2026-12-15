@echo off
setlocal
cd /d "%~dp0"

echo [1/4] Mencari Python versi x64...
set "PYCMD="
for %%T in ("-V:3.12-64" "-3.12-64" "-V:3.12" "-3.12" "-V:3.13-64" "-3.13-64") do (
  if not defined PYCMD (
    py %%~T -c "import sysconfig,sys; sys.exit(0 if sysconfig.get_platform()=='win-amd64' else 1)" >nul 2>&1 && set "PYCMD=py %%~T"
  )
)
if not defined PYCMD (
  echo.
  echo [GAGAL] Python x64 tidak ditemukan. Daftar Python di laptop ini:
  echo ------------------------------------------------------------
  py list
  echo ------------------------------------------------------------
  echo Kirim screenshot jendela ini ke Claude.
  pause & exit /b 1
)
echo Ditemukan: %PYCMD%

echo [2/4] Membuat lingkungan Python (.venv)...
if exist .venv rmdir /s /q .venv
%PYCMD% -m venv .venv
if not exist .venv\Scripts\python.exe (
  echo [GAGAL] .venv tidak terbentuk.
  pause & exit /b 1
)

echo [3/4] Memasang library (beberapa menit)...
.venv\Scripts\python -m pip install --upgrade pip
.venv\Scripts\python -m pip install -r requirements.txt
if errorlevel 1 (
  echo [GAGAL] Library tidak terpasang. Kirim screenshot pesan di atas.
  pause & exit /b 1
)

echo [4/4] Menyiapkan file .env...
if not exist .env copy .env.example .env >nul

echo.
echo SELESAI! Buka file .env, isi API key, lalu klik dua kali jalankan.bat
pause
