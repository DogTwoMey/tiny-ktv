using System.Security.Cryptography;
using System.Text;

// Stores login cookies encrypted for the current Windows user.
public sealed class CookieStore(string directory)
{
    private readonly string path = Path.Combine(directory, "session.dat");

    // Restore a saved session; damaged or foreign-user data is treated as expired.
    public string Load()
    {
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
        if (File.Exists(path)) File.Delete(path);
    }
}
