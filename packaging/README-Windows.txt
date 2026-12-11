DrugMule for Windows
====================

DrugMule-Windows-Executable.zip
  DrugMule.exe  - one file, nothing to install. Double-click it and DrugMule
                  opens in your web browser. It also works from a terminal:
                    DrugMule.exe check warfarin clarithromycin
                    DrugMule.exe update
                    DrugMule.exe sources

DrugMule-Windows-Desktop.zip
  Unzip the "DrugMule Desktop" folder anywhere (for example Documents) and run
  "DrugMule Desktop.exe". DrugMule opens in its own window. It uses Microsoft
  Edge WebView2, which is already part of Windows 10 and 11.

First run
  Accept the disclaimer. DrugMule then downloads this week's database by
  itself (about 170 MB, stored in %USERPROFILE%\.drugmule) and works offline.
  It refreshes itself when the data is over a week old.
  No internet on this PC? Download drugmule.db.gz from
  https://github.com/BajanBob/Drug-Mule/releases/download/data-latest/drugmule.db.gz
  on another computer, copy it over, and use "Load database file..." in the app.

If the desktop app shows an error about "Python.Runtime" or does not open:
  Windows has blocked files that came from the internet. Delete the extracted
  folder, right-click the zip > Properties > tick "Unblock" > OK, and extract
  again. (DrugMule Desktop also tries to fix this itself, and if its window
  still cannot open it opens in your web browser instead.)

Windows SmartScreen may warn that the app is from an unknown publisher,
because the executable is not code-signed yet. Choose "More info" and then
"Run anyway".

DrugMule is for healthcare professionals. It is a quick reference built from
public regulatory data, not medical advice and not a complete interaction
database: "nothing found" never means a combination is safe. The app shows
its full disclaimer and terms of use on first launch (also in DISCLAIMER.md
in the DrugMule repository).
