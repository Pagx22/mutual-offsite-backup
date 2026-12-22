# Report di verifica — 22 dicembre 2026

## Risultato attuale

**Deployment preparato, non ancora installato e validato sul nodo target.**
Verifiche locali eseguite su macOS/Python 3.14 e Docker Compose CLI v2.34.0.
I test offline verificano configurazione, guardie e comportamento SQLite reale;
non sostituiscono le prove sui dischi fisici, in un container Linux e sul collegamento
Tailscale/SFTP effettivo.

## Collaudo CI eseguito per la release alpha

La [pipeline 51126250622](https://github.com/Pagx22/mutual-offsite-backup/actions/runs/51126250622)
è terminata con successo sul commit `9ddd8a3b595e3c985886c86a302fe4ec63902bba`,
prima della creazione della prerelease `v0.1.0-alpha.1`:

- Ubuntu Linux: **39 test superati**, inclusa validazione Compose reale.
- Audit di **111 voci** tra working tree, index e i due commit pubblicati: superato.
- Pull riuscito dell'immagine Backrest fissata; binario incluso **Restic 0.20.0**
  estratto e usato su Linux amd64.
- Test Restic reale su **64 MiB di dati generati**: backup, deduplica, modifica
  parziale, rinomina/spostamento, recupero di file eliminato, check completo,
  copy idempotente, restore con confronto SHA-256 e password errata rifiutata:
  **tutti superati**.
- Test SFTP reale: **SKIP**, destinazione di laboratorio non configurata.
- Job di pubblicazione: riuscito; prerelease e tag creati senza muovere tag esistenti.

Questo integra le verifiche locali sotto descritte. Non certifica ancora dischi
fisici, architettura ARM, deployment completo Backrest, policy Tailscale né restore
applicativo dei database reali.

In questa sessione:

- Entrambi i tentativi SSH verso i Raspberry individuati nel workspace sono stati
  rifiutati dal sandbox (`Operation not permitted`), prima dell'autenticazione.
- Terminale non è accessibile attraverso il controllo del computer.
- Il demone Docker locale non è raggiungibile; Compose può solo validare/renderizzare.
- Restic non è installato localmente; il test d'integrazione termina con codice
  **77 / SKIP**, non con successo.
- I download dal terminale non risolvono i nomi di rete. La consultazione dei
  sorgenti ufficiali è riuscita tramite gli strumenti di lettura web/GitHub.

Nessun servizio esistente è stato modificato, nessun disco è stato formattato,
nessun endpoint di Alfonso è stato contattato. Nessuna credenziale reale è stata
generata o copiata in questo repository. I valori casuali dei test sono temporanei.

## Verifiche eseguite

```bash
python3 -m unittest discover -s tests -v
python3 -m py_compile scripts/manage.py scripts/audit-publication.py
for file in scripts/*.sh tests/integration.sh; do bash -n "$file"; done
for file in scripts/guard.sh scripts/restic-guard.sh scripts/entrypoint.sh scripts/restore-canary.sh scripts/container-health.sh scripts/authorize-peer.sh; do sh -n "$file"; done
```

**39 test superati**, inclusi:

| Area | Evidenza |
| --- | --- |
| Modalità solo remoto | Nessun bind o requisito Disco 2; una sola immagine upstream fissata |
| Menu dischi | Refresh + selezione per numero restituiscono UUID corretto; skip della destinazione opzionale |
| Dati già presenti sui dischi | Conservati i file estranei; rifiutate cartelle riservate non vuote e symlink senza modificarli |
| Dischi fisici | Rifiutati OS/destinazione sullo stesso disco, due partizioni dello stesso disco e mapping con membro condiviso |
| Ricorsione | Rifiutate sorgenti contenenti backup ricevuti, stato o filesystem intero |
| Mount guard | Mount assente, major/minor errato, marker errato e mount sostituito producono errore prima dell'operazione |
| Locale disabilitato | Bind rimosso; tentare operazione locale senza guardia fallisce; disable ripetuto e re-enable preservano policy |
| Configurazione GUI | Auth attiva, secret-file reference, init/unlock automatici disattivati, schedule di backup inizialmente disabilitati |
| Credenziali | Password indipendenti, non rigenerate al secondo passaggio e file 0600 |
| Input | Rifiutati percorsi/identità con metacaratteri e destinazioni pubbliche/non Tailscale |
| Host key / errori rete | Mismatch blocca prima delle scritture; init remoto fallito ripristina configurazioni GUI/SSH precedenti (mock) |
| SQLite reale | Online Backup include 100 record ancora presenti nel WAL; integrity_check OK |
| Export fallito | Segnalazione di fallimento e conservazione dell'ultimo dump valido |
| Compose reale | Merge/render sia solo remoto sia con locale; loopback, rootfs read-only, sorgenti read-only, nessun docker.sock o Disco 3 |
| Audit Git | Individuato indirizzo privato in un vecchio commit anche dopo eliminazione del file; `.env` staged rifiutato senza stampare valori |

I test di mount usano fixture di `mountinfo` e metadata simulati: non dichiarano
che un disco sia stato fisicamente staccato. I test di failure rete configurativa
usano mock: non dichiarano che un trasferimento reale sia stato interrotto.

## Suite Restic reale predisposta

```bash
./tests/integration.sh
```

Richiede Restic e Python. Genera 64 MiB di contenuti duplicati e piccoli file;
verifica backup locale, deduplica, seconda esecuzione invariata, modifica di 4 KiB,
spostamento/rinomina senza nuovi chunk di contenuto, recupero di file eliminato,
`check --read-data`, `restic copy` con parametri chunker condivisi, seconda copia
idempotente, restore completo con SHA-256 e rifiuto della password sbagliata.
Non usa configurazione o indice Backrest per il recupero.

Per provare anche il trasporto effettivo, assegnare **un nuovo percorso isolato
di test**, raggiungibile con una configurazione SSH e host key già verificate:

```bash
MOB_TEST_SFTP_REPO=sftp:backup-peer:/repo/mutual-backup-test-UNIQUE ./tests/integration.sh
```

La parte SFTP esegue init, backup, lettura completa, restore e confronto checksum;
una simulazione di trasporto rifiutato usa `sftp.command=false`, senza modificare
la rete reale. Il repository remoto di test viene lasciato intenzionalmente sul
server: può essere rimosso dal proprietario dopo la verifica, non automaticamente.
La sua password temporanea non è destinata a conservazione: non mettervi dati reali.

## Controllo preliminare distribuzione

Repository indipendente dal progetto contenitore, con file di runtime esclusi.
Lo scanner incluso controlla working tree, index e tutti i commit raggiungibili;
la ricerca nei vecchi commit è verificata con un repository temporaneo di test.
La pubblicazione dell'alpha è autorizzata mantenendo espliciti i test hardware
mancanti. La pipeline GitHub esegue nuovamente test, audit e suite Restic reale
prima di generare la prerelease `v0.1.0-alpha.1`. Il collaudo CI non certifica
dischi fisici o collegamento SFTP tra i due nodi; consultare anche il risultato
effettivo della pipeline, non presumere che sia riuscita dalla presenza del file.

La suite non misura il traffico di rete di produzione e non viene presentata come
un benchmark. `data_added` misura dati aggiunti al repository, non byte esatti
trasmessi su Tailscale/SFTP. Raccogliere separatamente `/usr/bin/time -v` su Linux,
`docker stats --no-stream`, spazio `du`, contatori di rete del processo di test,
durata, dimensione del dataset e versioni prima/dopo.

## Collaudo ancora necessario prima della produzione

| Requisito | Stato / prova da effettuare |
| --- | --- |
| Inventario Pi 5/Pi 2 | **Bloccato**: confermare OS, architettura, RAM, dischi, mount, capacità, container e servizi in uso |
| Pull immagine e versione effettiva | **Da eseguire**: verificare manifest ARM corretto e `restic version` incluso |
| Backup locale / remoto reali | **Da eseguire** con fixture, prima di dati personali |
| Dedup / modifica / rename / restore / copy | **Superati in CI Linux** con Restic 0.20.0 su dati temporanei; resta il collaudo sui nodi target |
| Interruzione rete durante upload | **Da eseguire** solo sulla sessione o sul processo SFTP di prova; ripetere backup e check dopo riconnessione |
| Disco pieno | **Da eseguire** su filesystem/quota di test isolati; mai riempire il disco dei servizi |
| Disco scollegato | **Da eseguire** su supporto di prova; controllare exit code e assenza di file nuovi sul filesystem OS |
| Riavvio container e host | **Da eseguire**: sorgenti/UUID, guardia, readiness e schedule recuperati correttamente |
| Aggiornamento e rollback | **Da eseguire** sullo stack di test, mantenendo password e snapshot |
| Mutual Node Sharing / policy | **Da eseguire da entrambi i proprietari**: inviti reciproci, user-owned nodes, test policy |
| Isolamento GUI e servizi | **Da eseguire dal peer autorizzato**: SFTP sì; GUI, admin SSH, altri container e LAN no |
| Jail e forwarding SFTP | **Da eseguire**: nessun accesso a file host esterni, nessuna shell e nessun tunnel |
| Protezione mount ricevitore | **Da eseguire**: nuove autenticazioni negate quando manca Disco 3 |
| Cifratura e restore su macchina nuova | **CI:** password sbagliata rifiutata e restore senza Backrest riuscito; resta la prova fisica con il kit offline |
| PostgreSQL / Immich | **Da eseguire**: export e restore applicativo isolato della versione realmente installata |
| Prestazioni / capacità / snapshot filesystem | **Da misurare** dopo inventario, senza assumere valori storici |
| Pubblicazione GitHub | **Eseguita:** prerelease `v0.1.0-alpha.1`, pipeline di validazione riuscita |

Per i test distruttivi usare esclusivamente supporti temporanei o una VM di prova.
Non spegnere la rete del laboratorio e non smontare i dischi dei servizi per
simulare un problema. Eventuali modifiche a servizi esistenti o policy richiedono
la revisione del proprietario, come previsto dall'architettura.
