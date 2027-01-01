"""The microphone and the voice, in a process of their own. Off means this process is gone, so the microphone is too.

Everything said is turned into text here, on this computer, and thrown away unless it starts with "Claude". Reads one
JSON object per line on stdin ({"say"}, {"hush"}, {"listen"}), writes one per line on stdout ({"ready"}, {"woke"},
{"heard"}, {"spoke"}, {"error"}). Ends by itself when Carmen does (stdin closes)."""
import json
import os
import queue
import re
import sys
import threading
import time

import dim
import wake

RATE = 16000
GATE_SECONDS = 2.5              # the name comes first, so only this much is written down of what isn't for Claude
SILENCE = 0.5                   # a stretch of speech is handed over this long after it ended
ECHO = 0.4                      # the room still carries Claude's voice this long after it stops
AWAKE_SECONDS = 8               # after only the name, or a question from Claude, the next sentence counts too
ASR = "sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8"
TTS = "kokoro-multi-lang-v1_0"
PACE = 0.8                      # this voice talks faster by itself than the one the speed was made for
WHO = "nemo_en_titanet_small.onnx"


def emit(**what):
    sys.stdout.write(json.dumps(what) + "\n")
    sys.stdout.flush()


def speakable(text):
    """Text as it is read out: no marks or addresses, and clock times the way people say them."""
    text = re.sub(r"```.*?```", " ", str(text), flags=re.S)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", "the link", text)

    def clock(match):
        hour, minute = int(match[1]), match[2]
        return f"{hour % 12 or 12}" + ("" if minute == "00" else f" {'oh ' if minute[0] == '0' else ''}{int(minute)}") + (
            " o'clock" if minute == "00" else "")
    text = re.sub(r"\b([01]?\d|2[0-3]):([0-5]\d)\b(?:\s?[ap]\.?m\.?)?", clock, text, flags=re.I)
    text = re.sub(r"\b(\d+)\s?[-–]\s?(\d+)\b", r"\1 to \2", text)
    text = re.sub(r"(?<=\d)\s?min\b", " minutes", text)
    text = re.sub(r"[*_#`>|]+", "", text)
    return " ".join(text.split())


def sentences(text):
    out = [s for s in re.split(r"(?<=[.!?:])\s+", speakable(text)) if re.search(r"\w", s)]
    if out and len(out[0]) > 60:                     # a long first one starts sooner from its first comma
        cut = re.match(r"(.{18,}?[,;])\s+(.+)", out[0])
        out[:1] = list(cut.groups()) if cut else out[:1]
    return out


def _words(text):
    """The different words in a text."""
    return set(re.findall(r"[a-z']+", str(text).lower()))


GUESS_SECONDS = 0.8


class Likeness:
    """Knows his voice from what he said while teaching it. Until then everyone is him."""

    def __init__(self, embed, path):
        self._embed, self._path, self._him, self.last = embed, path, None, 0
        self.also = ()
        self.load()

    def load(self):
        try:
            with open(self._path, encoding="utf-8") as f:
                self._him = json.load(f)
            self.also = tuple(self._him.get("also", ()))
        except (OSError, ValueError, AttributeError):
            self._him = None

    @property
    def known(self):
        return self._him is not None

    def __call__(self, samples):
        if not self._him:
            return True
        short = len(samples) < 1.3 * RATE               # a word or two says little about who it was
        self.last = _alike(self._embed(samples), self._him["voice"])
        return self.last >= self._him["leastShort" if short else "least"]


def _alike(a, b):
    return sum(x * y for x, y in zip(a, b))


def _middle(vectors):
    total = [sum(v) for v in zip(*vectors)]
    size = sum(x * x for x in total) ** 0.5 or 1
    return [x / size for x in total]


class Teacher:
    """Has him say the name in a few ways and a few sentences, and keeps what his voice is like and how the name comes out."""
    STEPS = (("name", "Say \"Claude\", the way you normally would."), ("name", "Again, in a lower voice."), ("name", "Again, higher."),
             ("name", "Now quietly."), ("name", "Now fast."), ("name", "Say \"Hey Claude\"."),
             ("other", "Now words that are not the name, in one go: cup, could, crowd, cloud, club."),
             ("talk", "Say: Claude, move my research twenty minutes back."),
             ("talk", "Say: Claude, search for binary search on YouTube."),
             ("talk", "Last one. Tell me anything for about five seconds."))

    def __init__(self, write, embed, path, tell=emit):
        self._write, self._embed, self._path, self._tell = write, embed, path, tell
        self.at, self._got = 0, []
        self._ask()

    def _ask(self, before=""):
        self._tell(teach=before + self.STEPS[self.at][1], at=self.at + 1, of=len(self.STEPS))

    @property
    def over(self):
        return self.at >= len(self.STEPS)

    def hear(self, samples):
        kind, seconds = self.STEPS[self.at][0], len(samples) / RATE
        text = self._write(samples)
        if kind == "name" and (seconds > 3 or len(text.split()) > 3):
            return self._ask("Only the name. ")
        if kind == "talk" and (seconds < 1.3 or not text):
            return self._ask("A bit longer. ")
        self._got.append((kind, text, self._embed(samples)))
        self.at += 1
        if not self.over:
            return self._ask()
        return self._keep()

    def _keep(self):
        talk, names = [v for k, _, v in self._got if k == "talk"], [v for k, _, v in self._got if k == "name"]
        voice = _middle(talk)
        among = min(_alike(v, _middle([o for o in talk if o is not v])) for v in talk)
        if among < 0.35:
            self._tell(taught="That was too noisy to learn from. Try again somewhere quieter.", ok=False)
            return
        other = set().union(*(_words(t) for k, t, _ in self._got if k == "other"))
        also, knew = set(), 0
        for kind, text, _ in self._got:
            if kind != "name":
                continue
            words = [w for w in re.findall(r"[a-z']+", text.lower()) if w not in ("hey", "hay", "a", "he")]
            knew += wake.meant(text) is not None
            if len(words) == 1 and wake.NEAR.match(words[0]) and words[0] not in wake.COMMON | wake._SURE and words[0] not in other:
                also.add(words[0])
        caught = sum(wake.meant(t, also) is not None for k, t, _ in self._got if k == "name")
        likely = sorted(_alike(v, voice) for v in names)
        with open(self._path, "w", encoding="utf-8") as f:
            json.dump({"voice": [round(float(x), 5) for x in voice], "least": max(0.4, min(0.5, among - 0.1)),
                       "leastShort": max(0.25, min(0.35, likely[1] - 0.08)), "also": sorted(also)}, f)
        self._tell(taught=f"Got it. I caught your name for me {caught} out of {len(names)} times"
                          f"{f', up from {knew}' if caught > knew else ''}, and I'll only listen to you.", ok=True)


class Ears:
    """Decides what to do with each stretch of speech. `write` turns samples into text."""

    def __init__(self, write, tell=emit, clock=time.monotonic, like_him=None):
        self._write, self._tell, self._clock = write, tell, clock
        self.like_him = like_him or (lambda samples: True)
        self.guess = False                      # he switched on: no name needed when it sounds like it is for Claude
        self.also = ()                          # ways the name is written down when he says it
        self._awake_until, self.speaking = 0, False
        self._ended, self._saying, self.fresh = -1e9, set(), False
        self._half = None                       # a sentence he hasn't finished
        self.cut = None                         # while Claude is held because somebody talked over it: what to do with what was said

    def says(self, text):
        """Claude starts talking: the microphone hears that too."""
        self.speaking, self._saying = True, _words(text)

    def spoke(self, asked):
        """Claude finished a sentence. If it asked him something, or he had just called it, he gets his time to answer."""
        self.speaking, self.fresh, self._ended = False, True, self._clock()
        if asked or self._awake_until:
            self.expect()

    def _hand_over(self, written, **what):
        """Something for Claude. `written` is all that was written down: whether it ended is in there.
        When it breaks off in the middle of a sentence, the rest is waited for and put behind it."""
        kind = "heard" if "heard" in what else "guess"
        if self._half:
            first = self._half
            what[kind] = f"{first['text'].rstrip(' .,')} {what[kind]}"
            kind = "heard" if "heard" in (kind, first["kind"]) else "guess"
        text = what.get("heard") or what.get("guess")
        end = written.strip()[-1:]
        seconds = wake.waits(text + end if end in (".", "?", "!") and text[-1:] not in ".?!" else text)
        if seconds < 1 and kind == "guess" and not self._half and not wake.request(text):
            seconds = 0                          # just talk, not the start of a question
        if seconds and (not self._half or self._half["parts"] < 4):
            self._half = {"text": text, "kind": kind, "until": self._clock() + seconds, "parts": self._half["parts"] + 1 if self._half else 1}
            return
        self._half = None
        self._tell(**({"heard": text} if kind == "heard" else {"guess": text, "kind": wake.request(text)}))

    def tick(self, talking):
        """Nothing came after the half sentence: then that was it."""
        if self._half and not talking and self._clock() > self._half["until"]:
            half, self._half = self._half, None
            self._tell(**({"heard": half["text"]} if half["kind"] == "heard" else {"guess": half["text"], "kind": wake.request(half["text"])}))

    def over_it(self, samples):
        """Said while Claude was talking, which is quiet now. True if it stays quiet."""
        text = self._write(samples).strip()
        words = _words(text)
        own = bool(words) and words <= self._saying
        short = len(samples) < 1.6 * RATE
        his = self.like_him(samples) or (short and getattr(self.like_him, "last", 0) >= 0.2)     # a word or two is hard to tell
        # a short burst over its voice means "stop", also when the word itself came out wrong
        if not own and (wake.cuts_off(text) or (his and short and 0 < len(words) <= 2 and not wake.request(text))):
            self.expect()
            self._tell(stop=True, said=text, over=True)
            return True
        if not words or own or not his:
            return False
        said = wake.meant(text, self.also)
        said = wake.called(text) if said is None else said
        self._hand_over(text, heard=said or text)
        return True

    def catch_stop(self, samples):
        """The last moment of sound while Claude is talking. A "stop" in it that Claude isn't saying itself is his, however
        quietly he said it: waiting for him to be louder than the speakers misses it."""
        said = _words(self._write(samples)) & {"stop", "shut", "quiet", "shush", "hush", "enough"}
        if not said - self._saying:
            return False
        self.expect()
        self._tell(stop=True, said=" ".join(sorted(said - self._saying)), over=True)
        return True

    def _maybe(self, samples, text):
        """Nobody was named. Only his own voice, and only a question or an order, goes on to be judged."""
        if len(samples) < GUESS_SECONDS * RATE or not getattr(self.like_him, "known", True):
            return
        if not self.like_him(samples):
            if self.guess:
                self._tell(other=round(getattr(self.like_him, "last", 0), 2))
            return
        text = (self._write(samples) if text is None else text).strip()
        if not re.search(r"\w", text):
            return
        named = wake.called(text)
        if named is not None and not wake.is_stop(named):
            self._hand_over(text, heard=named) if named else self._tell(woke=True)
        elif named is not None or (wake.is_stop(text) and len(text.split()) > 1):
            self._tell(stop=True, said=text)
        elif self.guess or self._half:
            self._hand_over(text, guess=text)

    def expect(self):
        """What he says next is for Claude, without the name."""
        self._awake_until = self._clock() + AWAKE_SECONDS

    def hear(self, samples):
        if self.cut:                            # he talked over it
            then, self.cut = self.cut, None
            return then(self.over_it(samples))
        began = self._clock() - len(samples) / RATE - SILENCE
        echo = self.speaking or began < self._ended + ECHO
        awake = bool(self._awake_until) and began < self._awake_until and not echo
        if self._awake_until and not awake and not echo:
            self._awake_until = 0
        gate = int(GATE_SECONDS * RATE)
        text = None
        if not awake:
            known = getattr(self.like_him, "known", False)
            if known and not echo and len(samples) >= 1.3 * RATE and not self.like_him(samples):
                return self._tell(other=round(getattr(self.like_him, "last", 0), 2)) if self.guess else None     # cheaper than writing it down
            text = self._write(samples if known and not echo else samples[:gate])
            if wake.meant(text, self.also) is None and not echo and (self.guess or getattr(self.like_him, "known", False)):
                return self._maybe(samples, text if known or len(samples) <= gate else None)
            if wake.meant(text, self.also) is None or (echo and _words(text) <= self._saying):
                return
        if text is None or (len(samples) > gate and not (not awake and known and not echo)):
            text = self._write(samples)
        said = wake.meant(text, self.also)
        if said is None:
            if not awake:
                return
            said = text.strip()
        if not re.search(r"\w", said) and awake and not re.search(r"\w", text):
            return                              # a cough, a door
        if not wake.is_stop(said) and not self.like_him(samples):
            return                              # somebody else, a video, or Claude itself
        if wake.is_stop(said):
            self._awake_until = 0
            self._tell(stop=True, said=said)
        elif not said:
            self.expect()
            self._tell(woke=True)
        else:
            self._awake_until = 0
            self._hand_over(text, heard=said)


NO_MIC = "no microphone is on. Plug it in or turn it on, I keep looking"


class Microphone:
    """Opens the microphone. Which devices there are is looked up only once by the sound library, so one that was off when Carmen
    started never came back: when opening fails, the list is made new and it is tried again."""

    def __init__(self, sd):
        self._sd = sd
        self.playing = threading.Lock()                  # a new list cuts off everything that is playing or recording

    def _again(self):
        if not self.playing.acquire(blocking=False):
            return False
        try:
            self._sd._terminate()
            self._sd._initialize()
            return True
        finally:
            self.playing.release()

    def _any(self):
        """None for the one Windows uses, a number when it has chosen none, or False when there is none."""
        try:
            self._sd.query_devices(kind="input")
            return None
        except Exception:
            try:
                return next((i for i, d in enumerate(self._sd.query_devices()) if d["max_input_channels"] > 0), False)
            except Exception:
                return False

    def open(self, took):
        want = dict(samplerate=RATE, channels=1, dtype="float32", blocksize=512, callback=took)
        try:
            return self._sd.InputStream(**want)
        except Exception:
            if not self._again():
                raise
        which = self._any()
        if which is False:
            raise RuntimeError(NO_MIC)
        return self._sd.InputStream(**want, **({} if which is None else {"device": which}))


class Held:
    """Hold to talk: the microphone is opened when the key goes down and closed when it comes up, and not otherwise."""
    SECONDS = 60                                 # a key stuck down doesn't record for ever

    def __init__(self, open_mic, done, failed):
        self._open, self._done, self._failed = open_mic, done, failed
        self._stream, self._pieces = None, []

    def press(self):
        if self._stream is not None:
            return
        self._pieces = []

        def took(data, frames, _time, _status):
            if len(self._pieces) * 512 < self.SECONDS * RATE:
                self._pieces.append(data[:, 0].copy())
        try:
            self._stream = self._open(took)
            self._stream.start()
        except Exception as e:
            self._stream = None
            self._failed(e)

    def release(self):
        stream, self._stream = self._stream, None
        if stream is None:
            return
        stream.stop()
        stream.close()
        if len(self._pieces) * 512 >= RATE // 3:        # a tap says nothing
            self._done(self._pieces)


class Barge:
    """Hears him start to talk while Claude is talking. The speakers reach the microphone too, so it learns how loud Claude's own
    voice arrives there and only counts what is clearly more than that."""
    OVER, NEEDED, WINDOW = 1.7, 5, 8             # times louder than expected, in 5 of 8 pieces of 32 ms

    def __init__(self):
        self._played, self._noise, self._share, self._loud = [], 0.004, None, []
        self._wrong = 0

    def played(self, when, level):
        """`when` this piece leaves the speakers, and how loud it is."""
        self._played.append((when, level))
        del self._played[:-400]

    def silence(self, level):
        """What the room sounds like when Claude is quiet."""
        self._noise += (min(level, 4 * self._noise + 0.002) - self._noise) * 0.02
        self._loud = []

    def heard(self, now, level):
        own = max((v for t, v in self._played if now - 0.45 <= t <= now + 0.05), default=0.0)
        first = self._played[0][0] if self._played else now
        learning = self._share is None or now - first <= 0.5
        expected = (self._share or 0) * own
        loud = level > 0.006 and level > (self.OVER + 0.8 * self._wrong) * expected + 3 * self._noise
        if own > 0.03 and (learning or not loud):        # what is clearly more than its own voice is his: nothing to learn from
            share = level / own
            old = self._share or 0.0
            self._share = max(old, share) if learning else old + (share - old) * (0.15 if share > old else 0.004)
        self._loud = [] if learning else (self._loud + [loud])[-self.WINDOW:]
        return sum(self._loud) >= self.NEEDED

    def was(self, him):
        """Whether the last time it thought so it was right."""
        self._wrong = 0 if him else min(4, self._wrong + 1)
        self._loud, self._played = [], []


class Meter:
    """How loud he is while he talks to it, for the bar on his screen. Nothing for other people or for Claude's own voice."""
    CHECK, EVERY = 0.5, 2                         # seconds of speech before it is sure who it is; pieces of 32 ms per message

    def __init__(self, tell=emit):
        self._tell, self._pieces, self._shown, self._his = tell, 0, False, None

    def piece(self, talking, level, sure, is_him):
        """`sure`: whatever he says now is for Claude. `is_him()` is asked once per stretch of speech."""
        if not talking:
            if self._shown:
                self._tell(level=0)
            self._pieces, self._shown, self._his = 0, False, None
            return
        self._pieces += 1
        if self._his is None and not sure and self._pieces * 0.032 >= self.CHECK:
            self._his = bool(is_him())
        if (sure or self._his) and self._pieces % self.EVERY == 0:
            self._shown = True
            self._tell(level=round(max(0.01, min(1.0, level * 9)), 2))


class Mouth:
    """Says things one after another, a sentence at a time so it starts quickly and can be cut off, or held and gone on with."""

    def __init__(self, make, play, done=lambda text: None, start=lambda text: None):
        self._make, self._play, self._done, self._start = make, play, done, start
        self._todo, self._hush, self._go = queue.Queue(), threading.Event(), threading.Event()
        self._held = False
        self._go.set()
        threading.Thread(target=self._run, daemon=True).start()

    def say(self, text):
        self._todo.put(text)

    def hush(self):
        while not self._todo.empty():
            try:
                self._todo.get_nowait()
            except queue.Empty:
                break
        self._held = False
        self._hush.set()
        self._go.set()

    def hold(self):
        """Quiet at once, but not over: he may be saying something."""
        self._held = True
        self._go.clear()
        self._hush.set()

    def go_on(self):
        """It was nothing. The sentence it was in is said again."""
        if self._held:
            self._held = False
            self._hush.clear()
            self._go.set()

    def _run(self):
        while True:
            text = self._todo.get()
            self._go.wait()
            self._hush.clear()
            self._start(text)
            for sentence in sentences(text):
                while True:
                    if self._hush.is_set() and not self._held:
                        break
                    samples, rate = self._make(sentence)
                    self._play(samples, rate, self._hush)
                    if not self._held and self._go.is_set():
                        break
                    self._go.wait()
                    self._start(text)
                if self._hush.is_set():
                    break
            self._done(text)


def main(folder):
    import numpy as np
    import sherpa_onnx as so
    import sounddevice as sd

    def at(*parts):
        return os.path.join(folder, *parts)
    threads = max(1, min(4, (os.cpu_count() or 2) // 2))
    hot = at("name.txt")
    with open(hot, "w", encoding="utf-8") as f:
        f.write("Claude\n")
    written, heard, listening = None, queue.Queue(maxsize=600), {"on": False}

    def load_voice(british):
        return so.OfflineTts(so.OfflineTtsConfig(model=so.OfflineTtsModelConfig(kokoro=so.OfflineTtsKokoroModelConfig(
            model=at(TTS, "model.onnx"), voices=at(TTS, "voices.bin"), tokens=at(TTS, "tokens.txt"), data_dir=at(TTS, "espeak-ng-data"),
            lexicon=at(TTS, f"lexicon-{'gb' if british else 'us'}-en.txt")), num_threads=max(threads, min(6, os.cpu_count() or 2)))))
    pace, loaded = {"speed": 1.3, "voice": 3}, {"british": None, "voice": None}

    speaking = threading.Lock()

    def make(sentence):
        number = pace["voice"]
        british = 20 <= number <= 27                        # each accent has its own way of saying words
        if loaded["british"] != british:
            loaded.update(voice=load_voice(british), british=british)
        audio = loaded["voice"].generate(sentence, sid=number, speed=pace["speed"] * PACE)
        return np.array(audio.samples, dtype=np.float32), audio.sample_rate

    dimmer = dim.Dimmer(at("dimmed.json"))

    meter = Meter()
    barge, first_sound = Barge(), {"emit": False}

    mic = Microphone(sd)

    def play(samples, rate, hush):
        dimmer.down()
        with mic.playing, sd.OutputStream(samplerate=rate, channels=1, dtype="float32", latency="low") as out:
            if first_sound["emit"]:
                first_sound["emit"] = False
                emit(sound=True)
            step = rate // 20
            for i in range(0, len(samples), step):
                if hush.is_set():
                    return
                piece = samples[i:i + step]
                barge.played(time.monotonic() + float(out.latency), float(np.sqrt(np.mean(piece ** 2))))
                out.write(piece.reshape(-1, 1))

    def write(samples):
        stream = written.create_stream()
        stream.accept_waveform(RATE, samples)
        written.decode_stream(stream)
        return stream.result.text.strip()
    knows = so.SpeakerEmbeddingExtractor(so.SpeakerEmbeddingExtractorConfig(model=at(WHO), num_threads=threads))

    def embed(samples):
        stream = knows.create_stream()
        stream.accept_waveform(RATE, samples)
        stream.input_finished()
        vector = np.array(knows.compute(stream))
        return (vector / (np.linalg.norm(vector) or 1)).tolist()
    him = Likeness(embed, at("me.json"))
    ears = Ears(write, like_him=him)
    ears.also = him.also
    teaching = {"now": None, "was": False}

    asked = []

    def finished(_text):
        dimmer.up()
        ears.spoke(asked.pop(0) if asked else False)
        emit(spoke=True)
    def made(sentence):
        with speaking:
            return make(sentence)
    mouth = Mouth(made, play, finished, ears.says)

    def load_ears():
        return so.OfflineRecognizer.from_transducer(
            encoder=at(ASR, "encoder.int8.onnx"), decoder=at(ASR, "decoder.int8.onnx"), joiner=at(ASR, "joiner.int8.onnx"),
            tokens=at(ASR, "tokens.txt"), num_threads=threads, model_type="nemo_transducer",
            decoding_method="modified_beam_search", max_active_paths=4, hotwords_file=hot, hotwords_score=0.3,       # more, and "cup" and "cool" become Claude too
            modeling_unit="bpe", bpe_vocab=at(ASR, "bpe.vocab"))

    def listen():
        nonlocal written
        config = so.VadModelConfig()
        config.silero_vad.model = at("silero_vad.onnx")
        config.silero_vad.min_silence_duration = SILENCE
        config.silero_vad.max_speech_duration = 25
        config.sample_rate = RATE
        while True:
            if not listening["on"]:
                time.sleep(0.2)
                continue
            try:
                written = written or load_ears()
                vad = so.VoiceActivityDetector(config, buffer_size_in_seconds=60)
                while not heard.empty():
                    heard.get_nowait()

                def took(data, _frames, _time, _status):
                    try:
                        heard.put_nowait(data[:, 0].copy())
                    except queue.Full:
                        pass
                with mic.open(took):
                    emit(listening=True)
                    quiet, fed, lately, held, checked = time.monotonic(), 0, np.zeros(0, dtype=np.float32), 0.0, 0.0
                    while listening["on"]:
                        try:
                            chunk = heard.get(timeout=1)
                            vad.accept_waveform(chunk)
                            lately = np.concatenate((lately, chunk))[-RATE * 30:]
                            fed += len(chunk)
                            quiet = time.monotonic()
                            if ears.fresh:                   # Claude just stopped: what it said is not the start of his answer
                                ears.fresh = False
                                vad, fed, lately = so.VoiceActivityDetector(config, buffer_size_in_seconds=60), 0, lately[:0]
                            ears.tick(vad.is_speech_detected())
                            level = float(np.sqrt(np.mean(chunk ** 2)))
                            if teaching["now"] is None:
                                meter.piece(vad.is_speech_detected() and (not ears.speaking or ears.cut is not None), level,
                                            bool(ears._awake_until) or ears.cut is not None, lambda: him.known and him(lately[-RATE:]))
                            mine = False
                            if ears.speaking and ears.cut is None and teaching["now"] is None and vad.is_speech_detected() and quiet - checked > 0.4:
                                checked = quiet
                                if ears.catch_stop(lately[-RATE * 3 // 2:]):
                                    mouth.hush()
                                    vad, fed, lately = so.VoiceActivityDetector(config, buffer_size_in_seconds=60), 0, lately[:0]
                                else:                        # not loud enough over the speakers, but it is his voice
                                    mine = him.known and him(lately[-RATE:])
                            if not ears.speaking:
                                barge.silence(level)
                            elif teaching["now"] is None and ears.cut is None and (barge.heard(quiet, level) or mine):
                                mouth.hold()                 # quiet within a third of a second, then see what it was
                                dimmer.up()
                                vad, before = so.VoiceActivityDetector(config, buffer_size_in_seconds=60), lately[-RATE // 2:]
                                for k in range(0, len(before) - 511, 512):
                                    vad.accept_waveform(before[k:k + 512])
                                fed, lately, held = len(before) // 512 * 512, before[:len(before) // 512 * 512], quiet

                                def decided(stays):
                                    barge.was(stays)
                                    mouth.hush() if stays else mouth.go_on()
                                ears.cut = decided
                            if ears.cut is not None and quiet - held > 1.4 and not vad.is_speech_detected() and vad.empty():
                                ears.cut = None              # a noise, a chair
                                barge.was(False)
                                mouth.go_on()
                        except queue.Empty:
                            if time.monotonic() - quiet > 5:
                                raise RuntimeError("the microphone went away") from None
                        while not vad.empty():
                            samples = np.array(vad.front.samples, dtype=np.float32)
                            first = vad.front.start - (fed - len(lately))
                            vad.pop()
                            if first > 0:                    # it cuts off the start of a word, and the name is the start
                                samples = np.concatenate((lately[max(0, first - RATE // 4):first], samples))
                            teacher = teaching["now"]
                            if teacher is None:
                                ears.heard_at = time.monotonic()
                                ears.hear(samples)
                                continue
                            teacher.hear(samples)
                            if teacher.over:
                                teaching["now"] = None
                                him.load()
                                ears.also = him.also
                                listening["on"] = teaching["was"]
                emit(listening=False)
            except Exception as e:                       # unplugged, or another program has it: keep trying quietly
                emit(error=f"I can't hear the microphone: {e}"[:200])
                time.sleep(5)
    threading.Thread(target=listen, daemon=True).start()

    def write_held(pieces):
        nonlocal written
        written = written or load_ears()
        text = write(np.concatenate(pieces))
        if re.search(r"\w", text):
            emit(**({"stop": True, "said": text} if wake.is_stop(text) else {"heard": text}))

    held_key = Held(mic.open, lambda pieces: threading.Thread(target=write_held, args=(pieces,), daemon=True).start(),
                    lambda error: emit(error=f"I can't hear the microphone: {error}"[:200]))
    emit(ready=True)

    def get_voice_ready():                               # loading it at his first question made that one seconds slower
        time.sleep(1)                                    # which voice he picked arrives first
        with speaking:
            make("Ready.")
    threading.Thread(target=get_voice_ready, daemon=True).start()
    for line in sys.stdin:
        try:
            order = json.loads(line)
        except ValueError:
            continue
        if "listen" in order:
            teaching["was"] = bool(order["listen"])
            listening["on"] = teaching["was"] or teaching["now"] is not None
        if "ptt" in order:
            if order["ptt"]:
                mouth.hush()
            held_key.press() if order["ptt"] else held_key.release()
        if "guess" in order:
            ears.guess = bool(order["guess"])
        if "teach" in order:
            mouth.hush()
            teaching["now"] = Teacher(write, embed, at("me.json")) if order["teach"] else None
            listening["on"] = bool(order["teach"]) or teaching["was"]
        if "voice" in order:
            pace["voice"] = max(0, min(53, int(order["voice"])))
        if order.get("speed"):
            pace["speed"] = max(0.8, min(1.8, float(order["speed"])))
        if order.get("hush"):
            asked.clear()
            mouth.hush()
        if order.get("say"):
            asked.append(bool(order.get("expect")))
            first_sound["emit"] = True
            mouth.say(str(order["say"])[:2000])
    dimmer.close()


if __name__ == "__main__":
    main(sys.argv[1])
