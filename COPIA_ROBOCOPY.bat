@echo off
rem ---------------------------------------------------------------------------
rem  Copia con robocopy (viene con Windows, no requiere instalar nada).
rem  Respaldo de CopiaSelectiva.exe por si ese PC no deja abrir programas.
rem  Excluye nubes de puntos, DEMs y ortofotos por carpeta y por extension.
rem  Para cambiar lo excluido, editar las dos lineas CARPETAS y EXTENSIONES.
rem ---------------------------------------------------------------------------
chcp 65001 >nul
setlocal

set CARPETAS="*nube*" "*ortofoto*" "*ortomosaico*" "*lidar*" "*point cloud*" "*pointcloud*" "DEM" "DEMs" "DEM_*" "*_DEM" "MDE" "MDT" "DSM" "DTM" "System Volume Information" "$RECYCLE.BIN"
set EXTENSIONES=*.las *.laz *.e57 *.ply *.pts *.ptx *.xyz *.rcp *.rcs *.pcd *.fls *.tif *.tiff *.ecw *.jp2 *.sid *.img *.ovr *.vrt

echo.
echo  COPIA SELECTIVA (robocopy)
echo  Se excluyen carpetas: %CARPETAS%
echo  Se excluyen archivos: %EXTENSIONES%
echo.
echo  Tip: puedes arrastrar la carpeta a esta ventana para escribir su ruta.
echo.
set /p ORIGEN= Carpeta ORIGEN :
set /p DESTINO= Carpeta DESTINO (en el pendrive):
set ORIGEN=%ORIGEN:"=%
set DESTINO=%DESTINO:"=%
if not exist "%ORIGEN%\" (echo. & echo  No existe el origen. & pause & exit /b 1)

set MAX=
set /p FAT= Si el pendrive es FAT32 (archivos de mas de 4 GB no caben), escribe S:
if /i "%FAT%"=="S" set MAX=/MAX:4294967295

set OPC=/E /COPY:DAT /DCOPY:T /R:1 /W:1 /XJ /FFT /XD %CARPETAS% /XF %EXTENSIONES% %MAX%

echo.
echo  1) Calculando lo que se copiara (no copia nada todavia)...
robocopy "%ORIGEN%" "%DESTINO%" %OPC% /L /NFL /NDL /NJH /NP
echo.
echo  Revisa arriba la fila "Bytes" (columna Total = lo que se copiara).
choice /m " 2) Copiar ahora"
if errorlevel 2 exit /b 0

if not exist "%DESTINO%\" mkdir "%DESTINO%"
robocopy "%ORIGEN%" "%DESTINO%" %OPC% /NP /TEE /UNILOG+:"%DESTINO%\_COPIA_ROBOCOPY.log"
if %errorlevel% geq 8 (echo. & echo  TERMINO CON ERRORES: revisar _COPIA_ROBOCOPY.log en el destino.) else (echo. & echo  Copia terminada. Registro: %DESTINO%\_COPIA_ROBOCOPY.log)
echo  Si se corta, vuelve a ejecutarlo: lo ya copiado se salta.
pause
