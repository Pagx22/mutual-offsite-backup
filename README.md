# mutual-offsite-backup

**0.2.0-alpha.2 — Backrest + Restic, sperimentale.**

Un server Linux riceve i backup **push** di più dispositivi tramite **SFTP su
Tailscale**, su un disco dedicato. Ogni sorgente ha repository cifrato, password,
chiave SSH e account SFTP distinti. Backrest upstream è l'unica GUI: nessun
backend applicativo, nessuna copia completa intermedia sull'SSD del ricevitore.
Configurazioni, cache e log restano sull'SSD; i repository sul disco di backup.

```mermaid
flowchart LR
  M["macOS · Backrest e Restic nativi"] -->|"SFTP · Tailscale"| H["Linux · OpenSSH · disco dedicato"]
  P["Linux ARM64 · Backrest e Restic nativi"] -->|"SFTP · Tailscale"| H
  M -. "stato e configurazione Multihost" .-> G["Backrest upstream sul server"]
  P -. "stato e configurazione Multihost" .-> G
  H --- G
```

**Collaudato:** macOS ARM64 → SFTP → Linux amd64, backup e ripristino con SHA-256,
metadati, deduplicazione e ripresa; isolamento di due account SFTP; disco assente,
mount sostituito e disco pieno simulato su una fixture limitata. **Non ancora
collaudato:** backup dal secondo dispositivo Linux ARM64, verifica del suo
filesystem dopo un incidente USB e ripristino dei suoi servizi reali. Nessuna
schedule è attiva e non viene dichiarata completa la protezione dei dati reali.
Risultati e limiti: [docs/TESTS.md](docs/TESTS.md).

[Release](https://github.com/Pagx22/mutual-offsite-backup/releases/tag/v0.2.0-alpha.2)
· [CI](https://github.com/Pagx22/mutual-offsite-backup/actions/workflows/alpha.yml)
· [Guida hub e client](docs/HUB.md)

## Installazione hub

Richiede Linux/systemd, Docker Engine e Compose v2+, Tailscale autenticato,
OpenSSH, Python 3.11+, curl, Git e `htpasswd`. Il disco deve essere **già montato**
come ext4, XFS o Btrfs, con UUID e unità fisica diversi dall'OS. Gli script non
formattano, partizionano, riparano filesystem né cambiano policy Tailscale.

```bash
sudo git clone --branch v0.2.0-alpha.2 https://github.com/Pagx22/mutual-offsite-backup.git /opt/mutual-offsite-backup
cd /opt/mutual-offsite-backup
sudo python3 scripts/hub.py install
```

Seleziona il filesystem montato e una **nuova** directory riservata. Per un setup
esplicito con password GUI generata e salvata privatamente, vedere la guida.
L'SSH amministrativo resta invariato; il ricevitore riusa OpenSSH con un demone
separato e configurazione dedicata, sulla sola interfaccia Tailscale.

La GUI è autenticata su loopback e sull'IP Tailscale del server, porta 9898.
SFTP usa di default la porta 2022. Nessun bind pubblico o LAN. Gli account SFTP
non hanno credenziali GUI, shell o forwarding e non possono creare link.

## Client nativi e cartelle dalla GUI

Su ogni sorgente si installano Backrest **v1.15.1** e Restic **0.20.0**, senza
Docker Desktop su macOS. Il download nativo verifica il digest della release;
Restic è installato e verificato dal meccanismo upstream di Backrest.

```bash
python3 scripts/client.py key
python3 scripts/download-backrest.py --output /tmp/backrest-native-NEW
```

La registrazione della chiave pubblica sul server e il bundle privato di pairing
sono descritti in [docs/HUB.md](docs/HUB.md). I client partono con una fixture,
GUI locale su `127.0.0.1:9899` e pianificazioni disabilitate. Su Linux i comandi
client richiedono `sudo`; su macOS si usa l'utente proprietario dei dati.

Le **cartelle e le esclusioni ordinarie si scelgono nella GUI upstream del
client**, modificando il piano `<sorgente>-data`. I controlli prima del backup
valgono anche per le scelte fatte dalla GUI. Lo stato del deployment non può
entrare ricorsivamente nel backup. Il backup ordinario include anche file SQLite
e altri database, senza blocchi basati sul nome o export automatici. Per garantire
il ripristino applicativo di database in uso si possono configurare export consistenti
espliciti: la sola copia di file aperti non ne garantisce la coerenza.

Multihost sincronizza operazioni e configurazioni verso il server con identità
fissate. I repository non sono condivisi automaticamente: il server usa URI
locali, ogni client il proprio URI SFTP. Il server può monitorare le configurazioni;
le scelte delle cartelle restano modificabili nella GUI locale autenticata.

## Operazioni e recupero

```bash
sudo python3 scripts/hub.py status
sudo python3 scripts/hub.py stop
sudo python3 scripts/hub.py start
```

Arresto, aggiornamento e disattivazione preservano i repository. La presenza
della directory di mount non basta: UUID, mount, device e marker vengono
verificati prima dell'uso. Il server inibisce la sospensione solo mentre il suo
stack è attivo, senza mascherare globalmente i target di sistema.

Esporta un **kit privato di recupero per ogni sorgente**, con password Restic,
chiave SSH dedicata, host key e programma Restic indipendente da Backrest. La
copia sullo stesso SSD non è una copia offline: trasferiscila su un supporto
scollegato, preferibilmente cifrato. Non mettere segreti in Git.

La modalità reciproca originaria rimane disponibile per chi la richiede:
[setup endpoint](docs/SETUP.md), [pairing](docs/PAIRING.md), [dati](docs/DATA.md),
[rete](docs/NETWORK.md), [recovery](docs/RECOVERY.md), [design](docs/DESIGN.md).
Non è necessario installarla per usare il nuovo hub. Endpoint di altri
proprietari e ulteriori dischi non vengono creati automaticamente.
