# Canalul mailbox / device pairing pe Ubuntu

**Confirmat pe 2026-12-27:** pairing-ul Muse Gadget pe Ubuntu dă citire și
scriere de fișiere, iar mailbox-ul, notificările și o aprobare cu nonce au
mers live. Mai jos e analiza făcută înainte.

## Ce presupune upstream
Pe Mac, Muse scrie/citește fișiere în `~/t3-muse-bridge/` prin
canalul de device paired (app-ul Muse pe Mac). Bridge-ul însuși nu
are listener de rețea: mailbox-ul e singura intrare. Securitatea
path-ului 2 = securitatea acelui canal + a contului Muse.

## Pe Ubuntu
Nu există app Muse nativ Linux. Opțiuni, în ordinea preferinței:

1. **Muse Gadget local (musegadget, Linux-only).** Setup-ul upstream
   sugerează că pairing-ul Gadget dă agentului acces la comenzi/
   fișiere pe hostul Linux ca utilizatorul selectat. Dacă e adevărat,
   mailbox-ul funcționează prin Gadget, iar notificările merg local,
   fără SSH. **De verificat empiric pe workstation** — nu e confirmat
   de noi. Suprafață mare: tratează pairing-ul ca acces shell.
2. **Tailscale (deja în ecosistemul lui Rnz).** Un canal propriu,
   auditat de noi: Muse VM ↔ workstation prin tailnet, cu un mic
   serviciu de mailbox legat doar pe interfața Tailscale, autentificat.
   Mai mult cod de întreținut, dar control total și fără dependență de
   Gadget. De proiectat separat dacă Gadget nu dă canalul.
3. **SSH tunnel / SSH direct.** Simplu, dar credențiale SSH pentru
   agent = suprafață mare; doar cu cheie dedicată, `command=`
   restrictionat la mailbox, fără shell. Ultima opțiune.

## De verificat pe workstation (înainte de activare)
- [x] Gadget pairing pe Ubuntu oferă scriere/citire fișiere în home?
- [x] CLI T3: pe workstation e `~/.local/bin/t3`; installerul îl caută singur
- [x] Baza T3: `~/.t3/userdata/statev2.sqlite`
- [x] `musegadget` instalat, `send-user-msg` funcțional local
- [ ] T3 Connect activat, MCP URL obținut (canal sigur, nu chat)
- [ ] systemd --user disponibil, linger dacă vrei bridge fără login
      grafic: `loginctl enable-linger $USER`
