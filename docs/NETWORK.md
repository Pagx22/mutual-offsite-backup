# Tailscale, GUI e SFTP

> Guida della modalità reciproca originaria. Per un server che riceve più sorgenti, usare [HUB.md](HUB.md).

## Due Tailnet indipendenti

Usare il Node Sharing per invito del singolo nodo, senza aggiungere l'amico alla
propria Tailnet. Entrambi condividono il proprio endpoint con l'account dell'altro
ed entrambi accettano l'invito. La condivisione reciproca consente connessioni
iniziate in entrambe le direzioni; una sola condivisione lascia la quarantena
unidirezionale. La funzione è disponibile nei piani Tailscale ma resta beta.

I nodi devono appartenere all'utente appropriato e **non essere tagged**: un nodo
con tag non può essere condiviso né accedere mediante questa forma di sharing.
Verificare chi ha accettato gli inviti; il nodo condiviso è visibile a quell'utente,
non automaticamente a tutti gli utenti della Tailnet. Usare il FQDN `.ts.net`
completo, oppure l'IPv4 mostrato effettivamente al destinatario. Non presumere
che l'indirizzo visto dalle due parti sia sempre uguale.

## Politiche da rivedere manualmente

L'installer **non legge né modifica automaticamente la policy amministrativa**.
Le autorizzazioni Tailscale sono additive: aggiungere una regola stretta non
annulla una precedente regola `src: ["*"]` verso tutte le porte.

In ciascuna Tailnet, integrare nel file esistente l'esempio
[config/tailscale-policy.hujson](../config/tailscale-policy.hujson), sostituendo
host e identità. Non sostituire l'intera policy senza analizzare i servizi già
presenti. Conservare una copia privata della policy precedente. Rimuovere o
restringere le regole sovrapposte che consentano al peer altro accesso.

Risultato da ottenere:

| Origine | Destinazione | Permesso |
| --- | --- | --- |
| Proprietario, propri dispositivi | Proprio nodo, TCP 9898 | GUI autenticata |
| Proprietario | Propri servizi amministrativi | Secondo policy già autorizzata |
| Account del peer condiviso | Nodo condiviso, TCP 2022 | Solo SFTP backup |
| Peer | SSH amministrativo, GUI, HTTP/S, SMB, app | Negato |
| Peer | Subnet LAN e altri nodi | Nessuna route/grant |

Lo sharing non trasferisce le subnet route e i tag. Non aggiungere exit node,
subnet router o forwarding come parte di questo progetto. Le altre applicazioni
del nodo potrebbero già avere ingressi pubblici: questo progetto non ne modifica
il funzionamento e non li usa per i backup.

## Ricezione con OpenSSH esistente

SFTPGo può essere riutilizzato se permette chiave dedicata, directory isolata su
Disco 3, niente shell/forwarding, host key verificabile e **listener SFTP privato
dedicato** o una regola per l'utente che limiti la sorgente al peer Tailscale.
Un account su un listener pubblico senza limitazione per quell'utente non soddisfa
il requisito di accesso privato. Non basta che il mittente scelga di usare Tailscale.
Verificare anche la guardia mount del server esistente, prima di riutilizzarlo.
Non vengono modificate configurazioni SFTPGo senza revisione/autorizzazione.

Fallback incluso: un secondo processo della **stessa implementazione OpenSSH**
del sistema, con una configurazione dedicata, una sola porta Tailscale e zero
container aggiuntivi. Non modifica `/etc/ssh/sshd_config` né la porta SSH admin.
Se esiste un listener equivalente già compatibile, usare quello e il solo comando
`send` dell'altro endpoint.

Per preparare il ricevitore, con la chiave **pubblica** del peer disponibile localmente:

```bash
sudo ./scripts/setup-peer.sh receive --public-key /root/peer-backup.pub
```

Se Disco 3 non è ancora configurato, viene proposto il menu dischi. Vengono creati
un utente `mutual-backup-peer` senza shell amministrativa, jail root-owned, directory
scrivibile `/repo`, chiave host dedicata e unità `mutual-backup-sftp.service`.
La porta predefinita è 2022, modificabile con `--port`. Il listener **non parte**
finché non si indica `--acl-reviewed`, dopo aver rivisto la policy:

```bash
sudo ./scripts/setup-peer.sh receive --public-key /root/peer-backup.pub --acl-reviewed
```

La chiave autorizza solo SFTP. Sono disabilitati password, terminale, shell,
port/agent/X11 forwarding, tunnel e RC utente. Il jail non contiene gli altri
dischi. Gli antenati del jail devono essere root-owned e non scrivibili da gruppo
o altri; il setup rifiuta strutture incompatibili senza cambiarne i permessi.
La directory riservata a questo progetto può essere adattata ai permessi del jail.

Il servizio dipende dal mount di Disco 3; inoltre ogni autenticazione pubblica
riesegue verifica UUID e marker. Se il disco manca, non vengono consegnate chiavi
autorizzate al demone. Validare il comportamento PAM/account locked della distro
con una sessione reale: non è ancora stato collaudato sui nodi target.

Condividere solo indirizzo, porta, utente, percorso nel jail e fingerprint pubblica.
Non condividere password Restic o chiavi SSH private. `send` confronta il risultato
di `ssh-keyscan` con la fingerprint fornita separatamente: lo scan da solo non è
considerato una verifica affidabile. I mismatch bloccano la configurazione.

## GUI privata

Dopo aver verificato i test della policy:

```bash
sudo python3 scripts/manage.py stop
sudo python3 scripts/manage.py publish-gui --acl-reviewed
```

Il comando mantiene l'autenticazione e pubblica il container soltanto sull'IPv4
Tailscale del nodo. Nessun bind wildcard, Caddy, Funnel o port forwarding router.
Da smartphone, tablet e computer del proprietario serve Tailscale attivo.
L'URL HTTP viaggia nel tunnel cifrato Tailscale. Le porte TCP pubblicate da Docker
non vanno protette confidando solo in UFW: devono essere limitate da bind e policy.

Dal peer verificare realmente: SFTP funziona; GUI, SSH admin e gli altri servizi
sono irraggiungibili; `ssh -p 2022 ... id` non dà una shell; SFTP non può leggere
file host esterni al jail. Un `cd ..` o `ls /` all'interno di un chroot può riuscire
ma deve restare nel suo filesystem isolato. Non serve proibire ogni `..` testuale.
