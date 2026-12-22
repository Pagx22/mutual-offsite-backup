# Report di verifica — 23 dicembre 2026

## Esito e perimetro

Collaudato: **client macOS ARM64 nativo → Restic/SFTP su Tailscale → disco ext4
su server Linux amd64**, con Backrest upstream 1.15.1 e Restic 0.20.0.
Il collaudo corrente riguarda due Mac: uno sorgente macOS e uno ricevitore Linux.
Il client Linux ARM64 è predisposto ma non collaudato sul dispositivo, fuori dal
perimetro del collaudo corrente. Non sono stati verificati i suoi dati o servizi.

Le sorgenti personali devono essere scelte dal proprietario nella GUI. Le prove
qui riportate usano file temporanei. Non equivalgono a una copia completa dei
dati reali del computer. Tutte le pianificazioni iniziali restano disabilitate.

## Prove reali completate

| Prova | Risultato |
| --- | --- |
| Push diretto macOS → SFTP → disco del ricevitore | PASS |
| Repository cifrato separato e host key fissata | PASS |
| Secondo backup invariato | PASS, zero nuovi byte di contenuto |
| Modifica parziale, rinomina, spostamento, eliminazione | PASS |
| Restore con confronto SHA-256 e recupero file eliminato | PASS |
| Symlink, permessi file e attributi estesi macOS nel restore | PASS |
| Password Restic errata respinta dal vero Restic | PASS |
| File SQLite ordinario senza export, backup e restore SHA-256 | PASS, selezione ed esclusioni preservate |
| Processo di test interrotto, lock stale e nuova esecuzione | PASS |
| check --read-data completo del repository di prova | PASS |
| Backup orchestrato dall'API della GUI upstream | PASS |
| Scelta cartella tramite API usata dalla GUI upstream | PASS |
| Snapshot visibili in Backrest sul server | PASS |
| Multihost autenticato, operazioni/config remote visibili | PASS |
| URI SFTP client distinto dall'URI locale server; nessun repo condiviso | PASS |
| Due account SFTP: accesso al proprio repo, chroot e chiavi incrociate | PASS, test dal computer del proprietario |
| Shell, forwarding, creazione symlink/hardlink SFTP vietati | PASS |
| Host key diversa rifiutata e API GUI senza login respinta | PASS |
| Disco smontato normalmente: verifica e avvio bloccati | PASS, nessuna scrittura sul filesystem OS |
| Mount sostituito con tmpfs diversa | PASS, destinazione rifiutata |
| Identità mount stale dentro il container | PASS con fixture stale esplicita; Linux ha riutilizzato l'ID del mount reale |
| Disco pieno simulato su tmpfs da 4 MiB | PASS, errore ENOSPC reale e nessuno snapshot committato |
| Riavvio controllato del solo stack | PASS, repository e credenziali preservati |
| Kit standalone senza config originale Backrest/SSH, in ambiente pulito | PASS, restore con SHA-256 |
| Inibitore sospensione limitato al ricevitore attivo | PASS, registrato in logind e rimosso all'arresto stack |

Non sono stati staccati cavi durante una scrittura. Il test di interruzione è
un processo dedicato con upload limitato, interrotto e poi ripreso, non un guasto
fisico della rete. La prova chroot dei due account non viene presentata come
un backup eseguito da due dispositivi sorgente. Nessun servizio estraneo fermato.

## Misure della fixture macOS

Dati casuali iniziali: 16 MiB, quattro file e un link simbolico. Primo backup:
2,666 s e 16.782.658 byte aggiunti al repository. Secondo: 2,015 s, zero byte
aggiunti. Modifica parziale/rinomina/spostamento: 2,066 s, 1.285.846 byte aggiunti.
Picco RSS dei processi figli del test: 104.136.704 byte; CPU complessiva: 5,772 s.
Sono misure di fixture e del repository, non un benchmark di grandi dati e non
contatori esatti dei byte trasferiti da Tailscale/SFTP.

## Test automatici e pubblicazione

```bash
python3 -m unittest discover -s tests -v
python3 -m py_compile scripts/*.py tests/*.py
python3 scripts/audit-publication.py
```

**57 test automatici superati localmente.** La suite copre anche selezioni GUI, ricorsione nello stato privato, input Restic
extra rispetto al piano, opzioni con spazi/virgolette, database SQLite con WAL,
fallimento export, UUID, path bind senza creazione automatica e isolamento SSH.
Gitleaks 8.30.1 verifica working tree e cronologia. Un solo falso positivo storico,
la frase italiana `indirizzo/utente/percorso`, ha un'esclusione per fingerprint
esatto; nessuna esclusione di file, directory o credenziali reali.

La CI della nuova release riesegue test Python, audit della cronologia, Gitleaks,
rendering Compose e integrazione Restic su Linux. Consultare lo stato effettivo
in [GitHub Actions](https://github.com/Pagx22/mutual-offsite-backup/actions/workflows/alpha.yml).
La precedente CI dell'alpha 0.1.0-alpha.1 passò 39 test e la suite Restic locale
su 64 MiB: [run storico](https://github.com/Pagx22/mutual-offsite-backup/actions/runs/51126250622).

## Ancora da eseguire

- Scelta sorgenti personali, verifica permessi macOS e primo backup/restore di
  dati reali pertinenti. La GUI è predisposta per la scelta del proprietario.
- Ripristino applicativo dei database reali; le API di dump hanno test SQLite e
  il supporto PostgreSQL non certifica un database applicativo non inventariato.
- Riavvio fisico del server, prova fisica coperchio, firmware e ripartenza dopo
  perdita di alimentazione. Il collaudo eseguito riguarda servizi e mount.
- Attivazione delle schedule, prova periodica mensile di recupero, retention e
  capacità su dati reali. Nessuna pianificazione viene dichiarata già attiva.
- Client Linux ARM64 e dispositivi ulteriori: non collaudati sul loro hardware.

I report con indirizzi, UUID, percorsi effettivi e inventari rimangono nello stato
privato del proprietario, fuori da Git. Nessuna password o chiave privata entra
nel repository pubblico o nei suoi log di test.
