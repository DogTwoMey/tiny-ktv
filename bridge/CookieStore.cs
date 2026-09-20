using System.Security.Cryptography;
using System.Text;
using System.Diagnostics;

// Stores login cookies in the current user's protected credential store.
public sealed class CookieStore(string directory)
{
    private readonly string path = Path.Combine(directory, "session.dat");

    // Restore a saved session; damaged or foreign-user data is treated as expired.
    public string Load()
    {
        if (!OperatingSystem.IsWindows())
        {
            try
            {
                var value = NativeStore("get");
                if (value.Contains('\r') || value.Contains('\n')) { Delete(); return ""; }
                return value;
            }
            catch (CredentialStoreException) { return ""; }
        }
        if (!File.Exists(path)) return "";
        try
        {
            var value = Encoding.UTF8.GetString(ProtectedData.Unprotect(File.ReadAllBytes(path), null, DataProtectionScope.CurrentUser));
            if (value.Contains('\r') || value.Contains('\n')) throw new CryptographicException();
            return value;
        }
        catch (CryptographicException) { Delete(); return ""; }
    }

    // Replace the encrypted session atomically after successful login validation.
    public void Save(string header)
    {
        if (header.Length > 65536 || header.Contains('\r') || header.Contains('\n'))
            throw new CredentialStoreException();
        if (!OperatingSystem.IsWindows()) { NativeStore("set", header); return; }
        Directory.CreateDirectory(directory);
        var encrypted = ProtectedData.Protect(Encoding.UTF8.GetBytes(header), null, DataProtectionScope.CurrentUser);
        var temporary = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            File.WriteAllBytes(temporary, encrypted);
            File.Move(temporary, path, true);
        }
        finally { File.Delete(temporary); }
    }

    // Explicit logout removes the persisted credential.
    public void Delete()
    {
        if (!OperatingSystem.IsWindows()) { NativeStore("delete"); return; }
        if (File.Exists(path)) File.Delete(path);
    }

    // Pass secret values only through private pipes to the worker's native-keyring helper.
    private string NativeStore(string operation, string value = "")
    {
        var python = Environment.GetEnvironmentVariable("BILIKTV_PYTHON");
        var helper = Environment.GetEnvironmentVariable("BILIKTV_CREDENTIAL_HELPER");
        if (string.IsNullOrEmpty(python) || string.IsNullOrEmpty(helper) || !File.Exists(python) || !File.Exists(helper))
            throw new CredentialStoreException();
        var start = new ProcessStartInfo(python)
        {
            UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
            StandardInputEncoding = new UTF8Encoding(false), StandardOutputEncoding = Encoding.UTF8,
        };
        foreach (var argument in new[] { helper, operation, "cookies", Path.GetFullPath(path) })
            start.ArgumentList.Add(argument);
        using var process = new Process { StartInfo = start };
        try
        {
            process.Start();
            using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(30));
            var output = process.StandardOutput.ReadToEndAsync(timeout.Token);
            var error = process.StandardError.ReadToEndAsync(timeout.Token);
            process.StandardInput.WriteAsync(value.AsMemory(), timeout.Token).GetAwaiter().GetResult();
            process.StandardInput.Close();
            process.WaitForExitAsync(timeout.Token).GetAwaiter().GetResult();
            error.GetAwaiter().GetResult();
            if (process.ExitCode != 0) throw new CredentialStoreException();
            var result = output.GetAwaiter().GetResult();
            if (result.Length > 65536) throw new CredentialStoreException();
            return result;
        }
        catch
        {
            try { if (!process.HasExited) process.Kill(true); } catch (InvalidOperationException) { }
            throw new CredentialStoreException();
        }
    }
}

// The parent receives a stable error code without secret-bearing backend diagnostics.
public sealed class CredentialStoreException : Exception { }
