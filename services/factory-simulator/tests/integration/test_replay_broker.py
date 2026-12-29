"""Opt-in real MQTT + OPC UA handoff; inference is outside this transport test."""

import asyncio
import base64
import json
import os
import socket
import threading

import cv2
import numpy as np
import pytest
from crystal_runtime.acquisition.replay import ReplayAcquisition
from crystal_runtime.industrial.contracts import IndustrialTriggerMessage
from paho.mqtt import client as mqtt

from factory_simulator.server import FactorySimulatorServer, SimulatorConfig


@pytest.mark.skipif(
    not os.environ.get("REPLAY_TEST_MQTT_PORT"), reason="requires disposable broker"
)
def test_real_trigger_frame_handoff(tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        opc_port = sock.getsockname()[1]
    port = int(os.environ["REPLAY_TEST_MQTT_PORT"])
    frames = []
    ready, received = threading.Event(), threading.Event()
    client = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2)

    def on_connect(client, *_):
        client.subscribe("crystal/simulator/sim-line-a/trigger", qos=1)

    def on_message(client, userdata, message):
        trigger = IndustrialTriggerMessage.model_validate_json(message.payload)
        frames.append(ReplayAcquisition(tmp_path).capture(trigger))
        received.set()

    client.on_connect = on_connect
    client.on_subscribe = lambda *_: ready.set()
    client.on_message = on_message
    client.connect("127.0.0.1", port)
    client.loop_start()
    assert ready.wait(5)

    async def run():
        simulator = FactorySimulatorServer(
            SimulatorConfig(
                endpoint=f"opc.tcp://127.0.0.1:{opc_port}/crystal/sim",
                mqtt_host="127.0.0.1",
                mqtt_port=port,
                frame_output_dir=tmp_path,
            )
        )
        try:
            await simulator.start()
            telemetry = await simulator.emit_trigger(product_id="part")
            assert await asyncio.to_thread(received.wait, 5)
            image = cv2.imdecode(
                np.frombuffer(base64.b64decode(frames[0]["image_base64"]), dtype=np.uint8),
                cv2.IMREAD_COLOR,
            )
            manifest = json.loads((tmp_path / f"{telemetry['sequence_id']}.json").read_text())
            assert manifest["frame_sha256"] == telemetry["frame_sha256"]
            assert image.shape == (32, 32, 3)
        finally:
            await simulator.stop()

    try:
        asyncio.run(run())
    finally:
        client.loop_stop()
        client.disconnect()
