from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from win_input_sim.core.models import (
    DelayPolicy,
    FailsafeConfig,
    InputMode,
    RecordingOptions,
    WindowTarget,
)


class AppConfig(BaseModel):
    """Persisted global application settings shared by GUI and CLI."""

    model_config = ConfigDict(extra="ignore")

    default_mode: InputMode = InputMode.SYSTEM_SEND_INPUT
    default_target: WindowTarget | None = None
    auto_rebind_target: bool = True
    prompt_admin_on_startup: bool = True
    log_level: str = "INFO"
    delay_policy: DelayPolicy = Field(default_factory=DelayPolicy)
    failsafe_config: FailsafeConfig = Field(default_factory=FailsafeConfig)
    recording_options: RecordingOptions = Field(default_factory=RecordingOptions)
    recent_workflows: list[str] = Field(default_factory=list)


def get_default_config_path() -> Path:
    env_override = os.environ.get("WIN_SIM_CONFIG_PATH")
    if env_override:
        return Path(env_override).expanduser()
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "win-input-simulator" / "config.json"


def load_app_config(path: Path | str | None = None) -> AppConfig:
    cfg_path = Path(path) if path is not None else get_default_config_path()
    if not cfg_path.exists():
        return AppConfig()
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        return AppConfig.model_validate(raw)
    except Exception:
        return AppConfig()


def save_app_config(config: AppConfig, path: Path | str | None = None) -> Path:
    cfg_path = Path(path) if path is not None else get_default_config_path()
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(
        config.model_dump_json(indent=2, exclude_none=True),
        encoding="utf-8",
    )
    return cfg_path
