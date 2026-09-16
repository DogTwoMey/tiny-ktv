using System.Diagnostics;
using System.Runtime.InteropServices;

bool verify = args.Length > 0 && args[0] == "--verify";
try
{
    if (!OperatingSystem.IsWindowsVersionAtLeast(10) || !Environment.Is64BitProcess)
        throw new InvalidOperationException("需要 Windows 10 或更新的 64 位系统。");
    var root = AppContext.BaseDirectory;
    var pythonRoot = Path.Combine(root, "runtime", "python");
    var python = Path.Combine(pythonRoot, verify ? "python.exe" : "pythonw.exe");
    var bootstrap = Path.Combine(root, "runtime", "app", "bootstrap.py");
    if (!File.Exists(python) || !File.Exists(bootstrap))
        throw new InvalidOperationException("发布包不完整。请解压整个 ZIP，再启动 BiliKTV.exe。");
    var start = new ProcessStartInfo(python)
    {
        UseShellExecute = false,
        CreateNoWindow = true,
        WorkingDirectory = Path.GetDirectoryName(bootstrap)!
    };
    start.ArgumentList.Add("-I");
    start.ArgumentList.Add("-B");
    start.ArgumentList.Add("-X");
    start.ArgumentList.Add("utf8");
    start.ArgumentList.Add(bootstrap);
    start.ArgumentList.Add(verify ? "verify" : "app");
    if (verify)
        foreach (var arg in args.Skip(1)) start.ArgumentList.Add(arg);
    start.Environment.Remove("PYTHONHOME");
    start.Environment.Remove("PYTHONPATH");
    start.Environment.Remove("PYTHONSTARTUP");
    start.Environment["BILIKTV_BUNDLE_ROOT"] = root;
    start.Environment["TCL_LIBRARY"] = Path.Combine(pythonRoot, "tcl", "tcl8.6");
    start.Environment["TK_LIBRARY"] = Path.Combine(pythonRoot, "tcl", "tk8.6");
    start.Environment["PATH"] = Path.Combine(root, "runtime", "ffmpeg") + Path.PathSeparator
        + pythonRoot + Path.PathSeparator + Environment.GetFolderPath(Environment.SpecialFolder.System);
    using var process = Process.Start(start) ?? throw new InvalidOperationException("无法启动运行环境。");
    process.WaitForExit();
    Environment.ExitCode = process.ExitCode;
    if (process.ExitCode != 0 && !verify)
        NativeMethods.MessageBox(0, "程序未能正常启动，请检查发布包是否完整。", "BiliKTV", 0x10);
}
catch (Exception)
{
    Environment.ExitCode = 1;
    if (!verify)
        NativeMethods.MessageBox(0, "无法启动 BiliKTV。请使用 Windows 10/11 x64，并完整解压发布包。", "BiliKTV", 0x10);
}

internal static class NativeMethods
{
    [DllImport("user32.dll", CharSet = CharSet.Unicode, EntryPoint = "MessageBoxW")]
    internal static extern int MessageBox(nint window, string text, string caption, uint type);
}
