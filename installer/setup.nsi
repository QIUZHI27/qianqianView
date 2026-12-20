Unicode true
RequestExecutionLevel user
ManifestDPIAware true
SetCompressor zlib
CRCCheck force
!include "MUI2.nsh"
!include "x64.nsh"
!include "FileFunc.nsh"
!include "Win\COM.nsh"
!include "payload.nsh"

!ifdef SIGN_THUMBPRINT
!uninstfinalize 'signtool.exe sign /sha1 ${SIGN_THUMBPRINT} /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 /d 千千看图 "%1"' = 0
!finalize 'signtool.exe sign /sha1 ${SIGN_THUMBPRINT} /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 /d 千千看图 "%1"' = 0
!endif

!define INSTALL_FOLDER "qianqianView"
!define ARP_ROOT "Software\Microsoft\Windows\CurrentVersion\Uninstall"
!define ARP "${ARP_ROOT}\千千看图"
!define APP "$INSTDIR\千千看图.exe"
!define REMOVE "$INSTDIR\卸载千千看图.exe"
!define MENU "$SMPROGRAMS\千千看图.lnk"
!define DESKTOP "$DESKTOP\千千看图.lnk"

Name "千千看图"
Caption "千千看图 ${VERSION} 安装向导"
UninstallCaption "卸载千千看图"
BrandingText "千千看图 ${VERSION}"
OutFile "千千看图安装包.exe"
InstallDir "$LOCALAPPDATA\Programs\${INSTALL_FOLDER}"
VIProductVersion "${VERSION}.0.0"
VIAddVersionKey /LANG=2052 "ProductName" "千千看图"
VIAddVersionKey /LANG=2052 "CompanyName" "千千看图"
VIAddVersionKey /LANG=2052 "ProductVersion" "${VERSION}"
VIAddVersionKey /LANG=2052 "FileDescription" "千千看图"
VIAddVersionKey /LANG=2052 "InternalName" "千千看图"
VIAddVersionKey /LANG=2052 "FileVersion" "${VERSION}.0.0"
VIAddVersionKey /LANG=2052 "LegalCopyright" "千千看图"

!define MUI_ICON "icon.ico"
!define MUI_UNICON "icon.ico"
!define MUI_WELCOMEFINISHPAGE_BITMAP "wizard.bmp"
!define MUI_WELCOMEFINISHPAGE_BITMAP_STRETCH AspectFitHeight
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "欢迎安装千千看图"
!define MUI_WELCOMEPAGE_TEXT "版本 ${VERSION}  ·  适用于 64 位 Windows$\r$\n$\r$\n本地浏览图片，编辑照片，阅读 PDF 和 OFD 文档。$\r$\n$\r$\n仅为当前用户安装，并在开始菜单和桌面添加快捷方式。系统默认打开方式保持不变。"
!insertmacro MUI_PAGE_WELCOME
!define MUI_PAGE_CUSTOMFUNCTION_LEAVE CheckTarget
!define MUI_DIRECTORYPAGE_TEXT_TOP "请选择一个尚未创建的本地文件夹。安装程序会自动创建该文件夹，保留现有的软件与个人文件。"
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "${APP}"
!define MUI_FINISHPAGE_RUN_NOTCHECKED
!define MUI_FINISHPAGE_RUN_TEXT "打开千千看图"
!insertmacro MUI_PAGE_FINISH
!define MUI_UNCONFIRMPAGE_TEXT_TOP "将移除千千看图的程序文件和快捷方式，保留个人图片和设置。如曾手动启用文件关联、资源管理器缩略图或屏保，请先在软件或系统设置中撤销，再退出千千看图。"
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

!macro Fail text
  MessageBox MB_OK|MB_ICONSTOP "${text}" /SD IDOK
  SetErrorLevel 2
  Abort
!macroend

!macro Init
  SetShellVarContext current
  SetRegView 64
  System::Call 'kernel32::CreateMutexW(p 0, i 0, w "Local\千千看图安装") p.r0 ?e'
  Pop $1
  ${If} $0 P= 0
  ${OrIf} $1 = 183
    !insertmacro Fail "请等待另一个安装或卸载任务结束。"
  ${EndIf}
!macroend

Function .onInit
  ${IfNot} ${IsNativeAMD64}
    !insertmacro Fail "此版本需要 Windows x64 系统。"
  ${EndIf}
  !insertmacro Init
  ClearErrors
  ReadRegStr $0 HKCU "${ARP}" "InstallLocation"
  ${If} ${Errors}
    ; Version 1.2 used its installation folder name as the uninstall key.
    ClearErrors
    ReadRegStr $0 HKCU "${ARP_ROOT}\${INSTALL_FOLDER}" "InstallLocation"
  ${EndIf}
  ${IfNot} ${Errors}
    !insertmacro Fail "当前用户已安装千千看图。请先在 Windows 设置的“已安装的应用”中卸载，再重新安装。"
  ${EndIf}
FunctionEnd

Function CheckTarget
  StrLen $0 "$INSTDIR"
  StrCpy $1 "$INSTDIR" 2 1
  ${If} $0 > ${DIR_LIMIT}
  ${OrIf} $1 != ":\"
  ${OrIf} ${FileExists} "$INSTDIR"
    !insertmacro Fail "请选择一个尚未创建的本地文件夹，路径长度不超过 ${DIR_LIMIT} 个字符。"
  ${EndIf}
  SetErrorLevel 0
FunctionEnd

Section "千千看图"
  Call CheckTarget
  ${GetParent} "$INSTDIR" $0
  ClearErrors
  CreateDirectory "$0"
  IfErrors denied
  System::Call 'kernel32::CreateDirectoryW(w "$INSTDIR", p 0) i.r0'
  IntCmp $0 0 denied
  ClearErrors
  SetOverwrite try
  !insertmacro InstallFiles
  SetOutPath "$INSTDIR"
  WriteUninstaller "${REMOVE}"
  IfErrors failed
  WriteRegStr HKCU "${ARP}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${ARP}" "PackageId" "${PACKAGE_ID}"
  WriteRegStr HKCU "${ARP}" "DisplayName" "千千看图"
  WriteRegStr HKCU "${ARP}" "Publisher" "千千看图"
  WriteRegStr HKCU "${ARP}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${ARP}" "DisplayIcon" '"${APP}",0'
  WriteRegStr HKCU "${ARP}" "UninstallString" '"${REMOVE}"'
  WriteRegStr HKCU "${ARP}" "QuietUninstallString" '"${REMOVE}" /S'
  WriteRegDWORD HKCU "${ARP}" "EstimatedSize" ${SIZE_KIB}
  WriteRegDWORD HKCU "${ARP}" "NoModify" 1
  WriteRegDWORD HKCU "${ARP}" "NoRepair" 1
  IfErrors registry_failed
  ${IfNot} ${FileExists} "${MENU}"
    CreateShortcut "${MENU}" "${APP}" "" "${APP}" 0
    IfErrors +2
    WriteRegDWORD HKCU "${ARP}" "StartMenuLink" 1
  ${EndIf}
  ClearErrors
  ${IfNot} ${FileExists} "${DESKTOP}"
    CreateShortcut "${DESKTOP}" "${APP}" "" "${APP}" 0
    IfErrors +2
    WriteRegDWORD HKCU "${ARP}" "DesktopLink" 1
  ${EndIf}
  SetErrorLevel 0
  Goto done

  registry_failed:
    DeleteRegKey HKCU "${ARP}"
  failed:
    SetOutPath "$TEMP"
    !insertmacro RemoveFiles
    Delete "${REMOVE}"
    !insertmacro RemoveFolders
    !insertmacro Fail "未能写入全部程序文件或登记卸载信息，请检查磁盘空间与文件夹权限。"
  denied:
    !insertmacro Fail "无法创建安装文件夹。请选择有写入权限的新路径。"
  done:
SectionEnd

Function un.onInit
  !insertmacro Init
  ReadRegStr $0 HKCU "${ARP}" "InstallLocation"
  ReadRegStr $1 HKCU "${ARP}" "PackageId"
  ${If} $0 != $INSTDIR
  ${OrIf} $1 != "${PACKAGE_ID}"
    !insertmacro Fail "当前路径与安装记录不符，未删除文件。请从原安装位置卸载。"
  ${EndIf}
FunctionEnd

Function un.CheckFolder
  System::Call 'kernel32::GetFileAttributesW(w r0) i.r1'
  ${If} $1 != -1
    IntOp $1 $1 & 0x400
    ${If} $1 != 0
      !insertmacro Fail "安装目录含重解析点，已停止卸载。$\r$\n$0"
    ${EndIf}
  ${EndIf}
FunctionEnd

Function un.CheckFile
  ${If} ${FileExists} "$0"
    ; Check deletion access before removing the first file.
    System::Call 'kernel32::CreateFileW(w r0, i 0x10000, i 7, p 0, i 3, i 0x200000, p 0) p.r1'
    ${If} $1 P= -1
      !insertmacro Fail "文件正被占用或无法删除。请先关闭千千看图和占用它的应用，再重新卸载。$\r$\n$0"
    ${EndIf}
    System::Call 'kernel32::CloseHandle(p r1)'
  ${EndIf}
FunctionEnd

Function un.RemoveShortcut
  ; $5 is the path of a shortcut that this package created. Preserve retargeted links.
  ${If} ${FileExists} "$5"
    !insertmacro ComHlpr_CreateInProcInstance ${CLSID_ShellLink} ${IID_IShellLink} r0 ""
    ${If} $0 P<> 0
      ${IUnknown::QueryInterface} $0 '("${IID_IPersistFile}",.r1)'
      ${If} $1 P<> 0
        ${IPersistFile::Load} $1 '(r5,0).r2'
        ${If} $2 = 0
          ${IShellLink::GetPath} $0 '(.r3,${NSIS_MAX_STRLEN},0,4).r2'
          ${If} $2 = 0
          ${AndIf} $3 == "${APP}"
            Delete "$5"
          ${EndIf}
        ${EndIf}
        ${IUnknown::Release} $1 ""
      ${EndIf}
      ${IUnknown::Release} $0 ""
    ${EndIf}
  ${EndIf}
FunctionEnd

Section "Uninstall"
  SetOutPath "$TEMP"
  !insertmacro CheckFolders
  !insertmacro CheckFiles
  StrCpy $0 "${REMOVE}"
  Call un.CheckFile
  ClearErrors
  !insertmacro RemoveFiles
  ${If} ${Errors}
    !insertmacro Fail "部分文件无法删除。请关闭占用程序，重新运行卸载。"
  ${EndIf}
  ReadRegDWORD $4 HKCU "${ARP}" "StartMenuLink"
  ${If} $4 = 1
    StrCpy $5 "${MENU}"
    Call un.RemoveShortcut
  ${EndIf}
  ReadRegDWORD $4 HKCU "${ARP}" "DesktopLink"
  ${If} $4 = 1
    StrCpy $5 "${DESKTOP}"
    Call un.RemoveShortcut
  ${EndIf}
  ClearErrors
  Delete "${REMOVE}"
  ${If} ${Errors}
    !insertmacro Fail "无法移除卸载程序，请关闭占用程序后重试。"
  ${EndIf}
  DeleteRegKey HKCU "${ARP}"
  !insertmacro RemoveFolders
  SetErrorLevel 0
SectionEnd

