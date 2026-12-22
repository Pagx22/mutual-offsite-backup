# Associazione degli endpoint e uso del backup

> Guida della modalità reciproca originaria. Per un server che riceve più sorgenti, usare [HUB.md](HUB.md).

## Quale disco contiene cosa

Su ciascun Pi il setup chiede due destinazioni distinte. I file già presenti sui
dischi restano dove sono; si creano soltanto directory riservate al progetto.

| Scelta nel setup | Directory creata sul disco scelto | Contenuto |
| --- | --- | --- |
| Backup locale / Disco 2 | `mutual-offsite-local/repository` | Backup cifrato dei propri dati |
| Backup remoto ricevuto / Disco 3 | `mutual-offsite-incoming/repo/repository` | Backup cifrato dell'altro proprietario |

**Il proprio backup offsite è sul Pi dell'altro**, nel Disco 3 scelto da lui.
Il Disco 3 del proprio Pi serve invece a ospitare i cifrati del peer. Non è
possibile scegliere dal proprio installer quale disco fisico userà il peer.

Il setup mostra UUID, mountpoint e directory prevista prima della conferma.
Rifiuta due partizioni dello stesso disco per ruoli che richiedono dischi distinti.
Non esegue mkfs, wipefs, partizionamenti, cancellazioni o sincronizzazioni mirror.
Se la directory riservata esiste già e contiene qualcosa, il nuovo setup si ferma
senza riutilizzarla: vecchi backup richiedono import/recovery espliciti.
Le normali operazioni future di retention/prune riguardano il repository gestito,
non gli altri file presenti sul disco.

## Come le due macchine si riconoscono

Non c'è un server centrale di associazione e GitHub non riceve credenziali di
backup. Si usano tre verifiche già implementate dal software esistente:

1. **Tailscale:** ciascuno condivide il proprio nodo con l'account dell'altro e
   accetta l'invito ricevuto. La condivisione deve essere reciproca; controllare
   identità degli account e policy. Consente il collegamento privato tra nodi.
2. **SSH/SFTP:** il proprietario ospitante autorizza la chiave pubblica dedicata del
   mittente. Il mittente verifica separatamente la fingerprint della chiave host
   del ricevitore e la memorizza in `known_hosts`. Il possesso della chiave privata
   corrispondente autentica il client nelle connessioni successive.
3. **Restic:** la password del repository viene usata dal mittente per leggere e
   scrivere i propri backup cifrati. Non viene inviata all'amico né inserita nella
   sua configurazione SFTP.

Queste verifiche identificano account, nodi e chiavi autorizzate; non sono un
controllo immutabile del numero di serie del Raspberry. Se una chiave privata
viene copiata da un attaccante va revocata. Se un server viene sostituito, una
host key cambiata blocca la connessione fino alla verifica della nuova fingerprint.

## Procedura pratica, una volta per direzione

Esempio per il backup di Andrea ospitato da Alfonso; ripetere scambiando i ruoli.

1. Andrea e Alfonso installano il progetto sui propri nodi. Possono farlo in
   momenti diversi. Preparano mutual sharing e policy come in `NETWORK.md`.
2. Andrea esegue `sudo ./scripts/setup-peer.sh key` e consegna ad Alfonso **solo
   l'output pubblico**, attraverso un canale concordato. La chiave privata resta
   nel suo stato locale e nel suo kit offline.
3. Alfonso salva la chiave pubblica in un file ed esegue sul proprio Pi:

```bash
sudo ./scripts/setup-peer.sh receive --public-key /root/peer-backup.pub
```

4. Alfonso rivede la policy e riesegue con `--acl-reviewed` per attivare il listener.
   Comunica ad Andrea indirizzo Tailscale, utente SFTP, porta 2022, percorso
   `/repo/repository` nel jail e fingerprint pubblica mostrata dal comando.
5. Andrea verifica la fingerprint separatamente, ferma il solo stack backup e
   configura il repository remoto vuoto assegnato da Alfonso:

```bash
sudo python3 scripts/manage.py stop
sudo ./scripts/setup-peer.sh send \
  --host NODO-PEER.TAILNET.ts.net --user mutual-backup-peer --port 2022 \
  --fingerprint SHA256:FINGERPRINT-VERIFICATA --initialize-empty
sudo python3 scripts/manage.py start
```

6. Andrea apre la propria GUI, esegue un backup manuale di prova e ripristina i file.
   Dopo il confronto dei dati abilita la pianificazione. Alfonso ripete la stessa
   sequenza come mittente per salvare i propri dati da Andrea.

Non scambiarsi le password Restic. Il server che ospita i cifrati non ha bisogno
di usarle nemmeno per rispondere alle connessioni SFTP. Non c'è pairing delle GUI
Backrest: restano amministrazioni separate. La whitelist Tailscale e il jail
limitano il peer al solo servizio e alla sola directory autorizzati.

## Quando serve usare il backup

**File cancellato o versione precedente:** nella propria Backrest scegliere il
repository locale o offsite, aprire uno snapshot della data desiderata e navigare
i file. Scaricare/ripristinare il file in una nuova destinazione e controllarlo
prima di sostituire quello attuale. Uno snapshot precedente può mantenere file
cancellati finché la retention lo conserva.

**Ripristino completo dopo perdita del Pi o del disco originale:** usare una
macchina nuova, il proprio account Tailscale e il kit offline contenente chiave
client e host key verificata. Conserva anche indirizzo, utente, percorso SFTP e password Restic.
Con Restic si elencano gli snapshot e si esegue restore in una directory vuota,
anche senza Backrest o il suo database originale. Il ricevitore deve essere acceso
e accessibile. I passi e i comandi completi sono in `RECOVERY.md`.

I dati Docker e delle applicazioni vengono ricollocati secondo il manifest;
i dump database vengono importati con gli strumenti ufficiali e l'OS si reinstalla.
Non è un'immagine del sistema da rendere avviabile automaticamente.
