package com.winlator.cmod;

import android.content.Context;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.AtomicFile;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import java.util.Arrays;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/** One Steam Guard grant per PICO container. Only Valve decides if the grant is valid. */
final class StratosSessionStore {
    private static final String PROVIDER = "AndroidKeyStore";
    private static final String CIPHER = "AES/GCM/NoPadding";
    private static final int IV = 12, TAG = 16;
    private final AtomicFile file;
    private final String alias;

    StratosSessionStore(Context context, int container) {
        if (container < 1) throw new IllegalArgumentException();
        alias = "stratos.steam.2537590.v1." + container;
        file = new AtomicFile(new File(context.getNoBackupFilesDir(), alias));
    }

    private KeyStore store() throws Exception {
        KeyStore ks = KeyStore.getInstance(PROVIDER);
        ks.load(null);
        return ks;
    }

    private SecretKey key(boolean create) throws Exception {
        SecretKey existing = (SecretKey) store().getKey(alias, null);
        if (existing != null || !create) return existing;
        KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, PROVIDER);
        generator.init(new KeyGenParameterSpec.Builder(alias,
                KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256).build());
        return generator.generateKey();
    }

    void save(byte[] grant, long expirySeconds) throws Exception {
        if (expirySeconds <= System.currentTimeMillis() / 1000L + 60) throw new IOException();
        Cipher cipher = Cipher.getInstance(CIPHER);
        cipher.init(Cipher.ENCRYPT_MODE, key(true));
        cipher.updateAAD(alias.getBytes(StandardCharsets.US_ASCII));
        byte[] iv = cipher.getIV();
        if (iv.length != IV) throw new IOException();
        byte[] plain = ByteBuffer.allocate(8 + grant.length).putLong(expirySeconds).put(grant).array();
        byte[] sealed;
        try {
            sealed = cipher.doFinal(plain);
        } finally {
            Arrays.fill(plain, (byte) 0);
        }
        FileOutputStream out = file.startWrite();
        try {
            out.write(iv);
            out.write(sealed);
            file.finishWrite(out);
        } catch (IOException e) {
            file.failWrite(out);
            throw e;
        }
    }

    byte[] load() throws Exception {
        if (!file.getBaseFile().exists()) return null;
        long size = file.getBaseFile().length();
        if (size < IV + TAG + 8 + 26 || size > IV + TAG + 8 + 24 + 64 + 8192) throw new IOException();
        byte[] sealed = file.readFully();
        Cipher cipher = Cipher.getInstance(CIPHER);
        cipher.init(Cipher.DECRYPT_MODE, key(false), new GCMParameterSpec(TAG * 8, sealed, 0, IV));
        cipher.updateAAD(alias.getBytes(StandardCharsets.US_ASCII));
        byte[] plain = cipher.doFinal(sealed, IV, sealed.length - IV);
        try {
            if (ByteBuffer.wrap(plain).getLong() <= System.currentTimeMillis() / 1000L + 60) {
                forget();
                return null;
            }
            return Arrays.copyOfRange(plain, 8, plain.length);
        } finally {
            Arrays.fill(plain, (byte) 0);
        }
    }

    void forget() throws Exception {
        file.delete();
        KeyStore ks = store();
        if (ks.containsAlias(alias)) ks.deleteEntry(alias);
        if (file.getBaseFile().exists()) throw new IOException();
    }
}
