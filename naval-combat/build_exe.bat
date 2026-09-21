@echo off
REM Gera dist\NavalCombat.exe (nao precisa de Python instalado para jogar)
python -m pip install --quiet pyinstaller pygame-ce numpy
python -m PyInstaller --noconfirm --onefile --windowed --name NavalCombat main.py
echo.
echo Pronto: dist\NavalCombat.exe
