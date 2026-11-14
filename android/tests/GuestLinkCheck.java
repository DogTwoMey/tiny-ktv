import com.biliktv.guest.GuestLink;
import java.net.URI;
import java.net.URISyntaxException;

public final class GuestLinkCheck {
    public static void main(String[] args) throws Exception {
        String suffix = "/?page=guest#guest=abcdefghijklmnopqrstuvwxyz0123456789ABCDE";
        URI joined = GuestLink.parse("http://192.168.1.50:8930" + suffix);
        if (!GuestLink.sameOrigin(joined, "http://192.168.1.50:8930/api/party/guest/state")) throw new AssertionError();
        if (GuestLink.sameOrigin(joined, "http://192.168.1.51:8930/")) throw new AssertionError();
        if (!GuestLink.sameOrigin(GuestLink.parse("http://192.168.1.50:80" + suffix), "http://192.168.1.50/")) throw new AssertionError();
        if (!"guest.html".equals(GuestLink.assetPath(joined, joined.toString()))) throw new AssertionError();
        if (!"assets/guest-a1.js".equals(GuestLink.assetPath(joined, "http://192.168.1.50:8930/assets/guest-a1.js"))) throw new AssertionError();
        for (String path : new String[]{"/api/party/guest/catalog", "/assets/../secret.js", "/assets/%2e%2e/secret.js", "/.env", "/sw.js"}) {
            if (GuestLink.assetPath(joined, "http://192.168.1.50:8930" + path) != null) throw new AssertionError("Accepted invalid asset path");
        }
        if (GuestLink.assetPath(joined, "https://evil.example/assets/guest-a1.js") != null) throw new AssertionError();
        if (!GuestLink.isGuestRequest(joined, "http://192.168.1.50:8930/api/party/guest/catalog", "GET")) throw new AssertionError();
        if (!GuestLink.isGuestRequest(joined, "http://192.168.1.50:8930/api/party/guest/state", "GET")) throw new AssertionError();
        if (!GuestLink.isGuestRequest(joined, "http://192.168.1.50:8930/api/party/guest/requests", "POST")) throw new AssertionError();
        if (!GuestLink.isGuestRequest(joined, "http://192.168.1.50:8930/api/party/guest/jobs", "GET")) throw new AssertionError();
        if (!GuestLink.isGuestRequest(joined, "http://192.168.1.50:8930/api/party/guest/prerender", "POST")) throw new AssertionError();
        if (GuestLink.isGuestRequest(joined, "http://192.168.1.50:8930/api/party/guest/jobs", "POST")) throw new AssertionError();
        if (GuestLink.isGuestRequest(joined, "http://192.168.1.50:8930/api/party/guest/prerender", "GET")) throw new AssertionError();
        if (GuestLink.isGuestRequest(joined, "http://192.168.1.51:8930/api/party/guest/prerender", "POST")) throw new AssertionError();
        if (GuestLink.isGuestRequest(joined, "http://192.168.1.50:8930/api/party/guest/requests", "GET")) throw new AssertionError();
        if (GuestLink.isGuestRequest(joined, "http://192.168.1.50:8930/api/settings", "GET")) throw new AssertionError();
        if (GuestLink.isGuestRequest(joined, "http://192.168.1.51:8930/api/party/guest/state", "GET")) throw new AssertionError();
        for (String value : new String[]{"file:///" + suffix, "http://example.com" + suffix,
                "http://192.168.1.50:8930/#token=secret", "http://user@192.168.1.50" + suffix,
                "http://192.168.999.1" + suffix, "javascript:alert(1)", "http://192.168.1.50/?page=guest"}) {
            try { GuestLink.parse(value); throw new AssertionError("Accepted invalid link"); }
            catch (URISyntaxException expected) { }
        }
        System.out.println("Guest link, bundled assets and API origin checks passed");
    }
}
