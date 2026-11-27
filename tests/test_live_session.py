import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace as NS

import pytest

from src.live.budget import DailyBudget, UsageMeter
from src.live.session import LiveSession
from src.live.tools import ToolBridge


class M(NS):
    def __getattr__(self, name):  # absent message fields read as None, like the SDK
        return None


def settings(**over):
    base = dict(model="gemini-3.8-live", voice="Fola", max_session_minutes=15.0, idle_timeout_seconds=90.0,
                daily_budget_usd=2.0, price_audio_in_per_m=3.0, price_audio_out_per_m=12.0,
                price_text_in_per_m=0.75, price_text_out_per_m=4.5)
    base.update(over)
    return NS(**base)


class FakeGemini:
    def __init__(self, script):
        self.sent_audio = []
        self.tool_responses = []
        self.texts = []
        self.queue = asyncio.Queue()
        for item in script:
            self.queue.put_nowait(item)

    async def send_realtime_input(self, audio=None, text=None, audio_stream_end=None):
        if audio is not None:
            self.sent_audio.append(audio.data)
        if text is not None:
            self.texts.append(text)

    async def send_tool_response(self, function_responses):
        self.tool_responses.extend(function_responses)

    async def receive(self):
        while True:
            item = await self.queue.get()
            yield item
            if getattr(item, "server_content", None) and item.server_content.turn_complete:
                return
            if getattr(item, "go_away", None):
                return


class Harness:
    def __init__(self, connections, **cfg):
        self.connections = list(connections)
        self.connect_count = 0
        self.json = []
        self.audio = []
        self.executed = []
        self.configs = []

        async def sj(p):
            self.json.append(p)

        async def sb(b):
            self.audio.append(b)

        harness = self

        class Exec:
            async def execute(self, command, conversation_id=None):
                harness.executed.append(command)
                return {"success": True, "response_data": None, "error": None}

        @asynccontextmanager
        async def connect(model, config):
            self.connect_count += 1
            self.configs.append(config)
            yield self.connections.pop(0)

        async def ident(name):
            return name

        bridge = ToolBridge(sj, executor_factory=lambda: Exec(), app_resolver=ident)
        self.session = LiveSession(settings(**cfg), sj, sb, connect, bridge=bridge,
                                   config_builder=lambda m, v, h: {"handle": h})

    def types(self):
        return [p["type"] for p in self.json]


def content(**kw):
    return M(server_content=M(**kw))


@pytest.mark.asyncio
async def test_audio_relay_transcripts_and_state_flow():
    gem = FakeGemini([
        content(input_transcription=NS(text="open notepad")),
        content(model_turn=NS(parts=[NS(inline_data=NS(data=b"\x01\x02"))])),
        content(output_transcription=NS(text="On it")),
    ])
    h = Harness([gem])
    await h.session.start()
    await asyncio.sleep(0.1)
    await h.session.feed_audio(b"mic")
    await asyncio.sleep(0.1)
    await h.session.stop("user")
    assert gem.sent_audio == [b"mic"]
    assert h.audio == [b"\x01\x02"]
    assert {"type": "transcript", "role": "user", "text": "open notepad"} in h.json
    assert any(p.get("state") == "speaking" for p in h.json)
    assert h.json[-1]["type"] == "ended" and h.json[-1]["reason"] == "user"


@pytest.mark.asyncio
async def test_tool_call_runs_executor_and_responds_with_scheduling():
    call = NS(id="x1", name="launch_app", args={"name": "notepad.exe"})
    gem = FakeGemini([
        content(input_transcription=NS(text="open notepad")),
        M(tool_call=NS(function_calls=[call])),
        content(output_transcription=NS(text="Opening")),
    ])
    h = Harness([gem])
    await h.session.start()
    await asyncio.sleep(0.3)
    await h.session.stop()
    assert h.executed == [{"type": "launch_app", "params": {"name": "notepad.exe"}}]
    response = gem.tool_responses[0]
    assert response.id == "x1" and response.response["success"] is True
    assert response.response["scheduling"] == "WHEN_IDLE"
    assert {"type": "transcript", "role": "assistant", "text": "Opening"} in h.json


@pytest.mark.asyncio
async def test_legacy_model_gets_no_async_scheduling():
    call = NS(id="x1", name="launch_app", args={"name": "notepad.exe"})
    gem = FakeGemini([content(input_transcription=NS(text="open notepad")), M(tool_call=NS(function_calls=[call]))])
    h = Harness([gem], model="gemini-3.1-flash-live-preview")
    await h.session.start()
    await asyncio.sleep(0.3)
    await h.session.stop()
    assert "scheduling" not in gem.tool_responses[0].response


@pytest.mark.asyncio
async def test_interruption_is_forwarded():
    gem = FakeGemini([content(interrupted=True)])
    h = Harness([gem])
    await h.session.start()
    await asyncio.sleep(0.1)
    await h.session.stop()
    assert "interrupted" in h.types()


@pytest.mark.asyncio
async def test_usage_accumulates_cost():
    usage = NS(prompt_tokens_details=[NS(modality="AUDIO", token_count=1_000_000)],
               response_tokens_details=[NS(modality="AUDIO", token_count=500_000)])
    gem = FakeGemini([M(usage_metadata=usage)])
    h = Harness([gem])
    await h.session.start()
    await asyncio.sleep(0.1)
    await h.session.stop()
    assert h.session.meter.cost_usd == pytest.approx(3.0 + 6.0)
    assert any(p["type"] == "usage" and p["cost_usd"] == 9.0 for p in h.json)


@pytest.mark.asyncio
async def test_go_away_reconnects_with_resumption_handle():
    first = FakeGemini([M(session_resumption_update=NS(new_handle="H1")), M(go_away=NS(time_left="5s"))])
    second = FakeGemini([])
    h = Harness([first, second])
    await h.session.start()
    await asyncio.sleep(0.4)
    await h.session.stop()
    assert h.connect_count == 2
    assert h.configs[1] == {"handle": "H1"}
    assert "reconnecting" in [p.get("state") for p in h.json]


@pytest.mark.asyncio
async def test_idle_timeout_ends_session():
    h = Harness([FakeGemini([])], idle_timeout_seconds=1.0)
    await h.session.start()
    await asyncio.wait_for(h.session.wait(), 5)
    assert h.session.ended_reason == "idle" and h.json[-1]["type"] == "ended"


@pytest.mark.asyncio
async def test_daily_budget_exhausted_ends_session(tmp_path):
    budget = DailyBudget(1.0, tmp_path / "u.json")
    budget.add(5.0)
    h = Harness([FakeGemini([])])
    h.session.meter.budget = budget
    await h.session.start()
    await asyncio.wait_for(h.session.wait(), 5)
    assert h.session.ended_reason == "budget"


@pytest.mark.asyncio
async def test_connection_errors_end_with_error_event():
    h = Harness([])  # connect raises IndexError on pop
    await h.session.start()
    await asyncio.wait_for(h.session.wait(), 20)
    assert "error" in h.types() and h.session.ended_reason == "error"


@pytest.mark.asyncio
async def test_ui_confirm_executes_and_notes_the_model():
    gem = FakeGemini([content(input_transcription=NS(text="close notepad"))])
    h = Harness([gem])
    await h.session.start()
    await asyncio.sleep(0.1)
    await h.session.bridge.handle("k1", "kill_process", {"name": "notepad.exe"})
    request = next(p for p in h.json if p["type"] == "confirm_request")
    await h.session.confirm(request["id"], True)
    assert h.executed and h.executed[0]["type"] == "kill_process"
    assert gem.texts and "pressed Confirm" in gem.texts[0]
    await h.session.stop()


def test_budget_persists_per_day(tmp_path):
    path = tmp_path / "u.json"
    DailyBudget(2.0, path).add(0.5)
    assert DailyBudget(2.0, path).spent() == pytest.approx(0.5)
    meter = UsageMeter(settings(), DailyBudget(2.0, path))
    meter.add(NS(prompt_tokens_details=[NS(modality="TEXT", token_count=1_000_000)], response_tokens_details=None))
    assert meter.snapshot()["day_spent_usd"] == pytest.approx(0.5 + 0.75)


def test_usage_without_modality_details_is_still_billed():
    meter = UsageMeter(settings())
    meter.add(NS(prompt_tokens_details=None, response_tokens_details=None, prompt_token_count=1_000_000,
                 response_token_count=1_000_000, thoughts_token_count=1_000_000))
    assert meter.cost_usd == pytest.approx(3.0 + 12.0 + 4.5)
