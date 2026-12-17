Unicode true
RequestExecutionLevel user
!include "MUI2.nsh"
!include "FileFunc.nsh"
!include "edition.nsh"
Name "${TITLE}"
OutFile "${OUTPUT}"
InstallDir "$LOCALAPPDATA\Programs\${PRODUCT}"
Icon "${APPICON}"
UninstallIcon "${APPICON}"
SetCompressor /SOLID zlib

!define MUI_ICON "${APPICON}"
!define MUI_UNICON "${APPICON}"
!define MUI_WELCOMEPAGE_TITLE "安装 ${TITLE}"
!define MUI_WELCOMEPAGE_TEXT "本程序将安装到当前 Windows 用户的开始菜单。$\r$\n$\r$\n从 ${LIMIT} 起，启动此版本将自动卸载本版程序和快捷方式。个人设置、运单、查询结果和 PDF 将保留。$\r$\n$\r$\n请在安装前关闭本版本的其他窗口。"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!define MUI_PAGE_CUSTOMFUNCTION_PRE un.confirm
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

Function un.confirm
  ${GetParameters} $0
  StrCmp $0 "/EXPIRED" 0 done
  Abort
done:
FunctionEnd

Var Migration
Var TemporaryInstaller

Function .onInit
  StrCpy $Migration "0"
  ${GetParameters} $0
  ClearErrors
  ${GetOptions} $0 "/MIGRATE" $1
  IfErrors normal
  StrCpy $Migration "1"
normal:
  StrCmp $EXEFILE "${APP}" 0 doneInit
  IfFileExists "$EXEDIR\_internal\*.*" 0 invalidUpdate
  GetTempFileName $TemporaryInstaller
  Delete $TemporaryInstaller
  StrCpy $TemporaryInstaller "$TemporaryInstaller.exe"
  CopyFiles /SILENT "$EXEPATH" "$TemporaryInstaller"
  IfErrors invalidUpdate
  Exec '"$TemporaryInstaller" /S /MIGRATE /D=$EXEDIR'
  Quit
invalidUpdate:
  MessageBox MB_OK "无法定位旧版本，请运行完整安装包。" /SD IDOK
  SetErrorLevel 2
  Quit
doneInit:
FunctionEnd

Section "Application"
  SetShellVarContext current
  StrCmp $Migration "1" newInstall
  ReadRegStr $0 HKCU "${KEY}" "InstallLocation"
  StrCmp $0 "" newInstall
  StrCpy $INSTDIR "$0"
newInstall:
  StrCpy $2 100
waitApp:
  IfFileExists "$INSTDIR\${APP}" 0 appReady
  ClearErrors
  FileOpen $3 "$INSTDIR\${APP}" a
  IfErrors waitMore
  FileClose $3
  Goto appReady
waitMore:
  Sleep 200
  IntOp $2 $2 - 1
  IntCmp $2 0 appBusy waitApp waitApp
appBusy:
  MessageBox MB_OK "请关闭本版本所有窗口后重试安装。" /SD IDOK
  SetErrorLevel 3
  Quit
appReady:
  SetOverwrite on
  ClearErrors
  !include "files.nsh"
  IfErrors installFailed
  SetOutPath "$INSTDIR"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateShortcut "$SMPROGRAMS\${TITLE}.lnk" "$INSTDIR\${APP}"
  WriteRegStr HKCU "${KEY}" "DisplayName" "${TITLE}"
  WriteRegStr HKCU "${KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${KEY}" "DisplayIcon" "$INSTDIR\${APP}"
  WriteRegStr HKCU "${KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegDWORD HKCU "${KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${KEY}" "NoRepair" 1
  Delete "$SMPROGRAMS\Shipment Track 1.4.0.lnk"
  StrCmp $Migration "1" 0 installDone
  Exec '"$INSTDIR\${APP}"'
  Goto installDone
installFailed:
  SetErrorLevel 4
  MessageBox MB_OK "安装未完成，请关闭程序后重新运行安装包。" /SD IDOK
installDone:
SectionEnd

Section "Uninstall"
  SetShellVarContext current
  ReadRegStr $0 HKCU "${KEY}" "InstallLocation"
  StrCmp $0 "$INSTDIR" registered
  Abort "安装位置与登记信息不一致，已停止卸载。"
registered:
  SetAutoClose true
  SetOutPath "$TEMP"
  StrCpy $1 50
retry:
  ClearErrors
  Delete "$INSTDIR\${APP}"
  IfErrors 0 released
  Sleep 200
  IntOp $1 $1 - 1
  IntCmp $1 0 busy retry retry
busy:
  MessageBox MB_OK|MB_ICONEXCLAMATION "请关闭本版本所有窗口后重试卸载。" /SD IDOK
  Abort
released:
  ClearErrors
  !include "remove.nsh"
  IfErrors 0 cleanup
  MessageBox MB_OK|MB_ICONEXCLAMATION "部分文件仍被占用，请在 Windows 已安装的应用中重试卸载。" /SD IDOK
  Abort
cleanup:
  !include "folders.nsh"
  Delete "$SMPROGRAMS\${TITLE}.lnk"
  DeleteRegKey HKCU "${KEY}"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
SectionEnd
