; Data directory (writable by all local users) and firewall rule.
; S-1-5-32-545 = local "Users" group, independent of the Windows display language.
; The firewall rule only matters after LAN access is switched on in the client.
!macro customInstall
  ReadEnvStr $R9 "PROGRAMDATA"
  CreateDirectory "$R9\FeedNavDemo"
  nsExec::Exec 'icacls "$R9\FeedNavDemo" /grant *S-1-5-32-545:(OI)(CI)M /T'
  Pop $R8
  nsExec::Exec 'netsh advfirewall firewall delete rule name="FeedNavDemo Backend"'
  Pop $R8
  nsExec::Exec 'netsh advfirewall firewall add rule name="FeedNavDemo Backend" dir=in action=allow program="$INSTDIR\resources\backend\FeedNavBackend.exe" profile=domain,private enable=yes'
  Pop $R8
!macroend

; The data directory is kept on uninstall.
!macro customUnInstall
  nsExec::Exec 'netsh advfirewall firewall delete rule name="FeedNavDemo Backend"'
  Pop $R8
!macroend
