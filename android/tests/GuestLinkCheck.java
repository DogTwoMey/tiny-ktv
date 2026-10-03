import com.biliktv.guest.GuestLink;
import java.net.URI;
import java.net.URISyntaxException;

public final class GuestLinkCheck {
    public static void main(String[] args) throws Exception {
        String suffix = "/?page=guest#guest=abcdefghijklmnopqrstuvwxyz0123456789ABCDE";
        URI joined = GuestLink.parse("http://192.168.1.50:8930" + suffix);
        if (!GuestLink.sameOrigin(joined, "http://192.168.1.50:8930/api/party/guest/state")) throw new AssertionError();
        if (GuestLink.sameOrigin(joined, "http://192.168.1.51:8930/")) throw new AssertionError();
        for (String value : new String[]{"file:///" + suffix, "http://example.com" + suffix,
                "http://192.168.1.50:8930/#token=secret", "http://user@192.168.1.50" + suffix,
                "http://192.168.999.1" + suffix, "javascript:alert(1)", "http://192.168.1.50/?page=guest"}) {
            try { GuestLink.parse(value); throw new AssertionError("Accepted invalid link"); }
            catch (URISyntaxException expected) { }
        }
        System.out.println("Guest link and origin checks passed");
    }
}
