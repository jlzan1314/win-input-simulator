from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

SCHEMA_VERSION = "1.0"


class InputMode(StrEnum):
    SYSTEM_SEND_INPUT = "system_send_input"
    WINDOW_MESSAGE = "window_message"
    DRY_RUN = "dry_run"


class CoordSpace(StrEnum):
    SCREEN_ABSOLUTE = "screen_absolute"
    VIRTUAL_SCREEN = "virtual_screen"
    WINDOW_CLIENT = "window_client"
    RELATIVE = "relative"


class MouseButton(StrEnum):
    LEFT = "left"
    RIGHT = "right"
    MIDDLE = "middle"
    X1 = "x1"
    X2 = "x2"


class MoveKind(StrEnum):
    INSTANT = "instant"
    LINEAR = "linear"
    BEZIER = "bezier"


class EasingKind(StrEnum):
    LINEAR = "linear"
    EASE_IN = "ease_in"
    EASE_OUT = "ease_out"
    EASE_IN_OUT = "ease_in_out"


class ScrollOrientation(StrEnum):
    VERTICAL = "vertical"
    HORIZONTAL = "horizontal"


class DelayDistribution(StrEnum):
    UNIFORM = "uniform"
    GAUSSIAN = "gaussian"


class WindowStateCondition(StrEnum):
    EXISTS = "exists"
    VISIBLE = "visible"
    ACTIVE = "active"


class MouseMoveRecordMode(StrEnum):
    NONE = "none"
    ENDPOINTS_AND_DRAG = "endpoints_and_drag"
    SAMPLED_PATH = "sampled_path"


class Point(BaseModel):
    model_config = ConfigDict(extra="forbid")

    x: int
    y: int
    space: CoordSpace = CoordSpace.SCREEN_ABSOLUTE


class MoveProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: MoveKind = MoveKind.INSTANT
    duration_ms: int = Field(default=0, ge=0, le=60_000)
    easing: EasingKind = EasingKind.EASE_IN_OUT
    jitter_px: int = Field(default=0, ge=0, le=50)
    steps: int | None = Field(default=None, ge=1, le=5000)
    bezier_curvature: float = Field(default=0.25, ge=0.0, le=2.0)


class WindowTarget(BaseModel):
    """Rule for locating a Windows HWND (and optional child window path)."""

    model_config = ConfigDict(extra="forbid")

    hwnd: int | None = Field(default=None, ge=1)
    title_regex: str | None = None
    title_contains: str | None = None
    class_name: str | None = None
    process_name: str | None = None
    pid: int | None = Field(default=None, ge=1)
    child_path: list[str] = Field(default_factory=list)
    child_index: int | None = Field(default=None, ge=0)

    def is_empty(self) -> bool:
        return (
            self.hwnd is None
            and not self.title_regex
            and not self.title_contains
            and not self.class_name
            and not self.process_name
            and self.pid is None
        )

    def summary(self) -> str:
        parts: list[str] = []
        if self.title_contains:
            parts.append(f"title~={self.title_contains!r}")
        if self.title_regex:
            parts.append(f"title_re={self.title_regex!r}")
        if self.process_name:
            parts.append(f"proc={self.process_name}")
        if self.class_name:
            parts.append(f"class={self.class_name}")
        if self.hwnd is not None:
            parts.append(f"hwnd=0x{self.hwnd:X}")
        if self.pid is not None:
            parts.append(f"pid={self.pid}")
        if self.child_path:
            parts.append("child=" + "/".join(self.child_path))
        return ", ".join(parts) if parts else "<未指定>"


class ProcessInfo(BaseModel):
    """Read-only snapshot entry of a running process (PID + image name)."""

    model_config = ConfigDict(extra="forbid")

    pid: int
    name: str = ""


class WindowInfo(BaseModel):
    """Snapshot metadata of an enumerated window."""

    model_config = ConfigDict(extra="forbid")

    hwnd: int
    title: str = ""
    class_name: str = ""
    pid: int = 0
    process_name: str = ""
    visible: bool = True
    minimized: bool = False
    active: bool = False
    is_elevated: bool | None = None
    uipi_blocked: bool = False
    rect: tuple[int, int, int, int] = (0, 0, 0, 0)
    client_rect: tuple[int, int, int, int] = (0, 0, 0, 0)
    client_origin: tuple[int, int] = (0, 0)
    parent_hwnd: int | None = None

    @property
    def client_width(self) -> int:
        return max(0, self.client_rect[2] - self.client_rect[0])

    @property
    def client_height(self) -> int:
        return max(0, self.client_rect[3] - self.client_rect[1])

    def to_target(self, *, keep_hwnd: bool = False) -> WindowTarget:
        return WindowTarget(
            hwnd=self.hwnd if keep_hwnd else None,
            title_contains=self.title or None,
            class_name=self.class_name or None,
            process_name=self.process_name or None,
        )


class DelayPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    speed_scale: float = Field(default=1.0, gt=0.05, le=20.0)
    step_gap_ms: int = Field(default=0, ge=0, le=60_000)
    step_gap_jitter_ms: int = Field(default=0, ge=0, le=30_000)
    high_precision: bool = False


class FailsafeConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_toggle_hotkey: str = "f10"
    emergency_hotkey: str = "ctrl+alt+f12"
    record_toggle_hotkey: str = "ctrl+alt+r"
    record_pause_hotkey: str = "ctrl+alt+p"
    corner_failsafe: bool = False
    corner_margin_px: int = Field(default=4, ge=1, le=50)
    release_keys_on_stop: bool = True


class RecordingOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    record_mouse_move: MouseMoveRecordMode = MouseMoveRecordMode.ENDPOINTS_AND_DRAG
    sample_interval_ms: int = Field(default=25, ge=5, le=2000)
    min_move_px: int = Field(default=5, ge=1, le=500)
    record_keyboard: bool = True
    record_scroll: bool = True
    merge_hotkeys: bool = True
    merge_double_click_ms: int = Field(default=300, ge=0, le=1500)
    long_press_threshold_ms: int = Field(default=350, ge=50, le=10_000)
    drag_distance_px: int = Field(default=8, ge=1, le=200)
    include_delays: bool = True
    min_delay_ms: int = Field(default=30, ge=0, le=60_000)
    max_delay_ms: int | None = Field(default=None, ge=1, le=3_600_000)
    ignore_injected: bool = True
    ignore_app_hwnd: int | None = None
    target_window: WindowTarget | None = None
    backend_mode: InputMode = InputMode.SYSTEM_SEND_INPUT


class RawInputEvent(BaseModel):
    """Low-level captured event produced by Win32HookRecorder or MockRecorderBackend."""

    model_config = ConfigDict(extra="forbid")

    timestamp_ms: float = Field(ge=0.0)
    kind: Literal[
        "mouse_move",
        "mouse_down",
        "mouse_up",
        "mouse_wheel",
        "key_down",
        "key_up",
    ]
    x: int | None = None
    y: int | None = None
    button: MouseButton | None = None
    wheel_delta: int = 0
    wheel_orientation: ScrollOrientation = ScrollOrientation.VERTICAL
    key: str | None = None
    vk_code: int | None = None
    scan_code: int | None = None
    injected: bool = False
    hwnd: int | None = None


# -------------------- Workflow Steps --------------------


class BaseStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: f"step_{uuid4().hex[:8]}")
    name: str = ""
    enabled: bool = True
    mode: InputMode | None = None
    target: WindowTarget | None = None
    delay_before_ms: int = Field(default=0, ge=0, le=3_600_000)
    delay_after_ms: int = Field(default=0, ge=0, le=3_600_000)


class MoveStep(BaseStep):
    type: Literal["move"] = "move"
    pos: Point
    profile: MoveProfile = Field(default_factory=MoveProfile)


class ClickStep(BaseStep):
    type: Literal["click"] = "click"
    pos: Point | None = None
    button: MouseButton = MouseButton.LEFT
    count: int = Field(default=1, ge=1, le=100)
    hold_ms: int = Field(default=40, ge=0, le=60_000)
    click_gap_ms: int = Field(default=80, ge=0, le=60_000)
    move_profile: MoveProfile = Field(default_factory=MoveProfile)


class DragStep(BaseStep):
    type: Literal["drag"] = "drag"
    start: Point
    end: Point
    button: MouseButton = MouseButton.LEFT
    duration_ms: int = Field(default=300, ge=0, le=60_000)
    hold_before_move_ms: int = Field(default=30, ge=0, le=10_000)
    hold_before_release_ms: int = Field(default=30, ge=0, le=10_000)
    move_profile: MoveProfile = Field(
        default_factory=lambda: MoveProfile(kind=MoveKind.LINEAR, duration_ms=300)
    )


class ScrollStep(BaseStep):
    type: Literal["scroll"] = "scroll"
    delta: int = Field(..., description="Positive scrolls up/right, negative down/left.")
    pos: Point | None = None
    orientation: ScrollOrientation = ScrollOrientation.VERTICAL
    steps: int = Field(default=1, ge=1, le=500)
    interval_ms: int = Field(default=0, ge=0, le=10_000)


class KeyStep(BaseStep):
    type: Literal["key"] = "key"
    key: str = Field(min_length=1)
    action: Literal["tap", "down", "up"] = "tap"
    hold_ms: int = Field(default=40, ge=0, le=60_000)
    repeat: int = Field(default=1, ge=1, le=1000)
    repeat_gap_ms: int = Field(default=50, ge=0, le=60_000)
    use_scancode: bool = True


class HotkeyStep(BaseStep):
    type: Literal["hotkey"] = "hotkey"
    keys: list[str] = Field(min_length=1)
    hold_ms: int = Field(default=40, ge=0, le=60_000)
    key_gap_ms: int = Field(default=10, ge=0, le=5_000)
    use_scancode: bool = True


class TypeTextStep(BaseStep):
    type: Literal["type_text"] = "type_text"
    text: str
    interval_ms: int = Field(default=20, ge=0, le=10_000)
    jitter_ms: int = Field(default=0, ge=0, le=5_000)
    use_unicode: bool = True


class IntervalClickStep(BaseStep):
    type: Literal["interval_click"] = "interval_click"
    pos: Point | None = None
    button: MouseButton = MouseButton.LEFT
    interval_ms: int = Field(default=500, ge=1, le=3_600_000)
    jitter_ms: int = Field(default=0, ge=0, le=60_000)
    hold_ms: int = Field(default=40, ge=0, le=60_000)
    count: int | None = Field(
        default=0,
        ge=0,
        le=1_000_000,
        description="Total clicks; 0 or None means loop continuously until stopped.",
    )
    duration_s: float | None = Field(default=None, gt=0.0, le=86_400.0)
    compensate_drift: bool = True
    move_profile: MoveProfile = Field(default_factory=MoveProfile)


class IntervalKeyStep(BaseStep):
    type: Literal["interval_key"] = "interval_key"
    key: str = Field(min_length=1)
    interval_ms: int = Field(default=500, ge=1, le=3_600_000)
    jitter_ms: int = Field(default=0, ge=0, le=60_000)
    hold_ms: int = Field(default=40, ge=0, le=60_000)
    count: int | None = Field(
        default=0,
        ge=0,
        le=1_000_000,
        description="Total key taps; 0 or None means loop continuously until stopped.",
    )
    duration_s: float | None = Field(default=None, gt=0.0, le=86_400.0)
    compensate_drift: bool = True
    use_scancode: bool = True


class WaitStep(BaseStep):
    type: Literal["wait"] = "wait"
    kind: Literal["fixed", "random", "until"] = "fixed"
    ms: int | None = Field(default=None, ge=0, le=86_400_000)
    min_ms: int | None = Field(default=None, ge=0, le=86_400_000)
    max_ms: int | None = Field(default=None, ge=0, le=86_400_000)
    distribution: DelayDistribution = DelayDistribution.UNIFORM
    mean_ms: float | None = Field(default=None, ge=0.0)
    std_ms: float | None = Field(default=None, gt=0.0)
    until: str | None = Field(
        default=None,
        description="Target time in 'HH:MM:SS(.fff)' or ISO-8601 datetime format.",
    )
    high_precision: bool = False

    @model_validator(mode="after")
    def _validate_wait_fields(self) -> WaitStep:
        if self.kind == "fixed":
            if self.ms is None:
                raise ValueError("wait step with kind='fixed' requires 'ms'")
        elif self.kind == "random":
            if self.min_ms is None or self.max_ms is None:
                raise ValueError("wait step with kind='random' requires 'min_ms' and 'max_ms'")
            if self.max_ms < self.min_ms:
                raise ValueError("'max_ms' must be >= 'min_ms'")
        elif self.kind == "until":
            if not self.until:
                raise ValueError("wait step with kind='until' requires 'until'")
        return self


class WaitWindowStep(BaseStep):
    type: Literal["wait_window"] = "wait_window"
    window: WindowTarget | None = None
    state: WindowStateCondition = WindowStateCondition.EXISTS
    timeout_ms: int = Field(default=10_000, ge=1, le=3_600_000)
    poll_ms: int = Field(default=100, ge=5, le=10_000)


class WaitKeyStep(BaseStep):
    type: Literal["wait_key"] = "wait_key"
    key: str = Field(min_length=1)
    timeout_ms: int | None = Field(default=None, ge=1, le=3_600_000)
    poll_ms: int = Field(default=25, ge=5, le=1_000)


class LoopStep(BaseStep):
    type: Literal["loop"] = "loop"
    count: int | None = Field(default=1, ge=0, le=1_000_000)
    duration_s: float | None = Field(default=None, gt=0.0, le=86_400.0)
    infinite: bool = False
    iteration_gap_ms: int = Field(default=0, ge=0, le=3_600_000)
    steps: list[Step] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_loop_bounds(self) -> LoopStep:
        if self.count == 0:
            self.infinite = True
        if not self.infinite and self.count is None and self.duration_s is None:
            raise ValueError("loop step requires 'count', 'duration_s', or infinite=True")
        return self


Step = Annotated[
    MoveStep
    | ClickStep
    | DragStep
    | ScrollStep
    | KeyStep
    | HotkeyStep
    | TypeTextStep
    | IntervalClickStep
    | IntervalKeyStep
    | WaitStep
    | WaitWindowStep
    | WaitKeyStep
    | LoopStep,
    Field(discriminator="type"),
]

LoopStep.model_rebuild()


# -------------------- Triggers --------------------


class AtTimeTrigger(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["at_time"] = "at_time"
    run_at: datetime | str
    enabled: bool = True


class DelayTrigger(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["delay"] = "delay"
    delay_s: float = Field(ge=0.0, le=86_400.0 * 7)
    enabled: bool = True


class IntervalTrigger(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["interval"] = "interval"
    interval_s: float = Field(gt=0.0, le=86_400.0 * 7)
    max_runs: int | None = Field(default=None, ge=1)
    enabled: bool = True


class CronTrigger(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["cron"] = "cron"
    expression: str = Field(min_length=5)
    max_runs: int | None = Field(default=None, ge=1)
    enabled: bool = True


Trigger = Annotated[
    AtTimeTrigger | DelayTrigger | IntervalTrigger | CronTrigger,
    Field(discriminator="type"),
]


# -------------------- Workflow Root --------------------


class Workflow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    id: str = Field(default_factory=lambda: f"wf_{uuid4().hex[:8]}")
    name: str = "Untitled Workflow"
    description: str = ""
    default_backend: InputMode = InputMode.WINDOW_MESSAGE
    default_target: WindowTarget | None = None
    delay_policy: DelayPolicy = Field(default_factory=DelayPolicy)
    failsafe_config: FailsafeConfig = Field(default_factory=FailsafeConfig)
    loop_count: int = Field(
        default=1,
        ge=0,
        le=100_000,
        description="Number of times to run the entire workflow; 0 means loop infinitely.",
    )
    loop_gap_ms: int = Field(
        default=0,
        ge=0,
        le=86_400_000,
        description="Delay in ms between workflow loop rounds.",
    )
    triggers: list[Trigger] = Field(default_factory=list)
    steps: list[Step] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_schema_version(self) -> Workflow:
        if self.schema_version != SCHEMA_VERSION:
            raise ValueError(
                f"Unsupported schema_version '{self.schema_version}'; expected '{SCHEMA_VERSION}'"
            )
        return self


def export_workflow_json_schema() -> dict:
    """Export JSON Schema for Workflow (consumed by AI agents & CLI schema command)."""
    return Workflow.model_json_schema()
