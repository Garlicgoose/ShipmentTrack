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

Section "Application"
  SetShellVarContext current
  ReadRegStr $0 HKCU "${KEY}" "InstallLocation"
  StrCmp $0 "" newInstall
  StrCpy $INSTDIR "$0"
newInstall:
  !include "files.nsh"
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
