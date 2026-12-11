"""Entry point frozen into DrugMule.exe (the single-file Windows executable).
Double-click: starts DrugMule and opens it in the browser.
From a terminal: DrugMule.exe check warfarin clarithromycin, DrugMule.exe update, …"""
from drugmule.cli import main

if __name__ == "__main__":
    main()
