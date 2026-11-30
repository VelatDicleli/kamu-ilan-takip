@echo off
REM =====================================================================
REM  Kamu Ilan Takip - Windows Gorev Zamanlayici Kurulumu
REM
REM  Her 30 dakikada bir scripts\auto_scan.py calistirilir.
REM  Betik kendi karar verir: 10:30-23:59 arasi, gunde en fazla 2 kez.
REM
REM  Bu dosyaya CIFT TIKLA (yonetici olarak calistir).
REM =====================================================================

setlocal
set PYTHON=C:\Users\User\AppData\Local\Programs\Python\Python312\python.exe
set PROJECT=%~dp0..
set TASKNAME=KamuIlanTakip-AutoScan

echo.
echo ============================================
echo   Kamu Ilan Takip - Zamanlayici Kurulumu
echo ============================================
echo.
echo Python  : %PYTHON%
echo Proje   : %PROJECT%
echo Gorev   : %TASKNAME%
echo.

if not exist "%PYTHON%" (
    echo [HATA] Python bulunamadi: %PYTHON%
    echo Lutfen asagidaki dosyada PYTHON degiskenini kendi yolunla guncelle.
    pause
    exit /b 1
)

echo [1/3] Eski gorev varsa kaldiriliyor...
schtasks /Delete /TN "%TASKNAME%" /F >nul 2>&1

echo [2/3] Yeni gorev olusturuluyor (her 30 dakika)...
schtasks /Create /TN "%TASKNAME%" ^
  /TR "\"%PYTHON%\" \"%PROJECT%\scripts\auto_scan.py\"" ^
  /SC MINUTE /MO 30 ^
  /RL LIMITED ^
  /F

if errorlevel 1 (
    echo [HATA] Gorev olusturulamadi. Bu dosyayi YONETICI olarak calistirin.
    pause
    exit /b 1
)

echo [3/3] Dogrulama:
schtasks /Query /TN "%TASKNAME%" /FO LIST | findstr /i "TaskName Status Next"

echo.
echo ============================================
echo   KURULUM TAMAM
echo ============================================
echo.
echo  - Her 30 dakikada bir kontrol edilir
echo  - 10:30-23:59 arasinda, gunde en fazla 2 tarama
echo  - Sonuclar: logs\scan.log
echo  - Telegram'a yeni ilanlar bildirilir
echo.
echo  Manuel test icin:
echo    "%PYTHON%" "%PROJECT%\scripts\auto_scan.py" --force
echo.
pause
