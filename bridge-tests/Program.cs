using System.Net;
using System.Net.Sockets;
using System.Text;

using var deadline = new CancellationTokenSource(TimeSpan.FromSeconds(10));
var listener = new TcpListener(IPAddress.Loopback, 0);
listener.Start();
var address = $"http://127.0.0.1:{((IPEndPoint)listener.LocalEndpoint).Port}";
bool cookieLeaked = false;
async Task Serve()
{
    for (int i = 0; i < 2; i++)
    {
        using var connection = await listener.AcceptTcpClientAsync(deadline.Token);
        await using var stream = connection.GetStream();
        var request = new StringBuilder();
        var buffer = new byte[1024];
        while (!request.ToString().Contains("\r\n\r\n", StringComparison.Ordinal))
        {
            int read = await stream.ReadAsync(buffer, deadline.Token);
            if (read == 0 || request.Length > 8192) throw new InvalidOperationException("Invalid test request");
            request.Append(Encoding.ASCII.GetString(buffer, 0, read));
        }
        if (i == 1) cookieLeaked = request.ToString().Contains("Cookie:", StringComparison.OrdinalIgnoreCase);
        var response = i == 0
            ? "HTTP/1.1 200 OK\r\nSet-Cookie: SESSDATA=synthetic; Path=/\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok"
            : $"HTTP/1.1 302 Found\r\nLocation: {address}/unexpected\r\nContent-Length: 0\r\nConnection: close\r\n\r\n";
        await stream.WriteAsync(Encoding.ASCII.GetBytes(response), deadline.Token);
    }
}
try
{
    var server = Serve();
    using var client = new HttpClient(CredentialFreeHttpHandler.Create()) { Timeout = TimeSpan.FromSeconds(5) };
    using var first = await client.GetAsync(address, deadline.Token);
    first.EnsureSuccessStatusCode();
    using var second = await client.GetAsync(address, deadline.Token);
    await server;
    if (cookieLeaked) throw new InvalidOperationException("HTTP handler retained credentials after provider logout");
    if (second.StatusCode != HttpStatusCode.Found) throw new InvalidOperationException("HTTP handler followed an untrusted redirect");
    Console.WriteLine("PASS: Set-Cookie is not retained; redirects are not automatically followed.");
}
finally { listener.Stop(); }

var cookieDirectory = Path.Combine(Path.GetTempPath(), "BiliKTV-cookie-test-" + Guid.NewGuid().ToString("N"));
if (!OperatingSystem.IsWindows())
{
    var python = Environment.GetEnvironmentVariable("BILIKTV_PYTHON");
    try
    {
        Environment.SetEnvironmentVariable("BILIKTV_PYTHON", null);
        var store = new CookieStore(cookieDirectory);
        if (store.Load() != "") throw new InvalidOperationException("Unavailable store restored a session");
        try { store.Save("SESSDATA=synthetic"); throw new InvalidOperationException("Unavailable store accepted persistence"); }
        catch (CredentialStoreException) { }
        if (Directory.Exists(cookieDirectory)) throw new InvalidOperationException("Native credentials fell back to files");
        Console.WriteLine("PASS: Missing native storage fails closed without credential files.");
    }
    finally { Environment.SetEnvironmentVariable("BILIKTV_PYTHON", python); }
    return;
}
try
{
    var store = new CookieStore(cookieDirectory);
    store.Delete();
    if (store.Load() != "") throw new InvalidOperationException("Unexpected initial credential");
    const string synthetic = "SESSDATA=synthetic-cookie-only; bili_jct=synthetic-csrf";
    store.Save(synthetic);
    var path = Path.Combine(cookieDirectory, "session.dat");
    if (Encoding.UTF8.GetString(File.ReadAllBytes(path)).Contains("synthetic-cookie-only"))
        throw new InvalidOperationException("Cookie was stored as plaintext");
    if (new CookieStore(cookieDirectory).Load() != synthetic)
        throw new InvalidOperationException("Saved session did not survive a new store instance");
    File.WriteAllBytes(path, [1, 2, 3]);
    if (store.Load() != "" || File.Exists(path)) throw new InvalidOperationException("Corrupt session was retained");
    store.Save(synthetic);
    store.Delete();
    if (new CookieStore(cookieDirectory).Load() != "") throw new InvalidOperationException("Logout did not clear disk");
    Console.WriteLine("PASS: DPAPI encryption, session restore, corruption recovery and logout deletion.");
}
finally { if (Directory.Exists(cookieDirectory)) Directory.Delete(cookieDirectory, true); }
