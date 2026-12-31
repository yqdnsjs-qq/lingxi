' 启动灵犀，已在托盘时恢复原窗口。
Option Explicit
Dim fso, sh, here, bat, rc, q
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
here = fso.GetParentFolderName(WScript.ScriptFullName)
bat = here & "\start.bat"
If Not fso.FileExists(bat) Then
  MsgBox "找不到 start.bat：" & vbCrLf & bat, 16, "宇之语·灵犀"
  WScript.Quit 1
End If
sh.Environment("PROCESS")("EG2_HIDDEN") = "1"
q = Chr(34)
' 0 = 隐藏窗口；True = 等它跑完，好拿退出码
rc = sh.Run("cmd /c " & q & q & bat & q & q, 0, True)
If rc <> 0 And rc <> 2 Then
  MsgBox "灵犀没启动成功（退出码 " & rc & "）。" & vbCrLf & vbCrLf & _
         "看日志：logs\server.log 最后 30 行" & vbCrLf & _
         "想看弹窗提示：直接双击 start.bat 再试一次", 48, "宇之语·灵犀"
End If
