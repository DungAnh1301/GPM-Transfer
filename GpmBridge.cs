// Route a user click to a visible GPM-Login toolbar button. No file paths,
// profile IDs, keyboard events or dialog confirmations are accepted here.
using System;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Automation;

internal static class GpmBridge
{
    internal const int Requested = 0, NotRunning = 10, Multiple = 11, Unsupported = 12,
        Busy = 13, ChooseProfiles = 14, Manual = 15, Uncertain = 16, Invalid = 17;

    [DllImport("user32.dll")] private static extern bool IsIconic(IntPtr window);
    [DllImport("user32.dll")] private static extern bool IsWindowEnabled(IntPtr window);
    [DllImport("user32.dll")] private static extern bool IsWindowVisible(IntPtr window);
    [DllImport("user32.dll")] private static extern bool ShowWindowAsync(IntPtr window, int command);
    [DllImport("user32.dll")] private static extern bool SetForegroundWindow(IntPtr window);
    [DllImport("user32.dll")] private static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(IntPtr window, out int pid);
    private delegate bool VisitWindow(IntPtr window, IntPtr data);
    [DllImport("user32.dll")] private static extern bool EnumWindows(VisitWindow callback, IntPtr data);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int GetWindowText(IntPtr window, StringBuilder title, int size);

    private static bool Owned(IntPtr window, int pid)
    {
        int owner;
        return window != IntPtr.Zero && GetWindowThreadProcessId(window, out owner) != 0
            && owner == pid && IsWindowVisible(window);
    }

    // A minimized GPM may designate a second, untitled window as MainWindowHandle.
    internal static IntPtr ProfileWindow(int pid)
    {
        var match = IntPtr.Zero;
        int matches = 0;
        var title = new StringBuilder(128);
        EnumWindows(delegate(IntPtr handle, IntPtr data) {
            if (Owned(handle, pid) && GetWindowText(handle, title, title.Capacity) > 0 &&
                title.ToString().StartsWith("GPM-Login v4.", StringComparison.OrdinalIgnoreCase))
            {
                match = handle;
                matches++;
            }
            return true;
        }, IntPtr.Zero);
        return matches == 1 ? match : IntPtr.Zero;
    }

    private static AutomationElement Find(AutomationElement root, string id, ControlType type)
    {
        var condition = new AndCondition(
            new PropertyCondition(AutomationElement.AutomationIdProperty, id),
            new PropertyCondition(AutomationElement.ControlTypeProperty, type));
        var control = root.FindFirst(TreeScope.Descendants, condition);
        if (control == null || control.Current.ProcessId != root.Current.ProcessId ||
            control.Current.IsOffscreen || !control.Current.IsEnabled) return null;
        return control;
    }

    internal static int RequestToolbar(bool export, Func<string, string> readLabel, Func<string, int> invoke)
    {
        // These are the toolbar entries, never the final Import in an open dialog.
        if (!export) return invoke("btnImportProfile");
        var label = readLabel("lblSelectedProfileCount");
        // GPM 4.3 shows e.g. "1 profiles đang chọn". Do not mistake a total
        // ("0 / 100") or a changed label with several counts for a selection.
        if (!System.Text.RegularExpressions.Regex.IsMatch(label ?? "",
            @"\A[^0-9/+-]*[1-9][0-9]*[^0-9/+-]*\z")) return ChooseProfiles;
        return invoke("btnBulkExportProfiles");
    }

    internal static int OpenDialog(IntPtr window, int pid, bool export)
    {
        if (!Owned(window, pid) || !IsWindowEnabled(window)) return Busy;
        if (IsIconic(window))
        {
            ShowWindowAsync(window, 9);  // SW_RESTORE
            for (int i = 0; i < 30 && IsIconic(window); ++i) Thread.Sleep(30);
        }
        if (!Owned(window, pid) || IsIconic(window)) return Manual;
        SetForegroundWindow(window);
        for (int i = 0; i < 20 && GetForegroundWindow() != window; ++i) Thread.Sleep(25);
        if (GetForegroundWindow() != window || !IsWindowEnabled(window)) return Manual;

        var root = AutomationElement.FromHandle(window);
        if (root == null || root.Current.ProcessId != pid) return Unsupported;
        if (root.FindFirst(TreeScope.Children, new PropertyCondition(
            AutomationElement.ControlTypeProperty, ControlType.Window)) != null) return Busy;
        return RequestToolbar(export, id => {
            var count = Find(root, id, ControlType.Text);
            return count == null ? null : count.Current.Name;
        }, id => InvokeToolbar(root, window, pid, id));
    }

    private static int InvokeToolbar(AutomationElement root, IntPtr window, int pid, string id)
    {
        var button = Find(root, id, ControlType.Button);
        if (button == null) return Manual;

        object pattern;
        if (!button.TryGetCurrentPattern(InvokePattern.Pattern, out pattern)) return Manual;
        if (!Owned(window, pid) || !IsWindowEnabled(window) || GetForegroundWindow() != window ||
            !button.Current.IsEnabled || button.Current.IsOffscreen) return Busy;
        // Invoke at most once. The user handles all subsequent choices in GPM.
        try { ((InvokePattern)pattern).Invoke(); }
        catch (Exception) { return Uncertain; }
        return Requested;
    }

    [MTAThread]
    private static int Main(string[] args)
    {
        if (args.Length != 1 || (args[0] != "export" && args[0] != "import")) return Invalid;
        try
        {
            int session = Process.GetCurrentProcess().SessionId;
            IntPtr window = IntPtr.Zero;
            int pid = 0;
            foreach (var process in Process.GetProcessesByName("GPMLogin"))
            using (process)
            {
                if (process.SessionId != session) continue;
                if (pid != 0) return Multiple;
                pid = process.Id;
                var version = process.MainModule.FileVersionInfo;
                if (version.ProductName != "GPMLogin" || version.FileMajorPart != 4 ||
                    version.CompanyName != "GPM Software Solutions" ||
                    !String.Equals(version.OriginalFilename, "GPMLogin.exe", StringComparison.OrdinalIgnoreCase))
                    return Unsupported;
                window = ProfileWindow(pid);
                if (window == IntPtr.Zero) return Busy;
            }
            if (pid == 0) return NotRunning;
            return OpenDialog(window, pid, args[0] == "export");
        }
        catch (Exception) { return Manual; }
    }
}
