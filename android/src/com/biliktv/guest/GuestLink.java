package com.biliktv.guest;

import java.net.URI;
import java.net.URISyntaxException;

public final class GuestLink {
    public static URI parse(String value) throws URISyntaxException {
        URI uri = new URI(value.trim());
        String host = uri.getHost();
        String fragment = uri.getRawFragment();
        if (!("http".equals(uri.getScheme()) || "https".equals(uri.getScheme()))
                || uri.getRawUserInfo() != null || !isLocal(host)
                || !("/".equals(uri.getPath()) || "".equals(uri.getPath()))
                || !"page=guest".equals(uri.getRawQuery())
                || fragment == null || !fragment.matches("guest=[A-Za-z0-9_-]{32,128}")) {
            throw new URISyntaxException("", "请使用主机手机点歌面板中的完整来宾链接");
        }
        return uri;
    }

    private static boolean isLocal(String host) {
        if (host == null) return false;
        if (host.equals("localhost") || host.endsWith(".local")) return true;
        String[] parts = host.split("\\.");
        if (parts.length != 4) return false;
        int[] address = new int[4];
        for (int i = 0; i < 4; i++) {
            if (!parts[i].matches("[0-9]{1,3}")) return false;
            address[i] = Integer.parseInt(parts[i]);
            if (address[i] > 255) return false;
        }
        return address[0] == 10 || address[0] == 127
                || address[0] == 192 && address[1] == 168
                || address[0] == 172 && address[1] >= 16 && address[1] <= 31;
    }

    public static boolean sameOrigin(URI origin, String value) {
        try {
            URI uri = new URI(value);
            return uri.getRawUserInfo() == null && origin.getScheme().equals(uri.getScheme())
                    && origin.getHost().equalsIgnoreCase(uri.getHost()) && port(origin) == port(uri);
        } catch (URISyntaxException error) {
            return false;
        }
    }

    private static int port(URI uri) {
        return uri.getPort() >= 0 ? uri.getPort() : "https".equals(uri.getScheme()) ? 443 : 80;
    }

    public static String assetPath(URI origin, String value) {
        if (!sameOrigin(origin, value)) return null;
        String path = URI.create(value).getRawPath();
        if (path.isEmpty() || "/".equals(path) || "/guest.html".equals(path)) return "guest.html";
        return path.matches("/assets/[A-Za-z0-9_.-]+\\.(js|css)") ? path.substring(1) : null;
    }

    public static boolean isGuestRequest(URI origin, String value, String method) {
        if (!sameOrigin(origin, value)) return false;
        String path = URI.create(value).getRawPath();
        return "GET".equals(method) && ("/api/party/guest/catalog".equals(path) || "/api/party/guest/state".equals(path) || "/api/party/guest/jobs".equals(path))
                || "POST".equals(method) && ("/api/party/guest/requests".equals(path) || "/api/party/guest/prerender".equals(path));
    }
}
