"""A sentence Sarvam never answers is said again, once, in its place (call 3fb137b3, 24 Dec: a question was never heard).
The real Pipecat service and its queues, with a fake socket: no network."""

import asyncio
import base64
import json

import pytest
from pipecat.frames.frames import EndFrame, TTSAudioRawFrame, TTSSpeakFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.frame_processor import FrameProcessor
from pipecat.workers.runner import WorkerRunner
from websockets.protocol import State

from pipecat_agent.tts import SteadySarvamTTS

pytestmark = [pytest.mark.integration]


class Socket:
    """Answers each text with one piece of audio that carries the text, unless `silent(text, nth socket)`."""

    def __init__(self, n, silent, sent):
        self.n, self.silent, self.sent, self.state, self.inbox = n, silent, sent, State.OPEN, asyncio.Queue()

    async def send(self, raw):
        msg = json.loads(raw)
        if msg["type"] == "text":
            text = msg["data"]["text"]
            self.sent.append((self.n, text))
            if not self.silent(text, self.n):
                audio = (text.encode() * 400)[:3200].ljust(3200, b"\0")
                self.inbox.put_nowait(json.dumps({"type": "audio", "data": {"audio": base64.b64encode(audio).decode()}}))
                self.inbox.put_nowait(json.dumps({"type": "event", "data": {"event_type": "final"}}))

    async def close(self):
        self.state = State.CLOSED
        self.inbox.put_nowait(None)

    def __aiter__(self):
        return self

    async def __anext__(self):
        item = await self.inbox.get()
        if item is None:
            raise StopAsyncIteration
        return item


class Ear(FrameProcessor):
    def __init__(self):
        super().__init__()
        self.heard = []

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if isinstance(frame, TTSAudioRawFrame):
            self.heard.append(frame.audio[:5].decode(errors="ignore"))
        await self.push_frame(frame, direction)


def _say(sentences, silent):
    async def go():
        sent, sockets = [], []
        tts, ear = SteadySarvamTTS(api_key="test", sample_rate=16000, stop_frame_timeout_s=0.3), Ear()

        async def connect(*args, **kwargs):
            sockets.append(Socket(len(sockets), silent, sent))
            return sockets[-1]

        tts._websocket_connect = connect
        worker = PipelineWorker(Pipeline([tts, ear]), params=PipelineParams(audio_out_sample_rate=16000), enable_rtvi=False,
                                idle_timeout_secs=None)
        await worker.queue_frames([TTSSpeakFrame(s) for s in sentences] + [EndFrame()])
        runner = WorkerRunner(handle_sigint=False)
        await runner.add_workers(worker)
        await asyncio.wait_for(runner.run(), 20)
        return ear.heard, sent, tts.said_again

    return asyncio.run(go())


def test_a_lost_sentence_is_said_again_in_its_place():
    heard, sent, again = _say(["first one.", "lost! one.", "third one."], lambda t, n: t.startswith("lost!") and n == 0)
    assert heard == ["first", "lost!", "third"] and again == 1
    assert [n for n, t in sent if t.startswith("lost!")] == [0, 1]  # the second time on a new connection


def test_it_is_tried_once_more_only():
    heard, sent, again = _say(["lost! one.", "third one."], lambda t, n: t.startswith("lost!"))
    assert heard == ["third"] and again == 1 and len([t for _, t in sent if t.startswith("lost!")]) == 2


def test_nothing_is_repeated_when_all_is_heard():
    heard, sent, again = _say(["first one.", "third one."], lambda t, n: False)
    assert heard == ["first", "third"] and again == 0 and len(sent) == 2
