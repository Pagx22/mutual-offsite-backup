# Decisioni operative e limiti

> Guida della modalità reciproca originaria. Per un server che riceve più sorgenti, usare [HUB.md](HUB.md).

## Versioni e strategia

Immagine upstream fissata a `ghcr.io/garethgeorge/backrest:v1.15.1`, con Restic
`0.20.0` incluso. La definizione di release upstream dichiara Linux amd64, ARM64,
ARMv6, ARMv7 e 386. Verificare anche il manifest del registro sul target prima
della produzione: non è stato possibile scaricare e avviare l'immagine in questa
sessione. Un tag esplicito controlla la versione; per la riproducibilità dei byte
registrare e fissare anche il digest verificato dopo il pull. Non inventare digest.

| Strategia | Beneficio | Costo / decisione |
| --- | --- | --- |
| A: piani locale e SFTP indipendenti | Pianificazione, retention, snapshot e log tutti nativi nella GUI; locale opzionale | Due scansioni metadata e possibile rilettura dei file cambiati; **default adottato** |
| B: locale + `restic copy` | Non rilegge gli originali durante la replica; copia snapshot già consistenti | Locale obbligatorio per replica; in questa versione Backrest non ha un job copy nativo con schedule/retention della replica nella GUI |

Un hook `SNAPSHOT_SUCCESS` può lanciare `restic copy`, ma non offre da solo un job
indipendente ogni 12 ore, con coordinamento di manutenzione e gestione delle code.
Aggiungere timer/stato di replica personalizzati ridurrebbe la semplicità e la
gestibilità richiesta dalla GUI. Inoltre la modalità solo remoto è un requisito
esplicito. Per questo la prima versione usa A, mantenendo B come evoluzione dopo
un collaudo dedicato; non dichiara supporto produttivo alla replica.

Nel test Restic è comunque prevista la verifica nativa di `copy`: repository
destinazione con password indipendente e inizializzazione
`init --from-repo ... --from-password-file ... --copy-chunker-params`. I parametri
di chunking compatibili evitano la perdita di deduplicazione nelle copie; non sono
modificabili dopo l'init. La copia legge il repository sorgente e ricifra i dati
per la destinazione. Gli snapshot già copiati vengono saltati. Non usare rsync
dei file interni mentre il repository viene modificato.

## Incrementalità e contenuti spostati

Restic conserva snapshot logici completi, memorizzando i chunk nuovi. Metadata
dei file invariati possono evitare la rilettura; ciascun repository ha però il
proprio storico e indice. Una modifica parziale di un file grande non richiede
normalmente di memorizzare nuovamente tutti i suoi byte. Contenuto identico in
percorsi diversi viene deduplicato nel medesimo repository: spostamenti/rinomine
possono comunque comportare scansione, lettura e nuovi metadata, quindi non sono
necessariamente gratuiti in CPU/I/O. File già compressi o cifrati possono ridurre
molto il beneficio di compressione o piccole modifiche.

## Schedule iniziali

I piani vengono creati **disabilitati** per il collaudo iniziale. Dopo un backup
manuale e un restore corretto, impostare dalla GUI:

| Operazione | Impostazione iniziale, orario del nodo |
| --- | --- |
| Backup locale opzionale | `0 */3 * * *` |
| Backup SFTP | `30 1,13 * * *` |
| Check locale strutturale | Domenica alle 04:00 |
| Check remoto strutturale | Lunedì alle 04:00 |
| Lettura integrale dei dati | Primo check settimanale che cade nei giorni 1–7 del mese |
| Ripristino selettivo del canary | Dopo il check riuscito nei giorni 1–7 |
| Prune locale | Martedì alle 05:00 |
| Prune remoto | Mercoledì alle 06:00 |

La GUI mantiene gli schedule originali. Il wrapper aggiunge `--read-data` ai check
nella prima settimana, salvo opzioni esplicite `--read-data*` scelte in GUI. In
quest'ultimo caso prevalgono le opzioni GUI. Un check manuale nella prima settimana
può quindi essere approfondito. Per disabilitare il test canary rimuovere il suo
hook dalla GUI; per cambiarne la finestra mensile serve cambiare lo script.
Il test canary verifica un piccolo ripristino byte per byte, non tutte le foto.
Prevedere anche un restore rappresentativo dei dati e dei database ogni mese.

Retention per ciascun piano: 30 giornalieri, 12 settimanali, 12 mensili e 3 annuali.
Sono bucket temporali Restic, non 57 copie fisiche complete né un limite di spazio
garantito. I due repository hanno storico indipendente e non hanno per forza gli
stessi snapshot o ID. Le cancellazioni delle sorgenti non rimuovono subito le
versioni precedenti; retention e prune ne controllano la durata.

Backrest coordina le proprie operazioni per repository e Restic mantiene i lock.
Non si disabilitano lock e non si esegue unlock automatico. I due piani possono
comunque sovrapporsi se un lavoro dura molte ore: sfalsare schedule, ridurre
frequenza o limitare banda nella GUI dopo misure reali. Il primo caricamento può
durare giorni. La banda del mittente, lo spazio e la RAM del ricevitore sono
limiti da misurare, non deducibili dall'architettura.

Il container parte con limite 768 MiB RAM e due CPU. Sono valori prudenti di
partenza per un Pi 5, **non validati per un dataset di grandi dimensioni o il Pi 2**.
Un indice molto grande o prune può richiedere più memoria e fallire con OOM.
Il Pi 2 può eventualmente ospitare solo SFTP; non decidere il nodo senza inventario
e prove di carico. Il progetto non installa componenti sul peer automaticamente.

## Mount e monitoraggio

L'identità persistente è UUID più inventario delle unità fisiche. All'avvio il
controller verifica gli UUID e registra mount ID e major/minor del kernel host.
Il container legge solo `/proc/1/mountinfo` dell'host, senza `/proc` completo né
Docker socket. Ogni comando Restic sul locale ricontrolla mount e marker; ogni
backup ricontrolla i mount sorgente. Un mount sostituito richiede arresto e
ricreazione del container dopo verifica UUID. Un bind Docker rimasto agganciato
al vecchio mount non passa il controllo sull'host.

I bind non creano directory host automaticamente; il root filesystem del
container è read-only. Il Disco 3 ricevuto non è montato in Backrest. Per usare
il solo remoto dopo aver già configurato Disco 2, eseguire `local disable` prima
di scollegarlo. La disabilitazione conserva i backup.

```bash
sudo ./scripts/healthcheck.sh
sudo journalctl -u mutual-offsite-backup -u mutual-backup-sftp -u mutual-backup-dumps
```

L'healthcheck host controlla mount, UUID, marker, spazio e freshness dei dump; segnala
meno del 10% o meno di 1 GiB libero. La GUI mostra esiti/snapshot e consente hook
di notifica upstream. Nessun servizio cloud o invio di notifiche viene configurato
automaticamente. Docker controlla ogni minuto mount, spazio disponibile e readiness
attraverso il probe del container, segnalando `unhealthy` in caso di errore.
L'healthcheck su richiesta **non è un sistema di allerta remoto
sempre attivo**; integrare opzionalmente il monitoraggio locale già presente.

## Protezione e disponibilità

La password Restic resta al mittente. Il server che conserva i cifrati vede
dimensioni, tempi e attività, ma non riceve la password. Perdere password e tutte
le copie delle chiavi significa perdere la possibilità di recupero.

SFTP con normali permessi Restic permette al client di creare e cancellare file.
Un mittente compromesso può eliminare il **proprio** repository remoto. Il jail
protegge il server, non fornisce immutabilità. Non vietare DELETE/rename a caso:
lock, forget e prune ne hanno bisogno.

Se Disco 3 è Btrfs, il proprietario ospitante può creare snapshot **read-only** del
sottovolume ricevuto, fuori dal jail e amministrabili solo da lui. XFS/ext4 non
forniscono da soli questo tipo di snapshot: possono servire LVM/storage già
predisposti. Il progetto non converte filesystem, non crea sottovolumi su dati
esistenti e non inventa immutabilità con permessi incompatibili. Snapshot locali
al server ospitante non proteggono da perdita fisica di quel disco o root remoto
compromesso; occorre una retention e un budget di spazio distinti.

## Update, rollback e disinstallazione

```bash
sudo python3 scripts/manage.py stop
sudo ./scripts/update.sh
```

Il comando conserva copia privata di config/data Backrest prima della ricreazione,
fa pull della versione **esplicitamente fissata** nel Compose e attende readiness.
Non esegue `git pull`, non passa a `latest`, non elimina cache/dati/backup.
Per cambiare versione, revisionare il nuovo tag, note upstream e compatibilità,
aggiornare il Compose e collaudare prima con repository temporanei. Non tornare
a un binario precedente usando dati Backrest già migrati: a stack fermo ripristinare
anche la copia pre-update di config e indice, conservando lo stato attuale.

Per disinstallare: arrestare solo questo stack, disabilitare le unità
`mutual-offsite-backup`, `mutual-backup-dumps.timer` e `mutual-backup-sftp` se
create da questo progetto; rimuovere le sole unità e il codice dopo aver conservato
credenziali e manifest. Non usare `down -v`, non rimuovere directory sui dischi,
non cancellare lo stato né l'account SFTP se contiene ancora backup da recuperare.
Revocare gli inviti Tailscale non più necessari dalla console del proprietario.

## Distribuzione pubblica

Tenere questo repository indipendente dal progetto contenitore, la cui cronologia
non è stata revisionata per pubblicazione. Prima del futuro push pubblico:

```bash
git status --short --ignored
git ls-files
python3 scripts/audit-publication.py
```

Lo scanner incluso controlla file versionati, index, messaggi di commit e blob di
tutti i commit raggiungibili. È euristico: aggiungere una scansione con un tool
affermato come Gitleaks e revisione della lista file/cronologia. Non mostrare i
valori trovati nei log. Configurazioni di runtime, inventari reali, chiavi, `.env`,
password e indirizzi privati non devono essere aggiunti con `git add -f`.
La versione `0.1.0-alpha.1` è autorizzata alla distribuzione per il collaudo, con
limiti espliciti. La pipeline GitHub verifica test offline, Compose, audit Git e
Restic reale su dati temporanei prima di creare il tag e la prerelease. Non muove
tag già pubblicati. Solo il job di pubblicazione su `main` ha permesso di scrittura;
i test delle pull request usano permessi di lettura. Non sono richiesti segreti
aggiunti dall'utente: usa il token effimero standard di GitHub Actions.
Il progetto di messaggistica rimane completamente separato.
