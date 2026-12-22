# Changelog

## 0.2.0-alpha.2 — 2026-12-23

- Corretto il blocco eccessivo dei normali backup di cartelle contenenti SQLite.
  Il client salva i file selezionati senza imporre export o nuove esclusioni.
- Gli export consistenti restano una scelta esplicita per database applicativi;
  nessuna scansione o classificazione automatica dei file blocca il piano nativo.
- Conservate le guardie UUID/destinazione, cifratura, isolamento SSH e protezioni
  dalla ricorsione nei segreti del deployment.
- Corretto il timeout CLI di 60 secondi per i primi backup di grandi dimensioni.
- Regression test e prova reale del file SQLite prima rifiutato: backup e restore
  con SHA-256 identico, senza export o modifiche alle selezioni utente.

## 0.2.0-alpha.1 — 2026-12-23

- Nuova modalità hub Linux: un disco dedicato, repository distinto per sorgente,
  ricezione push SFTP attraverso Tailscale e GUI Backrest upstream autenticata.
- Account OpenSSH dedicati, chroot separati, chiavi e password indipendenti,
  nessuna shell/forwarding e creazione symlink/hardlink SFTP vietata.
- Client Backrest nativo macOS/Linux, download upstream verificato, launchd o
  systemd, selezione esplicita sorgenti, export consistenti SQLite/PostgreSQL.
- Multihost con identità pubbliche fissate, monitoraggio di operazioni/config,
  senza propagare ai client gli URI locali del server.
- Guardie UUID/mount e marker su ogni comando Restic del ricevitore; lifecycle
  systemd legato al mount e inibizione sospensione limitata allo stack attivo.
- Kit Restic indipendente da Backrest, aggiornamento/arresto/disattivazione che
  preservano repository e credenziali; tutte le schedule iniziali disabilitate.
- Collaudo reale macOS ARM64 → SFTP → Linux amd64, restore SHA-256 e metadati,
  guasti di storage controllati e fixture ENOSPC limitata. Report in docs/TESTS.md.

**Limite:** il client Linux ARM64 resta da collaudare sul suo hardware ed è fuori
dal collaudo corrente fra macOS e ricevitore Linux. Le sorgenti personali vanno
scelte nella GUI; questa alpha non dichiara già completato il loro backup reale.

## 0.1.0-alpha.1 — 2026-12-22

Prima alpha pubblicabile del deployment Backrest/Restic per due endpoint indipendenti.

- Setup CLI con selezione numerata dei dischi, refresh e destinazioni opzionali.
- Backup locale indipendente, disabilitabile; funzionamento solo remoto.
- Directory dedicate sui dischi selezionati: niente formattazione, cancellazione
  dei dati esistenti o adozione automatica di directory non vuote.
- SFTP privato con chiave dedicata, verifica host key e jail OpenSSH opzionale.
- Guardia mount/UUID, sorgenti read-only, configurazione GUI autenticata.
- Export PostgreSQL/SQLite e procedura di disaster recovery.
- Bootstrap CLI versionato e documentazione dell'associazione reciproca.

**Limite alpha:** collaudo hardware Raspberry, backup Restic/SFTP reale e restore
applicativo ancora da completare. I risultati offline sono in `docs/TESTS.md`.
