# Installs the finished setup on this computer, opens the real app on a made-up
# home folder, clicks through every page and takes pictures. For the build server.
param([string]$Setup, [string]$Out)
$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force $Out | Out-Null
$p = Start-Process $Setup "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART" -Wait -PassThru
if ($p.ExitCode) { throw "setup failed: $($p.ExitCode)" }
$app = "$env:ProgramFiles\CoCleaner"
"Installed size: {0:N0} MB" -f ((Get-ChildItem $app -Recurse | Measure-Object Length -Sum).Sum / 1MB)

$realhome = $env:USERPROFILE
$sample = "$env:SystemDrive\Users\Demo"
function Sample($path, $mb) {
  $f = "$sample\$path"; New-Item -ItemType Directory -Force (Split-Path $f) | Out-Null
  $s = [IO.File]::Create($f); $s.SetLength($mb * 1MB); $s.Close()
}
Sample "AppData\Local\Google\Chrome\User Data\Default\Cache\Cache_Data\f_1" 940
Sample "AppData\Local\Google\Chrome\User Data\Default\Network\Cookies" 1
Sample "AppData\Local\pip\Cache\http\a" 1300
Sample "AppData\Local\npm-cache\_cacache\a" 610
Sample "AppData\Local\ms-playwright\chromium\a" 480
Sample "AppData\Local\CrashDumps\editor.exe.1234.dmp" 45
Sample "AppData\Roaming\Slack\Code Cache\js\a" 120
Sample "AppData\Roaming\Slack\Cache\a" 170
Sample "AppData\Roaming\Slack\Local State" 0
Sample "Downloads\Photo-Setup.exe" 88
$env:USERPROFILE = $sample
$msystem = $env:MSYSTEM; Remove-Item Env:MSYSTEM -ErrorAction SilentlyContinue  # like on a normal computer
$cli = "$app\cocleaner-cli.exe"
& $cli --version; if ($LASTEXITCODE) { throw "command line failed" }
& $cli scan --expert; if ($LASTEXITCODE) { throw "scan failed" }
& $cli apps | Select-Object -First 40
& $cli memory

Add-Type -AssemblyName System.Windows.Forms, System.Drawing
Add-Type 'using System; using System.Runtime.InteropServices; public class Win {
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out R r);
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(int f, int x, int y, int d, int e);
  public struct R { public int L, T, Right, B; } }'
[Win]::SetProcessDPIAware() | Out-Null
$watch = [Diagnostics.Stopwatch]::StartNew()
$env:G_MESSAGES_DEBUG = ""
$gui = Start-Process "$app\CoCleaner.exe" -PassThru -RedirectStandardError "$Out\stderr.txt"
while (-not $gui.MainWindowHandle -or $gui.MainWindowHandle -eq 0) {
  Start-Sleep -Milliseconds 100; $gui.Refresh()
  if ($gui.HasExited -or $watch.Elapsed.TotalSeconds -gt 60) { Get-Content "$Out\stderr.txt"; throw "no window" }
}
"Window after {0:N1} s" -f $watch.Elapsed.TotalSeconds
function Shot($name) {
  $r = New-Object Win+R; [Win]::GetWindowRect($gui.MainWindowHandle, [ref]$r) | Out-Null
  $i = New-Object Drawing.Bitmap ($r.Right - $r.L), ($r.B - $r.T)
  [Drawing.Graphics]::FromImage($i).CopyFromScreen($r.L, $r.T, 0, 0, $i.Size); $i.Save("$Out\$name.png")
}
function Keys($k, $wait) { [Win]::SetForegroundWindow($gui.MainWindowHandle) | Out-Null; [Windows.Forms.SendKeys]::SendWait($k); Start-Sleep $wait }
function Click($x, $y, $wait) {
  $r = New-Object Win+R; [Win]::GetWindowRect($gui.MainWindowHandle, [ref]$r) | Out-Null
  [Win]::SetForegroundWindow($gui.MainWindowHandle) | Out-Null
  [Win]::SetCursorPos($r.L + $x, $r.T + $y) | Out-Null; Start-Sleep -Milliseconds 400
  [Win]::mouse_event(2, 0, 0, 0, 0); Start-Sleep -Milliseconds 80; [Win]::mouse_event(4, 0, 0, 0, 0); Start-Sleep $wait
}
Start-Sleep 20
Shot "overview"
Keys "%2" 3; Shot "clean"
Keys "%3" 25; Shot "uninstall"
Click 329 557 6; Shot "app"
Keys "%4" 12; Shot "memory"
Keys "%5" 2; Shot "history"
Keys "^," 3; Shot "preferences"; Keys "{ESC}" 12
Keys "%2" 3; Click 971 698 3; Shot "confirm"
Keys "{TAB}{ENTER}" 25; Shot "result"
Keys "%5" 3; Shot "history"
if ($gui.HasExited) { Get-Content "$Out\stderr.txt"; throw "the window crashed" }
Stop-Process $gui
"--- stderr"; Get-Content "$Out\stderr.txt" | Select-Object -First 30

if (Test-Path "$sample\AppData\Local\Google\Chrome\User Data\Default\Cache") { throw "the window did not clean" }

Set-Content "$sample\AppData\Local\CoCleaner\settings.json" '{"low_memory": true, "low_memory_mb": 64000}'
$alert = Start-Process "$app\CoCleaner.exe" monitor -PassThru; Start-Sleep 9
$b = [Windows.Forms.Screen]::PrimaryScreen.Bounds; $i = New-Object Drawing.Bitmap $b.Width, $b.Height
[Drawing.Graphics]::FromImage($i).CopyFromScreen(0, 0, 0, 0, $b.Size); $i.Save("$Out\alert.png")
if ($alert.HasExited) { throw "the memory alert ended" }
Stop-Process $alert

# Clean for real, in the made-up home, the way Python behaves inside Git Bash.
$env:MSYSTEM = "UCRT64"
& $cli clean installers --apply --yes; if ($LASTEXITCODE) { throw "clean failed" }
if (Test-Path "$sample\Downloads\Photo-Setup.exe") { throw "installer still there" }
& $cli clean dev-caches --apply --yes; if ($LASTEXITCODE) { throw "clean failed" }
if (Test-Path "$sample\AppData\Local\pip\Cache") { throw "cache still there" }
if (-not (Test-Path "$sample\AppData\Local\Google\Chrome\User Data\Default\Network\Cookies")) { throw "cookies gone" }
& $cli clean system-temp windows-logs crash-reports --apply --yes; if ($LASTEXITCODE) { throw "administrator helper failed" }
& $cli memory drop-cache; if ($LASTEXITCODE) { throw "drop-cache failed" }
& $cli history

$env:USERPROFILE = $realhome
$p = Start-Process "$app\unins000.exe" "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART" -Wait -PassThru
Start-Sleep 3
if (Test-Path "$app\CoCleaner.exe") { throw "uninstall left files" }
"Uninstalled cleanly"
