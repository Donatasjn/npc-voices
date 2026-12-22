package io.github.npcvoices;

import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.NetworkInterface;
import java.net.Socket;
import java.net.SocketException;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;

/** Ищет компьютер мастера: опрашивает соседние адреса той же сети Wi-Fi. */
final class Finder {
    private static final int[] PORTS = {8000, 8001};
    private static final int CONNECT_MS = 500;
    private static final int THREADS = 64;

    private Finder() {}

    /** Адрес вида http://192.168.1.5:8000 или null. Вызывать не из главного потока. */
    static String find(String lastKnown) throws InterruptedException {
        if (lastKnown != null && isGame(lastKnown)) {
            return lastKnown;
        }
        List<Callable<String>> checks = new ArrayList<>();
        for (int port : PORTS) {
            for (String prefix : networkPrefixes()) {
                for (int host = 1; host < 255; host++) {
                    String address = prefix + host;
                    checks.add(() -> check(address, port));
                }
            }
        }
        ExecutorService pool = Executors.newFixedThreadPool(THREADS);
        try {
            for (Future<String> result : pool.invokeAll(checks)) {
                String url = result.get();
                if (url != null) {
                    return url;
                }
            }
            return null;
        } catch (ExecutionException error) {
            return null;
        } finally {
            pool.shutdownNow();
        }
    }

    private static String check(String address, int port) {
        try (Socket socket = new Socket()) {
            socket.connect(new InetSocketAddress(address, port), CONNECT_MS);
        } catch (IOException closed) {
            return null;
        }
        String url = "http://" + address + ":" + port;
        return isGame(url) ? url : null;
    }

    /** На порту 8000 может быть что угодно, поэтому спрашиваем, та ли это программа. */
    static boolean isGame(String base) {
        HttpURLConnection connection = null;
        try {
            connection = (HttpURLConnection) new URL(base + "/api/hello").openConnection();
            connection.setConnectTimeout(2000);
            connection.setReadTimeout(2000);
            if (connection.getResponseCode() != 200) {
                return false;
            }
            byte[] start = new byte[200];
            int length = 0;
            try (InputStream body = connection.getInputStream()) {
                int read;
                while (length < start.length && (read = body.read(start, length, start.length - length)) > 0) {
                    length += read;
                }
            }
            return new String(start, 0, length, StandardCharsets.UTF_8).contains("\"npc-voices\"");
        } catch (IOException | ClassCastException error) {
            return false;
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
