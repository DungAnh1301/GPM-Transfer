Unicode true
RequestExecutionLevel user
ManifestDPIAware true
Name "GPM Transfer"
OutFile "${OUTPUT}\GPM-Transfer-Setup.exe"
InstallDir "$LOCALAPPDATA\Programs\GPM Transfer"
BrandingText "GPM Transfer  ·  v${VERSION}"
SetCompress off ; The one-file application is already compressed.
SetFont "Segoe UI" 9

!include "MUI2.nsh"
!include "x64.nsh"
!include "WinVer.nsh"
!define APP "GPM-Transfer.exe"
!define UNINSTALL_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\GPM Transfer"
!define MUI_ICON "build\windows\Setup.ico"
!define MUI_UNICON "build\windows\Setup.ico"
!define MUI_WELCOMEFINISHPAGE_BITMAP "build\windows\Wizard.bmp"
!define MUI_WELCOMEFINISHPAGE_BITMAP_STRETCH "AspectFitHeight"
!define MUI_WELCOMEPAGE_TITLE "Cài đặt GPM Transfer"
!define MUI_WELCOMEPAGE_TEXT "GPM Transfer gom profile vào nhóm tạm và theo dõi số profile mới qua API. Bạn xuất và nhập ZIP trong GPM-Login v4.$\r$\n$\r$\nBộ cài sẽ tạo lối tắt trên Desktop và trong menu Start cho tài khoản của bạn.$\r$\n$\r$\nHãy đóng GPM Transfer trước khi cài đặt."
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_TITLE "Đã cài GPM Transfer"
!define MUI_FINISHPAGE_TEXT "Bạn có thể mở ứng dụng từ Desktop hoặc menu Start. Nhấn F1 trong ứng dụng để xem hướng dẫn."
!define MUI_FINISHPAGE_RUN "$INSTDIR\${APP}"
!define MUI_FINISHPAGE_RUN_TEXT "Mở GPM Transfer"
!define MUI_FINISHPAGE_BUTTON "Hoàn tất"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "Vietnamese"

VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "GPM Transfer"
VIAddVersionKey "FileDescription" "Cài đặt GPM Transfer"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "GPM Transfer"

Function .onInit
    ${IfNot} ${RunningX64}
    ${OrIfNot} ${AtLeastWin10}
        MessageBox MB_ICONSTOP|MB_OK "Cần Windows 10 hoặc 11 bản 64 bit." /SD IDOK
        Abort
    ${EndIf}
FunctionEnd

Section "GPM Transfer"
    SetRegView 64
    SetShellVarContext current
    ClearErrors
    SetOutPath "$INSTDIR"
    IfErrors write_failed
    ; Stage on the same volume. A running application must remain intact.
    GetTempFileName $0 "$INSTDIR"
    IfErrors write_failed
    File /oname=$0 "${OUTPUT}\${APP}"
    IfErrors write_failed
    retry:
    System::Call 'kernel32::MoveFileExW(w r0, w "$INSTDIR\${APP}", i 9) i.r1'
    ${If} $1 == 0
        MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "Không thể thay tệp ứng dụng. Hãy đóng GPM Transfer rồi thử lại." /SD IDCANCEL IDRETRY retry
        Delete "$0"
        Abort
    ${EndIf}
    WriteUninstaller "$INSTDIR\Uninstall.exe"
    IfErrors write_failed
    CreateShortCut "$DESKTOP\GPM Transfer.lnk" "$INSTDIR\${APP}"
    CreateShortCut "$SMPROGRAMS\GPM Transfer.lnk" "$INSTDIR\${APP}"
    WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayName" "GPM Transfer"
    WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayVersion" "${VERSION}"
    WriteRegStr HKCU "${UNINSTALL_KEY}" "InstallLocation" "$INSTDIR"
    WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayIcon" "$INSTDIR\${APP}"
    WriteRegStr HKCU "${UNINSTALL_KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
    WriteRegStr HKCU "${UNINSTALL_KEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
    WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoModify" 1
    WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoRepair" 1
    IfErrors write_failed
    Goto done
    write_failed:
    MessageBox MB_ICONSTOP|MB_OK "Không thể hoàn tất cài đặt. Hãy kiểm tra dung lượng trống và quyền ghi rồi thử lại." /SD IDOK
    Abort
    done:
SectionEnd

Section "Uninstall"
    SetRegView 64
    SetShellVarContext current
    retry:
    ClearErrors
    Delete "$INSTDIR\${APP}"
    ${If} ${Errors}
        MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "Hãy đóng GPM Transfer rồi thử lại." /SD IDCANCEL IDRETRY retry
        Abort
    ${EndIf}
    Delete "$DESKTOP\GPM Transfer.lnk"
    Delete "$SMPROGRAMS\GPM Transfer.lnk"
    DeleteRegKey HKCU "${UNINSTALL_KEY}"
    Delete "$INSTDIR\Uninstall.exe"
    RMDir "$INSTDIR"
SectionEnd
