# t3-muse — Ubuntu fork (Rnz)

[English](README.md)

T3 Code pe workstation Ubuntu, operat din chatul Muse: dispatch
thread-uri, **notificări Gadget în chat, aprobări în chat** cu nonce
one-time. Fork propriu al mzkmnk-labs/t3-muse v2.0.0 (MIT), fixat pe
commitul `93ec71e`. Proveniență: PROVENANCE.md.

## Arhitectură
- **Path 1 MCP oficial:** Muse → connector MCP → relay T3 Connect
  (OAuth+PKCE, scopes orchestration:read/operate, Supervised) → T3.
- **Path 2 bridge mailbox:** Muse scrie JSON în
  `~/t3-muse-bridge/inbox/` prin canalul de device/Gadget; daemonul
  systemd rulează doar allowlist (t3r read-only, t3w fallback,
  t3a relay aprobări), fără listener de rețea, rezultate în outbox/.
- **Notificări:** notify.py ascultă WS loopback T3, trimite notice-uri
  prin `musegadget send-user-msg` **local** (Linux-only, fără SSH).
- **Aprobări întărite:** `t3a pending` primește de la bridge un
  `approval_nonce` per cerere (10 min, single-use, hash stocat 0600).
  Un `pending` repetat nu anulează nonce-ul deja arătat; după 5
  încercări greșite cererea are nevoie de un nonce nou.
  Rnz citează nonce-ul în chat cu decizia; relay-ul fără nonce valid
  e respins. Flag-ul upstream `--user-approved` e respins la mailbox.

- **Cel mult o execuție:** cererea trece în `processing/` înainte să
  ruleze. Dacă bridge-ul cade între timp, la pornire răspunde
  `"outcome": "unknown"` și **nu** o rulează din nou.

## Diferențe față de upstream
launchd→systemd --user (+ .path restart trigger),
installer npm→`install.sh` lizibil/idempotent/uninstall, sender SSH
eliminat (doar local/log), nonce de aprobare, skills rescrise și
fixate local (fără Sync din main), căi configurabile prin
`T3_BRIDGE_HOME`/`T3_TOOLS_HOME` pentru teste.

## Instalare pe Ubuntu (Rnz, manual)
```bash
cd t3-muse-ubuntu && ./install.sh --dry-run   # vezi ce face
./install.sh
systemctl --user status t3-muse-bridge
loginctl enable-linger "$USER"   # opțional: bridge fără sesiune grafică
```
Installerul caută CLI-ul `t3` (`~/.t3/bin`, `~/.local/bin`, PATH), îl
fixează în serviciu și se oprește dacă lipsește; altă cale:
`T3M_T3CLI=/cale/t3 ./install.sh`. Reinstalarea repornește bridge-ul.

Apoi, pași manuali (nu în chat, credențiale doar prin canal sigur):
1. T3 Code: activează T3 Connect pe environment; MCP URL → Muse prin
   formular securizat; aprobă OAuth, mod Supervised.
2. Muse Gadget: pairing pe workstation, SDK token creat de tine.
   Pairing-ul dă și canalul de fișiere pentru mailbox, dar îi dă lui
   Muse acces de shell cu contul ales — vezi docs/mailbox-channel.md.
3. `~/t3-muse-bridge/notify.json`: `{"sender":"local"}` (+ opțional
   `executable` absolut, `project_id`, `session_id`); chmod 600;
   restart bridge prin fișier în `restart-trigger/`.
4. Token t3a: cerere mailbox `t3a issue-token` (sau local), verifică
   fișierul token 0600 lângă tools; TTL 90 zile, doar loopback.
5. Test: bridge-ping → t3r health → t3a pending → aprobare de test
   cu nonce citat în chat.

## Thread-uri Supervised
Implicit rămâne modul proiectului, adică Full access (decizia lui Rnz,
2026-12-31). `t3w start <proiect> <mesaj> --supervised` pornește un
singur thread care cere aprobare pentru comenzi și modificări de fișiere.
- Unele citiri și uneltele T3 pot rula fără întrebare. Testat doar cu
  Claude pe T3 Code 0.1.18; ceilalți provideri sunt netestați.
- **Portița allow:** ce permit `.claude/settings.json` și
  `.claude/settings.local.json` din proiect rulează fără aprobare. Apare
  în `warnings`, dar nu blochează pornirea. Setările de user și hook-urile
  nu sunt verificate.
- `send` păstrează modul thread-ului. `--worktree` e refuzat împreună cu
  `--supervised`, fiindcă T3 ar rula comenzile de setup fără aprobare.
- Are nevoie de tokenul t3a.

## Dezinstalare
`./install.sh --uninstall` (păstrează datele) sau `--uninstall
--purge` (șterge bridge+tools; tokenul t3a rămâne valid în T3 până la
expirare/revocare manuală).

## Riscuri reziduale (onest)
- **Fără sandbox de fișiere.** Ubuntu restricționează user namespaces,
  deci `ProtectSystem`/`ProtectHome` ar fi ignorate tăcut într-un unit
  `--user`. Daemonul are acces la tot ce poate citi/scrie userul;
  bariera e allowlist-ul. Izolare reală = user separat sau container.
- Mailbox = canal de comandă către agenți de cod; securitatea lui =
  canalul Gadget/device + contul Muse. Nonce-ul leagă decizia de o
  cerere și un moment, dar un agent complet compromis care citește
  `pending` poate vedea un nonce proaspăt — regula procedurală
  (doar nonce citat de Rnz) rămâne esențială.
- Protocol WS intern T3 neoficial: se poate rupe la update T3.
- Grant MCP operate ~30 zile; dependență de relay T3 Connect și de
  serviciul Gadget. t3r citește titluri/stări ale tuturor thread-urilor.
- Gadget-ul îi dă lui Muse acces de shell cu contul ales, deci Muse
  poate ocoli bridge-ul; allowlist-ul limitează doar mailbox-ul.
- `t3w start` pornește thread-ul în modul implicit al proiectului (Full
  access dacă nu l-ai schimbat); acolo nu se cer aprobări. `--supervised`
  limitează doar agentul din acel thread: un agent Full access de pe
  același cont poate aproba în locul tău.
