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

    private StratosLoginUri() {}
}
