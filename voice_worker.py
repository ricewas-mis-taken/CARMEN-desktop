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

import wake

RATE = 16000
GATE_SECONDS = 2.5              # the name comes first, so only this much is written down of what isn't for Claude
AWAKE_SECONDS = 8               # after only the name, or a question from Claude, the next sentence counts too
ASR = "sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8"
TTS = "vits-piper-en_GB-alan-medium"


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
    text = re.sub(r"(?<=\d)\s?min\b", " minutes", text)
    text = re.sub(r"[*_#`>|]+", "", text)
    return " ".join(text.split())


def sentences(text):
    return [s for s in re.split(r"(?<=[.!?:])\s+", speakable(text)) if re.search(r"\w", s)]


class Ears:
    """Decides what to do with each stretch of speech. `write` turns samples into text."""

    def __init__(self, write, tell=emit, clock=time.monotonic):
        self._write, self._tell, self._clock = write, tell, clock
        self._awake_until, self.speaking = 0, False

    def spoke(self, asked):
        """Claude finished a sentence. If it asked him something, or he had just called it, he gets his time to answer."""
        self.speaking = False
        if asked or self._awake_until:
            self.expect()

    def expect(self):
        """What he says next is for Claude, without the name."""
        self._awake_until = self._clock() + AWAKE_SECONDS

    def hear(self, samples):
        began = self._clock() - len(samples) / RATE
        awake = bool(self._awake_until) and began < self._awake_until and not self.speaking
        if self._awake_until and not awake and not self.speaking:
            self._awake_until = 0
        gate = int(GATE_SECONDS * RATE)
        text = None
        if not awake:
            text = self._write(samples[:gate])
            if wake.meant(text) is None:
                return
        if text is None or len(samples) > gate:
            text = self._write(samples)
        said = wake.meant(text)
        if said is None:
            if not awake:
                return
            said = text.strip()
        if wake.is_stop(said):
            self._awake_until = 0
            self._tell(stop=True)
        elif not said:
            self.expect()
            self._tell(woke=True)
        else:
            self._awake_until = 0
            self._tell(heard=said)


class Mouth:
    """Says things one after another, a sentence at a time so it starts quickly and can be cut off."""

    def __init__(self, make, play, done=lambda text: None, start=lambda: None):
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
            self._start()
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
    voice = so.OfflineTts(so.OfflineTtsConfig(model=so.OfflineTtsModelConfig(vits=so.OfflineTtsVitsModelConfig(
        model=at(TTS, "en_GB-alan-medium.onnx"), tokens=at(TTS, "tokens.txt"), data_dir=at(TTS, "espeak-ng-data")),
        num_threads=threads)))

    def make(sentence):
        audio = voice.generate(sentence, sid=0, speed=1.1)
        return np.array(audio.samples, dtype=np.float32), audio.sample_rate

    def play(samples, rate, hush):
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
    ears = Ears(write)

    def started():
        ears.speaking = True

    asked = []

    def finished(_text):
        ears.spoke(asked.pop(0) if asked else False)
        emit(spoke=True)
    mouth = Mouth(make, play, finished, started)

    def load_ears():
        return so.OfflineRecognizer.from_transducer(
            encoder=at(ASR, "encoder.int8.onnx"), decoder=at(ASR, "decoder.int8.onnx"), joiner=at(ASR, "joiner.int8.onnx"),
            tokens=at(ASR, "tokens.txt"), num_threads=threads, model_type="nemo_transducer",
            decoding_method="modified_beam_search", max_active_paths=4, hotwords_file=hot, hotwords_score=1.5,
            modeling_unit="bpe", bpe_vocab=at(ASR, "bpe.vocab"))

    def listen():
        nonlocal written
        config = so.VadModelConfig()
        config.silero_vad.model = at("silero_vad.onnx")
        config.silero_vad.min_silence_duration = 0.7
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
                    quiet = time.monotonic()
                    while listening["on"]:
                        try:
                            vad.accept_waveform(heard.get(timeout=1))
                            quiet = time.monotonic()
                        except queue.Empty:
                            if time.monotonic() - quiet > 5:
                                raise RuntimeError("the microphone went away") from None
                        while not vad.empty():
                            samples = np.array(vad.front.samples, dtype=np.float32)
                            vad.pop()
                            ears.hear(samples)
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
            listening["on"] = bool(order["listen"])
        if order.get("hush"):
            asked.clear()
            mouth.hush()
        if order.get("say"):
            asked.append(bool(order.get("expect")))
            mouth.say(str(order["say"])[:2000])


if __name__ == "__main__":
    main(sys.argv[1])
