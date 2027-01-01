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
SILENCE = 0.55                  # a stretch of speech is handed over this long after it ended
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

    def says(self, text):
        """Claude starts talking: the microphone hears that too."""
        self.speaking, self._saying = True, _words(text)

    def spoke(self, asked):
        """Claude finished a sentence. If it asked him something, or he had just called it, he gets his time to answer."""
        self.speaking, self.fresh, self._ended = False, True, self._clock()
        if asked or self._awake_until:
            self.expect()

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
            self._tell(**({"heard": named} if named else {"woke": True}))
        elif named is not None or (wake.is_stop(text) and len(text.split()) > 1):
            self._tell(stop=True, said=text)
        elif self.guess:
            self._tell(guess=text, kind=wake.request(text))

    def expect(self):
        """What he says next is for Claude, without the name."""
        self._awake_until = self._clock() + AWAKE_SECONDS

    def hear(self, samples):
        began = self._clock() - len(samples) / RATE - SILENCE
        echo = self.speaking or began < self._ended + ECHO
        awake = bool(self._awake_until) and began < self._awake_until and not echo
        if self._awake_until and not awake and not echo:
            self._awake_until = 0
        gate = int(GATE_SECONDS * RATE)
        text = None
        if not awake:
            text = self._write(samples[:gate])
            if wake.meant(text, self.also) is None and not echo and (self.guess or getattr(self.like_him, "known", False)):
                return self._maybe(samples, text if len(samples) <= gate else None)
            if wake.meant(text, self.also) is None or (echo and _words(text) <= self._saying):
                return
        if text is None or len(samples) > gate:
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
            self._tell(heard=said)


class Mouth:
    """Says things one after another, a sentence at a time so it starts quickly and can be cut off."""

    def __init__(self, make, play, done=lambda text: None, start=lambda text: None):
        self._make, self._play, self._done, self._start = make, play, done, start
        self._todo, self._hush = queue.Queue(), threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def say(self, text):
        self._todo.put(text)

    def hush(self):
        while not self._todo.empty():
            try:
                self._todo.get_nowait()
            except queue.Empty:
                break
        self._hush.set()

    def _run(self):
        while True:
            text = self._todo.get()
            self._hush.clear()
            self._start(text)
            for sentence in sentences(text):
                if self._hush.is_set():
                    break
                samples, rate = self._make(sentence)
                self._play(samples, rate, self._hush)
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

    def make(sentence):
        number = pace["voice"]
        british = 20 <= number <= 27                        # each accent has its own way of saying words
        if loaded["british"] != british:
            loaded.update(voice=load_voice(british), british=british)
        audio = loaded["voice"].generate(sentence, sid=number, speed=pace["speed"] * PACE)
        return np.array(audio.samples, dtype=np.float32), audio.sample_rate

    dimmer = dim.Dimmer(at("dimmed.json"))

    def play(samples, rate, hush):
        dimmer.down()
        with sd.OutputStream(samplerate=rate, channels=1, dtype="float32") as out:
            step = rate // 20
            for i in range(0, len(samples), step):
                if hush.is_set():
                    return
                out.write(samples[i:i + step].reshape(-1, 1))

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
    mouth = Mouth(make, play, finished, ears.says)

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
                with sd.InputStream(samplerate=RATE, channels=1, dtype="float32", blocksize=512, callback=took):
                    emit(listening=True)
                    quiet, fed, lately = time.monotonic(), 0, np.zeros(0, dtype=np.float32)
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
                time.sleep(10)
    threading.Thread(target=listen, daemon=True).start()
    emit(ready=True)
    for line in sys.stdin:
        try:
            order = json.loads(line)
        except ValueError:
            continue
        if "listen" in order:
            teaching["was"] = bool(order["listen"])
            listening["on"] = teaching["was"] or teaching["now"] is not None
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
            mouth.say(str(order["say"])[:2000])
    dimmer.close()


if __name__ == "__main__":
    main(sys.argv[1])
