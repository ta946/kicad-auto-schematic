@echo off
set choice=""
if NOT [%1]==[] (
    set choice=%1
) ELSE (
    set /p choice= "Enter KiCad schematic path: " 
)
if "%choice%"=="" exit

echo %choice%
"C:\Program Files\KiCad\10.0\bin\kicad-cli.exe" sch export netlist --format kicadxml -o netlist.xml %choice%
