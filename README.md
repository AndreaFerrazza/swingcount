<img src="icon.png" width="128" align="right" alt="Swing Count">

# Swing Count

Conta il tempo della musica che suona sul Mac per allenarsi nel ballo swing:
**1 · 2**, **6 tempi** (Lindy) oppure **8 tempi** (Swing out), con il nome del passo
(rock step, triple step…). In più suona una **base di batteria swing** a tempo, mixata sopra
Apple Music: la musica non si ferma mai, l'app la ascolta soltanto. Funziona da **60 a 340 BPM**.

## 1. Installazione (una volta sola)

1. Apri il Terminale nella cartella `swingcount` e lancia:
   ```
   ./installa.sh
   ```
   Lo script installa Python 3.12, Tk, ffmpeg, BlackHole e le librerie, tra cui BeatNet,
   l'intelligenza artificiale che riconosce i battiti. Ci vogliono alcuni minuti.
   Se mancano, ti chiede prima di installare i Command Line Tools (`xcode-select --install`) e
   [Homebrew](https://brew.sh).
2. **Fai arrivare l'audio a BlackHole senza perderlo dalle casse.** Apri *Configurazione MIDI Audio*,
   premi **+**, scegli *Crea dispositivo a uscita multipla* e spunta **Altoparlanti** e
   **BlackHole 2ch**. Poi in *Impostazioni › Suono › Uscita* scegli questo dispositivo.
   Con l'uscita multipla i tasti del volume del Mac non funzionano: regola il volume dall'app
   musicale. Quando hai finito di allenarti, rimetti l'uscita sugli altoparlanti.

   In alternativa puoi saltare BlackHole e usare il microfono del Mac. Funziona lo stesso, ma è
   meno preciso.

## 2. Uso

Avvia l'app con un doppio clic su **Swing Count.command**. La prima volta macOS potrebbe chiedere
il permesso per il microfono: concedilo al Terminale.

- **Ingresso**: scegli *BlackHole 2ch*, oppure il microfono. Poi premi **▶ Ascolta**.
  Dopo circa 5 secondi l'app si aggancia al tempo. Quando il tempo resta coerente per qualche
  secondo compare **● fisso per il brano**: da lì il BPM non cambia più fino al brano successivo,
  e l'app segue solo la fase.
- **Nuovo brano**: quando finisce un brano e c'è una pausa di silenzio, l'app riparte da zero
  da sola. Fa lo stesso se il brano cambia senza pausa (riproduzione gapless o crossfade): in
  quel caso se ne accorge in 5–10 secondi. Per riagganciare subito premi **↻ Nuovo brano**
  (tasto `N`).
- **Motore**: *BeatNet (IA)* riconosce anche l'"1" della battuta. *Semplice* è più leggero e
  capisce l'1 dal rullante, che nello swing cade sul 2 e sul 4.
- **Apri file…**: analizza in anticipo un MP3, M4A o WAV e lo riproduce. Così il conteggio è
  preciso fin dal primo battito.
- **1 · 2 / 6 tempi / 8 tempi**: il tipo di conteggio. Con *8 tempi* l'app sa dov'è l'1 della
  battuta ma non quale delle due battute apre la frase: premi **Questo è l'1** (tasto `1`) sul
  battito giusto.
- **Inverti 1↔2** (tasto `F`): se l'1 e il 2 sono scambiati.
- **Tap tempo** (barra spaziatrice): batti almeno 3 volte a tempo per impostarlo a mano. Il tempo
  resta bloccato finché non togli *Blocca tempo*.
- **÷2 / ×2**: se l'app ha preso il tempo doppio o dimezzato. Di solito lo corregge da sola:
  raddoppia quando l'analisi aggancia metà tempo (swing veloce) e divide quando aggancia le
  terzine (swing lento). Se sbaglia, correggi tu. L'app **impara dalle tue correzioni**: dopo un
  ÷2 ricorda che sopra quel tempo preferisci contare a metà e lo fa da sola sui brani successivi
  (il limite è salvato in `preferenze.json`). Un ×2 su un brano più veloce alza il limite.
- **Segui Apple Music** (attivo di default): l'app legge da Musica il brano in corso. Non modifica
  niente. La prima volta macOS chiede il permesso «Terminale vuole controllare Musica»: concedilo.
  Se lo neghi, puoi riattivarlo in *Impostazioni › Privacy e sicurezza › Automazione*. Con il
  permesso l'app:
  - riparte da zero esattamente quando cambia brano, anche col crossfade o se salti un brano;
  - ferma conteggio e base quando metti in pausa;
  - mostra in alto titolo e artista.
- **Storico brani** (`storico.db`): ogni brano agganciato viene ricordato con il suo tempo. Quando
  lo riascolti, il tempo è fissato in circa 4 secondi invece di 10 («● fisso dallo storico»).
  Se correggi un brano con ÷2/×2 o con il tap, l'app lo ricorda come **tuo** e l'ascolto non lo
  ribalta più. Da **Storico brani…** vedi l'elenco e puoi far dimenticare un brano.
- **GetSongBPM** (facoltativo): per i brani mai ascoltati l'app chiede il BPM a
  [GetSongBPM.com](https://getsongbpm.com). Lo usa solo per scegliere tra tempo doppio e metà,
  perché sullo swing il dato del servizio a volte è sbagliato di ×2. Serve una chiave gratuita:
  registrati su getsongbpm.com/api e incollala in **Chiave GetSongBPM…**. Al servizio vengono
  inviati solo titolo e artista, una volta per brano. Il risultato resta nello storico.
- **Registro**: in `registro.txt` l'app annota cosa fa durante l'ascolto (tempo fissato, nuovo
  brano, raddoppi, tue correzioni). Se su un brano "impazzisce", annota l'ora: dal registro si
  capisce cosa è successo.
- **Base**: *Batteria swing* (ride "ding, ding-a ding", spazzola e charleston sul 2 e sul 4,
  cassa leggera con accento sull'1), *Click* (metronomo), oppure *Nessuna*. Regola il volume con
  **Volume**.
- **Uscita base**: dove suona la base. Scegli le **casse** o le **cuffie**, non BlackHole né
  l'uscita multipla, altrimenti l'app sentirebbe anche la sua stessa base. L'app la propone già
  così. Se ascolti col microfono, usa le cuffie per lo stesso motivo.
- **Anticipo**: se il numero arriva dopo il battito che senti, spostalo verso destra.

## Privacy

L'app crea nella sua cartella alcuni file personali, esclusi dal repository (`.gitignore`):
`preferenze.json` (con la chiave GetSongBPM), `storico.db` (i brani ascoltati) e `registro.txt`.
L'unico dato che esce dal Mac sono titolo e artista dei brani nuovi, inviati a GetSongBPM solo se
hai inserito una chiave.

## Crediti

Dati BPM forniti da [GetSongBPM](https://getsongbpm.com).
Riconoscimento dei battiti: [BeatNet](https://github.com/mjhydri/BeatNet) e [madmom](https://github.com/CPJKU/madmom).
