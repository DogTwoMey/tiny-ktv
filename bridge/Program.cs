using System.Net;
using System.Text.Json;
using DownKyi.Application.Bilibili;
using DownKyi.Core.BiliApi;
using DownKyi.Core.BiliApi.Login;
using DownKyi.Core.BiliApi.Sign;
using DownKyi.Core.BiliApi.Users;
using DownKyi.Core.BiliApi.Video;
using DownKyi.Core.BiliApi.VideoStream;
using DownKyi.Core.Utils;
using DownKyi.Infrastructure.Bilibili;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Logging;

// Only JSON replies go to the private parent/child pipe. Never emit exception text,
// request URLs, cookies, refresh tokens, account IDs or raw API responses.
Console.InputEncoding = System.Text.Encoding.UTF8;
Console.OutputEncoding = new System.Text.UTF8Encoding(false);
var store = new CookieStore(Environment.GetEnvironmentVariable("BILIKTV_DATA_DIR")
    ?? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "BiliKTV"));
var cookies = new MemoryCookies();
cookies.Restore(store.Load());
var services = new ServiceCollection();
services.AddLogging(b => b.ClearProviders());
services.AddSingleton<IBilibiliCookieProvider>(cookies);
services.AddDownKyiBilibiliInfrastructure(_ => new BilibiliNetworkOptions(
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36", true, null));
// Upstream's general-purpose API handler otherwise keeps an implicit cookie jar.
// Make MemoryCookies the sole credential owner and forbid automatic redirects
// carrying the manually attached Cookie header to a different host.
services.AddHttpClient("DownKyi.Bilibili")
    .ConfigurePrimaryHttpMessageHandler(CredentialFreeHttpHandler.Create);
using var provider = services.BuildServiceProvider();
var api = provider.GetRequiredService<IBilibiliApiClient>();
var factory = provider.GetRequiredService<IBilibiliLoginSessionFactory>();
IBilibiliLoginSession? login = null;
string? qrKey = null;
try
{
    while (await Console.In.ReadLineAsync() is { } line)
    {
        try
        {
            using var json = JsonDocument.Parse(line);
            var command = json.RootElement;
            object result;
            switch (command.GetProperty("op").GetString())
            {
                case "ping": result = new { ready = true }; break;
                case "session":
                    bool restored = false;
                    if (cookies.GetCookieHeader().Length > 0)
                    {
                        restored = (await api.GetUserInfoForNavigationAsync())?.IsLogin == true;
                        if (!restored) { store.Delete(); cookies.Clear(); }
                    }
                    result = new { authenticated = restored };
                    break;
                case "login":
                    login?.Dispose();
                    login = factory.Create();
                    var qr = (await login.GetLoginUrlAsync())?.Data
                        ?? throw new InvalidOperationException();
                    qrKey = qr.QrcodeKey;
                    result = new { qr = qr.QrCodeAddress };
                    break;
                case "poll":
                    if (login is null || qrKey is null) throw new InvalidOperationException();
                    var status = await login.GetLoginStatusAsync(qrKey);
                    var data = status.Status.Data ?? throw new InvalidOperationException();
                    bool authenticated = false;
                    if (data.Code == 0)
                    {
                        var callback = new Uri(data.RedirectAddress);
                        var returned = await login.FollowCallbackAsync(callback, default);
                        cookies.Set(status.Cookies.Concat(returned).Concat(
                            ObjectHelper.ParseCookie(callback).Select(c =>
                                new BilibiliLoginCookie(c.Name, System.Web.HttpUtility.UrlEncode(c.Value) ?? "", c.Domain ?? ".bilibili.com"))));
                        try
                        {
                            authenticated = (await api.GetUserInfoForNavigationAsync())?.IsLogin == true;
                            if (authenticated) store.Save(cookies.GetCookieHeader());
                            else { store.Delete(); cookies.Clear(); }
                        }
                        catch { cookies.Clear(); throw; }
                        login.Dispose(); login = null; qrKey = null;
                    }
                    result = new { code = data.Code, authenticated };
                    break;
                case "logout":
                    store.Delete(); cookies.Clear(); login?.Dispose(); login = null; qrKey = null;
                    result = new { authenticated = false };
                    break;
                case "resolve":
                case "download":
                    using (var timeout = new CancellationTokenSource(TimeSpan.FromHours(3)))
                    {
                        var ct = timeout.Token;
                        var navigation = await api.GetUserInfoForNavigationAsync(ct);
                        var wbi = navigation?.Wbi ?? throw new InvalidOperationException();
                        var keys = new WbiKeys(WbiKeyProvider.ExtractKey(wbi.ImageAddress), WbiKeyProvider.ExtractKey(wbi.SubAddress));
                        var id = command.GetProperty("id").GetString()!;
                        var video = await api.VideoViewInfoAsync(keys, DateTimeOffset.UtcNow.ToUnixTimeSeconds(),
                            id.StartsWith("BV", StringComparison.Ordinal) ? id : null,
                            id.StartsWith("av", StringComparison.Ordinal) ? long.Parse(id[2..]) : -1, ct)
                            ?? throw new InvalidOperationException();
                        if (command.GetProperty("op").GetString() == "resolve")
                        {
                            result = new { title = video.Title, description = video.Desc, id = video.Bvid,
                                pages = video.Pages!.Select(p => new { page = p.Page, title = p.Part, duration = p.Duration }) };
                            break;
                        }
                        var pageNumber = command.GetProperty("page").GetInt32();
                        var page = video.Pages!.Single(p => p.Page == pageNumber);
                        var play = await api.GetVideoPlayUrlAsync(keys, DateTimeOffset.UtcNow.ToUnixTimeSeconds(),
                            video.Aid, video.Bvid, page.Cid, 127, ct) ?? throw new InvalidOperationException();
                        var dir = Path.GetFullPath(command.GetProperty("directory").GetString()!);
                        Directory.CreateDirectory(dir);
                        if (play.Dash?.Video is { Count: > 0 })
                        {
                            var v = play.Dash.Video.OrderByDescending(v => (long)v.Width * v.Height)
                                .ThenByDescending(v => v.Id).ThenBy(v => v.CodecId == 7 ? 0 : 1).First();
                            var audio = play.Dash.Audio.AsEnumerable();
                            if (!string.IsNullOrEmpty(play.Dash.Flac?.Audio?.BaseAddress))
                                audio = audio.Append(play.Dash.Flac.Audio);
                            var a = audio.OrderByDescending(a => a.Id).First();
                            await MediaDownload.Fetch(v.BaseAddress, v.BackupUrl, Path.Combine(dir, "video.m4s"), ct);
                            await MediaDownload.Fetch(a.BaseAddress, a.BackupUrl, Path.Combine(dir, "audio.m4s"), ct);
                            result = new { title = video.Title, description = video.Desc, part = video.Pages!.Count > 1 ? page.Part : null,
                                video = Path.Combine(dir, "video.m4s"),
                                audio = Path.Combine(dir, "audio.m4s"), width = v.Width, height = v.Height, quality = v.Id };
                        }
                        else
                        {
                            if (play.Durl.Count == 0) throw new InvalidOperationException();
                            var segments = new List<string>();
                            foreach (var segment in play.Durl.OrderBy(d => d.Order))
                            {
                                var path = Path.Combine(dir, $"segment-{segments.Count}.flv");
                                await MediaDownload.Fetch(segment.SourceAddress, segment.BackupUrl, path, ct);
                                segments.Add(path);
                            }
                            result = new { title = video.Title, description = video.Desc, part = video.Pages!.Count > 1 ? page.Part : null,
                                segments, quality = play.Quality };
                        }
                    }
                    break;
                default: throw new ArgumentException();
            }
            Console.WriteLine(JsonSerializer.Serialize(new { ok = true, result }));
        }
        catch (Exception error)
        {
            // A numeric platform code is safe; exception.Message/ToString are not.
            Console.WriteLine(JsonSerializer.Serialize(new { ok = false,
                error = error is BilibiliApiResponseException e ? $"BILIBILI_{e.Code ?? -1}" :
                    error is HttpRequestException ? "NETWORK" :
                    error is CredentialStoreException ? "SECURE_STORAGE_UNAVAILABLE" :
                    error is OperationCanceledException ? "TIMEOUT" : "REQUEST_FAILED" }));
        }
    }
}
finally { cookies.Clear(); login?.Dispose(); }

sealed class MemoryCookies : IBilibiliCookieProvider
{
    private string header = "";
    public string GetCookieHeader() => header;
    public void Clear() => header = "";
    public void Restore(string saved) => header = saved;
    public void Set(IEnumerable<BilibiliLoginCookie> values)
    {
        header = string.Join("; ", values.Where(c => c.Domain.TrimStart('.').Equals("bilibili.com", StringComparison.OrdinalIgnoreCase))
            .GroupBy(c => c.Name).Select(g => g.Last())
            .Where(c => c.Name.Length > 0 && c.Value.Length > 0 && !c.Name.Contains('\r') && !c.Name.Contains('\n') && !c.Value.Contains('\r') && !c.Value.Contains('\n'))
            .Select(c => $"{c.Name}={c.Value}"));
    }
}

static class MediaDownload
{
    static readonly string[] OfficialHosts = { "bilivideo.com", "bilivideo.cn", "bilibili.com", "akamaized.net" };
    // NOTE: Bilibili playurl hands out third-party PCDN nodes (often on ports 4483/8082); keep them as last resort.
    static readonly string[] PcdnHosts = { "mountaintoys.cn", "szbdyd.com" };

    const double MinBytesPerSecond = 96 * 1024;

    static bool HostIn(Uri uri, IEnumerable<string> domains) =>
        domains.Any(d => uri.Host.Equals(d, StringComparison.OrdinalIgnoreCase) || uri.Host.EndsWith("." + d, StringComparison.OrdinalIgnoreCase));

    // NOTE: Official upos nodes 302 to rotating third-party edge domains, so redirect targets only need to be public hosts.
    static bool IsPublicHost(Uri uri)
    {
        var host = uri.IdnHost.TrimEnd('.');
        if (IPAddress.TryParse(host.Trim('[', ']'), out var ip))
        {
            if (IPAddress.IsLoopback(ip) || ip.IsIPv6LinkLocal || ip.IsIPv6SiteLocal || ip.IsIPv6UniqueLocal || ip.IsIPv6Multicast)
                return false;
            var b = ip.MapToIPv4().GetAddressBytes();
            return ip.AddressFamily != System.Net.Sockets.AddressFamily.InterNetwork
                || !(b[0] is 0 or 10 or 127 || b[0] >= 224 || (b[0] == 169 && b[1] == 254) || (b[0] == 172 && b[1] is >= 16 and <= 31) || (b[0] == 192 && b[1] == 168) || (b[0] == 100 && b[1] is >= 64 and <= 127));
        }
        return host.Contains('.') && !new[] { "localhost", "local", "lan", "internal", "home.arpa" }
            .Any(s => host.Equals(s, StringComparison.OrdinalIgnoreCase) || host.EndsWith("." + s, StringComparison.OrdinalIgnoreCase));
    }

    // Lower is better: official upos/cn-* nodes, then official MCDN, then PCDN.
    static int Rank(string address)
    {
        if (!Uri.TryCreate(address, UriKind.Absolute, out var uri)) return 9;
        if (HostIn(uri, PcdnHosts)) return 3;
        if (uri.Host.Contains(".mcdn.", StringComparison.OrdinalIgnoreCase) || !uri.IsDefaultPort) return 2;
        return HostIn(uri, OfficialHosts) ? 0 : 9;
    }

    // Media requests never receive the account Cookie header. Validate each redirect.
    public static async Task Fetch(string address, IReadOnlyList<string> backups, string target, CancellationToken ct)
    {
        var candidates = new[] { address }.Concat(backups).Where(c => !string.IsNullOrEmpty(c))
            .Distinct().Select((c, i) => (c, i)).OrderBy(x => Rank(x.c)).ThenBy(x => x.i).Select(x => x.c).ToList();
        bool debug = Environment.GetEnvironmentVariable("BILIKTV_BRIDGE_DEBUG") == "1";
        for (int index = 0; index < candidates.Count; index++)
        {
            var candidate = candidates[index];
            bool hasFallback = index + 1 < candidates.Count;
            try
            {
                using var handler = new HttpClientHandler { AllowAutoRedirect = false, UseCookies = false };
                using var http = new HttpClient(handler) { Timeout = Timeout.InfiniteTimeSpan };
                var uri = new Uri(candidate);
                for (int redirect = 0; redirect < 6; redirect++)
                {
                    bool trusted = redirect == 0 ? HostIn(uri, OfficialHosts) || HostIn(uri, PcdnHosts) : IsPublicHost(uri);
                    if (debug) Console.Error.WriteLine($"media hop {uri.Scheme}://{uri.Host}:{uri.Port} trusted={trusted}");
                    if (!trusted || uri.UserInfo.Length != 0 || uri.Scheme is not ("https" or "http"))
                        throw new HttpRequestException();
                    // NOTE: CDN nodes on custom ports (e.g. MCDN :8082) serve TLS on the same port.
                    if (uri.Scheme == "http") uri = new UriBuilder(uri) { Scheme = "https", Port = uri.IsDefaultPort ? -1 : uri.Port }.Uri;
                    using var request = new HttpRequestMessage(HttpMethod.Get, uri);
                    request.Headers.Referrer = new Uri("https://www.bilibili.com/");
                    request.Headers.UserAgent.ParseAdd("Mozilla/5.0");
                    using var stall = CancellationTokenSource.CreateLinkedTokenSource(ct);
                    stall.CancelAfter(TimeSpan.FromSeconds(60));
                    using var response = await http.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, stall.Token);
                    if ((int)response.StatusCode is >= 300 and < 400 && response.Headers.Location is { } location)
                    { uri = new Uri(uri, location); continue; }
                    response.EnsureSuccessStatusCode();
                    await using var input = await response.Content.ReadAsStreamAsync(ct);
                    await using var output = new FileStream(target, FileMode.Create, FileAccess.Write, FileShare.None, 131072, true);
                    var buffer = new byte[131072];
                    long total = 0;
                    var clock = System.Diagnostics.Stopwatch.StartNew();
                    while (true)
                    {
                        stall.CancelAfter(TimeSpan.FromSeconds(60));
                        int count = await input.ReadAsync(buffer, stall.Token);
                        if (count == 0) break;
                        await output.WriteAsync(buffer.AsMemory(0, count), ct);
                        total += count;
                        // NOTE: Some PCDN nodes trickle bytes forever; give up so a fallback (or a fresh playurl retry) can win.
                        double elapsed = clock.Elapsed.TotalSeconds;
                        if (hasFallback ? elapsed > 15 && total / elapsed < MinBytesPerSecond : elapsed > 30 && total / elapsed < MinBytesPerSecond / 3)
                            throw new HttpRequestException();
                    }
                    if (total == 0 || response.Content.Headers.ContentLength is { } expected && expected != total)
                        throw new HttpRequestException();
                    return;
                }
            }
            catch (Exception e) when (e is HttpRequestException or IOException or OperationCanceledException)
            {
                if (debug) Console.Error.WriteLine($"media candidate {index} failed: {e.GetType().Name} {(e as HttpRequestException)?.StatusCode}");
                File.Delete(target);
                ct.ThrowIfCancellationRequested();
            }
        }
        throw new HttpRequestException();
    }
}
