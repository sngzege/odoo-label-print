@echo off
python -m pip install -r requirements.txt pyinstaller || exit /b 1
python -m PyInstaller --noconfirm --clean --onedir --windowed --name OdooLabelPrint --collect-submodules keyring --collect-submodules reportlab.pdfbase --collect-submodules reportlab.graphics.barcode run.py || exit /b 1
echo dist\OdooLabelPrint\OdooLabelPrint.exe
