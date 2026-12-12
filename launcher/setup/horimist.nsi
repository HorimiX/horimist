; Horimist-Setup.exe: installs a Horimist release folder (tools/make_release.py --setup) for the current user:
; Horimist.exe and the build kit it runs, Start menu and desktop shortcuts, an entry in Settings > Apps and an
; uninstaller. The games Horimist builds, their saves and Horimist's own settings live elsewhere and stay.
;
;   makensis -INPUTCHARSET UTF8 -DSOURCE=<release folder> -DOUTFILE=<setup exe> -DVERSION=<release string> -DVIVERSION=<a.b.c.d>
;            -DICON=<launcher/icons/icon.ico> launcher/setup/horimist.nsi

Unicode true
ManifestDPIAware true
SetCompressor /SOLID lzma
SetCompressorDictSize 64
RequestExecutionLevel user

!include "MUI2.nsh"
!include "FileFunc.nsh"
!include "LogicLib.nsh"

!define UNINSTALL_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\Horimist"
!define UNINSTALLER "Uninstall Horimist.exe"

Name "Horimist"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\Programs\Horimist"
InstallDirRegKey HKCU "Software\Horimist" "InstallDir"
BrandingText "Horimist ${VERSION}"
ShowInstDetails nevershow
ShowUninstDetails nevershow

!define MUI_ICON "${ICON}"
!define MUI_UNICON "${ICON}"
!define MUI_ABORTWARNING
!define MUI_FINISHPAGE_RUN "$INSTDIR\Horimist.exe"
!define MUI_FINISHPAGE_NOREBOOTSUPPORT

!define MUI_PAGE_CUSTOMFUNCTION_LEAVE CheckFolder
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH

!define MUI_UNCONFIRMPAGE_TEXT_TOP "$(Keeps)"
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "English"
!insertmacro MUI_LANGUAGE "French"

LangString FolderTaken ${LANG_ENGLISH} "This folder holds other files. Choose an empty folder, or the folder of an earlier Horimist."
LangString FolderTaken ${LANG_FRENCH} "Ce dossier contient d'autres fichiers. Choisis un dossier vide, ou celui d'un Horimist déjà installé."
LangString Running ${LANG_ENGLISH} "Horimist is open. Close it, then choose Retry."
LangString Running ${LANG_FRENCH} "Horimist est ouvert. Ferme-le, puis choisis Réessayer."
LangString Keeps ${LANG_ENGLISH} "Horimist and its build kit will be removed. The games it built, their saves and Horimist's settings stay."
LangString Keeps ${LANG_FRENCH} "Horimist et son kit de compilation vont être supprimés. Les jeux compilés, leurs sauvegardes et les réglages de Horimist restent."

VIProductVersion "${VIVERSION}"
VIAddVersionKey /LANG=${LANG_ENGLISH} "ProductName" "Horimist"
VIAddVersionKey /LANG=${LANG_ENGLISH} "FileDescription" "Horimist setup"
VIAddVersionKey /LANG=${LANG_ENGLISH} "ProductVersion" "${VERSION}"
VIAddVersionKey /LANG=${LANG_ENGLISH} "FileVersion" "${VIVERSION}"
VIAddVersionKey /LANG=${LANG_ENGLISH} "LegalCopyright" "MIT; see THIRD_PARTY_NOTICES.md"

; A folder holds a release when it has what tools/make_release.py puts there, and is no git checkout: the repository
; also has VERSION and installer/, and its recomp/, tools/ and runtime/ must never be removed.
!macro IfRelease
  ${If} ${FileExists} "$INSTDIR\VERSION"
  ${AndIf} ${FileExists} "$INSTDIR\installer\__main__.py"
  ${AndIf} ${FileExists} "$INSTDIR\python\python.exe"
  ${AndIfNot} ${FileExists} "$INSTDIR\.git"
  ${AndIfNot} ${FileExists} "$INSTDIR\.git\*.*"
!macroend

; Removes the items of a release (tools/make_release.py main) and nothing else, so a newer release replaces an older
; one without leftovers, and the uninstaller leaves any other file of the folder alone. Waits for Horimist to close.
!macro RemoveRelease
  !insertmacro IfRelease
    again:
    ClearErrors
    Delete "$INSTDIR\Horimist.exe"
    ${If} ${Errors}
      MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "$(Running)" IDRETRY again
      Abort
    ${EndIf}
    RMDir /r "$INSTDIR\python"
    RMDir /r "$INSTDIR\llvm"
    RMDir /r "$INSTDIR\runtime"
    RMDir /r "$INSTDIR\bin"
    RMDir /r "$INSTDIR\recomp"
    RMDir /r "$INSTDIR\tools"
    RMDir /r "$INSTDIR\data"
    RMDir /r "$INSTDIR\installer"
    RMDir /r "$INSTDIR\licenses"
    Delete "$INSTDIR\TotK-Setup.exe"
    Delete "$INSTDIR\THIRD_PARTY_NOTICES.md"
    Delete "$INSTDIR\totk.ini.example"
    Delete "$INSTDIR\VERSION"
  ${EndIf}
!macroend

Function RemoveOld
  !insertmacro RemoveRelease
FunctionEnd

Function un.RemoveOld
  !insertmacro RemoveRelease
FunctionEnd

; The folder page accepts a new or empty folder, or one that holds a release (an update).
Function CheckFolder
  !insertmacro IfRelease
    Return
  ${EndIf}
  FindFirst $0 $1 "$INSTDIR\*.*"
  ${DoWhile} $1 != ""
    ${If} $1 != "."
    ${AndIf} $1 != ".."
      FindClose $0
      MessageBox MB_OK|MB_ICONEXCLAMATION "$(FolderTaken)"
      Abort
    ${EndIf}
    FindNext $0 $1
  ${Loop}
  FindClose $0
FunctionEnd

Section
  Call RemoveOld
  SetOutPath "$INSTDIR"
  File /r /x __pycache__ "${SOURCE}\*.*"
  WriteUninstaller "$INSTDIR\${UNINSTALLER}"
  CreateShortcut "$SMPROGRAMS\Horimist.lnk" "$INSTDIR\Horimist.exe"
  CreateShortcut "$DESKTOP\Horimist.lnk" "$INSTDIR\Horimist.exe"
  WriteRegStr HKCU "Software\Horimist" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayName" "Horimist"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "Publisher" "Horimist"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayIcon" "$INSTDIR\Horimist.exe"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "UninstallString" '"$INSTDIR\${UNINSTALLER}"'
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoRepair" 1
  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  IntFmt $0 "0x%08X" $0
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "EstimatedSize" "$0"
SectionEnd

Section "Uninstall"
  Call un.RemoveOld
  Delete "$INSTDIR\${UNINSTALLER}"
  RMDir "$INSTDIR"
  Delete "$SMPROGRAMS\Horimist.lnk"
  Delete "$DESKTOP\Horimist.lnk"
  DeleteRegKey HKCU "${UNINSTALL_KEY}"
  DeleteRegKey HKCU "Software\Horimist"
SectionEnd
