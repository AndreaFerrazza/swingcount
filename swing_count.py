#!/usr/bin/env python3
"""
Swing Count — ascolta la musica che suona sul Mac e conta il tempo
per allenarsi nel ballo swing: 1·2, 6 tempi (Lindy) o 8 tempi (Swing out).

Motori:
  • BeatNet (IA): rete neurale che riconosce battiti e "1" della battuta.
  • Semplice: analisi delle onset + autocorrelazione (fallback leggero).
File audio: analisi completa in anticipo (BeatNet + DBN) → conteggio preciso dal primo battito.
Base ritmica (batteria swing o click) mixata sopra Apple Music sulle casse/cuffie: non la interrompe mai.
Tempo da 60 a 340 BPM, con raddoppio automatico quando l'analisi aggancia metà tempo.

Avvio:  python swing_count.py
"""
import math
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
from collections import deque

import numpy as np

import brani

if not hasattr(np, "in1d"):      # rimosso in NumPy 2.x, serve a BeatNet
    np.in1d = np.isin

SR = 22050          # frequenza di lavoro di BeatNet
HOP = 441           # 20 ms
WIN = 1411          # 64 ms
OUT_SR = 44100

STEPS = {
    2: ["tempo", "backbeat"],
    6: ["rock", "step", "tri-ple", "step", "tri-ple", "step"],
    8: ["rock", "step", "tri-ple", "step", "step", "step", "tri-ple", "step"],
}

# ---------------------------------------------------------------- BeatNet
try:
    import torch
    import BeatNet.model as _bn_model
    from BeatNet.model import BDA
    from BeatNet.log_spect import LOG_SPECT
    torch.set_num_threads(2)
    HAVE_BEATNET = True
    BEATNET_ERR = ""
except Exception as e:                       # pragma: no cover
    HAVE_BEATNET = False
    BEATNET_ERR = f"{type(e).__name__}: {e}"


def load_bda(model_id=1):
    m = BDA(272, 150, 2, "cpu")
    path = os.path.join(os.path.dirname(_bn_model.__file__), f"models/model_{model_id}_weights.pt")
    m.load_state_dict(torch.load(path, map_location="cpu"), strict=False)
    m.eval()
    return m


MIN_BPM, MAX_BPM = 60, 340

HERE = os.path.dirname(os.path.abspath(__file__))
PREFS = os.path.join(HERE, "preferenze.json")
LOG = os.path.join(HERE, "registro.txt")
_t0 = time.time()


def load_prefs():
    import json
    try:
        with open(PREFS) as f:
            return json.load(f)
    except Exception:
        return {}


def save_prefs(p):
    import json
    try:
        with open(PREFS, "w") as f:
            json.dump(p, f, indent=1)
    except Exception:
        pass


def log(msg):
    """Registro degli eventi (aggancio, cambio brano, raddoppi…) per capire cosa è successo."""
    try:
        with open(LOG, "a") as f:
            f.write(f"{time.strftime('%H:%M:%S')}  {msg}\n")
    except Exception:
        pass


# ---------------------------------------------------------------- Onset (energia per bande)
class OnsetEnv:
    """Curva di "attacchi" su 3 bande (bassi, medi, alti) a 50 frame/s."""
    NFFT = 1024

    def __init__(self, seconds=10):
        self.fr = HOP / SR
        n = int(seconds / self.fr)
        self.env, self.hi, self.ts = deque(maxlen=n), deque(maxlen=n), deque(maxlen=n)
        self.buf = np.zeros(self.NFFT, np.float32)
        self.wnd = np.hanning(self.NFFT).astype(np.float32)
        f = np.fft.rfftfreq(self.NFFT, 1 / SR)
        self.bands = [(f < 200), (f >= 200) & (f < 2500), (f >= 3500)]
        self.prev = np.zeros(3)

    def push(self, hop, t):
        self.buf = np.concatenate([self.buf[HOP:], hop])
        s = np.abs(np.fft.rfft(self.buf * self.wnd)) ** 2
        e = np.log10(1e-10 + np.array([s[b].sum() for b in self.bands]))
        d = np.maximum(0, e - self.prev)
        self.prev = e
        self.env.append(float(d @ np.array([1.0, 0.7, 0.6])))
        self.hi.append(float(d[2]))
        self.ts.append(t)


def half_ratio(ts, env, A, P, t0, t1):
    """Energia a metà tra i battiti / energia sui battiti. Alta ⇒ il tempo vero è il doppio.
    Nello swing lento le crome sono "swingate" (a 2/3), quindi a metà esatta c'è poco."""
    if P is None or A is None or len(ts) < 50:
        return None
    on = mid = 0.0
    k = math.ceil((t0 - A) / P)
    while A + (k + 0.5) * P < t1:
        for ph, add in ((0.0, 0), (0.5, 1)):
            b = A + (k + ph) * P
            m = (ts > b - 0.03) & (ts < b + 0.03)
            v = env[m].max() if m.any() else 0.0
            if add:
                mid += v
            else:
                on += v
        k += 1
    return mid / (on + 1e-9) if on > 0 else None


def fold(ts, env, A, P, n, t0, t1):
    """Energia sui punti A + kP raggruppati per k mod n."""
    acc = np.zeros(n)
    k = math.ceil((t0 - A) / P)
    while A + k * P < t1:
        b = A + k * P
        m = (ts > b - 0.03) & (ts < b + 0.03)
        if m.any():
            acc[k % n] += env[m].max()
        k += 1
    return acc


# ---------------------------------------------------------------- Tracker
def estimate_grid(env, ts, fr, center=150.0, width=0.7):
    """Autocorrelazione (tempo) + pettine (fase) sugli ultimi 8 s. Ritorna (periodo, t_battito, fiducia).
    `center`/`width` (in ottave) sono la preferenza sul tempo: larga per cercarlo, stretta per seguirlo."""
    N = len(env)
    if N < int(4 / fr):
        return None
    M = min(N, int(8 / fr))
    env = np.asarray(env)
    x = env[-M:] - env[-M:].mean()
    lmin, lmax = max(2, int(60 / MAX_BPM / fr)), int(math.ceil(60 / 55 / fr))
    ac = np.array([np.dot(x[l:], x[:M - l]) / (M - l) for l in range(lmax + 2)])
    if ac[0] <= 1e-12:
        return None
    best, bs = -1, -1e18
    for l in range(lmin, lmax + 1):
        if ac[l] >= ac[l - 1] and ac[l] >= ac[l + 1]:
            o = math.log2(60 / (l * fr) / center)
            sc = ac[l] * math.exp(-0.5 * (o / width) ** 2)
            if sc > bs:
                best, bs = l, sc
    if best < 0:
        return None
    a, b, c = ac[best - 1], ac[best], ac[best + 1]
    den = a - 2 * b + c
    lf = best + (0.5 * (a - c) / den if den else 0)
    conf = max(0.0, min(1.0, b / ac[0] * 2.2))
    K = int((4 / fr) / lf)
    bp, bv = 0, -1
    for ph in range(int(lf) + 1):
        s = 0.0
        for k in range(K):
            i = int(round(N - 1 - ph - k * lf))
            if i < 1:
                break
            s += 0.88 ** k * max(env[i], 0.5 * env[i - 1], 0.5 * env[min(i + 1, N - 1)])
        if s > bv:
            bv, bp = s, ph
    return lf * fr, ts[-1] - bp * fr, conf


def _per_pos(tr, ts, val, meter):
    """Media di `val` (picco vicino a ogni battito) per posizione k mod meter, sugli ultimi 9 s."""
    P, A = tr.period, tr.anchor
    acc, cnt = np.zeros(meter), np.zeros(meter)
    w = max(0.05, 0.12 * P)
    k0 = math.ceil((ts[-1] - 9 - A) / P)
    k = k0
    while A + k * P < ts[-1] - 0.1:
        b = A + k * P
        m = (ts > b - w) & (ts < b + w)
        if m.any():
            acc[k % meter] += val[m].max()
            cnt[k % meter] += 1
        k += 1
    return acc / np.maximum(cnt, 1), k0


def _z(x):
    return (x - x.mean()) / (x.std() + 1e-9)


def grid_fit(ts, sig, A, P, t0, t1):
    """Quanto la griglia A + kP cade sugli attacchi: energia sui battiti / media su 8 fasi.
    ≈1 se la griglia non c'entra con la musica, nettamente >1 se è quella giusta."""
    if P is None or A is None or P <= 0 or len(ts) < 50:
        return None
    w = min(0.04, P / 10)
    vals = np.zeros(8)
    for j in range(8):
        off = A + j * P / 8
        k = math.ceil((t0 - off) / P)
        s = n = 0
        while off + k * P < t1:
            b = off + k * P
            i0, i1 = np.searchsorted(ts, (b - w, b + w))
            if i1 > i0:
                s += sig[i0:i1].max()
                n += 1
            k += 1
        vals[j] = s / max(n, 1)
    mu = vals.mean()
    return float(vals[0] / mu) if mu > 1e-9 else None


def related(p, base, tol=0.04):
    """p è lo stesso tempo di base, o il doppio/metà/triplo/terzo?"""
    return any(abs(p / (base * r) - 1) < tol for r in (1, 2, 0.5, 3, 1 / 3))


def bar_vote(tr, ts, hi, down=None):
    """Trova l'"1": dove la rete vede l'inizio battuta (down) e dove NON c'è il rullante/charleston,
    che nello swing cade sul 2 e sul 4. Ritorna (tempo di un "1", metrica) oppure None."""
    if not tr.period or tr.anchor is None or len(ts) < 100:
        return None
    meter = 4 if down is not None else 2
    h, k0 = _per_pos(tr, ts, hi, meter)
    hpar = np.array([h[i % 2::2].sum() for i in range(meter)]) if meter == 4 else h
    if max(hpar) < 1.15 * min(hpar) and down is None:
        return None
    decisive = max(hpar) >= 1.1 * min(hpar)
    if down is None:
        score = -_z(hpar)
    else:
        d, _ = _per_pos(tr, ts, down, meter)
        if decisive:            # parità decisa dal rullante; la rete sceglie solo tra 1 e 3
            score = -_z(hpar) * 10 + _z(d)
        elif tr.bar_ref is None:
            score = _z(d)
        else:
            return None
    i = int(np.argmax(score))
    return tr.anchor + (k0 + ((i - k0) % meter)) * tr.period, meter


class Tracker:
    """Griglia dei battiti: periodo + àncora (tempo di un battito) + posizione nella battuta."""

    LOCK_N = 24         # analisi coerenti di fila (~6 s) per fissare il tempo del brano
    LOCK_MAX = 80       # dopo ~20 s si fissa comunque sul tempo più frequente
    CHANGE_N = 20       # ~5 s di griglia che non torna → è cambiato brano

    def __init__(self):
        self.song_id = 0        # cresce a ogni nuovo brano (la UI riparte col conteggio)
        self.reset_req = False  # richiesta di "Nuovo brano" dalla UI, eseguita dal thread di analisi
        self.pref_max = MAX_BPM  # sopra questo tempo preferisci la metà (imparato da ÷2/×2)
        self.log = False         # scrive gli eventi nel registro (solo in ascolto live)
        # suggerimento sul tempo del brano: (bpm, forte). Forte = dallo storico (aggancio subito);
        # debole = GetSongBPM o campo BPM di Musica (decide solo tra doppio e metà).
        self.hint = None
        self.next_hint = None    # quello da usare al prossimo nuovo brano (lo imposta la UI)
        self.follow = False      # Apple Music sa quale brano suona: decide lui i cambi brano
        self.reset()

    def _log(self, msg):
        if self.log:
            bpm = f"{60 / self.period:.1f} BPM" if self.period else "—"
            log(f"[{bpm}] {msg}")

    def new_song(self, why="", keep_hint=True):
        """Dimentica il brano precedente e riaggancia da zero (salvo "Blocca tempo")."""
        if self.locked:
            return
        self._log(f"NUOVO BRANO ({why})")
        self.reset()
        self.hint = self.next_hint if keep_hint else None
        if not keep_hint:
            self.next_hint = None
        self.song_id += 1

    def reset(self):
        self.song_lock = False  # tempo del brano riconosciuto e fissato
        self.hist = deque(maxlen=self.LOCK_MAX)
        self.lock_age = 0
        self.fit_ref = None
        self.change = 0
        self.bar_votes = 0
        self.out_n = 0
        self.hint_tries = 0
        self.from_hint = False   # tempo fissato grazie allo storico
        self.user_set = False    # tempo deciso da te con ÷2/×2: non si ricomincia da solo
        self.tri_votes = 0       # conferme di fila per attivare/togliere la correzione terzine
        self.base = None        # periodo misurato (s)
        self.user_factor = 1.0  # ×2 / ÷2 manuali
        self.auto_factor = 1.0  # raddoppio automatico per lo swing veloce
        self.oct_r = 0.0
        self.anchor = None
        self.cand = None
        self.dis = 0
        self.meter = 4
        self.bar_ref = None     # tempo di un battito che è l'"1"
        self.locked = False
        self.conf = 0.0

    @property
    def factor(self):
        return self.user_factor * self.auto_factor

    @property
    def period(self):
        return None if self.base is None else self.base * self.factor

    def meter_eff(self):
        return self.meter

    def _update_base(self, p):
        if self.base is None:
            self.base = p
        elif abs(p / self.base - 1) < 0.06:
            self.base = 0.85 * self.base + 0.15 * p
            self.dis = 0
        elif self.cand and abs(p / self.cand - 1) < 0.06:
            self.dis += 1
            # un doppio/metà/terzina dello stesso tempo deve insistere molto di più per vincere
            if self.dis >= (12 if related(p, self.base, 0.06) else 6):
                self._log(f"cambio tempo misurato: {60 / self.base:.0f} → {60 / p:.0f} BPM (prima di fissarlo)")
                self.base, self.dis, self.anchor = p, 0, None
                self.auto_factor, self.oct_r = 1.0, 0.0
                self.hist.clear()
        else:
            self.cand, self.dis = p, 1

    # ---- ciclo di analisi (ogni 0,25 s, dal thread audio)
    def analyse(self, sig, ts, on, down=None):
        ts = np.asarray(ts)
        sig = np.asarray(sig)
        if self.song_lock and not self.locked:
            self._track_locked(sig, ts, on.fr)
        elif not self.locked and self.hint and self.hint[1] and self.hint_tries < 24 \
                and self._try_hint(sig, ts, on.fr):
            pass
        else:
            g = estimate_grid(sig, ts, on.fr)
            if g:
                self.set_grid(*g)
                self.octave_check(on)
                self._try_lock()
        self.set_bar(bar_vote(self, ts, np.asarray(on.hi), down))

    def _try_lock(self):
        if self.locked or self.base is None or self.anchor is None:
            return
        self.hist.append((self.base * self.auto_factor, self.auto_factor))
        h = list(self.hist)
        if len(h) < self.LOCK_N:
            return
        rec = np.array([x[0] for x in h[-self.LOCK_N:]])
        med = float(np.median(rec))
        if np.all(np.abs(rec / med - 1) < 0.03):
            self._lock(med, h[-self.LOCK_N:])
        elif len(h) >= self.LOCK_MAX:            # tentenna: prendi il tempo più frequente
            arr = np.array([x[0] for x in h])
            cnt = [(np.abs(arr / x - 1) < 0.03).sum() for x in arr]
            x0 = arr[int(np.argmax(cnt))]
            sel = [x for x in h if abs(x[0] / x0 - 1) < 0.03]
            self._lock(float(np.median([x[0] for x in sel])), sel)

    def user_scale(self, f):
        """÷2 (f=2) o ×2 (f=0.5) premuto da te: il tempo giusto è quello mostrato ×/÷ 2.
        Se il tempo non era ancora fissato lo fisso subito lì, invece di sommare la tua correzione
        a una stima che sta ancora cambiando."""
        if self.period is None or not (30 <= 60 / (self.period * f) <= MAX_BPM):
            return
        if self.song_lock:
            self.user_factor *= f
        else:
            self.base, self.auto_factor, self.user_factor = self.period * f, 1.0, 1.0
            self.song_lock, self.lock_age, self.fit_ref, self.change, self.out_n = True, 0, None, 0, 0
            self.from_hint = False
        self.user_set = True
        self._log(f"tempo deciso da te: {60 / self.period:.1f} BPM")

    def _try_hint(self, sig, ts, fr):
        """Brano già conosciuto: cerco una griglia al tempo salvato (o a un suo livello: metà,
        doppio, terzina) e, se c'è, fisso subito il tempo senza la solita ricerca."""
        if len(ts) < int(4 / fr):
            return False
        self.hint_tries += 1
        Ph = 60 / self.hint[0]
        for m, f in ((1, 1.0), (2, 0.5), (0.5, 2.0), (1 / 3, 3.0)):   # periodo misurato = Ph·m
            Pm = Ph * m
            if not (MIN_BPM - 5 <= 60 / Pm <= MAX_BPM):
                continue
            g = estimate_grid(sig, ts, fr, center=60 / Pm, width=0.08)
            if g and abs(g[0] / Pm - 1) < 0.03:
                self.base, self.auto_factor, self.user_factor = g[0], f, 1.0
                self.anchor = g[1]
                self.song_lock, self.lock_age, self.fit_ref, self.change = True, 0, None, 0
                self.from_hint = True
                self.user_set = len(self.hint) > 2 and self.hint[2]
                self._log(f"brano conosciuto: tempo dallo storico {self.hint[0]:.1f} BPM "
                          f"(griglia misurata ×{m:g}, dopo {self.hint_tries} analisi)")
                return True
        if self.hint_tries >= 24:
            self._log("il tempo dello storico non torna con l'audio: lo cerco da zero")
        return False

    def _lock(self, T, entries):
        fs = [f for p, f in entries if abs(p / T - 1) < 0.03] or [self.auto_factor]
        f = max(set(fs), key=fs.count)
        note = ""
        # suggerimento debole (GetSongBPM / campo BPM): decide solo tra doppio e metà
        if self.hint and not self.hint[1]:
            disp, hb = 60 / (T * self.user_factor), self.hint[0]
            if abs(disp / (2 * hb) - 1) < 0.04:
                T, f, note = T * 2, f * 2, f" — dimezzato: GetSongBPM dice {hb:.0f}"
            elif abs(disp / (hb / 2) - 1) < 0.04 and hb <= MAX_BPM:
                T, f, note = T / 2, f / 2, f" — raddoppiato: GetSongBPM dice {hb:.0f}"
        # hai detto (con ÷2) che sopra pref_max preferisci contare a metà
        while 60 / (T * self.user_factor) > self.pref_max * 1.02 and 30 / (T * self.user_factor) >= MIN_BPM:
            note += f" — dimezzato perché oltre {self.pref_max:.0f} BPM"
            T, f = T * 2, f * 2
        if f != self.auto_factor and (self.auto_factor < 1 or f != int(f)):
            self.anchor = None               # l'àncora può non stare sulla nuova griglia: rifaccio la fase
        self.auto_factor, self.base = f, T / f
        self.song_lock, self.lock_age, self.fit_ref, self.change = True, 0, None, 0
        self._log(f"tempo fissato per il brano (fattore {f:g}){note}")

    def _track_locked(self, sig, ts, fr):
        """Tempo fissato: segue solo la fase (e piccole derive), e controlla se è cambiato brano."""
        P0 = self.base
        g = estimate_grid(sig, ts, fr, center=60 / P0, width=0.1)
        if g:
            p, tb, conf = g
            self.conf = 0.8 * self.conf + 0.2 * conf
            if abs(p / P0 - 1) < 0.03:
                self.base = 0.96 * P0 + 0.04 * p
                if self.anchor is None:
                    self.anchor = tb
                else:
                    self._phase(tb)
        if self.anchor is None or len(ts) < 100:
            return
        self.lock_age += 1
        fit = grid_fit(ts, sig, self.anchor, self.base * min(1.0, self.auto_factor), ts[-1] - 5, ts[-1] - 0.1)
        if fit is None:
            return
        if self.user_set or self.follow:
            # tempo deciso da te, o Apple Music garantisce che è lo stesso brano: anche se la
            # griglia combacia poco (rubato, ballata) non si ricomincia da zero
            return
        if self.lock_age <= 16:                    # i primi 4 s: impara quanto "combacia" questo brano
            self.fit_ref = fit if self.fit_ref is None else 0.8 * self.fit_ref + 0.2 * fit
            return
        poor = (fit - 1) < 0.45 * (self.fit_ref - 1)
        wide = estimate_grid(sig, ts, fr)
        if poor and wide is not None and not related(wide[0], self.base):
            self.change += 1
        else:
            self.change = max(0, self.change - 1)
        if not poor:
            self.fit_ref = 0.98 * self.fit_ref + 0.02 * fit
        if self.change >= self.CHANGE_N:
            self.new_song(f"la griglia non torna più: fit {fit:.2f} vs {self.fit_ref:.2f}, "
                          f"stima libera {60 / wide[0]:.0f} BPM", keep_hint=False)

    def _phase(self, tb):
        P = self.period
        k = round((tb - self.anchor) / P)
        pred = self.anchor + k * P
        err = tb - pred
        m = self.base                   # passo della griglia misurata
        if P > 1.01 * m:
            # griglia mostrata più larga di quella misurata (÷2, terzine): il battito misurato può
            # cadere su un punto intermedio, che non è un errore di fase. Conta solo lo scarto
            # dal punto misurato più vicino.
            err = ((err + m / 2) % m) - m / 2
            if abs(err) > 0.15 * m:
                return
        if self.song_lock and self.lock_age > 16:
            # fase già assestata: uno scarto grande isolato è un battito "sbagliato" (rullante,
            # controtempo, accordo swingato). Lo accetto solo se insiste per ~2 s.
            if abs(err) > 0.18 * P:
                self.out_n += 1
                if self.out_n < 8:
                    return
                self._log(f"fase spostata di {err * 1000:+.0f} ms (insisteva)")
            self.out_n = 0
            # uno scarto che insiste nello stesso verso vuol dire che la griglia va un po' troppo
            # piano o troppo forte (le orchestre dal vivo accelerano): correggo anche il passo
            self.base = min(max(self.base + 0.02 * err * m / P, 0.97 * m), 1.03 * m)
        self.anchor = pred + 0.22 * err

    def set_grid(self, p, tb, conf):
        self.conf = 0.8 * self.conf + 0.2 * conf
        if self.locked:
            return
        self._update_base(p)
        if self.anchor is None:
            self.anchor = tb
            return
        # la fase misurata è sulla griglia "base": la confronto con la griglia più fitta
        self._phase(tb)

    def octave_check(self, on):
        """Corregge il tempo agganciato a metà (swing veloce) o alla terzina (swing lento)."""
        if self.locked or self.base is None or self.anchor is None or len(on.ts) < 200:
            return
        ts, env = np.array(on.ts), np.array(on.env)
        P0 = self.base * self.user_factor
        t0, t1 = ts[-1] - 8, ts[-1] - 0.1
        # terzine: nello swing la nota centrale della terzina è vuota. Se sulla griglia misurata
        # un punto ogni tre è vuoto, abbiamo agganciato la terzina (forte·vuoto·medio → ×3)
        # o due terzi di battito (forte·medio·vuoto → ×1,5).
        if self.auto_factor != 0.5:
            acc = fold(ts, env, self.anchor, P0, 3, ts[-1] - 10, t1)
            if acc.max() > 0:
                # ballata in 12/8: le tre terzine sono tutte suonate, ma una su tre (il battito,
                # con basso e accento) è sempre più forte. In un vero 4/4 veloce, raggruppando a tre,
                # gli accenti della battuta si mescolano e nessuna posizione domina.
                jm = int(np.argmax(acc))
                empty = acc.min() < 0.35 * acc.max()
                accent = (not empty and 60 / (P0 * 3) >= MIN_BPM
                          and acc[jm] > 1.5 * (acc.sum() - acc[jm]) / 2)
                # serve la stessa conclusione per 3 analisi di fila, sennò oscilla
                if self.auto_factor == 1.0 and (empty or accent):
                    self.tri_votes += 1
                    j, e = jm, int(np.argmin(acc))
                    f = 3.0 if accent or e == (j + 1) % 3 else 1.5
                    if self.tri_votes >= 3 and 60 / (P0 * f) >= MIN_BPM:
                        self.anchor += j * P0
                        self.auto_factor = f
                        self.tri_votes = 0
                        self._log(f"terzine: tempo ÷{f:g}")
                        return
                elif self.auto_factor != 1.0 and acc.min() > 0.55 * acc.max() and not accent:
                    self.tri_votes += 1
                    if self.tri_votes >= 3:
                        self.auto_factor = 1.0
                        self.tri_votes = 0
                        self._log("tolgo la correzione terzine")
                else:
                    self.tri_votes = 0
            if self.auto_factor != 1.0 or self.tri_votes > 0:
                return              # terzine in valutazione: il raddoppio aspetta
        r = half_ratio(ts, env, self.anchor, P0, t0, t1)
        if r is None:
            return
        self.oct_r = 0.7 * self.oct_r + 0.3 * r
        if self.auto_factor == 1.0 and self.oct_r > 0.6 and 120 / P0 <= MAX_BPM:
            self.auto_factor = 0.5
            self._log(f"raddoppio (energia a metà battito {self.oct_r:.2f})")
        elif self.auto_factor == 0.5 and self.oct_r < 0.4:
            self.auto_factor = 1.0
            self._log("tolgo il raddoppio")

    def set_bar(self, res):
        """Cambia l'1 solo se la nuova stima resta uguale per 3 analisi di fila (~0,75 s),
        o per 8 (~2 s) quando il tempo del brano è già fissato."""
        if res is None:
            return
        t, meter = res
        if self.bar_ref is None or meter != self.meter or self.pos(t) == 0:
            self.bar_ref, self.meter, self.bar_votes = t, meter, 0
            return
        self.bar_votes += 1
        if self.bar_votes >= (8 if self.song_lock else 3):
            self.bar_ref, self.bar_votes = t, 0

    def pos(self, t):
        ref, P, m = self.bar_ref, self.period, self.meter   # copie: l'analisi può azzerarli intanto
        if ref is None or P is None:
            return None
        return int(round((t - ref) / P)) % m


# ---------------------------------------------------------------- Motori live
SIL_ABS = 0.001         # -60 dBFS: sotto è silenzio comunque
SIL_REL = 0.03          # -30 dB rispetto al volume medio del brano
SIL_RESET = 1.5         # secondi di silenzio che separano due brani


class LiveEngine:
    """Parte comune: silenzio tra i brani e "Nuovo brano" azzerano tutto, come al primo ascolto."""

    def __init__(self, tracker):
        self.tr = tracker
        self.loud = 0.0
        self.sil = 0.0
        self.idle = False       # già azzerato, in attesa che riparta la musica
        self.clear()

    def clear(self):
        self.on = OnsetEnv()
        self.last = 0.0

    def gate(self, hop):
        """True = salta l'analisi di questo blocco."""
        if self.tr.reset_req:
            self.tr.reset_req = False
            self.clear()
            self.tr.new_song(getattr(self.tr, "reset_why", "") or "pulsante Nuovo brano")
        rms = float(np.sqrt(np.mean(hop ** 2)))
        if rms < max(SIL_ABS, SIL_REL * self.loud):
            self.sil += HOP / SR
            self.loud *= 0.999
            if self.sil >= SIL_RESET and not self.idle:
                self.idle = True
                self.clear()
                self.tr.new_song(f"{SIL_RESET:g} s di silenzio")
            return self.idle            # una pausa breve (break) si analizza normalmente
        self.loud = rms if self.loud == 0 else 0.995 * self.loud + 0.005 * rms
        self.sil = 0.0
        self.idle = False
        return False


class BeatNetEngine(LiveEngine):
    """La rete BeatNet dà, ogni 20 ms, la probabilità di battito e di "1" della battuta;
    tempo e fase li stima estimate_grid (più stabile del filtro a particelle di BeatNet)."""
    name = "BeatNet (IA)"
    latency = 0.04        # ritardo tipico tra suono e rilevamento

    def __init__(self, tracker, model_id=1):
        self.model = load_bda(model_id)
        super().__init__(tracker)

    def clear(self):
        super().clear()
        self.proc = LOG_SPECT(sample_rate=SR, win_length=WIN, hop_size=HOP, n_bands=[24], mode="stream")
        self.win = np.zeros(WIN + 2 * HOP, np.float32)
        n = self.on.env.maxlen
        self.act, self.down, self.ts = deque(maxlen=n), deque(maxlen=n), deque(maxlen=n)
        self.n = 0

    def feed_hop(self, hop, t):
        if self.gate(hop):
            return
        self.on.push(hop, t)
        self.win = np.concatenate([self.win[HOP:], hop])
        self.n += 1
        b = d = 0.0
        if self.n >= 5:
            with torch.no_grad():
                f = self.proc.process_audio(self.win).T[-1]
                x = torch.from_numpy(np.ascontiguousarray(f)).float().unsqueeze(0).unsqueeze(0)
                p = self.model.final_pred(self.model(x)[0]).numpy()
            b, d = float(p[0, 0]), float(p[1, 0])
        self.act.append(b + d)
        self.down.append(d)
        self.ts.append(t)
        if t - self.last > 0.25:
            self.last = t
            self.tr.analyse(self.act, self.ts, self.on, np.array(self.down))


class SimpleEngine(LiveEngine):
    name = "Semplice"
    latency = 0.02

    def feed_hop(self, hop, t):
        if self.gate(hop):
            return
        self.on.push(hop, t)
        if t - self.last > 0.25:
            self.last = t
            # il rullante/charleston è più forte sul 2: la parità con meno alti è l'1
            self.tr.analyse(self.on.env, self.on.ts, self.on)


# ---------------------------------------------------------------- Analisi file
def analyse_file(y22):
    """Ritorna (tempi_battiti, posizioni_nella_battuta 0..3 o None).
    1) stima il tempo con lo stesso metodo del live (gestisce terzine e swing veloce);
    2) BeatNet + DBN, vincolato a quel tempo, posiziona battiti e "1" con precisione."""
    on = OnsetEnv(seconds=len(y22) / SR + 1)
    for i in range(0, len(y22) - HOP, HOP):
        on.push(y22[i:i + HOP], (i + HOP) / SR)
    ts, env, hi = np.array(on.ts), np.array(on.env), np.array(on.hi)
    preds = None
    if HAVE_BEATNET:
        model = load_bda(1)
        proc = LOG_SPECT(sample_rate=SR, win_length=WIN, hop_size=HOP, n_bands=[24], mode="online")
        with torch.no_grad():
            feats = torch.from_numpy(proc.process_audio(y22).T).float().unsqueeze(0)
            preds = np.transpose(model.final_pred(model(feats)[0]).numpy()[:2, :])
    # 1) tempo globale, simulando il tracker live
    act = (preds.sum(axis=1) if preds is not None else env)
    n = min(len(act), len(ts))
    tr, win, tempos = Tracker(), OnsetEnv(), []
    step = int(0.25 * SR / HOP)
    for i in range(n):
        win.env.append(env[i]); win.hi.append(hi[i]); win.ts.append(ts[i])
        if i % step == 0 and i > 0:
            lo = max(0, i - win.env.maxlen)
            g = estimate_grid(act[lo:i + 1], ts[lo:i + 1], on.fr)
            if g:
                tr.set_grid(*g)
                tr.octave_check(win)
                if ts[i] > 8:
                    tempos.append(60 / tr.period)
    T = float(np.median(tempos)) if tempos else None
    # 2) battiti precisi
    if preds is not None:
        from madmom.features import DBNDownBeatTrackingProcessor
        lo_b, hi_b = (T * 0.9, T * 1.1) if T else (MIN_BPM, MAX_BPM)
        out = DBNDownBeatTrackingProcessor(beats_per_bar=[4], fps=50, min_bpm=lo_b, max_bpm=hi_b)(preds)
        beats, pos = out[:, 0], (out[:, 1].astype(int) - 1)
    else:
        import librosa
        _, beats = librosa.beat.beat_track(y=y22, sr=SR, units="time", start_bpm=T or 120, tightness=400)
        beats, pos = np.asarray(beats), np.arange(len(beats)) % 4
    if len(beats) > 8:
        # l'"1" non ha il rullante/charleston: se i battiti "1-3" hanno più alti dei "2-4", sposta di uno
        def hpk(t):
            m = (ts > t - 0.05) & (ts < t + 0.06)
            return hi[m].max() if m.any() else 0.0
        hv = np.array([hpk(b) for b in beats])
        ev, od = hv[pos % 2 == 0].mean(), hv[pos % 2 == 1].mean()
        if ev > 1.1 * od:
            pos = (pos + 1) % 4
    return beats, pos


# ---------------------------------------------------------------- Suoni della base
def make_kit():
    sr, rng = OUT_SR, np.random.default_rng(7)

    def t(d):
        return np.arange(int(d * sr)) / sr

    def hp(x):                      # passa-alto grezzo
        return np.diff(x, prepend=0)

    def lp(x, a=0.2):               # passa-basso a un polo
        y = np.empty_like(x)
        acc = 0.0
        for i, v in enumerate(x):
            acc += a * (v - acc)
            y[i] = acc
        return y

    k = t(0.35)
    kick = np.sin(2 * np.pi * (48 * k + 60 / 25 * (1 - np.exp(-k * 25)))) * np.exp(-k * 9)
    s = t(0.22)
    brush = lp(rng.standard_normal(len(s)), 0.5) * (1 - np.exp(-s * 300)) * np.exp(-s * 16) * 0.5
    r = t(0.9)
    ride = sum(np.sin(2 * np.pi * f * r + rng.uniform(0, 6)) for f in (3010, 4170, 5230, 6480, 7790)) / 5
    ride = (ride * 0.6 + hp(rng.standard_normal(len(r))) * 0.15) * np.exp(-r * 4.5) * (1 - np.exp(-r * 900))
    h = t(0.07)
    hat = hp(hp(rng.standard_normal(len(h)))) * np.exp(-h * 70) * 0.35
    c = t(0.05)
    click_hi = np.sin(2 * np.pi * 1600 * c) * np.exp(-c * 90) * 0.6
    click_lo = np.sin(2 * np.pi * 1000 * c) * np.exp(-c * 90) * 0.45
    f32 = lambda x: (x / max(1e-9, np.abs(x).max()) * 0.8).astype(np.float32)
    return {"kick": f32(kick), "brush": f32(brush), "ride": f32(ride) * 0.6, "hat": f32(hat) * 0.7,
            "click_hi": click_hi.astype(np.float32), "click_lo": click_lo.astype(np.float32)}


VOICE_WORDS = ["one", "two", "three", "four", "five", "six", "seven", "eight"]
VOICE_CACHE = {}        # riempito all'avvio da un thread (make_voice); vuoto = voce non ancora pronta


def make_voice(voice="Samantha", rate=240):
    """Le parole "one"…"eight" dette dalla sintesi vocale di macOS (`say`), senza silenzio iniziale,
    così la parola parte esattamente sul battito. Ritorna {} se `say` non c'è o fallisce."""
    import soundfile as sf
    tmp = tempfile.mkdtemp(prefix="swingcount-voce-")
    procs = {}
    try:
        for w in VOICE_WORDS:            # in parallelo: ognuna richiede circa un secondo
            f = os.path.join(tmp, w + ".wav")
            cmd = ["say", "-r", str(rate), "-o", f, "--file-format=WAVE", f"--data-format=LEI16@{OUT_SR}", w]
            procs[w] = (f, subprocess.Popen(cmd[:1] + ["-v", voice] + cmd[1:],
                                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        out = {}
        for w, (f, p) in procs.items():
            if p.wait(timeout=20) != 0 or not os.path.exists(f):     # voce mancante: quella di sistema
                subprocess.run(["say", "-r", str(rate), "-o", f, "--file-format=WAVE",
                                f"--data-format=LEI16@{OUT_SR}", w], timeout=20, capture_output=True)
            x, sr = sf.read(f, dtype="float32")
            if x.ndim > 1:
                x = x.mean(axis=1)
            on = np.flatnonzero(np.abs(x) > 0.01 * np.abs(x).max())
            if sr != OUT_SR or not len(on):
                continue
            x = x[max(0, on[0] - int(0.005 * sr)):on[-1] + int(0.02 * sr)]
            out[w] = (x / np.abs(x).max() * 0.8).astype(np.float32)
        return out
    except Exception as e:                       # pragma: no cover
        log(f"voce non disponibile: {e}")
        return {}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def output_devices():
    import sounddevice as sd
    return [(i, d["name"]) for i, d in enumerate(sd.query_devices()) if d["max_output_channels"] > 0]


def preferred_output(devs):
    """Casse o cuffie del Mac, mai BlackHole/uscita multipla (la base finirebbe nell'analisi)."""
    import sounddevice as sd
    bad = ("blackhole", "multi", "aggreg", "uscita multipla", "soundflower", "loopback")
    ok = [k for k, (_, n) in enumerate(devs) if not any(b in n.lower() for b in bad)]
    try:
        di = sd.default.device[1]
        for k in ok:
            if devs[k][0] == di:
                return k
    except Exception:
        pass
    for word in ("cuffie", "headphones", "macbook", "altoparlanti", "speakers"):
        for k in ok:
            if word in devs[k][1].lower():
                return k
    return ok[0] if ok else 0


# ---------------------------------------------------------------- Audio I/O
class AudioIn:
    """Cattura da un dispositivo di input e passa blocchi da 20 ms al motore (thread separato)."""

    def __init__(self, device, engine, on_error):
        import sounddevice as sd
        self.engine, self.on_error = engine, on_error
        self.q = queue.Queue()
        self.running = True
        info = sd.query_devices(device, "input")
        ch = min(2, int(info["max_input_channels"]))
        try:
            self.stream = sd.InputStream(device=device, channels=ch, samplerate=SR, blocksize=HOP,
                                         dtype="float32", callback=self._cb)
            self.rate = SR
        except Exception:
            self.rate = int(info["default_samplerate"])
            self.stream = sd.InputStream(device=device, channels=ch, samplerate=self.rate,
                                         dtype="float32", callback=self._cb)
        self.th = threading.Thread(target=self._work, daemon=True)
        self.th.start()
        self.stream.start()
        self.level = 0.0

    def _cb(self, data, frames, tinfo, status):
        self.q.put((data.mean(axis=1).copy(), time.perf_counter()))

    def _work(self):
        from math import gcd
        buf = np.zeros(0, np.float32)
        g = gcd(SR, self.rate)
        up, down = SR // g, self.rate // g
        try:
            while self.running:
                try:
                    x, t_end = self.q.get(timeout=0.5)
                except queue.Empty:
                    continue
                if self.q.qsize() > 100:        # troppo indietro: svuota
                    while self.q.qsize() > 5:
                        x, t_end = self.q.get()
                if self.rate != SR:
                    from scipy.signal import resample_poly
                    x = resample_poly(x, up, down).astype(np.float32)
                self.level = 0.9 * self.level + 0.1 * float(np.sqrt(np.mean(x ** 2)) if len(x) else 0)
                buf = np.concatenate([buf, x])
                while len(buf) >= HOP:
                    hop, buf = buf[:HOP], buf[HOP:]
                    self.engine.feed_hop(hop, t_end - len(buf) / SR)
        except Exception as e:                 # pragma: no cover
            self.on_error(f"Errore analisi: {e}")

    def stop(self):
        self.running = False
        try:
            self.stream.stop()
            self.stream.close()
        except Exception:
            pass



class AudioOut:
    """Uscita della base ritmica (e dei file): suona SOPRA Apple Music, non la ferma mai."""

    def __init__(self, device=None):
        import sounddevice as sd
        self.file = None
        self.pos = 0
        self.playing = False
        self.events = []            # [suono, ritardo_in_campioni, indice]
        self.lock = threading.Lock()
        self.stamp = (0, time.perf_counter())
        self.kit = make_kit()
        self.voice = VOICE_CACHE
        self.stream = sd.OutputStream(device=device, samplerate=OUT_SR, channels=2, dtype="float32",
                                      blocksize=256, callback=self._cb)
        self.stream.start()
        lat = self.stream.latency
        self.latency = float(lat if isinstance(lat, (int, float)) else lat[0])

    def _cb(self, out, frames, tinfo, status):
        out[:] = 0
        with self.lock:
            if self.file is not None and self.playing:
                chunk = self.file[self.pos:self.pos + frames]
                out[:len(chunk)] = chunk
                self.pos += frames
                if self.pos >= len(self.file):
                    self.playing = False
            self.stamp = (self.pos, time.perf_counter())
            keep = []
            for ev in self.events:
                buf, delay, i = ev
                if delay >= frames:
                    ev[1] -= frames
                    keep.append(ev)
                    continue
                n = min(frames - delay, len(buf) - i)
                out[delay:delay + n] += buf[i:i + n, None]
                if i + n < len(buf):
                    keep.append([buf, 0, i + n])
            self.events = keep
        np.clip(out, -1, 1, out=out)

    def play_at(self, name, t_perf, gain):
        if gain <= 0:
            return
        delay = max(0, int((t_perf - time.perf_counter() - self.latency) * OUT_SR))
        with self.lock:
            self.events.append([self.kit[name] * gain, delay, 0])

    def say_at(self, idx, P, t_perf, gain):
        """Dice il numero del battito ("one", "two"…). Sui tempi veloci la parola è tagliata prima
        del battito successivo, così le voci non si accavallano."""
        x = self.voice.get(VOICE_WORDS[idx % len(VOICE_WORDS)]) if self.voice else None
        if x is None or gain <= 0:
            return
        n = min(len(x), int(0.92 * P * OUT_SR))
        x = x[:n].copy()
        f = min(n, int(0.03 * OUT_SR))          # dissolvenza di 30 ms sul taglio
        x[n - f:] *= np.linspace(1, 0, f, dtype=np.float32)
        delay = max(0, int((t_perf - time.perf_counter() - self.latency) * OUT_SR))
        with self.lock:
            self.events.append([x * gain, delay, 0])

    def play_beat(self, idx, P, t, style, gain):
        """idx = posizione nel conteggio (0 = "1"). Nello swing l'accento è sui pari (2, 4, 6, 8):
        ride "ding, ding-a ding", spazzola e charleston sul 2 e sul 4, cassa leggera e uguale su tutti."""
        back = idx % 2 == 1                      # 2, 4, 6, 8: il backbeat
        if style in ("Voce", "Batteria + voce"):
            self.say_at(idx, P, t, gain * (1.0 if back else 0.7))
            if style == "Voce":
                return
            gain *= 0.6                          # la batteria resta sotto la voce
        if style == "Click":
            self.play_at("click_hi" if back else "click_lo", t, gain)
        elif style in ("Batteria swing", "Batteria + voce"):
            self.play_at("kick", t, gain * 0.45)
            self.play_at("ride", t, gain * 0.55)
            if back:
                self.play_at("brush", t, gain * 0.8)
                self.play_at("hat", t, gain * 0.6)
                self.play_at("ride", t + P * 2 / 3, gain * 0.38)

    def file_time(self):
        pos, t = self.stamp
        adv = (time.perf_counter() - t) if self.playing else 0.0
        return pos / OUT_SR + adv - self.latency

    def load(self, stereo):
        with self.lock:
            self.file, self.pos, self.playing = stereo, 0, True

    def stop_file(self):
        with self.lock:
            self.playing = False
            self.events = []

    def close(self):
        try:
            self.stream.stop()
            self.stream.close()
        except Exception:
            pass


# ---------------------------------------------------------------- Interfaccia
class App:
    BG, INK, MUTE, ONE, TWO, LINE = "#2a0a14", "#fbe9ec", "#c99aa6", "#ff5a5f", "#6fd3ff", "#5a2234"
    LOOK = 0.09     # i battiti si preparano 90 ms prima, così il suono parte puntuale

    def __init__(self):
        import tkinter as tk
        from tkinter import ttk
        import sounddevice as sd
        self.tk, self.sd = tk, sd
        self.tr = Tracker()
        self.prefs = load_prefs()
        self.tr.pref_max = float(self.prefs.get("max_bpm", MAX_BPM))
        try:                                    # il registro non cresce all'infinito
            if os.path.getsize(LOG) > 300_000:
                with open(LOG) as f:
                    tail = f.readlines()[-2000:]
                with open(LOG, "w") as f:
                    f.writelines(tail)
        except Exception:
            pass
        self.ui_q = queue.Queue()   # risultati dai thread (Apple Music, GetSongBPM) per l'interfaccia
        self.storico = brani.Storico()
        self.watcher = None
        self.track_key = None       # brano che Apple Music sta suonando
        self.song_row = None        # sua riga nello storico
        self.hint_src = ""          # da dove viene il suggerimento sul tempo
        self.paused = False
        self.music_pos = 0.0
        self.track_info = None
        self.music_msg = False
        self.service_msg = False
        self.engine = None
        self.inp = None
        self.file_beats = None      # (tempi, posizioni) in modalità file
        self.fi = 0
        self.taps = []
        self._reset_count()

        r = self.root = tk.Tk()
        r.title("Swing Count")
        r.configure(bg=self.BG)
        try:                    # paperella in frack: icona della finestra e, su macOS, del Dock
            self._icon = tk.PhotoImage(file=os.path.join(HERE, "icon.png"))
            r.iconphoto(True, self._icon)
        except Exception:
            pass
        r.geometry("940x740")
        r.minsize(640, 580)

        self.cv = tk.Canvas(r, bg=self.BG, highlightthickness=0)
        self.cv.pack(fill="both", expand=True, padx=14, pady=(14, 6))
        self.cv.bind("<Configure>", lambda e: self.draw())

        ctl = ttk.Frame(r, padding=10)
        ctl.pack(fill="x")
        self.status = tk.StringVar(value="Scegli l'ingresso (consigliato: BlackHole) e premi Ascolta.")

        row1 = ttk.Frame(ctl); row1.pack(fill="x", pady=3)
        ttk.Label(row1, text="Ingresso").pack(side="left")
        self.devs = [(i, d["name"]) for i, d in enumerate(sd.query_devices()) if d["max_input_channels"] > 0]
        names = [n for _, n in self.devs]
        self.dev = ttk.Combobox(row1, values=names, state="readonly", width=24)
        pref = next((k for k, n in enumerate(names) if "blackhole" in n.lower()), None)
        if pref is None:
            try:
                di = sd.default.device[0]
                pref = next((k for k, (i, _) in enumerate(self.devs) if i == di), 0)
            except Exception:
                pref = 0
        if names:
            self.dev.current(pref)
        self.dev.pack(side="left", padx=6)
        self.eng = ttk.Combobox(row1, values=(["BeatNet (IA)"] if HAVE_BEATNET else []) + ["Semplice"],
                                state="readonly", width=13)
        self.eng.current(0)
        self.eng.pack(side="left", padx=6)
        ttk.Button(row1, text="▶ Ascolta", command=self.start_live).pack(side="left", padx=3)
        ttk.Button(row1, text="Apri file…", command=self.open_file).pack(side="left", padx=3)
        ttk.Button(row1, text="■ Stop", command=self.stop).pack(side="left", padx=3)
        ttk.Button(row1, text="↻ Nuovo brano  [N]", command=self.new_song).pack(side="left", padx=3)

        row2 = ttk.Frame(ctl); row2.pack(fill="x", pady=3)
        self.mode = tk.IntVar(value=2)
        for v, t in ((2, "1 · 2"), (6, "6 tempi"), (8, "8 tempi")):
            ttk.Radiobutton(row2, text=t, value=v, variable=self.mode, command=self.draw).pack(side="left", padx=4)
        ttk.Button(row2, text="Questo è l'1  [1]", command=self.is_one).pack(side="left", padx=(14, 3))
        ttk.Button(row2, text="Inverti 1↔2  [F]", command=self.flip).pack(side="left", padx=3)
        self.auto = tk.BooleanVar(value=True)
        ttk.Checkbutton(row2, text="Allinea all'1 in automatico", variable=self.auto).pack(side="left", padx=10)

        row3 = ttk.Frame(ctl); row3.pack(fill="x", pady=3)
        ttk.Button(row3, text="Tap tempo  [spazio]", command=self.tap).pack(side="left", padx=3)
        ttk.Button(row3, text="÷2", width=3, command=lambda: self.scale_tempo(2)).pack(side="left", padx=3)
        ttk.Button(row3, text="×2", width=3, command=lambda: self.scale_tempo(0.5)).pack(side="left", padx=3)
        self.lock = tk.BooleanVar(value=False)
        ttk.Checkbutton(row3, text="Blocca tempo", variable=self.lock,
                        command=lambda: setattr(self.tr, "locked", self.lock.get())).pack(side="left", padx=8)
        ttk.Label(row3, text="Anticipo").pack(side="left", padx=(12, 2))
        self.offset = tk.IntVar(value=0)
        self.offlbl = ttk.Label(row3, text="0 ms", width=7)
        ttk.Scale(row3, from_=-200, to=300, variable=self.offset, length=150,
                  command=lambda v: self.offlbl.config(text=f"{int(float(v))} ms")).pack(side="left")
        self.offlbl.pack(side="left")

        row4 = ttk.Frame(ctl); row4.pack(fill="x", pady=3)
        ttk.Label(row4, text="Base").pack(side="left")
        styles = ["Batteria swing", "Batteria + voce", "Voce", "Click", "Nessuna"]
        self.style = ttk.Combobox(row4, values=styles, state="readonly", width=15)
        self.style.current(styles.index(self.prefs.get("base", "Batteria swing"))
                           if self.prefs.get("base") in styles else 0)
        self.style.pack(side="left", padx=6)
        self.style.bind("<<ComboboxSelected>>", lambda e: self._save_style())
        # la voce ("one, two…") la prepara la sintesi vocale di macOS, in sottofondo
        threading.Thread(target=lambda: VOICE_CACHE.update(make_voice()), daemon=True).start()
        ttk.Label(row4, text="Volume").pack(side="left", padx=(8, 2))
        self.vol = tk.IntVar(value=60)
        ttk.Scale(row4, from_=0, to=100, variable=self.vol, length=130).pack(side="left")
        ttk.Label(row4, text="Uscita base").pack(side="left", padx=(14, 2))
        self.odevs = output_devices()
        self.odev = ttk.Combobox(row4, values=[n for _, n in self.odevs], state="readonly", width=24)
        if self.odevs:
            self.odev.current(preferred_output(self.odevs))
        self.odev.pack(side="left", padx=6)
        self.odev.bind("<<ComboboxSelected>>", lambda e: self.open_output())
        self.out = None
        self.open_output()

        row5 = ttk.Frame(ctl); row5.pack(fill="x", pady=3)
        self.follow = tk.BooleanVar(value=self.prefs.get("apple_music", True))
        ttk.Checkbutton(row5, text="Segui Apple Music (brano in corso, pausa, storico)", variable=self.follow,
                        command=self.toggle_music).pack(side="left")
        ttk.Button(row5, text="Storico brani…", command=self.show_storico).pack(side="left", padx=10)
        ttk.Button(row5, text="Chiave GetSongBPM…", command=self.ask_key).pack(side="left", padx=3)

        ttk.Label(ctl, textvariable=self.status, foreground="#666").pack(fill="x", pady=(6, 0))

        r.bind_all("<space>", lambda e: (self.tap(), "break")[1])
        r.bind_all("1", lambda e: self.is_one())
        r.bind_all("<KeyPress-f>", lambda e: self.flip())
        r.bind_all("<KeyPress-F>", lambda e: self.flip())
        r.bind_all("<KeyPress-n>", lambda e: self.new_song())
        r.bind_all("<KeyPress-N>", lambda e: self.new_song())
        self.seen_song, self.seen_lock = self.tr.song_id, False
        r.protocol("WM_DELETE_WINDOW", self.quit)
        if not HAVE_BEATNET:
            self.status.set("BeatNet non installato: uso il motore Semplice. (" + BEATNET_ERR[:80] + ")")
        self.toggle_music()
        self.draw()
        self.tick()

    # ---- Apple Music, storico, GetSongBPM
    def toggle_music(self):
        on = self.follow.get()
        if on != self.prefs.get("apple_music", True):
            self.prefs["apple_music"] = on
            save_prefs(self.prefs)
        if on and not self.watcher:
            self.watcher = brani.MusicWatcher(lambda st: self.post(self._music_state, st))
        elif not on and self.watcher:
            self.watcher.stop()
            self.watcher = None
            self.track_key, self.song_row, self.hint_src, self.paused = None, None, "", False
            self.tr.next_hint = None
            self.tr.follow = False
            self.draw()

    def _music_state(self, st):
        if not self.watcher:
            return
        s = st.get("stato")
        if s == "negato":
            if not self.music_msg:
                self.music_msg = True
                self.status.set("Apple Music: permesso negato. Concedilo in Impostazioni › Privacy e sicurezza › "
                                "Automazione (Terminale → Musica), poi riavvia l'app.")
            return
        if s in ("off", "stopped", "errore") or not st.get("titolo"):
            if self.track_key is not None or self.paused:
                self.track_key, self.song_row, self.hint_src, self.paused = None, None, "", False
                self.track_info = None
                self.tr.follow = False
                self.tr.next_hint = None
                self.draw()
            return
        if s == "paused":
            if not self.paused:
                self.paused = True
                log("Apple Music in pausa")
                self.draw()
            return
        # in riproduzione
        key = (st["artista"], st["titolo"], round(st["durata"]))
        restart = key == self.track_key and self.music_pos > 5 and st["pos"] < 2.5
        resumed, self.paused = self.paused, False
        self.music_pos = st["pos"]
        if key != self.track_key or restart:
            self._on_track(st, "riparte da capo" if restart else "Apple Music: nuovo brano")
        elif resumed:
            log("Apple Music riprende")
            self._request_reset("ripresa dopo la pausa")

    def _on_track(self, st, why):
        self._save_tempo("analisi")              # tempo affinato del brano che finisce
        self.track_key = (st["artista"], st["titolo"], round(st["durata"]))
        self.track_info = st
        if not self.engine or self.file_beats is not None:   # non in ascolto: lo storico non si tocca
            self.song_row, self.hint_src, self.tr.next_hint = None, "", None
            self.draw()
            return
        row = self.song_row = self.storico.played(st)
        if row.get("bpm"):
            hint = (row["bpm"], True, row.get("fonte") == "tuo")
            self.hint_src = f"dallo storico · {row['ascolti']}° ascolto"
        elif st.get("bpm"):
            hint, self.hint_src = (st["bpm"], False), f"BPM in Musica: {st['bpm']:.0f}"
        elif row.get("bpm_servizio"):
            hint, self.hint_src = (row["bpm_servizio"], False), f"GetSongBPM.com: {row['bpm_servizio']:.0f}"
        else:
            hint, self.hint_src = None, ""
        log(f"♪ {st['titolo']} — {st['artista']} ({why}); suggerimento: {self.hint_src or 'nessuno'}")
        self.tr.follow = True           # da qui i cambi brano li decide Apple Music
        self._request_reset(why, hint)
        key = self.prefs.get("getsongbpm_key")
        if key and not row.get("servizio_ok"):
            self._lookup(row["id"], key, st["artista"], st["titolo"])
        self.draw()

    def _request_reset(self, why, hint="keep"):
        if hint != "keep":
            self.tr.next_hint = hint
        if not self.engine or self.file_beats is not None:
            return
        self.lock.set(False)            # un tempo battuto a mano valeva per il brano precedente
        self.tr.locked = False
        self.tr.reset_why = why
        self.tr.reset_req = True

    def _save_tempo(self, fonte):
        if self.song_row and self.tr.song_lock and self.tr.period and self.engine:
            self.storico.set_bpm(self.song_row["id"], 60 / self.tr.period, fonte)
            self.song_row["bpm"] = 60 / self.tr.period

    def _lookup(self, rid, key, artist, title):
        def work():
            try:
                bpm, err = brani.cerca_bpm(key, artist, title), None
            except brani.ServiceError as e:
                bpm, err = None, str(e)
            self.post(self._lookup_done, rid, bpm, err, title)
        threading.Thread(target=work, daemon=True).start()

    def _lookup_done(self, rid, bpm, err, title):
        if err:
            log(err)
            if not self.service_msg:
                self.service_msg = True
                self.status.set(err + " — controlla la chiave in «Chiave GetSongBPM…».")
            return
        self.storico.set_service(rid, bpm)
        log(f"GetSongBPM per «{title}»: {bpm if bpm else 'non trovato'}")
        if not bpm or not self.song_row or self.song_row["id"] != rid:
            return
        self.song_row["bpm_servizio"] = bpm
        if self.tr.next_hint is None:           # non scavalca storico o campo BPM di Musica
            self.tr.next_hint = (bpm, False)
            if self.tr.hint is None:
                self.tr.hint = (bpm, False)     # usato quando fisserà il tempo
            self.hint_src = f"GetSongBPM.com: {bpm:.0f}"
            self.draw()

    def ask_key(self):
        from tkinter import simpledialog
        k = simpledialog.askstring(
            "Chiave GetSongBPM",
            "Chiave API gratuita di GetSongBPM.com\n(si ottiene su getsongbpm.com/api).\n"
            "Al servizio vengono inviati solo titolo e artista dei brani nuovi.\n"
            "Lascia vuoto per non usarlo.",
            initialvalue=self.prefs.get("getsongbpm_key", ""), parent=self.root)
        if k is None:
            return
        k = k.strip()
        if k:
            self.prefs["getsongbpm_key"] = k
        else:
            self.prefs.pop("getsongbpm_key", None)
        save_prefs(self.prefs)
        self.service_msg = False
        self.status.set("Chiave GetSongBPM salvata." if k else "GetSongBPM disattivato.")
        if k and self.song_row and not self.song_row.get("servizio_ok") and self.track_key:
            self._lookup(self.song_row["id"], k, self.track_key[0], self.track_key[1])

    def show_storico(self):
        tk = self.tk
        from tkinter import ttk
        w = tk.Toplevel(self.root)
        w.title("Storico brani")
        w.geometry("860x420")
        cols = (("titolo", "Titolo", 260), ("artista", "Artista", 190), ("bpm", "BPM", 60),
                ("fonte", "Fonte", 70), ("bpm_servizio", "GetSongBPM", 85), ("ascolti", "Ascolti", 60),
                ("ultimo", "Ultimo ascolto", 120))
        tv = ttk.Treeview(w, columns=[c for c, _, _ in cols], show="headings")
        for c, t, wd in cols:
            tv.heading(c, text=t)
            tv.column(c, width=wd, anchor="w" if c in ("titolo", "artista") else "center")
        sb = ttk.Scrollbar(w, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=sb.set)

        def fill():
            tv.delete(*tv.get_children())
            for r in self.storico.all():
                tv.insert("", "end", iid=str(r["id"]), values=(
                    r["titolo"], r["artista"], f"{r['bpm']:.0f}" if r["bpm"] else "—",
                    {"tuo": "tua", "analisi": "ascolto"}.get(r["fonte"] or "", "—"),
                    f"{r['bpm_servizio']:.0f}" if r["bpm_servizio"] else ("non c'è" if r["servizio_ok"] else "—"),
                    r["ascolti"], r["ultimo"] or ""))

        def forget():
            for iid in tv.selection():
                self.storico.delete(int(iid))
                if self.song_row and self.song_row["id"] == int(iid):
                    self.song_row = None
            fill()

        bar = ttk.Frame(w, padding=8)
        bar.pack(side="bottom", fill="x")
        ttk.Button(bar, text="Dimentica selezionati", command=forget).pack(side="left")
        ttk.Label(bar, text="Fonte «tua» = corretto da te con ÷2/×2 o tap: l'ascolto non lo ribalta.",
                  foreground="#666").pack(side="left", padx=12)
        link = ttk.Label(bar, text="Dati BPM: GetSongBPM.com", foreground="#3366cc", cursor="hand2")
        link.pack(side="right")
        link.bind("<Button-1>", lambda e: __import__("webbrowser").open("https://getsongbpm.com"))
        sb.pack(side="right", fill="y")
        tv.pack(fill="both", expand=True)
        fill()

    def _reset_count(self):
        self.count = -1          # conteggio dell'ultimo battito preparato
        self.shift = 0
        self.idx = None          # posizione mostrata (None = niente ancora)
        self.pending = 0         # battiti preparati ma non ancora mostrati
        self.last_sched = -1e9   # tempo-griglia dell'ultimo battito preparato
        self.last_shown = -1e9   # istante in cui è stato mostrato l'ultimo battito
        self.last_pos = None
        self.last_m = 4
        self.pulse = 0.0

    def open_output(self):
        if self.out:
            was = (self.out.file, self.out.pos, self.out.playing)
            self.out.close()
        else:
            was = None
        dev = self.odevs[self.odev.current()][0] if self.odevs else None
        try:
            self.out = AudioOut(dev)
        except Exception as e:
            self.status.set(f"Uscita non disponibile: {e}")
            self.out = AudioOut(None)
        if was and was[0] is not None:
            self.out.file, self.out.pos, self.out.playing = was

    def gain(self):
        return 1.4 * (self.vol.get() / 100) ** 2

    # ---- sorgenti
    def start_live(self):
        self.stop()
        if not self.devs:
            self.status.set("Nessun dispositivo di input trovato.")
            return
        dev_id, name = self.devs[self.dev.current()]
        oname = self.odevs[self.odev.current()][1] if self.odevs else ""
        if any(b in oname.lower() for b in ("blackhole", "multi", "aggreg")):
            self.status.set("Attenzione: l'uscita della base finisce anche nell'analisi. Scegli casse o cuffie.")
        self.tr.reset()
        self.tr.locked = self.lock.get()
        self.tr.reset_req = False
        self.tr.hint = self.tr.next_hint       # brano che sta già suonando in Apple Music
        self.tr.follow = False                 # torna True se Apple Music sta suonando qualcosa
        self.tr.log = True
        self.seen_song, self.seen_lock = self.tr.song_id, False
        log(f"===== ascolto «{name}» con {self.eng.get()} — limite metà tempo {self.tr.pref_max:.0f} BPM")
        try:
            self.engine = BeatNetEngine(self.tr) if self.eng.get().startswith("BeatNet") else SimpleEngine(self.tr)
            self.inp = AudioIn(dev_id, self.engine, lambda m: self.root.after(0, self.status.set, m))
        except Exception as e:
            self.status.set(f"Impossibile aprire «{name}»: {e}")
            return
        self.status.set(f"Ascolto «{name}» con {self.engine.name}… La base parte dopo ~5 secondi.")
        if self.track_info and not self.paused:
            self._on_track(self.track_info, "già in riproduzione")

    def open_file(self):
        from tkinter import filedialog
        path = filedialog.askopenfilename(title="Scegli un brano",
                                          filetypes=[("Audio", "*.mp3 *.wav *.m4a *.aiff *.aif *.flac *.ogg"), ("Tutti", "*")])
        if not path:
            return
        self.stop()
        self.status.set("Analizzo il brano… (qualche secondo)")

        def work():
            try:
                import librosa
                y, _ = librosa.load(path, sr=OUT_SR, mono=False)
                y = np.atleast_2d(y)
                stereo = (np.vstack([y, y]) if y.shape[0] == 1 else y[:2]).T.astype(np.float32).copy()
                y22 = librosa.resample(stereo.mean(axis=1), orig_sr=OUT_SR, target_sr=SR)
                beats, pos = analyse_file(y22)
                self.root.after(0, self._file_ready, stereo, beats, pos, os.path.basename(path))
            except Exception as e:
                self.root.after(0, self.status.set, f"Errore nel file: {e}")
        threading.Thread(target=work, daemon=True).start()

    def _file_ready(self, stereo, beats, pos, name):
        self.file_beats = (beats, pos)
        self.fi = 0
        self._reset_count()
        if len(beats) > 2:
            self.tr.reset()
            self.tr.base = float(np.polyfit(np.arange(len(beats)), beats, 1)[0])
        self.out.load(stereo)
        self.status.set(f"Riproduco «{name}» — {len(beats)} battiti" + (", con l'1 di battuta." if pos is not None else "."))

    def stop(self):
        self._save_tempo("analisi")
        self.song_row = None
        if self.inp:
            self.inp.stop()
            self.inp = None
        self.engine = None
        if self.out:
            self.out.stop_file()
        self.file_beats = None
        self._reset_count()
        self.draw()

    def quit(self):
        if self.watcher:
            self.watcher.stop()
        self.stop()
        if self.out:
            self.out.close()
        self.root.destroy()

    # ---- conteggio
    def _align(self, pos, m):
        """Fa coincidere il conteggio con la posizione nella battuta (pos ∈ 0..m-1)."""
        if pos is None or not self.auto.get() or (self.mode.get() == 6 and self.count > 0):
            return
        target = (pos + self.shift) % m
        d = (target - self.count) % m
        if d > m // 2:
            d -= m
        self.count += d

    def _save_style(self):
        self.prefs["base"] = self.style.get()
        save_prefs(self.prefs)
        if "oce" in self.style.get() and not VOICE_CACHE:
            self.status.set("La voce si sta ancora preparando: parte tra qualche secondo.")

    def schedule(self, pos, m, t_show):
        """Prepara un battito: suono programmato al campione, numero mostrato a t_show."""
        self.count += 1
        self._align(pos, m)
        n = self.mode.get()
        idx = self.count % n
        self.out.play_beat(idx, self.tr.period or 0.4, t_show, self.style.get(), self.gain())
        self.pending += 1
        ms = max(0, int((t_show - time.perf_counter()) * 1000))
        self.root.after(ms, self._show, idx, t_show, pos, m)

    def _show(self, idx, t, pos, m):
        self.pending = max(0, self.pending - 1)
        self.idx, self.last_shown, self.last_pos, self.last_m = idx, t, pos, m
        self.pulse = time.perf_counter()
        self.draw()

    def post(self, fn, *a):
        """Da un thread qualsiasi: esegui fn(*a) nel thread dell'interfaccia."""
        self.ui_q.put((fn, a))

    def tick(self):
        try:
            while not self.ui_q.empty():
                fn, a = self.ui_q.get_nowait()
                try:
                    fn(*a)
                except Exception as e:      # pragma: no cover
                    log(f"errore interfaccia: {e}")
            self._tick()
        finally:
            self.root.after(4, self.tick)

    def new_song(self):
        """Forza il riaggancio da zero (anche se il tempo era bloccato a mano)."""
        if not self.engine or self.file_beats is not None:
            return
        self.lock.set(False)
        self.tr.locked = False
        self.tr.reset_req = True       # lo esegue il thread di analisi, che azzera anche i buffer

    def _watch_song(self):
        if self.tr.song_id != self.seen_song:
            self.seen_song = self.tr.song_id
            self.seen_lock = False
            self._reset_count()
            self.draw()
            if self.engine:
                self.status.set("Nuovo brano: riaggancio il tempo…")
        if self.tr.song_lock and not self.seen_lock and self.tr.period:
            self.seen_lock = True
            src = " dallo storico" if self.tr.from_hint else ""
            self.status.set(f"Tempo del brano agganciato{src}: {round(60 / self.tr.period)} BPM "
                            "(resta fisso fino al prossimo brano — ↻ Nuovo brano per rifarlo).")
            self._save_tempo("analisi")
            self.draw()

    def _tick(self):
        now = time.perf_counter()
        if self.file_beats is None:
            self._watch_song()
        if self.pulse and now - self.pulse > 0.09:
            self.pulse = 0
            self.draw()
        off = self.offset.get() / 1000
        if self.file_beats is not None:
            beats, pos = self.file_beats
            ft = self.out.file_time() + off
            while self.fi < len(beats) and beats[self.fi] - ft <= self.LOOK:
                dt = beats[self.fi] - ft
                if dt > -0.1:
                    self.schedule(None if pos is None else int(pos[self.fi]) % 4, 4, now + max(0.0, dt))
                self.fi += 1
            return
        if self.paused:                 # Apple Music in pausa: niente conteggio né base
            return
        P, A = self.tr.period, self.tr.anchor
        if not P or A is None:
            return
        shift_t = off + (self.engine.latency if self.engine else 0.0)   # griglia → istante mostrato
        nxt = A + math.ceil((self.last_sched + 0.5 * P - A) / P) * P
        t_show = nxt - shift_t
        if now - t_show > P:            # siamo rimasti indietro: riaggancia
            self.last_sched = A + math.floor((now + shift_t - A) / P) * P
            return
        if t_show - now <= self.LOOK:
            self.last_sched = nxt
            if t_show >= now - 0.03:
                self.schedule(self.tr.pos(nxt), self.tr.meter_eff(), t_show)

    def is_one(self):
        P = self.tr.period or 0.4
        recent = time.perf_counter() - self.last_shown < 0.5 * P
        self.count = self.pending if recent else self.pending - 1
        m = self.last_m
        if self.last_pos is not None:
            p = self.last_pos if recent else (self.last_pos + 1) % m
            self.shift = (-p) % m
        if recent:
            self.idx = 0
            self.draw()

    def flip(self):
        self.count += 1
        self.shift += 1
        if self.idx is not None:
            self.idx = (self.idx + 1) % self.mode.get()
        self.draw()

    def tap(self):
        t = time.perf_counter()
        if self.taps and t - self.taps[-1] > 2:
            self.taps = []
        self.taps.append(t)
        self.taps = self.taps[-8:]
        if len(self.taps) >= 3 and self.file_beats is None:
            d = sorted(np.diff(self.taps))
            p = d[len(d) // 2]
            lat = self.engine.latency if self.engine else 0.0
            self.tr.base, self.tr.user_factor, self.tr.auto_factor = p, 1.0, 1.0
            self.tr.anchor = t + self.offset.get() / 1000 + lat
            self.last_sched = self.tr.anchor
            self.tr.locked = True
            self.lock.set(True)
            if self.song_row and self.engine:
                self.storico.set_bpm(self.song_row["id"], 60 / p, "tuo")
            self.status.set(f"Tempo battuto a mano: {round(60 / p)} BPM (bloccato — togli «Blocca tempo» per tornare all'automatico).")

    def scale_tempo(self, f):
        """f = 2 → ÷2 (periodo doppio), f = 0.5 → ×2. In ascolto live impara la tua fascia di tempo."""
        if not self.tr.base or not self.tr.period:
            return
        shown = 60 / self.tr.period
        # impara il limite solo da una correzione "pulita": tempo già fissato dall'analisi
        # (non mentre cerca) e davvero veloce. Un ÷2 su una ballata non deve cambiare gli altri brani.
        learn = self.tr.song_lock and not self.tr.user_set and not self.tr.from_hint
        if self.file_beats is None:
            self.tr.user_scale(f)
        else:
            self.tr.user_factor *= f
        if self.engine and self.file_beats is None:
            new = self.tr.pref_max
            if learn and f == 2 and shown >= 150:   # sopra ~shown preferisci la metà
                new = max(140.0, min(self.tr.pref_max, shown * 0.9))
            elif f == 0.5 and shown * 2 > self.tr.pref_max:   # il doppio era giusto: alza il limite
                new = min(float(MAX_BPM), shown * 2 * 1.08)
            if round(new) != round(self.tr.pref_max):
                self.tr.pref_max = new
                self.prefs["max_bpm"] = round(new)
                save_prefs(self.prefs)
                self.status.set(f"Ricorderò: sopra {round(new)} BPM conto a metà tempo. "
                                "(×2 su un brano più veloce alza il limite.)")
            log(f"utente {'÷2' if f == 2 else '×2'}: {shown:.0f} → {60 / self.tr.period:.0f} BPM, "
                f"limite {self.tr.pref_max:.0f}")
            if self.song_row:                   # questo brano lo conti così: lo ricordo
                self.storico.set_bpm(self.song_row["id"], 60 / self.tr.period, "tuo")
                self.song_row["bpm"] = 60 / self.tr.period
        self.draw()

    # ---- disegno
    def draw(self):
        cv = self.cv
        W, H = max(cv.winfo_width(), 200), max(cv.winfo_height(), 200)
        cv.delete("all")
        n = self.mode.get()
        idx = None if self.idx is None else self.idx % n
        col = self.MUTE if idx is None else (self.ONE if idx % 2 == 0 else self.TWO)
        big = int(min(W * 0.42, H * 0.55) * (1.1 if self.pulse else 1.0))
        cv.create_text(W / 2, H * 0.42, text=str(idx + 1) if idx is not None else "·",
                       fill=col, font=("Helvetica Neue", -big, "bold"))
        cv.create_text(W / 2, H * 0.75, text=STEPS[n][idx] if idx is not None else "",
                       fill=self.MUTE, font=("Helvetica Neue", -max(18, int(H * 0.05))))
        r = max(8, int(min(W, H) * 0.02))
        gap = r * 3
        x0 = W / 2 - (n - 1) * gap / 2
        for i in range(n):
            x = x0 + i * gap
            fill = (self.ONE if i % 2 == 0 else self.TWO) if i == idx else ""
            cv.create_oval(x - r, H * 0.86 - r, x + r, H * 0.86 + r, outline=self.LINE, width=2, fill=fill)
        P = self.tr.period
        cv.create_text(18, 16, anchor="nw", text="BPM", fill=self.MUTE, font=("Helvetica Neue", -14))
        cv.create_text(18, 34, anchor="nw", text=str(round(60 / P)) if P else "—", fill=self.INK,
                       font=("Helvetica Neue", -40, "bold"))
        if self.track_key and self.file_beats is None:
            t = f"♪ {self.track_key[1]} — {self.track_key[0]}"
            if len(t) > 70:
                t = t[:69] + "…"
            cv.create_text(W / 2, 16, anchor="n", text=t, fill=self.INK, font=("Helvetica Neue", -15))
            sub = "⏸ pausa" if self.paused else self.hint_src
            if sub:
                cv.create_text(W / 2, 36, anchor="n", text=sub, fill=self.MUTE, font=("Helvetica Neue", -12))
        if self.engine and self.file_beats is None:
            st = ("bloccato a mano" if self.tr.locked else
                  "● fisso dallo storico" if self.tr.song_lock and self.tr.from_hint else
                  "● fisso per il brano" if self.tr.song_lock else "cerco il tempo…")
            cv.create_text(18, 84, anchor="nw", text=st, fill=self.TWO if self.tr.song_lock else self.MUTE,
                           font=("Helvetica Neue", -13))
        eng = "File (analisi completa)" if self.file_beats is not None else (self.engine.name if self.engine else "")
        cv.create_text(W - 18, 16, anchor="ne", text=eng, fill=self.MUTE, font=("Helvetica Neue", -14))
        cw = 120
        cv.create_text(W - 24 - cw, 42, anchor="e", text="aggancio", fill=self.MUTE, font=("Helvetica Neue", -12))
        cv.create_rectangle(W - 18 - cw, 38, W - 18, 46, fill=self.LINE, outline="")
        conf = 1.0 if self.file_beats is not None else self.tr.conf
        if conf > 0:
            cv.create_rectangle(W - 18 - cw, 38, W - 18 - cw + cw * conf, 46, fill=self.TWO, outline="")
        if self.inp:
            cv.create_text(W - 24 - cw, 55, anchor="e", text="livello", fill=self.MUTE, font=("Helvetica Neue", -12))
            lv = min(1.0, self.inp.level * 8)
            cv.create_rectangle(W - 18 - cw, 52, W - 18 - cw + cw * lv, 56, fill=self.ONE, outline="")

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    App().run()
