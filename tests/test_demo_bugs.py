"""Bugs found while recording demos of 2.2.4."""

import asyncio
from types import SimpleNamespace

import pytest

from src.core.assistant import AidenAssistant
from src.core.assistant_helpers import missing_requested_actions
from src.execution.system_controller import SystemController
from src.utils.command_capabilities import plan_action_errors


@pytest.mark.parametrize("line", ["22 %, 52.30, 2743 MiB, 12227 MiB", "22 %, 52, 2743 MiB, 12227 MiB"])
def test_gpu_status_reads_decimal_figures(line):
    controller = SystemController.__new__(SystemController)
    controller.nvidia_smi_path = None
    controller._run_command = lambda command: (True, line, "")

    success, data = asyncio.run(controller.get_gpu_status())

    assert success and data["temperature"] == 52 and data["utilization"] == 22


def test_memory_usage_is_a_supported_command():
    controller = SystemController.__new__(SystemController)
    success, data = asyncio.run(controller.get_memory_usage())

    assert success and data["message"].startswith("RAM usage is ")
    command = {"type": "system_control", "params": {"action": "system.memory_usage"}}
    assert plan_action_errors([command]) == []


def test_an_answer_is_spoken_after_the_actions_that_came_with_it():
    assistant = AidenAssistant.__new__(AidenAssistant)
    results = [
        {"command": "fan_control", "params": {"operation": "speed"}, "success": True, "response_data": None},
        {"command": "system_control", "params": {"action": "system.cpu_usage"}, "success": True,
         "response_data": {"message": "CPU usage is 12.0%."}},
    ]

    reply = assistant._response_after_execution("Setting the fan and checking your CPU.", results)

    assert reply == "Setting the fan and checking your CPU. CPU usage is 12.0%."


def test_a_question_that_also_asks_to_open_apps_is_not_left_as_one_command():
    ups = {"type": "ups_control", "params": {"action": "get_status"}}
    said = "What is my UPS status? And open paint, calculator, and Warframe."

    assert missing_requested_actions(said, [ups]) == ["open/launch"]
    assert missing_requested_actions(said, [ups, {"type": "launch_app", "params": {"name": "paint"}}]) == []
