"""Step 7 typed runtime configuration tests."""

from crystal_runtime.config import RuntimeConfig


def test_step7_configuration_exposes_bounded_runtime_settings() -> None:
    config = RuntimeConfig()

    assert hasattr(config, "frame_buffer_capacity")
    assert hasattr(config, "frame_drop_policy")
    assert hasattr(config, "api_base_url")
    assert hasattr(config, "heartbeat_interval_seconds")
    assert hasattr(config, "recipe_poll_interval_seconds")
    assert hasattr(config, "trigger_timeout_seconds")
    assert hasattr(config, "reconnect_max_attempts")


def test_step7_configuration_accepts_cli_friendly_aliases() -> None:
    config = RuntimeConfig(
        frame_buffer_size=3,
        drop_policy="drop_newest",
        api_url="http://control.test/api/v1/crystal",
        api_token="secret",
    )

    assert hasattr(config, "frame_buffer_capacity")
    assert config.frame_buffer_capacity == 3
    assert config.frame_drop_policy.value == "drop_newest"
    assert config.api_base_url == "http://control.test/api/v1/crystal"
    assert config.api_token == "secret"
