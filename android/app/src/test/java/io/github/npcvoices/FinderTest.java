package io.github.npcvoices;

import static org.junit.Assert.assertEquals;

import org.junit.Test;

/** Те же числа проверяет tests/test_app.py: телефон и компьютер должны вычислять один и тот же адрес. */
public class FinderTest {
    @Test
    public void beaconAddressMatchesPython() throws Exception {
        assertEquals("i54fommqr2esxxxmojvqfebe3y.srv.us",
                Finder.beaconHost(Finder.publicKey(Finder.beaconSeed("ABC234"))));
    }

    @Test
    public void publicKeyFollowsStandard() throws Exception {
        byte[] seed = new byte[32];
        String hex = "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60";
        for (int i = 0; i < 32; i++) {
            seed[i] = (byte) Integer.parseInt(hex.substring(2 * i, 2 * i + 2), 16);
        }
        StringBuilder key = new StringBuilder();
        for (byte part : Finder.publicKey(seed)) {
            key.append(String.format("%02x", part));
        }
        assertEquals("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a", key.toString());
    }
}