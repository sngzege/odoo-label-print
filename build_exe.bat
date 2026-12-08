@echo off
python -m pip install -r requirements.txt pyinstaller || exit /b 1
python -m PyInstaller --noconfirm --clean --onedir --windowed --name OdooLabelPrint --collect-submodules keyring --collect-submodules reportlab.pdfbase run.py || exit /b 1
echo dist\OdooLabelPrint\OdooLabelPrint.exe
