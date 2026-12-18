param([Parameter(Mandatory=$true)][string]$Root,[ValidateSet('automatic','owner')][string]$Mode='automatic')
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Set-Location -LiteralPath $Root
$env:TEMP = Join-Path $Root 'temp'
$env:TMP = $env:TEMP
New-Item -ItemType Directory -Path $env:TEMP -Force | Out-Null
Add-Type -AssemblyName System.Windows.Forms,System.Drawing
Add-Type -ReferencedAssemblies System.Windows.Forms -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Text;
using System.Windows.Forms;
public class OwnedConsentWindow : Form {
  protected override bool ShowWithoutActivation { get { return true; } }
  public void RecreateOwnedHandle() { RecreateHandle(); }
  [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
  [DllImport("user32.dll")] public static extern IntPtr GetThreadDesktop(uint thread);
  [DllImport("user32.dll",CharSet=CharSet.Unicode)] public static extern bool GetUserObjectInformation(IntPtr obj,int index,StringBuilder text,uint size,out uint needed);
  [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr hwnd,IntPtr dc,uint flags);
  [StructLayout(LayoutKind.Sequential)] public struct Rect { public int left,top,right,bottom; }
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hwnd,out Rect rect);
  public static string Desktop() { uint n; var s=new StringBuilder(256); if(!GetUserObjectInformation(GetThreadDesktop(GetCurrentThreadId()),2,s,512,out n)) throw new Exception("Cannot identify desktop"); return s.ToString(); }
}
'@
$desktop = [OwnedConsentWindow]::Desktop()
if($Mode -eq 'automatic' -and $desktop -ne 'GXDE_R130_WinConsent') { throw 'Automatic acceptance requires the unswitched private desktop' }
$profileRoot = Join-Path $Root 'profile'
foreach($entry in @{'HOME'='home';'USERPROFILE'='home';'APPDATA'='roaming';'LOCALAPPDATA'='local';'XDG_CONFIG_HOME'='config';'XDG_DATA_HOME'='data';'XDG_CACHE_HOME'='cache';'DSH_HOME'='dsh';'DSH_AGENTS_HOME'='agents'}.GetEnumerator()) {
  $path = Join-Path $profileRoot $entry.Value
  New-Item -ItemType Directory -Path $path -Force | Out-Null
  [Environment]::SetEnvironmentVariable($entry.Key,$path,'Process')
}
$env:GXDE_WINCONSENT_MODE = $Mode
$env:GXDE_WINCONSENT_DESKTOP = $desktop
$form = New-Object OwnedConsentWindow
$form.Text = 'R130 WinConsent - OWNED SYNTHETIC WINDOW'
$form.ClientSize = New-Object Drawing.Size(670,280)
$form.StartPosition = 'Manual'
$form.Location = New-Object Drawing.Point(60,60)
$label = New-Object Windows.Forms.Label
$label.Text = 'R130 owned test only. No user data. Input below is synthetic. Consent/revoke/emergency controls are in the separate GXDE local window. No OS permission changes.'
$label.Location = New-Object Drawing.Point(15,15)
$label.Size = New-Object Drawing.Size(640,70)
$form.Controls.Add($label)
$text = New-Object Windows.Forms.TextBox
$text.Multiline = $true
$text.Location = New-Object Drawing.Point(15,95)
$text.Size = New-Object Drawing.Size(640,150)
$text.AccessibleName = 'R130 synthetic text'
$form.Controls.Add($text)
$form.ActiveControl = $text
$script:probe = $null
$script:rc = 1
$script:generation = 0
function PublishTarget {
  $script:generation++
  @{task='R130-WinConsent-owned';pid=$PID;window_id=$form.Handle.ToInt64().ToString();desktop=$desktop;generation=$script:generation} | ConvertTo-Json -Compress | Set-Content -Encoding UTF8 (Join-Path $Root 'owned-target.json')
}
function Snapshot([string]$name,[IntPtr]$handle=$form.Handle,[int]$ownerPid=$PID) {
  $rect = New-Object OwnedConsentWindow+Rect
  if(![OwnedConsentWindow]::GetWindowRect($handle,[ref]$rect)){throw 'Cannot bound owned window capture'}
  $bitmap = New-Object Drawing.Bitmap(($rect.right-$rect.left),($rect.bottom-$rect.top))
  $graphics = [Drawing.Graphics]::FromImage($bitmap)
  $dc = $graphics.GetHdc()
  try { $ok = [OwnedConsentWindow]::PrintWindow($handle,$dc,2) }
  finally { $graphics.ReleaseHdc($dc); $graphics.Dispose() }
  try { $bitmap.Save((Join-Path $Root $name),[Drawing.Imaging.ImageFormat]::Png) }
  finally { $bitmap.Dispose() }
  @{image=$name;source='owned HWND PrintWindow';desktop=$desktop;owner=$ownerPid;captured=$ok;cropped=$false} | ConvertTo-Json -Compress | Set-Content -Encoding UTF8 (Join-Path $Root ($name+'.json'))
}
$timer = New-Object Windows.Forms.Timer
$timer.Interval = 50
$script:deadline = [DateTime]::UtcNow.AddSeconds($(if($Mode -eq 'owner'){180}else{80}))
$script:captureAt = [DateTime]::UtcNow.AddSeconds(8)
$script:safetyCaptured = $false
$timer.Add_Tick({
  try {
    $clear = Join-Path $Root 'clear.request'
    if(Test-Path -LiteralPath $clear) { Remove-Item -LiteralPath $clear; $text.Clear() }
    @{text=$text.Text;generation=$script:generation;window_id=$form.Handle.ToInt64().ToString()} | ConvertTo-Json -Compress | Set-Content -Encoding UTF8 (Join-Path $Root 'fixture-state.json')
    if($script:probe -and !$script:safetyCaptured -and [DateTime]::UtcNow -gt $script:captureAt) {
      $script:safetyCaptured=$true
      $children = @(Get-CimInstance Win32_Process -Filter ('ParentProcessId='+$script:probe.Id))
      foreach($child in $children) {
        if($child.Name -ne 'powershell.exe'){continue}
        $process = Get-Process -Id $child.ProcessId
        if($process.MainWindowHandle -ne [IntPtr]::Zero){ Snapshot 'owned-safety.png' $process.MainWindowHandle $child.ProcessId }
      }
    }
    $recreate = Join-Path $Root 'recreate.request'
    if(Test-Path -LiteralPath $recreate) { Remove-Item -LiteralPath $recreate; $form.RecreateOwnedHandle(); PublishTarget }
    if(!$script:probe) {
      PublishTarget
      Snapshot 'owned-before.png'
      $start = New-Object Diagnostics.ProcessStartInfo
      $start.FileName = (Get-Command node.exe).Source
      $start.Arguments = 'device.mjs'
      $start.WorkingDirectory = $Root
      $start.UseShellExecute = $false
      $start.CreateNoWindow = $true
      $start.RedirectStandardOutput = $true
      $start.RedirectStandardError = $true
      $script:probe = New-Object Diagnostics.Process
      $script:probe.StartInfo = $start
      [void]$script:probe.Start()
      $script:stdout = $script:probe.StandardOutput.ReadToEndAsync()
      $script:stderr = $script:probe.StandardError.ReadToEndAsync()
    } elseif($script:probe.HasExited) {
      $script:probe.WaitForExit()
      [IO.File]::WriteAllText((Join-Path $Root 'device.log'),$script:stdout.Result)
      [IO.File]::WriteAllText((Join-Path $Root 'device.stderr.log'),$script:stderr.Result)
      $script:rc = $script:probe.ExitCode
      Snapshot 'owned-after.png'
      $form.Close()
    } elseif([DateTime]::UtcNow -gt $script:deadline) {
      # Cleanup timeout is a failed test, NEVER emergency-stop evidence.
      $script:probe.Kill(); $script:probe.WaitForExit(); $script:rc=124; $form.Close()
    }
  } catch {
    $_.ToString() | Set-Content -Encoding UTF8 (Join-Path $Root 'fixture-error.log')
    $form.Close()
  }
})
$form.Add_Shown({$timer.Start()})
try { [Windows.Forms.Application]::Run($form) }
finally {
  $timer.Stop(); $timer.Dispose()
  if($script:probe -and !$script:probe.HasExited){$script:probe.Kill();$script:probe.WaitForExit()}
  $form.Dispose()
}
exit $script:rc
