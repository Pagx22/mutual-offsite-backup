# mutual-offsite-backup

**Versione 0.1.0-alpha.1 — alpha sperimentale, da collaudare sul proprio hardware.**

Deployment simmetrico di **Backrest + Restic**, con backup locale opzionale e
backup remoto via **SFTP su Tailscale**. Una sola GUI originale e un solo container
aggiuntivo per endpoint. Ogni proprietario gestisce account, configurazione,
password e pianificazione autonomamente.

**Stato: alpha pubblicata, verificata offline e con Restic reale in CI Linux;
non ancora collaudata sui Raspberry o sul collegamento SFTP fra i due nodi.**
L'accesso di rete al laboratorio non era disponibile durante la preparazione.
Le prove effettivamente svolte e quelle mancanti sono in [docs/TESTS.md](docs/TESTS.md).
Questo repository non certifica ancora backup di dati personali in produzione.

[Release 0.1.0-alpha.1](https://github.com/Pagx22/mutual-offsite-backup/releases/tag/v0.1.0-alpha.1)
· [Pipeline di validazione riuscita](https://github.com/Pagx22/mutual-offsite-backup/actions/runs/51126250622)

| Supporto | Contenuto | Necessario per iniziare |
| --- | --- | --- |
| Disco 1 | OS, Docker e dati originali | Sì |
| Disco 2 | Repository Restic locale, cifrato | **No: attivabile dopo** |
| Disco 3 | Repository cifrato ricevuto dall'altro proprietario | Solo per ospitare il peer |

Il setup da terminale elenca filesystem e dischi reali, con dimensione, UUID e
mountpoint. Scegli per numero, `r` aggiorna dopo aver collegato un disco, `s` salta
la destinazione. Non formatta, non partiziona e non monta automaticamente i dischi.
Su ciascun disco crea solo la propria cartella; una cartella riservata già non
vuota blocca una nuova installazione, senza modificarne il contenuto.
Puoi iniziare in **modalità solo remoto**, senza acquistare o collegare Disco 2.
La configurazione finale completa fornisce tre copie su tre dischi e due località;
in modalità solo remoto le copie sono due.

```mermaid
flowchart TB
  subgraph A["Endpoint A"]
    A1["Originali · Disco 1"] --> A2["Locale opzionale · Disco 2"]
    A3["Cifrati di B · Disco 3"]
  end
  subgraph B["Endpoint B"]
    B1["Originali · Disco 1"] --> B2["Locale opzionale · Disco 2"]
    B3["Cifrati di A · Disco 3"]
  end
  A1 -->|"SFTP · Tailscale"| B3
  B1 -->|"SFTP · Tailscale"| A3
```

Si usano inizialmente **due piani Backrest indipendenti**: uno per locale, uno
per remoto, ciascuno disabilitabile. Restic gestisce incrementalità, chunking,
deduplicazione, compressione, cifratura e ripristino. Nessuna sincronizzazione
dei file interni del repository. La valutazione di `restic copy` è in
[docs/DESIGN.md](docs/DESIGN.md).

Richiede Linux con systemd, Docker Engine e Compose v2+, Tailscale, OpenSSH,
Python 3.11+ con SQLite e `htpasswd`. Sono ammessi ext4, XFS e Btrfs identificabili
tramite UUID; dischi distinti sono verificati anche risalendo alle unità fisiche.
Il Raspberry Pi 5 ARM64 è il candidato primario; Pi 2 ARMv7 è supportato upstream
ma va valutato con carico e RAM reali. Nessun deployment Docker Desktop/macOS.

Percorso consigliato sul nodo, con codice root-owned: `/opt/mutual-offsite-backup`.
Leggere la guida prima di avviare l'installer:

```bash
sudo python3 scripts/manage.py inventory
sudo ./scripts/install.sh
```

Installazione da GitHub sul Pi, con dipendenze già presenti e Tailscale autenticato:

```bash
curl -fsSL https://raw.githubusercontent.com/Pagx22/mutual-offsite-backup/v0.1.0-alpha.1/scripts/bootstrap.sh | sudo bash
```

Il bootstrap scarica la release in `/opt/mutual-offsite-backup` e apre il wizard
dal terminale. Richiede `git`, `curl` e i prerequisiti descritti in `docs/SETUP.md`;
non installa né aggiorna automaticamente Docker, Tailscale o servizi esistenti.
Per leggere lo script prima di eseguirlo, scaricarlo in un file locale e ispezionarlo.
La release deve essere stata effettivamente pubblicata con il tag indicato.

La GUI parte autenticata e vincolata a loopback. I piani partono senza schedule,
per consentire test manuali su dati temporanei. Non vengono modificati Caddy,
regole Tailscale, SSH amministrativo o container applicativi esistenti.

Guide:

- [Setup identico per entrambi, selezione dischi e modalità solo remoto](docs/SETUP.md)
- [Associazione delle due macchine e come usare il backup](docs/PAIRING.md)
- [Tailscale, SFTP, isolamento e GUI privata](docs/NETWORK.md)
- [Dati Docker, PostgreSQL, SQLite e Immich](docs/DATA.md)
- [Disaster recovery senza configurazione Backrest](docs/RECOVERY.md)
- [Architettura, retention, aggiornamenti e limiti](docs/DESIGN.md)
- [Report e piano di collaudo](docs/TESTS.md)
- [Fonti upstream verificate](docs/SOURCES.md)

Questo repository contiene solo deployment e documentazione generici. Lo stato
privato, i segreti e l'inventario reale restano fuori da Git. L'alpha può essere
distribuita per il collaudo, mantenendo espliciti i test hardware ancora mancanti.
Non pubblicare il progetto contenitore o lo stato privato.
