# Installazione da terminale

> Guida della modalità reciproca originaria. Per un server che riceve più sorgenti, usare [HUB.md](HUB.md).

Questa procedura è la stessa per Andrea e Alfonso. Non richiede che l'altro
endpoint sia già installato. Non richiede accesso amministrativo al server del
peer. Ogni proprietario esegue la propria metà.

Dopo la pubblicazione della release `v0.1.0-alpha.1`, sul Pi con i prerequisiti
già presenti si può avviare tutto il wizard con:

```bash
curl -fsSL https://raw.githubusercontent.com/Pagx22/mutual-offsite-backup/v0.1.0-alpha.1/scripts/bootstrap.sh | sudo bash
```

L'input interattivo viene letto da `/dev/tty`; da SSH serve una sessione con TTY.
Il codice viene clonato come root sotto `/opt`. Non vengono aggiornati checkout
di versioni diverse né sovrascritti file del codice modificati localmente.

## Inventario prima di installare

Sul nodo candidato, eseguire il comando da una shell amministrativa Linux:

```bash
sudo python3 scripts/manage.py inventory
```

Raccoglie OS/architettura, RAM, filesystem/UUID/mountpoint, spazio, container,
bind mount e volumi, porte, Tailscale, eventuale Serve e presenza SSH/SFTPGo/Caddy.
Non stampa variabili d'ambiente Docker, password, file `.env` o contenuti dei DB.
L'output contiene identità di rete e percorsi privati: conservarlo fuori da Git.

Ripeterlo sul Pi 5 e sul Pi 2, poi scegliere **un solo nodo** per endpoint. Non
confondere due nodi nella stessa casa con due località offsite. Verificare che i
dischi previsti siano collegati al nodo scelto. L'inventario già presente in altri
progetti può essere storico: non sostituisce questa verifica.

## Dipendenze e codice

Su Debian/DietPi, installare le dipendenze mancanti attraverso i normali pacchetti
del sistema: `python3`, `python3-sqlite3` se separato dalla distribuzione,
`openssh-client`, `openssh-server`, `apache2-utils`, `util-linux`. Docker Engine,
Compose e Tailscale devono già essere installati e autenticati dal proprietario.
L'installer non esegue upgrade dell'OS né sostituisce questi servizi.

Verificare `docker info`, `docker compose version`, `tailscale status`, `lsblk`,
`findmnt`, `htpasswd`. Clonare/copiare il solo repository sotto `/opt`, con file e
antenati di proprietà root e non scrivibili da gruppo/altri: gli script eseguiti
da systemd e `AuthorizedKeysCommand` devono essere protetti da modifiche di utenti
non amministratori. Non registrare unità root che puntano a una home modificabile.

Montare i dischi scelti con il metodo del sistema, usando UUID e mountpoint
persistenti. L'installer non modifica `/etc/fstab`. Non usare partizioni diverse
dello stesso disco per fingere due supporti fisici. Filesystem remoti, exFAT/NTFS
e mapping fisici ambigui vengono rifiutati da questa prima versione.

## Wizard

```bash
sudo ./scripts/install.sh
# Oppure, dopo aver preparato un manifest DB privato:
sudo ./scripts/install.sh --databases /root/backup-databases.json
```

Il wizard richiede nome istanza, directory di stato privata, sorgenti esplicite,
Disco 2 opzionale, Disco 3 opzionale e password della GUI. Per ogni destinazione
mostra il menu numerato e supporta `r` per aggiornare e `s` per saltare. Se un
disco non è montato, fermarsi e montarlo prima; non selezionare una directory
vuota che copra un mount assente. I percorsi devono essere assoluti, senza spazi
o metacaratteri; non sono supportate sorgenti symlink attraverso filesystem diversi.

Su Disco 2 si crea `mutual-offsite-local/`; su Disco 3 si crea
`mutual-offsite-incoming/`. Il resto del contenuto dei dischi viene conservato.
Una directory riservata già non vuota o un symlink con quel nome blocca il setup.
Il Disco 3 è per i backup **ricevuti dal peer**: il proprio offsite risiede sul
server di lui. Vedi [PAIRING.md](PAIRING.md) per associazione e recupero dei dati.

Per il primo giro usare **solo una directory di prova**, con file generati.
Non selezionare `/`, `/var/lib/docker` intero, repository ricevuti o directory
che contengano i mount dei backup. I mount figli sono esclusi da
`--one-file-system`: aggiungerli esplicitamente come sorgenti se servono.

Stato predefinito esterno al codice: `/var/lib/mutual-offsite-backup`. Include
configurazione Backrest, indice operativo interno di Backrest, cache, password,
chiavi, UUID e manifest privato. Non è un nuovo servizio database. L'installer
genera password Restic distinte senza stamparle e una chiave SSH esclusiva.

Al termine controllare lo stato del container e aprire la GUI dal nodo oppure
mediante un normale tunnel SSH del proprietario, inizialmente verso loopback:

```bash
ssh -N -L 9898:127.0.0.1:9898 PROPRIETARIO@NODO
```

Aprire `http://127.0.0.1:9898` sul proprio computer e autenticarsi. Nessuna
credenziale del proprietario viene consegnata al peer. Pubblicazione privata su
Tailscale: [NETWORK.md](NETWORK.md).

## Solo remoto e aggiunta successiva del locale

Nel wizard saltare Disco 2; si può anche saltare Disco 3 finché non si ospita il
peer. La GUI può iniziare senza repository: sarà aggiunto quello remoto quando
il server SFTP autorizzato sarà pronto.

```bash
sudo ./scripts/setup-peer.sh key
```

Mostra **solo la chiave pubblica** da consegnare al peer. Ricevuti da lui utente
SFTP, indirizzo Tailscale, porta e fingerprint verificata con un canale separato:

```bash
sudo python3 scripts/manage.py stop
sudo ./scripts/setup-peer.sh send \
  --host NODO-PEER.TAILNET.ts.net --user UTENTE-SFTP --port 2022 \
  --fingerprint SHA256:FINGERPRINT-VERIFICATA --initialize-empty
sudo python3 scripts/manage.py start
```

I segnaposto vanno sostituiti. `--initialize-empty` è il consenso a inizializzare
il **proprio** percorso vuoto assegnato; non cancella repository esistenti. Se si
importa un repository già creato con le password di questa installazione, ometterlo.
Per repository di una precedente installazione usare prima la procedura recovery;
non generare una nuova password. `--remote-path /PERCORSO-NEL-JAIL` consente di
riutilizzare un SFTPGo/OpenSSH compatibile; default `/repo/repository`.

Per aggiungere Disco 2 dopo:

```bash
sudo python3 scripts/manage.py stop
sudo python3 scripts/manage.py local
sudo python3 scripts/manage.py start
```

Riappare il menu numerato. Per scollegare volontariamente il disco locale:

```bash
sudo python3 scripts/manage.py stop
sudo python3 scripts/manage.py local disable
sudo python3 scripts/manage.py start
```

Il comando conserva repository, password e storico, disattiva i suoi job di
backup/manutenzione e rimuove il bind mount. Il remoto continua indipendente.
Ricollegare lo stesso UUID e usare `local enable` per reinserirlo; poi riabilitare
lo schedule del piano dalla GUI. Disabilitare **solo lo schedule** dalla GUI ferma
i backup ma mantiene il disco configurato, richiesto per accesso e manutenzione.

## Avvio, arresto e modifiche

Usare `manage.py start|stop`, non un `docker compose up` isolato: servono anche
l'overlay dei mount generato privatamente e la validazione UUID. Modificare i
piani dalla GUI a container avviato; modificare configurazioni da CLI solo dopo
`stop`. Non sovrascrivere il file della GUI mentre Backrest è in esecuzione.

L'installazione ripetuta conserva stato e credenziali; uno stato non vuoto senza
`.env` riconosciuto viene rifiutato per evitare sovrascritture. Un errore a metà
della primissima installazione può richiedere revisione dello stato parziale:
non cancellare password o repository per ricominciare alla cieca.
