package com.winlator.cmod;

public final class StratosLoginUriTest {
    public static void main(String[] args) {
        String[] good = {
            "https://login.live.com/oauth20_authorize.srf?scope=example",
            "https://LOGIN.microsoftonline.com/common/oauth2/v2.0/authorize",
            "https://sisu.xboxlive.com/connect", "https://www.microsoft.com/link",
            "https://microsoft.com/devicelogin"
        };
        String[] bad = {
            null, "http://login.live.com/", "javascript:alert(1)", "file:///etc/hosts",
            "https://login.live.com.example.org/", "https://login.live.com:8080/",
            "https://login.live.com@elsewhere.invalid/", "https://bad@login.live.com/",
            "https://login.live.com\\@elsewhere.invalid/", "https://login.live.com%2Fexample.org/",
            "https://www.microsoft.com/other", "https://www.microsoft.com/link/../elsewhere",
            "https://example.com/#login.live.com", "https://stratos-browser-probe.invalid/"
        };
        for (String value : good) if (!StratosLoginUri.allows(value)) throw new AssertionError(value);
        for (String value : bad) if (StratosLoginUri.allows(value)) throw new AssertionError(value);
        System.out.println("Login URL checks passed: " + (good.length + bad.length));
    }
}
