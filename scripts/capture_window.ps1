# Capture a window (including WebView2 content) to PNG: powershell -File capture_window.ps1 -Title "..." -Out out.png
param([string]$Title = "Claude-GPT 协作台", [string]$Out = "$env:TEMP\collab-window.png")
Add-Type -AssemblyName System.Drawing
Add-Type -Namespace W -Name Cap -MemberDefinition @'
[DllImport("user32.dll")] public static extern bool GetWindowRect(System.IntPtr h, out RECT r);
[DllImport("user32.dll")] public static extern bool PrintWindow(System.IntPtr h, System.IntPtr dc, uint flags);
public struct RECT { public int L, T, R, B; }
'@
$p = Get-Process | Where-Object { $_.MainWindowTitle -eq $Title } | Select-Object -First 1
if (-not $p) { Write-Error "window not found: $Title"; exit 1 }
$r = New-Object W.Cap+RECT
[void][W.Cap]::GetWindowRect($p.MainWindowHandle, [ref]$r)
$bmp = New-Object System.Drawing.Bitmap ($r.R - $r.L), ($r.B - $r.T)
$g = [System.Drawing.Graphics]::FromImage($bmp)
$dc = $g.GetHdc()
[void][W.Cap]::PrintWindow($p.MainWindowHandle, $dc, 2)  # PW_RENDERFULLCONTENT
$g.ReleaseHdc($dc); $g.Dispose()
$bmp.Save($Out, [System.Drawing.Imaging.ImageFormat]::Png); $bmp.Dispose()
$Out
