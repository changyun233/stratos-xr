package com.winlator.cmod;

import java.net.URI;
import java.net.URISyntaxException;
import java.util.Locale;

final class StratosLoginUri {
    // Validate the complete authority before parsing with Android's more permissive Uri.
    static boolean allows(String raw) {
        if (raw == null || raw.length() > 16384 || raw.indexOf('\\') >= 0) return false;
        try {
            URI uri = new URI(raw);
            String host = uri.getHost();
            if (!"https".equalsIgnoreCase(uri.getScheme()) || host == null ||
                    !host.equalsIgnoreCase(uri.getRawAuthority()) || uri.getRawUserInfo() != null)
                return false;
            switch (host.toLowerCase(Locale.ROOT)) {
                case "login.live.com":
                case "account.live.com":
                case "login.microsoftonline.com":
                case "login.microsoft.com":
                case "sisu.xboxlive.com":
                    return true;
                case "microsoft.com":
                case "www.microsoft.com":
                    return "/link".equals(uri.getRawPath()) || "/devicelogin".equals(uri.getRawPath());
                default:
                    return false;
            }
        } catch (URISyntaxException invalid) {
            return false;
        }
    }

    // Strict validation for localhost OAuth loopback redirect callbacks (CEF-free Xbox Live flow).
    static boolean allowsCallback(String raw) {
        if (raw == null || raw.length() > 16384 || raw.indexOf('\\') >= 0) return false;
        try {
            URI uri = new URI(raw);
            String scheme = uri.getScheme();
            String host = uri.getHost();
            if (scheme == null || uri.getRawUserInfo() != null) return false;
            if ("http".equalsIgnoreCase(scheme)) {
                if (host == null) return false;
                String lower = host.toLowerCase(Locale.ROOT);
                if (!"127.0.0.1".equals(lower) && !"localhost".equals(lower)) return false;
                int port = uri.getPort();
                if (port < 1024 || port > 65535) return false;
                String expectedAuth = host + ":" + port;
                if (!expectedAuth.equalsIgnoreCase(uri.getRawAuthority())) return false;
                String path = uri.getRawPath();
                return "/callback".equals(path) || "/oauth/callback".equals(path);
            }
            // Accept Xbox XAL custom redirect schemes (ms-xal-<digits>://auth) without userinfo.
            String lowerScheme = scheme.toLowerCase(Locale.ROOT);
            if (lowerScheme.startsWith("ms-xal-") && lowerScheme.length() > 7) {
                for (int i = 7; i < lowerScheme.length(); i++) {
                    char c = lowerScheme.charAt(i);
                    if (c < '0' || c > '9') return false;
                }
                return host != null && "auth".equalsIgnoreCase(host) && host.equalsIgnoreCase(uri.getRawAuthority());
            }
            return false;
        } catch (URISyntaxException invalid) {
            return false;
        }
    }

    private StratosLoginUri() {}
}
