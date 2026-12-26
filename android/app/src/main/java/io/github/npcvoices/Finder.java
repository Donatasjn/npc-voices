package io.github.npcvoices;

import java.io.IOException;
import java.io.InputStream;
import java.math.BigInteger;
import java.net.HttpURLConnection;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.NetworkInterface;
import java.net.Socket;
import java.net.SocketException;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import javax.crypto.SecretKeyFactory;
import javax.crypto.spec.PBEKeySpec;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * Ищет игру по коду партии: опрашивает соседей по сети Wi-Fi и маяк в интернете.
 * Адрес маяка вычисляется из кода. Вычисления те же, что в finder.py, менять их можно только вместе.
 */
final class Finder {
    /** Найденная партия: адрес игры вида http://192.168.1.5:8000 и название. */
    static final class Party {
        final String base;
        final String code;
        final String name;

        Party(String base, String code, String name) {
            this.base = base;
            this.code = code;
            this.name = name;
        }
    }

    static final String CODE = "[2-9A-HJ-NP-Z]{6}";
    private static final String SERVICE = "srv.us";
    private static final int[] PORTS = {8000, 8001};
    private static final int CONNECT_MS = 600;
    private static final int THREADS = 64;

    private Finder() {}

    /** null - не нашлась. Вызывать не из главного потока. */
    static Party find(String code) throws InterruptedException {
        ExecutorService pool = Executors.newFixedThreadPool(THREADS);
        try {
            Future<Party> far = pool.submit(() -> findFar(code));
            List<Callable<Party>> checks = new ArrayList<>();
            for (int port : PORTS) {
                for (String prefix : networkPrefixes()) {
                    for (int host = 1; host < 255; host++) {
                        String address = prefix + host;
                        checks.add(() -> knock(address, port) ? ask("http://" + address + ":" + port, code) : null);
                    }
                }
            }
            for (Future<Party> near : pool.invokeAll(checks)) { // домашняя сеть быстрее, поэтому она важнее
                if (near.get() != null) {
                    return near.get();
                }
            }
            return far.get();
        } catch (ExecutionException error) {
            return null;
        } finally {
            pool.shutdownNow();
        }
    }

    /** Есть ли по этому адресу партия с таким кодом. */
    static Party ask(String base, String code) {
        if (!isGame(base)) {
            return null;
        }
        JSONObject answer = get(base + "/api/join/" + code);
        return answer == null ? null : new Party(base, code, answer.optString("name"));
    }

    /** На порту 8000 может быть что угодно, поэтому спрашиваем, та ли это программа. */
    static boolean isGame(String base) {
        JSONObject hello = get(base + "/api/hello");
        return hello != null && "npc-voices".equals(hello.optString("app"));
    }

    private static Party findFar(String code) {
        try {
            JSONObject answer = get("https://" + beaconHost(publicKey(beaconSeed(code))) + "/api/where/" + code);
            String url = answer == null ? "" : answer.optString("url");
            // Маяк может поставить любой, кто знает код, поэтому ведём только на адреса того же сервиса.
            return url.matches("https://[a-z0-9-]+\\.srv\\.us") ? ask(url, code) : null;
        } catch (GeneralSecurityException error) {
            return null;
        }
    }

    // --- адрес маяка ---

    static byte[] beaconSeed(String code) throws GeneralSecurityException {
        PBEKeySpec spec = new PBEKeySpec(
                code.toCharArray(), "npc-voices:beacon:1".getBytes(StandardCharsets.US_ASCII), 200_000, 256);
        return SecretKeyFactory.getInstance("PBKDF2WithHmacSHA256").generateSecret(spec).getEncoded();
    }

    static String beaconHost(byte[] publicKey) throws GeneralSecurityException {
        MessageDigest sha = MessageDigest.getInstance("SHA-256");
        for (byte[] part : new byte[][] {"ssh-ed25519".getBytes(StandardCharsets.US_ASCII), publicKey}) {
            sha.update(new byte[] {0, 0, 0, (byte) part.length});
            sha.update(part);
        }
        sha.update(new byte[] {0, '1'});
        byte[] digest = sha.digest();
        String alphabet = "abcdefghijklmnopqrstuvwxyz234567";
        StringBuilder host = new StringBuilder();
        int buffer = 0;
        int bits = 0;
        for (int i = 0; i < 16; i++) {
            buffer = (buffer << 8 | digest[i] & 0xFF) & 0xFFFF;
            bits += 8;
            while (bits >= 5) {
                bits -= 5;
                host.append(alphabet.charAt(buffer >> bits & 31));
            }
        }
        if (bits > 0) {
            host.append(alphabet.charAt(buffer << (5 - bits) & 31));
        }
        return host.append('.').append(SERVICE).toString();
    }

    private static final BigInteger P = BigInteger.ONE.shiftLeft(255).subtract(BigInteger.valueOf(19));
    private static final BigInteger D =
            BigInteger.valueOf(-121665).multiply(BigInteger.valueOf(121666).modInverse(P)).mod(P);

    /** Открытый ключ Ed25519 (RFC 8032): до Android 13 системного способа его получить нет. */
    static byte[] publicKey(byte[] seed) throws GeneralSecurityException {
        byte[] hash = MessageDigest.getInstance("SHA-512").digest(seed);
        byte[] scalar = new byte[32];
        for (int i = 0; i < 32; i++) {
            scalar[31 - i] = hash[i];
        }
        scalar[31] &= (byte) 248;
        scalar[0] = (byte) (scalar[0] & 63 | 64);
        BigInteger times = new BigInteger(1, scalar);

        BigInteger y = BigInteger.valueOf(4).multiply(BigInteger.valueOf(5).modInverse(P)).mod(P);
        BigInteger x = recoverX(y);
        BigInteger[] step = {x, y, BigInteger.ONE, x.multiply(y).mod(P)};
        BigInteger[] point = {BigInteger.ZERO, BigInteger.ONE, BigInteger.ONE, BigInteger.ZERO};
        for (int i = 0; i < times.bitLength(); i++) {
            if (times.testBit(i)) {
                point = add(point, step);
            }
            step = add(step, step);
        }
        BigInteger inverse = point[2].modInverse(P);
        x = point[0].multiply(inverse).mod(P);
        y = point[1].multiply(inverse).mod(P);
        BigInteger packed = x.testBit(0) ? y.setBit(255) : y;
        byte[] result = new byte[32];
        for (int i = 0; i < 32; i++) {
            result[i] = packed.shiftRight(8 * i).byteValue();
        }
        return result;
    }

    private static BigInteger recoverX(BigInteger y) {
        BigInteger y2 = y.multiply(y);
        BigInteger x2 = y2.subtract(BigInteger.ONE).multiply(D.multiply(y2).add(BigInteger.ONE).modInverse(P)).mod(P);
        BigInteger x = x2.modPow(P.add(BigInteger.valueOf(3)).shiftRight(3), P);
        if (x.multiply(x).subtract(x2).mod(P).signum() != 0) {
            x = x.multiply(BigInteger.valueOf(2).modPow(P.subtract(BigInteger.ONE).shiftRight(2), P)).mod(P);
        }
        return x.testBit(0) ? P.subtract(x) : x;
    }

    private static BigInteger[] add(BigInteger[] a, BigInteger[] b) {
        BigInteger p = a[1].subtract(a[0]).multiply(b[1].subtract(b[0])).mod(P);
        BigInteger q = a[1].add(a[0]).multiply(b[1].add(b[0])).mod(P);
        BigInteger r = a[3].multiply(b[3]).shiftLeft(1).mod(P).multiply(D).mod(P);
        BigInteger s = a[2].multiply(b[2]).shiftLeft(1).mod(P);
        BigInteger e = q.subtract(p);
        BigInteger f = s.subtract(r);
        BigInteger g = s.add(r);
        BigInteger h = q.add(p);
        return new BigInteger[] {e.multiply(f).mod(P), g.multiply(h).mod(P), f.multiply(g).mod(P), e.multiply(h).mod(P)};
    }

    // --- сеть ---

    private static boolean knock(String address, int port) {
        try (Socket socket = new Socket()) {
            socket.connect(new InetSocketAddress(address, port), CONNECT_MS);
            return true;
        } catch (IOException closed) {
            return false;
        }
    }

    private static JSONObject get(String url) {
        HttpURLConnection connection = null;
        try {
            connection = (HttpURLConnection) new URL(url).openConnection();
            connection.setConnectTimeout(6000);
            connection.setReadTimeout(6000);
            if (connection.getResponseCode() != 200) {
                return null;
            }
            byte[] start = new byte[2000];
            int length = 0;
            try (InputStream body = connection.getInputStream()) {
                int read;
                while (length < start.length && (read = body.read(start, length, start.length - length)) > 0) {
                    length += read;
                }
            }
            return new JSONObject(new String(start, 0, length, StandardCharsets.UTF_8));
        } catch (IOException | JSONException | ClassCastException error) {
            return null;
        } finally {
            if (connection != null) {
                connection.disconnect();
            }
        }
    }

    private static List<String> networkPrefixes() {
        List<String> prefixes = new ArrayList<>();
        try {
            for (NetworkInterface network : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                // tun и ppp - это VPN, rmnet - мобильный интернет: мастера там нет.
                if (!network.isUp() || network.isLoopback() || network.getName().matches("(tun|ppp|rmnet).*")) {
                    continue;
                }
                for (InetAddress address : Collections.list(network.getInetAddresses())) {
                    if (address instanceof Inet4Address && address.isSiteLocalAddress()) {
                        String text = address.getHostAddress();
                        String prefix = text.substring(0, text.lastIndexOf('.') + 1);
                        if (!prefixes.contains(prefix)) {
                            prefixes.add(prefix);
                        }
                    }
                }
            }
        } catch (SocketException error) {
            return prefixes;
        }
        return prefixes;
    }
}
