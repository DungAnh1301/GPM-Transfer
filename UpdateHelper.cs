// Runs independently of PyInstaller while Windows releases the old EXE.
using System;
using System.Diagnostics;
using System.IO;
using System.Security.Cryptography;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

internal static class UpdateHelper
{
    private static Version ReadVersion(string path)
    {
        var info = FileVersionInfo.GetVersionInfo(path);
        if (info.ProductName != "GPM Transfer" || info.OriginalFilename != "GPM-Transfer.exe")
            throw new InvalidDataException("Tệp không phải GPM Transfer.");
        return new Version(info.FileMajorPart, info.FileMinorPart, info.FileBuildPart);
    }

    private static void UpdateRegistration(string target, Version version)
    {
        try
        {
            using (var key = Registry.CurrentUser.OpenSubKey(
                @"Software\Microsoft\Windows\CurrentVersion\Uninstall\GPM Transfer", true))
            {
                if (key == null) return;
                var folder = key.GetValue("InstallLocation") as string;
                if (!String.IsNullOrEmpty(folder) && String.Equals(target,
                        Path.Combine(folder, "GPM-Transfer.exe"), StringComparison.OrdinalIgnoreCase))
                    key.SetValue("DisplayVersion", version.ToString());
            }
        }
        catch (Exception) { /* A stale entry in Apps is not an installation failure. */ }
    }

    private static void TryDelete(string path)
    {
        try { File.Delete(path); } catch (IOException) { } catch (UnauthorizedAccessException) { }
    }

    [STAThread]
    private static int Main(string[] args)
    {
        if (args.Length != 5 || !Regex.IsMatch(args[2], @"\A[0-9a-f]{64}\z")) return 2;
        string target = Path.GetFullPath(args[0]);
        var cache = AppDomain.CurrentDomain.BaseDirectory;
        string download = Path.Combine(cache, args[2] + ".exe");
        string next = target + "." + Guid.NewGuid().ToString("N") + ".exe";
        string backup = next + ".bak";
        bool replaced = false;
        try
        {
            var version = new Version(args[3]);
            if (!target.EndsWith(".exe", StringComparison.OrdinalIgnoreCase) ||
                (File.GetAttributes(target) & FileAttributes.ReparsePoint) != 0 ||
                ReadVersion(target) >= version)
                throw new InvalidDataException("Không thể cập nhật tệp đang dùng.");

            // Stage on the destination volume for an atomic File.Replace.
            File.Copy(download, next, false);
            using (var sha = SHA256.Create())
            using (var file = File.OpenRead(next))
            {
                var hash = BitConverter.ToString(sha.ComputeHash(file)).Replace("-", "");
                if (!String.Equals(hash, args[2], StringComparison.OrdinalIgnoreCase))
                    throw new InvalidDataException("Sai mã SHA-256 của bản cập nhật.");
            }
            if (ReadVersion(next) != version)
                throw new InvalidDataException("Phiên bản trong tệp không đúng với bản phát hành.");

            // The Python child exits before the one-file bootloader releases the executable.
            try
            {
                using (var parent = Process.GetProcessById(Int32.Parse(args[1])))
                    if (!parent.WaitForExit(20000)) throw new IOException("Ứng dụng chưa đóng.");
            }
            catch (ArgumentException) { /* The old process has already exited. */ }
            for (int attempt = 0; ; ++attempt)
            {
                try { File.Replace(next, target, backup); break; }
                catch (IOException) { if (attempt >= 60) throw; }
                catch (UnauthorizedAccessException) { if (attempt >= 60) throw; }
                Thread.Sleep(250);
            }
            replaced = true;
            var launch = new ProcessStartInfo(target, "--self-test") {
                UseShellExecute = false, WorkingDirectory = Path.GetDirectoryName(target)
            };
            using (var probe = Process.Start(launch))
            {
                if (probe == null || !probe.WaitForExit(60000) || probe.ExitCode != 0)
                    throw new IOException("Bản mới không khởi động được.");
            }
            if (args[4] == "restart")
            {
                launch.Arguments = "";
                using (var app = Process.Start(launch))
                    if (app == null) throw new IOException("Không mở được ứng dụng.");
            }
            UpdateRegistration(target, version);
            TryDelete(backup);
            TryDelete(download);
            return 0;
        }
        catch (Exception e)
        {
            string message = e.Message;
            if (replaced)
            {
                try { File.Replace(backup, target, null); message += "\nĐã khôi phục bản cũ."; }
                catch (Exception) { message += "\nBản dự phòng nằm tại " + backup; }
            }
            MessageBox.Show(message + "\nBạn có thể tải lại bộ cài từ GitHub Releases.",
                            "Chưa cập nhật được GPM Transfer", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return 1;
        }
        finally { TryDelete(next); }
    }
}
