' 安静启动.vbs —— 隐藏黑色命令窗口，后台启动挂机助手
' 双击本文件即可；出问题请改双击「开始刷课.bat」，那个窗口会写明原因。
Option Explicit

Dim sh, fso, root, bat, i, ok
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
root = fso.GetParentFolderName(WScript.ScriptFullName)

bat = root & "\开始刷课.bat"
If Not fso.FileExists(bat) Then bat = root & "\一键刷课.bat"
If Not fso.FileExists(bat) Then
  MsgBox "没找到「开始刷课.bat」，请把本文件和它放在同一个文件夹里。", 16, "挂机助手"
  WScript.Quit 1
End If

' 0 = 窗口完全隐藏；False = 不等它结束就返回（它是常驻服务）
sh.Run """" & bat & """", 0, False

' 最多等 25 秒，看板起来了就静默退出，用户什么都不用做
ok = False
For i = 1 To 25
  WScript.Sleep 1000
  If PanelUp() Then
    ok = True
    Exit For
  End If
Next

If Not ok Then
  MsgBox "启动 25 秒后仍没连上看板，可能没成功。" & vbCrLf & vbCrLf & _
         "最常见的原因：" & vbCrLf & _
         "  1. 杀毒软件把 程序\python 文件夹删了或隔离了" & vbCrLf & _
         "  2. 文件夹还在压缩包里，没有「全部解压」到桌面" & vbCrLf & _
         "  3. 文件夹在微信接收目录里，权限不够" & vbCrLf & vbCrLf & _
         "想知道具体原因：双击同目录的「开始刷课.bat」，" & vbCrLf & _
         "窗口里会写明卡在哪一步。", 48, "挂机助手"
End If

' 看板默认端口 8787；用 WinHttp 直连，不受 IE 代理设置影响
Function PanelUp()
  Dim h
  On Error Resume Next
  PanelUp = False
  Set h = CreateObject("WinHttp.WinHttpRequest.5.1")
  If Err.Number <> 0 Then
    On Error GoTo 0
    Exit Function
  End If
  h.SetTimeouts 1500, 1500, 1500, 2500
  h.Open "GET", "http://127.0.0.1:8787/version", False
  h.Send
  If Err.Number = 0 Then
    If h.Status >= 200 And h.Status < 500 Then PanelUp = True
  End If
  On Error GoTo 0
End Function
