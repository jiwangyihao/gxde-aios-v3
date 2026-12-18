using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Automation;
using System.Windows.Forms;
// Run against the official GUI component (bin/share/licenses) and a new owned output directory.
// The supervisor never enumerates the everyday desktop. Input is possible only
// with --foreground-approved, on the exact desktop created by this invocation.
internal static class WindowsGridProbe
{
    const string TargetTitle = "R126 N07 owned receiver";
    const string SourceTitle = "R126 N07 owned source";
    const string DecoyTitle = "R126 N07 owned decoy";
    const string Payload = "R126 N07 synthetic text\r\nWindows OLE target only.";
    static readonly Stopwatch Clock = Stopwatch.StartNew();
    static StreamWriter Log;
    static string Root, Release, Desktop;
    static bool Foreground;
    static Process Product;
    static Form Target, Source, Decoy;
    static Panel SourceArea;
    static Label TargetLabel;
    static int TargetDrops, DecoyDrops, DragRuns;
    static string Received;
    static DragDropEffects DragResult;
    static Exception DragFailure;
    static readonly List<IntPtr> Owned = new List<IntPtr>();

    [StructLayout(LayoutKind.Sequential)] struct Rect { public int Left, Top, Right, Bottom; }
    [StructLayout(LayoutKind.Sequential)] struct Point { public int X, Y; }
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)] struct Startup {
        public int cb; public string reserved, desktop, title;
        public int x, y, width, height, charsX, charsY, fill, flags;
        public short show, reservedBytes; public IntPtr reserved2, stdin, stdout, stderr;
    }
    [StructLayout(LayoutKind.Sequential)] struct ProcessInfo { public IntPtr process, thread; public int pid, tid; }
    [StructLayout(LayoutKind.Sequential)] struct Input { public uint type; public InputUnion data; }
    [StructLayout(LayoutKind.Explicit)] struct InputUnion {
        [FieldOffset(0)] public MouseInput mouse;
        [FieldOffset(0)] public KeyInput key;
    }
    [StructLayout(LayoutKind.Sequential)] struct MouseInput {
        public int x, y; public uint data, flags, time; public UIntPtr extra;
    }
    [StructLayout(LayoutKind.Sequential)] struct KeyInput {
        public ushort key, scan; public uint flags, time; public UIntPtr extra;
    }
    [StructLayout(LayoutKind.Sequential)] struct BasicLimit {
        public long processTime, jobTime; public uint flags; public UIntPtr min, max;
        public uint active; public UIntPtr affinity; public uint priority, scheduling;
    }
    [StructLayout(LayoutKind.Sequential)] struct IoCounters { public ulong readOps, writeOps, otherOps, readBytes, writeBytes, otherBytes; }
    [StructLayout(LayoutKind.Sequential)] struct JobLimit {
        public BasicLimit basic; public IoCounters io; public UIntPtr processMemory, jobMemory, peakProcess, peakJob;
    }
    delegate bool EnumWindow(IntPtr window, IntPtr context);
    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)] static extern IntPtr CreateDesktop(string name, IntPtr device, IntPtr mode, uint flags, uint access, IntPtr security);
    [DllImport("user32.dll", SetLastError = true)] static extern IntPtr OpenInputDesktop(uint flags, bool inherit, uint access);
    [DllImport("user32.dll", SetLastError = true)] static extern bool SwitchDesktop(IntPtr desktop);
    [DllImport("user32.dll")] static extern bool CloseDesktop(IntPtr desktop);
    [DllImport("user32.dll")] static extern IntPtr GetThreadDesktop(uint thread);
    [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)] static extern bool GetUserObjectInformation(IntPtr value, int index, StringBuilder buffer, int length, out int needed);
    [DllImport("user32.dll")] static extern bool EnumDesktopWindows(IntPtr desktop, EnumWindow callback, IntPtr context);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr window, out uint pid);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr window);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr window, StringBuilder text, int capacity);
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern bool SetWindowPos(IntPtr window, IntPtr after, int x, int y, int width, int height, uint flags);
    [DllImport("user32.dll")] static extern IntPtr WindowFromPoint(Point point);
    [DllImport("user32.dll")] static extern IntPtr GetAncestor(IntPtr window, uint flags);
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr window, out Rect rect);
    [DllImport("user32.dll")] static extern bool PrintWindow(IntPtr window, IntPtr dc, uint flags);
    [DllImport("user32.dll")] static extern uint GetDpiForWindow(IntPtr window);
    [DllImport("user32.dll")] static extern bool SetProcessDpiAwarenessContext(IntPtr context);
    [DllImport("user32.dll")] static extern uint SendInput(uint count, Input[] input, int size);
    [DllImport("user32.dll")] static extern int GetSystemMetrics(int index);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)] static extern bool CreateProcess(string app, StringBuilder command, IntPtr processSecurity, IntPtr threadSecurity, bool inherit, uint flags, IntPtr environment, string cwd, ref Startup startup, out ProcessInfo info);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);
    [DllImport("kernel32.dll")] static extern uint WaitForSingleObject(IntPtr handle, uint milliseconds);
    [DllImport("kernel32.dll")] static extern bool GetExitCodeProcess(IntPtr handle, out uint code);
    [DllImport("kernel32.dll")] static extern IntPtr CreateJobObject(IntPtr security, string name);
    [DllImport("kernel32.dll")] static extern bool SetInformationJobObject(IntPtr job, int kind, ref JobLimit info, uint length);
    [DllImport("kernel32.dll")] static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
    [DllImport("kernel32.dll")] static extern uint ResumeThread(IntPtr thread);
    [DllImport("kernel32.dll")] static extern bool TerminateProcess(IntPtr process, uint code);

    static void Record(string value) { lock (Log) { Log.WriteLine(Clock.Elapsed.TotalSeconds.ToString("F3", System.Globalization.CultureInfo.InvariantCulture) + " " + value); Log.Flush(); } }
    static void Require(bool value, string why) { if (!value) throw new InvalidOperationException(why + " win32=" + Marshal.GetLastWin32Error()); }
    static void Wait(Func<bool> done, int milliseconds, string why) {
        long end = Clock.ElapsedMilliseconds + milliseconds;
        while (!done()) { Require(Clock.ElapsedMilliseconds < end, why); Application.DoEvents(); Thread.Sleep(12); }
    }
    static void Pump(int milliseconds) { long end = Clock.ElapsedMilliseconds + milliseconds; while (Clock.ElapsedMilliseconds < end) { Application.DoEvents(); Thread.Sleep(12); } }
    static string DeskName(IntPtr desktop) { var text = new StringBuilder(256); int needed; Require(GetUserObjectInformation(desktop, 2, text, text.Capacity * 2, out needed), "desktop name"); return text.ToString(); }
    static void InputGate() {
        Require(Foreground && Desktop.StartsWith("GXDE-R126-N07Win-", StringComparison.Ordinal), "foreground slot not approved");
        IntPtr input = OpenInputDesktop(0, false, 1);
        Require(input != IntPtr.Zero, "input desktop handle");
        try { Require(DeskName(input) == Desktop && DeskName(GetThreadDesktop(GetCurrentThreadId())) == Desktop, "input desktop changed; no input sent"); }
        finally { CloseDesktop(input); }
    }
    static bool Ours(IntPtr window) { uint pid; GetWindowThreadProcessId(window, out pid); return pid == (uint)Process.GetCurrentProcess().Id || (Product != null && pid == (uint)Product.Id); }
    static void Move(int x, int y, uint button) {
        InputGate();
        IntPtr hit = WindowFromPoint(new Point { X = x, Y = y });
        Require(hit != IntPtr.Zero && Ours(hit), "pointer destination is not an owned window");
        int left = GetSystemMetrics(76), top = GetSystemMetrics(77), width = GetSystemMetrics(78), height = GetSystemMetrics(79);
        var input = new Input { type = 0, data = new InputUnion { mouse = new MouseInput { x = (int)((long)(x - left) * 65535 / (width - 1)), y = (int)((long)(y - top) * 65535 / (height - 1)), flags = 0xC001 | button } } };
        Require(SendInput(1, new[] { input }, Marshal.SizeOf(typeof(Input))) == 1, "owned pointer input");
    }
    static void Key(ushort key) {
        InputGate(); Require(Ours(GetForegroundWindow()), "keyboard foreground is not owned");
        var down = new Input { type = 1, data = new InputUnion { key = new KeyInput { key = key } } };
        var up = down; up.data.key.flags = 2;
        Require(SendInput(2, new[] { down, up }, Marshal.SizeOf(typeof(Input))) == 2, "owned key input");
    }
    static void Click(Control control) { var p = control.PointToScreen(new System.Drawing.Point(control.Width / 2, control.Height / 2)); Move(p.X, p.Y, 2); Move(p.X, p.Y, 4); Pump(100); }
    static void Capture(IntPtr window, string name) {
        Require(Ours(window), "capture must be PID-owned"); Rect r; Require(GetWindowRect(window, out r), "window rectangle");
        using (var bitmap = new Bitmap(r.Right - r.Left, r.Bottom - r.Top, PixelFormat.Format32bppArgb))
        using (var graphics = Graphics.FromImage(bitmap)) {
            IntPtr dc = graphics.GetHdc(); bool printed;
            try { printed = PrintWindow(window, dc, 2); } finally { graphics.ReleaseHdc(dc); }
            Require(printed, "PrintWindow"); bitmap.Save(Path.Combine(Root, name + ".png"), ImageFormat.Png);
            Record("frame=" + name + " pixels=" + bitmap.Width + "x" + bitmap.Height + " dpi=" + GetDpiForWindow(window));
        }
    }
    static List<IntPtr> ProductWindows() {
        var result = new List<IntPtr>();
        Require(DeskName(GetThreadDesktop(GetCurrentThreadId())) == Desktop, "enumeration desktop mismatch");
        Require(EnumDesktopWindows(GetThreadDesktop(GetCurrentThreadId()), delegate(IntPtr w, IntPtr unused) {
            uint pid; GetWindowThreadProcessId(w, out pid);
            if (Product != null && pid == (uint)Product.Id && IsWindowVisible(w)) result.Add(w);
            return true;
        }, IntPtr.Zero), "owned desktop enumeration");
        return result;
    }
    static IntPtr Portal() {
        foreach (IntPtr w in ProductWindows()) { var title = new StringBuilder(256); GetWindowText(w, title, 256); if (title.ToString().Contains("传送门") || title.ToString().Contains("Portal")) return w; }
        return IntPtr.Zero;
    }
    static void PlacePortal(IntPtr panel) {
        Require(Ours(panel), "place owned portal"); Rect r; Require(GetWindowRect(panel, out r), "portal geometry");
        var bounds = Screen.PrimaryScreen.Bounds;
        Require(SetWindowPos(panel, IntPtr.Zero, bounds.Right - (r.Right - r.Left) - 20, bounds.Top + 30, 0, 0, 0x15), "place owned portal");
        Pump(150);
    }
    static AutomationElement Find(IntPtr window, Func<AutomationElement, bool> predicate) {
        Require(Ours(window), "UIA root must be PID-owned");
        var elements = AutomationElement.FromHandle(window).FindAll(TreeScope.Descendants, Condition.TrueCondition);
        foreach (AutomationElement e in elements) if (predicate(e)) return e;
        return null;
    }
    static AutomationElement Tile(IntPtr window) { return Find(window, delegate(AutomationElement e) { return e.Current.ControlType == ControlType.Button && e.Current.Name.Contains(TargetTitle) && !e.Current.IsOffscreen; }); }
    static void Invoke(AutomationElement element) { Require(element != null, "missing accessible action"); object pattern; Require(element.TryGetCurrentPattern(InvokePattern.Pattern, out pattern), "action has no InvokePattern"); ((InvokePattern)pattern).Invoke(); }
    static Process StartProduct(string intent) {
        var info = new ProcessStartInfo(Path.Combine(Release, "bin", "gxde-aios-desktop.exe"), "--" + intent + " --data-dir \"" + Path.Combine(Root, "profile") + "\"");
        info.UseShellExecute = false; info.WorkingDirectory = Root; info.CreateNoWindow = true;
        info.RedirectStandardOutput = true; info.RedirectStandardError = true;
        var p = new Process { StartInfo = info };
        p.OutputDataReceived += delegate(object sender, DataReceivedEventArgs e) { if (e.Data != null) { lock (Log) { Record("product.stdout " + e.Data); } } };
        p.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs e) { if (e.Data != null) { lock (Log) { Record("product.stderr " + e.Data); } } };
        Require(p.Start(), "start product"); p.BeginOutputReadLine(); p.BeginErrorReadLine(); return p;
    }
    static IntPtr ShowPortal() {
        using (var activation = StartProduct("portal")) { Wait(delegate { return activation.HasExited; }, 2500, "portal IPC exit"); Require(activation.ExitCode == 0, "portal IPC result"); }
        Wait(delegate { return Portal() != IntPtr.Zero; }, 2500, "visible portal");
        IntPtr panel = Portal(); PlacePortal(panel); Wait(delegate { return Tile(panel) != null; }, 2500, "owned target card"); return panel;
    }
    static Form MakeForm(string title, int x, int y) {
        var form = new Form { Text = title, StartPosition = FormStartPosition.Manual, Bounds = new Rectangle(x, y, 540, 280), AutoScaleMode = AutoScaleMode.None };
        form.Show(); Owned.Add(form.Handle); return form;
    }
    static void DragThrough(IntPtr panel, bool cancel) {
        AutomationElement tile = Tile(panel); Require(tile != null, "drag target card");
        var r = tile.Current.BoundingRectangle; int tx = (int)(r.X + r.Width / 2), ty = (int)(r.Y + r.Height / 2);
        Require(r.Width > 0 && r.Height > 0, "nonempty target card");
        var sourcePoint = SourceArea.PointToScreen(new System.Drawing.Point(60, 60));
        // Raising only our source keeps its drag origin exposed. Do not cover the card.
        Source.BringToFront(); Pump(100);
        DragFailure = null; DragResult = DragDropEffects.None; int before = DragRuns, phase = 0;
        var timer = new System.Windows.Forms.Timer { Interval = 40 };
        long start = Clock.ElapsedMilliseconds;
        timer.Tick += delegate {
            try {
                long elapsed = Clock.ElapsedMilliseconds - start;
                if (phase == 0 && elapsed >= 200) { phase = 1; Move(tx, ty, 0); Record("drag.enter-card cancel=" + cancel + " point=" + tx + "," + ty); }
                else if (cancel && phase == 1 && elapsed >= 400) { phase = 3; Key(27); Move(sourcePoint.X, sourcePoint.Y, 4); timer.Stop(); Record("drag.escape"); }
                else if (!cancel && phase == 1 && elapsed >= 1150) {
                    phase = 2; Require(GetAncestor(GetForegroundWindow(), 2) == Target.Handle, "hover did not activate the owned receiver");
                    Require(TargetDrops == 0 && DecoyDrops == 0, "hover delivered before release");
                    Record("drag.hover-activated receiver=1 drops=0 decoy=0");
                    Capture(Target.Handle, "hover-target");
                    var p = TargetLabel.PointToScreen(new System.Drawing.Point(TargetLabel.Width / 2, TargetLabel.Height / 2)); Move(p.X, p.Y, 0);
                }
                else if (!cancel && phase == 2 && elapsed >= 1500) { phase = 3; var p = TargetLabel.PointToScreen(new System.Drawing.Point(TargetLabel.Width / 2, TargetLabel.Height / 2)); Move(p.X, p.Y, 4); timer.Stop(); }
            } catch (Exception e) { DragFailure = e; timer.Stop(); try { Key(27); Move(sourcePoint.X, sourcePoint.Y, 4); } catch { } }
        };
        timer.Start();
        try { Move(sourcePoint.X, sourcePoint.Y, 2); Wait(delegate { return DragRuns > before || DragFailure != null; }, 4500, "OLE drag return"); }
        finally { timer.Stop(); timer.Dispose(); if (phase < 3) { Key(27); Move(sourcePoint.X, sourcePoint.Y, 4); } }
        if (DragFailure != null) throw DragFailure;
        Record("drag.return cancel=" + cancel + " effect=" + DragResult + " receiver=" + TargetDrops + " decoy=" + DecoyDrops);
        if (cancel) Require(DragResult == DragDropEffects.None && TargetDrops == 0 && DecoyDrops == 0, "cancel delivered data");
        else Require(DragResult == DragDropEffects.Copy && TargetDrops == 1 && DecoyDrops == 0 && Received == Payload, "OLE payload/target mismatch");
    }
    static void QuitProduct() {
        using (var activation = StartProduct("chat")) { Wait(delegate { return activation.HasExited; }, 2500, "chat IPC exit"); Require(activation.ExitCode == 0, "chat IPC result"); }
        AutomationElement menu = null;
        Wait(delegate { foreach (IntPtr w in ProductWindows()) { menu = Find(w, delegate(AutomationElement e) { return e.Current.Name == "桌面菜单" || e.Current.Name == "Desktop menu"; }); if (menu != null) return true; } return false; }, 2500, "desktop menu");
        Invoke(menu); AutomationElement quit = null;
        Wait(delegate { foreach (IntPtr w in ProductWindows()) { quit = Find(w, delegate(AutomationElement e) { return e.Current.Name == "退出" || e.Current.Name == "Quit"; }); if (quit != null) return true; } return false; }, 1500, "quit menu action");
        Invoke(quit); Wait(delegate { return Product.HasExited; }, 4000, "product graceful exit");
        Require(Product.ExitCode == 0, "product exit status"); Record("product.menu-quit exit=0");
    }
    static int Exercise(string root, string release, string desktop, bool foreground, string scale) {
        Root = root; Release = release; Desktop = desktop; Foreground = foreground;
        Directory.CreateDirectory(root); Log = new StreamWriter(Path.Combine(root, "probe.log"), false, new UTF8Encoding(false));
        try {
            Require(DeskName(GetThreadDesktop(GetCurrentThreadId())) == desktop, "child desktop");
            foreach (string key in new[] { "APPDATA", "LOCALAPPDATA", "USERPROFILE", "HOME", "TEMP", "TMP" }) { string p = Path.Combine(root, "environment", key); Directory.CreateDirectory(p); Environment.SetEnvironmentVariable(key, p); }
            string windows = Environment.GetEnvironmentVariable("SystemRoot"); Environment.SetEnvironmentVariable("PATH", Path.Combine(windows, "System32") + ";" + windows);
            foreach (string key in new[] { "QT_QPA_PLATFORM", "QT_QPA_PLATFORM_PLUGIN_PATH", "QT_PLUGIN_PATH", "QML_IMPORT_PATH", "QML2_IMPORT_PATH", "QT_QUICK_BACKEND", "QT_SCREEN_SCALE_FACTORS", "QT_FONT_DPI", "QT_LOGGING_TO_CONSOLE", "GXDE_DSH_LAUNCH_URL" }) Environment.SetEnvironmentVariable(key, null);
            Environment.SetEnvironmentVariable("QT_SCALE_FACTOR", scale);
            Environment.SetEnvironmentVariable("QT_FORCE_STDERR_LOGGING", "1");
            Environment.SetEnvironmentVariable("QT_LOGGING_RULES", "gxde.todo.launch.info=true;gxde.desktop.data.info=true");
            Environment.SetEnvironmentVariable("QT_ACCESSIBILITY", "1");
            SetProcessDpiAwarenessContext(new IntPtr(-4)); Application.EnableVisualStyles();
            var screen = Screen.PrimaryScreen.Bounds;
            Target = MakeForm(TargetTitle, screen.Left + 20, screen.Top + 30);
            TargetLabel = new Label { Dock = DockStyle.Fill, Text = "OWNED RECEIVER\r\nSynthetic OLE text only\r\nDrops: 0", TextAlign = ContentAlignment.MiddleCenter, Font = new Font("Segoe UI", 16), AllowDrop = true };
            Target.Controls.Add(TargetLabel);
            TargetLabel.DragEnter += delegate(object sender, DragEventArgs e) { e.Effect = e.Data.GetDataPresent(DataFormats.UnicodeText) ? DragDropEffects.Copy : DragDropEffects.None; };
            TargetLabel.DragDrop += delegate(object sender, DragEventArgs e) { Received = e.Data.GetData(DataFormats.UnicodeText) as string; TargetDrops++; TargetLabel.Text = "OWNED RECEIVER\r\nDrops: " + TargetDrops + "\r\n" + Received; e.Effect = DragDropEffects.Copy; Record("receiver.drop payload-exact=" + (Received == Payload)); };
            Decoy = MakeForm(DecoyTitle, screen.Left + 20, screen.Top + 340); Decoy.AllowDrop = true;
            Decoy.DragEnter += delegate(object sender, DragEventArgs e) { e.Effect = DragDropEffects.Copy; };
            Decoy.DragDrop += delegate { DecoyDrops++; Record("decoy.unexpected-drop"); };
            Source = MakeForm(SourceTitle, screen.Left + 20, screen.Top + 650);
            SourceArea = new Panel { Dock = DockStyle.Fill, BackColor = Color.LightSteelBlue };
            Source.Controls.Add(SourceArea);
            SourceArea.Paint += delegate(object sender, PaintEventArgs e) { e.Graphics.DrawString("OWNED SOURCE - synthetic text", SystemFonts.CaptionFont, Brushes.Black, 20, 25); };
            SourceArea.MouseDown += delegate(object sender, MouseEventArgs e) { if (e.Button != MouseButtons.Left) return; var data = new DataObject(); data.SetData(DataFormats.UnicodeText, Payload); DragResult = SourceArea.DoDragDrop(data, DragDropEffects.Copy); DragRuns++; };
            Record("scope=dedicated-win32-desktop mode=" + (foreground ? "foreground-approved" : "inactive-guard") + " qt-scale-factor=" + scale + " screen=" + screen.Width + "x" + screen.Height);
            Product = StartProduct("daemon"); Record("product.pid=" + Product.Id + " entry=daemon");
            Wait(delegate { return File.Exists(Path.Combine(root, "profile", "desktop.lock")) || Product.HasExited; }, 5000, "daemon primary lock");
            Require(!Product.HasExited, "daemon failed before portal");
            Require(Product.WaitForInputIdle(5000), "daemon GUI input-idle readiness");
            Record("daemon.input-idle=1");
            foreach (ProcessModule module in Product.Modules) if (module.ModuleName.StartsWith("Qt6", StringComparison.OrdinalIgnoreCase)) Record("primary.module=" + module.ModuleName);
            // Input-idle can occur during Qt's nested font/QML initialization.
            Pump(2000); Record("daemon.qml-settle=2000ms");
            using (var activation = StartProduct("portal")) { Wait(delegate { return activation.HasExited; }, 5000, "initial portal IPC exit"); Record("portal.ipc-exit=" + activation.ExitCode + " primary-exited=" + Product.HasExited + " owned-visible=" + ProductWindows().Count + " portal-visible=" + (Portal() != IntPtr.Zero)); Require(activation.ExitCode == 0, "initial portal IPC result"); }
            Wait(delegate { return Portal() != IntPtr.Zero || Product.HasExited; }, 5000, "first portal window"); Require(!Product.HasExited, "product failed before portal");
            IntPtr panel = Portal(); PlacePortal(panel); Pump(700); Capture(panel, foreground ? "grid-initial" : "inactive-guard");
            if (!foreground) {
                Require(Tile(panel) == null, "inactive desktop exposed target selection");
                Record("inactive-guard target-card=absent input-sent=0");
            } else {
                Wait(delegate { return Tile(panel) != null; }, 2500, "initial owned target card");
                Record("card.receiver bounds=" + Tile(panel).Current.BoundingRectangle);
                Key(27); Wait(delegate { return Portal() == IntPtr.Zero; }, 1000, "Escape hides grid");
                Require(TargetDrops == 0 && DecoyDrops == 0, "grid cancel delivered"); Record("grid.escape receiver=0 decoy=0");
                Click(TargetLabel); panel = ShowPortal(); Capture(panel, "grid-choice");
                AutomationElement tile = Tile(panel); tile.SetFocus(); Key(13);
                Wait(delegate { return GetAncestor(GetForegroundWindow(), 2) == Target.Handle && Portal() == IntPtr.Zero; }, 1500, "Enter activates exact receiver");
                Require(TargetDrops == 0 && DecoyDrops == 0, "selection alone delivered"); Record("grid.enter owned-foreground=1 receiver=0 decoy=0");
                Capture(Target.Handle, "selected-target");
                panel = ShowPortal(); DragThrough(panel, true); Capture(Target.Handle, "cancelled-target");
                Click(TargetLabel); panel = ShowPortal(); DragThrough(panel, false); Capture(Target.Handle, "delivered-target");
            }
            QuitProduct(); Record("RESULT=PASS"); return 0;
        } catch (Exception e) { Record("RESULT=FAIL " + e); return 1; }
        finally { if (Source != null) Source.Dispose(); if (Decoy != null) Decoy.Dispose(); if (Target != null) Target.Dispose(); Log.Dispose(); }
    }
    static string Quote(string value) { Require(!value.Contains("\""), "quote in path"); return "\"" + value + "\""; }
    static int Supervise(string root, string release, bool foreground) {
        Require(!Directory.Exists(root), "output must be new"); Directory.CreateDirectory(root);
        string desktopName = "GXDE-R126-N07Win-" + Guid.NewGuid().ToString("N");
        IntPtr desktop = CreateDesktop(desktopName, IntPtr.Zero, IntPtr.Zero, 0, 0x1FF, IntPtr.Zero);
        Require(desktop != IntPtr.Zero, "create owned desktop");
        IntPtr previous = OpenInputDesktop(0, false, 0x101); Require(previous != IntPtr.Zero, "save input desktop");
        bool switched = false; int result = 0;
        try {
            if (foreground) { Require(SwitchDesktop(desktop), "switch approved dedicated desktop"); switched = true; }
            foreach (string scale in foreground ? new[] { "1", "1.5" } : new[] { "1" }) {
                string caseRoot = Path.Combine(root, "scale-" + scale);
                var startup = new Startup { cb = Marshal.SizeOf(typeof(Startup)), desktop = "winsta0\\" + desktopName };
                ProcessInfo info; string self = Process.GetCurrentProcess().MainModule.FileName;
                string command = Quote(self) + " --child " + Quote(caseRoot) + " " + Quote(release) + " " + Quote(desktopName) + " " + (foreground ? "yes" : "no") + " " + scale;
                Require(CreateProcess(self, new StringBuilder(command), IntPtr.Zero, IntPtr.Zero, false, 4, IntPtr.Zero, root, ref startup, out info), "launch isolated child");
                IntPtr job = CreateJobObject(IntPtr.Zero, null);
                try {
                    var limit = new JobLimit { basic = new BasicLimit { flags = 0x2000 } };
                    if (job == IntPtr.Zero || !SetInformationJobObject(job, 9, ref limit, (uint)Marshal.SizeOf(typeof(JobLimit))) || !AssignProcessToJobObject(job, info.process)) { TerminateProcess(info.process, 125); throw new InvalidOperationException("cannot scope child process tree"); }
                    ResumeThread(info.thread);
                    uint wait = WaitForSingleObject(info.process, 35000), code;
                    if (wait != 0) { File.WriteAllText(Path.Combine(caseRoot, "watchdog.log"), "owned child exceeded 35s; job cleanup\n"); result = 124; }
                    else { Require(GetExitCodeProcess(info.process, out code), "child exit status"); if (code != 0) result = (int)code; }
                } finally { if (job != IntPtr.Zero) CloseHandle(job); CloseHandle(info.thread); CloseHandle(info.process); }
                if (result != 0) break;
            }
        } finally {
            bool restored = !switched || SwitchDesktop(previous);
            File.WriteAllText(Path.Combine(root, "cleanup.log"), "switched=" + switched + " restored=" + restored + " child-jobs-closed=True result=" + result + "\n");
            CloseDesktop(previous); CloseDesktop(desktop);
            Require(restored, "restore prior input desktop");
        }
        return result;
    }
    [STAThread] static int Main(string[] args) {
        try {
            if (args.Length == 6 && args[0] == "--child") return Exercise(args[1], args[2], args[3], args[4] == "yes", args[5]);
            if ((args.Length == 3 || args.Length == 4) && args[0] == "--run") return Supervise(Path.GetFullPath(args[1]), Path.GetFullPath(args[2]), args.Length == 4 && args[3] == "--foreground-approved");
            Console.Error.WriteLine("WindowsGridProbe --run NEW_OUTPUT COMPLETE_RELEASE [--foreground-approved]"); return 2;
        } catch (Exception e) { Console.Error.WriteLine(e); return 1; }
    }
}
