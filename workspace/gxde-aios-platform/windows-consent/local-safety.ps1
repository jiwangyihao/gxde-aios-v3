$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Add-Type -AssemblyName System.Windows.Forms,System.Drawing
Add-Type -ReferencedAssemblies System.Windows.Forms -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Text;
using System.Windows.Forms;
public static class SafetyInbox {
  private static readonly System.Collections.Concurrent.ConcurrentQueue<string> Lines = new System.Collections.Concurrent.ConcurrentQueue<string>();
  public static volatile bool Closed;
  public static void Start() {
    var reader=new System.Threading.Thread(()=> {
      try { string line; while((line=Console.In.ReadLine())!=null) Lines.Enqueue(line); }
      finally { Closed=true; }
    });
    reader.IsBackground=true; reader.Start();
  }
  public static bool TryTake(out string line) { return Lines.TryDequeue(out line); }
}
public class GxdeSafetyForm : Form {
  public event EventHandler Emergency;
  public bool Bound;
  public bool Destroyed;
  public IntPtr Target;
  public uint TargetPid;
  private IntPtr hook;
  private WinEvent callback;
  private delegate void WinEvent(IntPtr h,uint e,IntPtr w,int obj,int child,uint thread,uint time);
  [DllImport("user32.dll")] private static extern bool RegisterHotKey(IntPtr w,int id,uint mods,uint key);
  [DllImport("user32.dll")] private static extern bool UnregisterHotKey(IntPtr w,int id);
  [DllImport("user32.dll")] private static extern bool IsWindow(IntPtr w);
  [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(IntPtr w,out uint pid);
  [DllImport("user32.dll",CharSet=CharSet.Unicode)] private static extern int GetWindowText(IntPtr w,StringBuilder text,int count);
  [DllImport("user32.dll")] private static extern IntPtr SetWinEventHook(uint min,uint max,IntPtr module,WinEvent fn,uint pid,uint thread,uint flags);
  [DllImport("user32.dll")] private static extern bool UnhookWinEvent(IntPtr h);
  protected override bool ShowWithoutActivation { get { return true; } }
  protected override void OnHandleCreated(EventArgs e) {
    base.OnHandleCreated(e);
    Bound=RegisterHotKey(Handle,130,0x4007,0x1B); // Ctrl+Alt+Shift+Escape, no repeat
  }
  protected override void WndProc(ref Message m) {
    if(m.Msg==0x0312 && m.WParam.ToInt32()==130) { if(Emergency!=null) Emergency(this,EventArgs.Empty); }
    base.WndProc(ref m);
  }
  public bool Watch(long hwnd,uint pid) {
    Unwatch(); Target=new IntPtr(hwnd); TargetPid=pid; Destroyed=false;
    callback=(h,e,w,obj,child,t,time)=>{if(w==Target && obj==0) Destroyed=true;};
    hook=SetWinEventHook(0x8001,0x8001,IntPtr.Zero,callback,pid,0,0);
    return hook!=IntPtr.Zero && Valid();
  }
  public bool Valid() { uint pid; return !Destroyed && IsWindow(Target) && GetWindowThreadProcessId(Target,out pid)!=0 && pid==TargetPid; }
  public string TargetTitle() { var s=new StringBuilder(256); GetWindowText(Target,s,s.Capacity); return s.ToString(); }
  public void Unwatch() { if(hook!=IntPtr.Zero) UnhookWinEvent(hook); hook=IntPtr.Zero; Target=IntPtr.Zero; }
  protected override void Dispose(bool disposing) { Unwatch(); if(Bound) { Bound=false; if(IsHandleCreated) UnregisterHotKey(Handle,130); } base.Dispose(disposing); }
}
'@
function Send($value) { [Console]::Out.WriteLine(($value | ConvertTo-Json -Compress)); [Console]::Out.Flush() }
$form = New-Object GxdeSafetyForm
$form.Text = 'GXDE Windows - Local window permission'
$form.ClientSize = New-Object Drawing.Size(650,250)
$form.StartPosition = 'CenterScreen'
$form.ShowInTaskbar = $true
$label = New-Object Windows.Forms.Label
$label.Location = New-Object Drawing.Point(15,15)
$label.Size = New-Object Drawing.Size(620,135)
$label.Text = 'No permission. A local owner must approve one finite window lease. Ctrl+Alt+Shift+Escape stops this provider permanently.'
$form.Controls.Add($label)
$allow = New-Object Windows.Forms.Button
$allow.Text = 'Allow this window'
$allow.Location = New-Object Drawing.Point(15,160)
$allow.Size = New-Object Drawing.Size(145,36)
$allow.Enabled = $false
$deny = New-Object Windows.Forms.Button
$deny.Text = 'Deny / Revoke'
$deny.Location = New-Object Drawing.Point(170,160)
$deny.Size = New-Object Drawing.Size(145,36)
$stop = New-Object Windows.Forms.Button
$stop.Text = 'EMERGENCY STOP'
$stop.Location = New-Object Drawing.Point(325,160)
$stop.Size = New-Object Drawing.Size(200,36)
$form.Controls.AddRange(@($allow,$deny,$stop))
$form.AcceptButton = $deny
$form.CancelButton = $deny
$script:request = $null
$script:lease = $null
$script:stopped = $false
$script:closing = $false
function Revoke([string]$reason, [string]$source = 'native-local') {
  $script:lease = $null
  $allow.Enabled = $false
  $form.Unwatch()
  $deniedRequest = $script:request
  $script:request = $null
  Send @{event=$reason;source=$source}
  if($deniedRequest) { Send @{id=$deniedRequest.id;approved=$false;reason=$reason} }
  $label.Text = 'Permission denied: '+$reason+'. No automatic resume. A new local request is required.'
}
function Emergency([string]$source) {
  $script:stopped = $true
  Revoke 'stopped' $source
  $label.Text = 'STOPPED ('+$source+'). In-flight work cancelled. Remote reset is forbidden. Close this local session to start over.'
}
$allow.Add_Click({
  if($script:stopped -or !$script:request -or !$form.Bound -or !$form.Valid() -or [DateTime]::UtcNow -ge $script:answerDeadline) { Revoke 'revoked'; return }
  $now = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
  $script:lease = @{identity=[Guid]::NewGuid().ToString();expiresAt=($now+[long]$script:request.ttlMs)}
  Send @{id=$script:request.id;approved=$true;identity=$script:lease.identity;expiresAt=$script:lease.expiresAt}
  $script:request = $null
  $allow.Enabled = $false
  $label.Text = 'ACTIVE: '+$form.TargetTitle()+"`r`nExpires: "+[DateTimeOffset]::FromUnixTimeMilliseconds($script:lease.expiresAt).ToLocalTime()+"`r`nDeny / Revoke withdraws permission. Ctrl+Alt+Shift+Escape is the physical emergency stop."
})
$deny.Add_Click({ Revoke 'revoked' })
$stop.Add_Click({ Emergency 'local-button' })
$form.add_Emergency({ Emergency 'physical-hotkey' })
$form.Add_FormClosing({ if(!$script:closing) { $script:stopped=$true; Revoke 'stopped' } })
[SafetyInbox]::Start()
$timer = New-Object Windows.Forms.Timer
$timer.Interval = 20
$timer.Add_Tick({
  try {
    if(($script:lease -or $script:request) -and !$form.Valid()) { Revoke 'destroyed' }
    if($script:lease -and [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() -ge $script:lease.expiresAt) { Revoke 'expired' }
    if($script:request -and [DateTime]::UtcNow -ge $script:answerDeadline) { Revoke 'revoked' }
    $raw = $null
    if(![SafetyInbox]::TryTake([ref]$raw)) {
      if([SafetyInbox]::Closed) { $script:closing=$true; $form.Close() }
      return
    }
    if($raw.Length -gt 8192) { Emergency 'invalid channel'; return }
    $msg = $raw | ConvertFrom-Json
    switch($msg.method) {
      'ready' { Send @{id=$msg.id;ready=(!$script:stopped -and $form.Bound)} }
      'request' {
        if($script:stopped -or !$form.Bound -or $script:lease -or $script:request) { Send @{id=$msg.id;approved=$false;reason='stopped, hotkey unavailable or already busy'}; break }
        if($msg.level -notin @('observe','control') -or $msg.ttlMs -lt 1 -or $msg.ttlMs -gt 300000 -or $msg.pid -le 0 -or $msg.window_id -le 0 -or !$form.Watch([long]$msg.window_id,[uint32]$msg.pid)) { Send @{id=$msg.id;approved=$false;reason='invalid window or lease bounds'}; break }
        $script:request = $msg
        $script:answerDeadline = [DateTime]::UtcNow.AddSeconds(30)
        $label.Text = 'LOCAL PERMISSION REQUEST (default: deny)'+"`r`nWindow: "+$form.TargetTitle()+"`r`nPID: "+$msg.pid+'  HWND: '+$msg.window_id+"`r`nLevel: "+$msg.level+'  Duration: '+$msg.ttlMs+' ms'+"`r`nOnly this window. No OS grant change. Stop: Ctrl+Alt+Shift+Escape."
        $allow.Enabled = $true
      }
      'check' { Send @{id=$msg.id;valid=(!$script:stopped -and $script:lease -and $msg.identity -eq $script:lease.identity -and $form.Valid() -and [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() -lt $script:lease.expiresAt)} }
      'cancel' { Revoke 'revoked' }
      default { Send @{id=$msg.id;error='Only ready, request, check and cancel are accepted. Remote approval/reset is forbidden.'} }
    }
  } catch { Emergency 'safety channel error'; $script:closing=$true; $form.Close() }
})
$form.Add_Shown({$timer.Start(); if(!$form.Bound){$label.Text='Unavailable: Ctrl+Alt+Shift+Escape could not be registered. Permission remains denied.'}})
try { [Windows.Forms.Application]::Run($form) }
finally { $timer.Stop(); $timer.Dispose(); $form.Dispose() }
