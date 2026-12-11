Tarkka - a video player for close inspection
=============================================

Search the subtitles, read along in a transcript (also one made from the
speech), zoom into the picture, step frame by frame, and clean up the
sound to hear speech better. Nothing needs to be installed:

- Windows: run tarkka.exe in this folder. Keep the folder together; the
  program needs the files next to it.
- Linux: make the AppImage file executable (chmod +x) and run it.

The user guide has every feature and keyboard shortcut:
https://github.com/Zeamar/tarkka/blob/main/docs/user-guide.md

Problems and ideas
------------------

Report them at https://github.com/Zeamar/tarkka/issues and include the
system information: the version, where Tarkka found libmpv and FFmpeg, and
where it keeps its log, crash log, subtitle cache and settings. Open
Help > System information and press Copy. The same report is printed by
--system-info in a terminal opened in the program's folder:

    Windows, Command Prompt:  tarkka.exe --system-info
    Windows, PowerShell:      .\tarkka.exe --system-info
    Linux:                    ./Tarkka-<version>-x86_64.AppImage --system-info

--help lists the other command-line options.

Licence
-------

Tarkka is free software under the GNU General Public License, version 3 or
later (LICENSES/GPL-3.0.txt). Its source code is at
https://github.com/Zeamar/tarkka. It includes other free software (Python,
Qt, mpv, FFmpeg and more); THIRD-PARTY-NOTICES.txt lists each part, its
licence and where its source code is available.
