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
                            result = new { title = video.Title, video = Path.Combine(dir, "video.m4s"),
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
                            result = new { title = video.Title, segments, quality = play.Quality };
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
    // Media requests never receive the account Cookie header. Validate each redirect.
    public static async Task Fetch(string address, IReadOnlyList<string> backups, string target, CancellationToken ct)
    {
        foreach (var candidate in new[] { address }.Concat(backups))
        {
            try
            {
                using var handler = new HttpClientHandler { AllowAutoRedirect = false, UseCookies = false };
                using var http = new HttpClient(handler) { Timeout = Timeout.InfiniteTimeSpan };
                var uri = new Uri(candidate);
                for (int redirect = 0; redirect < 6; redirect++)
                {
                    bool trusted = new[] { "bilivideo.com", "bilivideo.cn", "bilibili.com", "akamaized.net" }
                        .Any(d => uri.Host == d || uri.Host.EndsWith("." + d, StringComparison.OrdinalIgnoreCase));
                    if (!trusted || uri.UserInfo.Length != 0 || !uri.IsDefaultPort || uri.Scheme is not ("https" or "http"))
                        throw new HttpRequestException();
                    if (uri.Scheme == "http") uri = new UriBuilder(uri) { Scheme = "https", Port = -1 }.Uri;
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
                    while (true)
                    {
                        stall.CancelAfter(TimeSpan.FromSeconds(60));
                        int count = await input.ReadAsync(buffer, stall.Token);
                        if (count == 0) break;
                        await output.WriteAsync(buffer.AsMemory(0, count), ct);
                        total += count;
                    }
                    if (total == 0 || response.Content.Headers.ContentLength is { } expected && expected != total)
                        throw new HttpRequestException();
                    return;
                }
            }
            catch (Exception e) when (e is HttpRequestException or IOException or OperationCanceledException)
            {
                File.Delete(target);
                ct.ThrowIfCancellationRequested();
            }
        }
        throw new HttpRequestException();
    }
}
