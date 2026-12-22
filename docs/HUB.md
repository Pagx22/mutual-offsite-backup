# Hub Linux e sorgenti native

Questa guida riguarda la modalità 0.2.0-alpha.2. La modalità reciproca di
`manage.py` è separata: non installarla insieme all'hub senza progettare prima
porte, directory e responsabilità di manutenzione.

## Prima di installare

Inventaria Linux, dischi e sorgenti reali. Un precedente errore USB o filesystem
rimontato read-only richiede diagnosi; SMART PASSED non dimostra l'integrità dei
file. Non eseguire fsck su filesystem montati. La riparazione offline e il riavvio
della macchina sorgente richiedono una finestra esplicita.

Il server richiede Docker/Compose, Tailscale, OpenSSH, Python 3.11+, Git, curl e
`htpasswd` (`apache2-utils` su Debian/Ubuntu). I client richiedono Python, curl,
OpenSSH client e htpasswd. Il codice di un servizio root deve essere root-owned
e non scrivibile da altri utenti. Nessuno script cambia ACL, DNS o grants Tailscale.

Prepara e monta separatamente il disco dedicato. L'installer non lo formatta.
Un'eventuale entry fstab deve usare UUID, `nofail` e timeout dispositivo limitato,
per consentire il boot senza disco. Verifica fisicamente che non sia l'unità OS.
L'hub non parte se UUID/marker/filesystem non corrispondono; il solo mountpoint
vuoto non è una destinazione valida. Non usare filesystem exFAT per questo hub.

## Server

```bash
sudo git clone --branch v0.2.0-alpha.2 https://github.com/Pagx22/mutual-offsite-backup.git /opt/mutual-offsite-backup
cd /opt/mutual-offsite-backup
sudo python3 scripts/hub.py install
```

In alternativa, dopo aver verificato il mount e la directory nuova:

```bash
sudo python3 scripts/hub.py install --mount /mnt/mutual-backup --folder mutual-backup-hub --username admin --generate-password --yes
```

La variante esplicita evita di stampare la password: è in
`/var/lib/mutual-backup-hub/secrets/gui.password`, leggibile solo da root.
La GUI autenticata ascolta su loopback e Tailscale, porta 9898; il ricevitore
SFTP su Tailscale, porta 2022. Nessun bind pubblico o all'interfaccia LAN.
Le password SFTP sono disabilitate; non sono password di login GUI.

Stato privato root-owned 0700: `/var/lib/mutual-backup-hub`.
LaCie/disco scelto: solo `<mount>/<cartella>/<sorgente>/repository` ospita i dati.
Ogni cartella/repository viene creata esclusivamente nuova. Non vengono adottati,
svuotati o riformattati dati già presenti. Un'installazione interrotta richiede
recupero esplicito, non rigenerazione delle password.

Il demone SSH amministrativo resta invariato. Il servizio OpenSSH aggiuntivo ha
config dedicata, host key propria, `internal-sftp`, chroot per account e bind
privati ai singoli repository. Shell, password, forwarding, TTY, symlink e
hardlink SFTP sono vietati. Le chiavi sono autorizzate solo con disco verificato.

systemd lega lo stack al mount. Il container ricontrolla mount ID, device e
marker a ogni comando Restic; UUID e filesystem sono verificati prima dell'avvio.
Linux può riutilizzare un mount ID: la combinazione con device, marker e UUID è
necessaria. Un inibitore impedisce sospensione/idle mentre lo stack è attivo;
si interrompe fermando lo stack, senza mascherare i target globali di sistema.
Non sono stati verificati con un riavvio fisico firmware, autoaccensione o coperchio.

## Registrare ciascuna sorgente

Esegui sul dispositivo sorgente (su Linux aggiungi sudo ai comandi client):

```bash
python3 scripts/client.py key
python3 scripts/download-backrest.py --output /tmp/backrest-native-NEW
```

Il downloader usa asset e SHA-256 fissati di Backrest v1.15.1. `client.py key`
conserva una chiave esistente e stampa solo il percorso della chiave pubblica.
Trasferisci il file `.pub` al server mediante il suo SSH amministrativo già
verificato; mai la chiave privata nella registrazione ordinaria.

Con i client inattivi, sul server:

```bash
cd /opt/mutual-offsite-backup
sudo python3 scripts/hub.py stop
sudo python3 scripts/hub.py add-client --name source-name --public-key /tmp/source-name.pub
sudo python3 scripts/hub.py export-client --name source-name --output /tmp/source-name-pairing-NEW.json
sudo python3 scripts/hub.py start
```

Il bundle 0600 contiene password Restic e host key SFTP, non la chiave privata
del client. Trasferiscilo via SSH autenticato al proprietario della sorgente.
Esso deve corrispondere alla chiave pubblica già registrata. Non stamparlo e non
pubblicarlo. Dopo avere conservato il kit di recupero, elimina le copie di
trasferimento temporanee; non eliminare la credenziale corrente.

Sul client, con il bundle in un file privato 0600:

```bash
python3 scripts/client.py configure --bundle /private/path/pairing.json --binary /tmp/backrest-native-NEW/backrest
python3 scripts/client.py install-deps
python3 scripts/client.py start
```

Restic 0.20.0 è installato dal verificatore upstream di Backrest. macOS usa un
LaunchAgent dell'utente; Linux un servizio systemd root con limiti CPU/RAM. La
GUI client è autenticata su `http://127.0.0.1:9899`, utente `admin`. Password:
`<stato-client>/secrets/gui.password`. Stato macOS:
`~/Library/Application Support/mutual-backup-client`; Linux:
`/var/lib/mutual-backup-client`. Nessun Docker Desktop e nessuna modifica al
comportamento di sospensione del Mac sorgente.

## Selezione dalla GUI e database

Apri la GUI locale, modifica il piano `source-name-data` e scegli cartelle ed
esclusioni. Non serve la CLI per normali cartelle. La selezione iniziale contiene
solo fixture. Anche le modifiche della GUI passano per le guardie prima del
backup: UUID sorgente fissato, niente intero OS e niente inclusione ricorsiva di
stato, cache, password o chiavi del deployment.

Esclusioni iniziali: node_modules, .cache, Caches, __pycache__, .venv, venv,
DerivedData, .next, .Trash e .DS_Store. Non si presume che directory personali,
foto, librerie applicative o grandi dataset siano stati scelti. I file iCloud
non scaricati e le librerie aperte richiedono una verifica dedicata. Per directory
protette macOS potrebbe richiedere Full Disk Access al servizio/binari responsabili;
non viene modificata automaticamente la privacy del sistema.

Il backup ordinario non analizza o blocca i file perché sono database: salva i file
leggibili delle cartelle selezionate, SQLite compresi, con le esclusioni scelte dal
proprietario. Non genera dump e non esclude database automaticamente.

Gli export consistenti sono opzionali, per un ripristino applicativo affidabile
di database attivi. Per configurarli esplicitamente, fermare il client:

```bash
python3 scripts/client.py stop
python3 scripts/client.py sources --databases /private/path/jobs.json --exclude /absolute/source/cache /absolute/source
python3 scripts/client.py start
```

Il formato jobs usa `name`, `type: sqlite`, `path`, oppure su Linux Docker
`name`, `type: postgres`, `container`, `user`, `database`. Sono supportati SQLite
Online Backup API e pg_dump custom-format verificato con pg_restore --list.
Solo per gli export dichiarati, i file raw e WAL corrispondenti vengono esclusi e
sostituiti dai dump prodotti atomicamente prima del backup. Se un export dichiarato
fallisce, il piano segnala il problema. Gli altri file continuano a essere normali
sorgenti, senza classificazioni implicite in base a nome o immagine Docker.
La coerenza applicativa di MySQL/MariaDB, Redis, Mongo e altri servizi richiede
procedure appropriate; il backup di file non viene presentato come un loro dump.

## Multihost privato

Dopo il primo avvio ogni istanza genera la propria identità upstream. Esporta
solo le identità pubbliche e scambiale attraverso l'SSH amministrativo fidato:

```bash
python3 scripts/client.py public-identity --output /private/path/client-public.json
sudo python3 scripts/hub.py public-identity --output /tmp/hub-public-NEW.json
```

Ferma l'hub, esegui `hub.py trust-client --identity FILE`, riavvialo. Ferma il
client, esegui `client.py trust-server --identity FILE`, riavvialo. Variazioni di
identità vengono respinte senza sostituire la fiducia. Il client concede lettura
delle proprie operazioni e configurazioni con scope al solo repo/piano locale.
Il server non espone configurazioni o repository ai client. Non si concede
`RECEIVE_SHARED_REPOS`: gli URI locali del server non raggiungono le sorgenti.
La GUI del server mostra stato e configurazione remota; le cartelle si modificano
nella GUI locale del client. Lo stream h2c passa solo dentro Tailscale e usa anche
l'autenticazione/trasporto cifrato di Multihost upstream.

## Collaudo e pianificazione

Prima i dati temporanei, poi sorgenti reali confermate:

```bash
python3 tests/push-integration.py --report /private/path/source-validation.json
python3 scripts/client.py backup
python3 scripts/client.py status
```

`tests/sftp-isolation.py` verifica due identità dal computer del proprietario;
questo NON equivale a un backup eseguito dalla seconda macchina. La prova opzionale
`sudo python3 tests/hub-storage-integration.py --clients-idle` arresta solo questo
stack e smonta normalmente il suo disco dedicato: client e altri utenti del
mount devono essere inattivi. La simulazione disco pieno usa una tmpfs da 4 MiB,
non riempie il disco vero. Non vengono scollegati cavi o interrotti altri servizi.

Proposta da attivare nella GUI solo dopo test e restore di entrambe le sorgenti:
backup ogni 3 ore, sfalsati fra i client; check strutturale settimanale per repo
in giorni diversi; prima settimana del mese `restic-guard.sh` aggiunge read-data;
prova mensile di recupero con il kit offline. Retention configurata nei piani:
30 giornalieri, 12 settimanali, 12 mensili e 3 annuali. Non attivare manutenzioni
duplicate su server e client. I lock Restic coordinano accessi allo stesso repo;
misura durata/capacità prima di fissare finestre di manutenzione.
Le schedule rimangono inizialmente disabilitate. La prova mensile di ripristino
è per ora una procedura da eseguire, non un'automazione già verificata.

## Aggiornamento, arresto, disattivazione

Da un checkout pulito indipendente, con i backup inattivi: verifica e seleziona
esplicitamente la nuova release, senza reset o pull forzati. Non spostare vecchi tag.

```bash
sudo python3 scripts/hub.py stop
sudo git fetch origin --tags
sudo git checkout v0.2.0-alpha.2
sudo python3 scripts/hub.py update
```

Per i client, dopo avere aggiornato il checkout e scaricato un binario verificato:

```bash
python3 scripts/client.py stop
python3 scripts/client.py update --binary /tmp/backrest-native-NEW/backrest
python3 scripts/client.py start
```

Non eseguire update dal codice runtime copiato in `<stato>/code`: usa il checkout
pubblico aggiornato. `hub.py uninstall` e `client.py uninstall` fermano/disabilitano
l'avvio automatico; conservano repository, password, chiavi e stato. Non rimuovono
il disco o cancellano dati. Disabilitare il ricevitore rende indisponibile SFTP
finché non viene riattivato.

## Kit di recupero

```bash
python3 scripts/client.py export-recovery --output /private/NEW-offline-kit
```

La directory nuova 0700 contiene password 0600, chiave SSH dedicata, known_hosts,
endpoint e wrapper standalone. Python standard library, OpenSSH, Restic e un
accesso Tailscale autorizzato sono sufficienti; il config originale Backrest non serve.
Copia il kit su supporto scollegato, preferibilmente cifrato, e verifica la copia.

```bash
/path/to/kit/restic-recovery.sh snapshots
/path/to/kit/restic-recovery.sh restore latest --target /absolute/NEW-restore-directory
/path/to/kit/restic-recovery.sh check --read-data
```

Il wrapper fissa host key, chiave e password-file; non espone password in argv.
Verifica un cambio di host key dalla console del server prima di aggiornare la
fiducia. La password Restic perduta non è recuperabile dal repository cifrato.

## Avanzamento live

Aprire la GUI del client, selezionare il piano e aprire i dettagli dell'operazione
di backup in corso. La Dashboard mostra percentuale e byte elaborati/totali;
i dettagli mostrano anche file elaborati e file corrente. View logs mostra gli
errori reali. Durante la scansione il totale può ancora cambiare. I byte elaborati
non sono tutti byte trasferiti: Restic deduplica e comprime prima di aggiungere
dati al repository. Il riepilogo finale distingue file nuovi, modificati, invariati
e dati effettivamente aggiunti al repository. La CLI backup attende il completamento
senza un timeout fisso di 60 secondi.
