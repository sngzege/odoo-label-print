@echo off
python -m pip install -r requirements.txt pyinstaller || exit /b 1
python -m PyInstaller --noconfirm --clean --onedir --windowed --name OdooLabelPrint --collect-submodules keyring --collect-submodules reportlab.pdfbase --collect-submodules reportlab.graphics.barcode --collect-data sv_ttk --collect-all pypdfium2 --collect-all pypdfium2_raw run.py || exit /b 1
powershell -NoProfile -Command "$v='3.6.1'; $d='dist\OdooLabelPrint\SumatraPDF'; New-Item -ItemType Directory -Force $d | Out-Null; Invoke-WebRequest \"https://www.sumatrapdfreader.org/dl/rel/$v/SumatraPDF-$v-64.zip\" -OutFile sumatra.zip; Expand-Archive sumatra.zip -DestinationPath sumatra_tmp -Force; Copy-Item (Get-ChildItem sumatra_tmp -Filter SumatraPDF*.exe -Recurse | Select-Object -First 1).FullName \"$d\SumatraPDF.exe\"" || exit /b 1
echo dist\OdooLabelPrint\OdooLabelPrint.exe
