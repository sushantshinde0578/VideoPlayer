"""Builds one FFmpeg command from a project and runs it (PRD 6.6)."""

from __future__ import annotations

import logging
import math
import os
import shutil
import subprocess
import tempfile
import threading
from collections import deque
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Callable

from PIL import Image

from ..domain.model import Clip, Project
from ..domain.plan import VisualSegment, audio_pieces, visual_segments
from ..domain.transitions import XFADE_NAMES
from . import ffmpeg_runner
from .compositor import render_text, upright_image
from .ffprobe import is_online
from .media_graph import color_matrix, fitted_size, sec, video_read

log = logging.getLogger(__name__)

LARGE_TIMELINE = 100
MAX_COMMAND = 32000  # Windows limits a command line to 32,767 characters
TO_BT709 = "out_color_matrix=bt709:out_range=tv"


@dataclass(frozen=True, slots=True)
class Preset:
    short_side: int
    crf: int
    max_bitrate_mbps: int
    audio_kbps: int


PRESETS = {
    "720p": Preset(720, 23, 5, 128),
    "1080p": Preset(1080, 21, 10, 192),
    "4K": Preset(2160, 22, 35, 256),
}


@dataclass(frozen=True, slots=True)
class ExportSettings:
    path: str
    width: int
    height: int
    fps: Fraction
    crf: int = 21
    max_bitrate_mbps: int | None = None  # caps peaks; None for custom settings
    audio_kbps: int = 192


class ExportError(Exception):
    """Export failed; the message is shown to the user."""


class ExportCancelled(Exception):
    pass


def even(value: float) -> int:
    return max(2, 2 * round(value / 2))


def preset_size(preset: Preset, width: int, height: int) -> tuple[int, int]:
    """Preset resolution in the project's shape (1080p means 1920x1080 for 16:9)."""
    ratio = preset.short_side / min(width, height)
    return even(width * ratio), even(height * ratio)


def preflight(project: Project) -> tuple[list[str], list[str]]:
    """Returns (problems that block export, warnings)."""
    errors, warnings = [], []
    clips = [c for _, c in project.sequence.all_clips()]
    if not clips:
        errors.append("The timeline is empty. Add a clip before exporting.")
    used = {c.asset_id for c in clips if c.asset_id}
    offline = [a.name for a in project.assets.values() if a.id in used and not is_online(a)]
    if offline:
        errors.append("These files are missing. Relink them in the bin first:\n• " + "\n• ".join(offline))
    if len(clips) > LARGE_TIMELINE:
        warnings.append(
            f"This timeline has {len(clips)} clips. Exports over {LARGE_TIMELINE} clips "
            "can be slow and use a lot of memory."
        )
    return errors, warnings


class _GraphBuilder:
    def __init__(self, project: Project, settings: ExportSettings, work: Path) -> None:
        self.project, self.work = project, work
        self.size = (settings.width, settings.height)
        self.fps = project.settings.fps
        self.inputs: list[str] = []
        self.count = 0
        self.graph: list[str] = []
        self._pictures: dict[object, str] = {}

    def add_input(self, args: list[str]) -> int:
        self.inputs += args
        self.count += 1
        return self.count - 1

    # --- video -----------------------------------------------------------

    def _picture_file(self, clip: Clip) -> str:
        """A still image FFmpeg can read directly: titles are drawn by Qt, photos turned upright."""
        key = clip.text or clip.asset_id
        if key not in self._pictures:
            target = self.work / f"still{len(self._pictures)}.png"
            if clip.text is not None:
                image = render_text(clip.text, *self.size, self.project.settings.height)
                if not image.save(str(target)):
                    raise ExportError("A title could not be written to the temporary folder.")
                self._pictures[key] = str(target)
            else:
                source = self.project.assets[clip.asset_id].path
                with Image.open(source) as picture:
                    rotated = picture.getexif().get(0x0112, 1) != 1
                if rotated:
                    upright_image(source).save(target)
                self._pictures[key] = str(target) if rotated else source
        return self._pictures[key]

    def _clip_stream(self, clip: Clip, start: int, count: int, label: str) -> str:
        """Emit filters producing `count` frames of a clip, timed from 0. Returns overlay x:y."""
        offset = start - clip.start
        still = self.project.clip_kind(clip) != "video"
        filters = []
        if still:
            index = self.add_input(["-i", self._picture_file(clip)])
        else:
            asset = self.project.assets[clip.asset_id]
            read = video_read(asset, clip.source_in + offset, self.fps, count)
            index = self.add_input(["-an", "-sn", "-dn", *read.input_args])
            filters.append(read.filters)

        content = self.size
        if clip.text is None:
            asset = self.project.assets[clip.asset_id]
            left, top, right, bottom = clip.crop
            content = (asset.width - left - right, asset.height - top - bottom)
            if any(clip.crop):
                filters.append(f"scale={asset.width}:{asset.height}")
                filters.append(f"crop={content[0]}:{content[1]}:{left}:{top}:exact=1")
        w, h = fitted_size(content, self.size, clip.scale)
        matrix = "" if still else f"in_color_matrix={color_matrix(asset)}:"
        filters.append(f"scale={w}:{h}:flags=bicubic:{matrix}{TO_BT709},setsar=1")
        filters.append("format=yuva420p")
        if clip.rotation % 360:
            angle = math.radians(clip.rotation)
            rw = abs(w * math.cos(angle)) + abs(h * math.sin(angle))
            rh = abs(w * math.sin(angle)) + abs(h * math.cos(angle))
            w, h = even(math.ceil(rw)), even(math.ceil(rh))
            filters.append(f"rotate=a={angle:.8f}:ow={w}:oh={h}:c=black@0")
        if clip.opacity < 1:
            filters.append(f"lutyuv=a=val*{clip.opacity:.4f}")
        if still:
            filters.append(f"loop=loop={count}:size=1:start=0,trim=end_frame={count}")
        # Fades are timed from the clip start, so shift there first, then back to 0.
        filters.append(f"settb={1 / self.fps},setpts=N+{offset}")
        if clip.fade_in:
            filters.append(f"fade=t=in:st=0:d={sec(clip.fade_in / self.fps)}:alpha=1")
        if clip.fade_out:
            begin = (clip.duration - clip.fade_out) / self.fps
            filters.append(f"fade=t=out:st={sec(begin)}:d={sec(clip.fade_out / self.fps)}:alpha=1")
        filters.append(f"setpts=PTS-{offset}")
        self.graph.append(f"[{index}:v:0]{','.join(filters)}[{label}]")
        x = round(self.size[0] / 2 * (1 + clip.position[0]) - w / 2)
        y = round(self.size[1] / 2 * (1 + clip.position[1]) - h / 2)
        return f"x={x}:y={y}"

    def _transition_stream(self, segment: VisualSegment, label: str) -> None:
        """Blend two clips on transparent full-size canvases, so lower tracks stay visible.

        xfade mixes channels independently, which is only right for premultiplied alpha.
        """
        count = segment.end - segment.start
        seconds = sec(count / self.fps)
        size = f"{self.size[0]}x{self.size[1]}"
        sides = []
        for side, clip in (("a", segment.outgoing), ("b", segment.clip)):
            at = self._clip_stream(clip, segment.start, count, f"{label}{side}c")
            self.graph.append(
                f"color=c=black@0:s={size}:r={self.fps}:d={seconds},format=gbrap[{label}{side}k]"
            )
            self.graph.append(
                f"[{label}{side}k][{label}{side}c]overlay={at}:format=gbrp:eof_action=repeat,"
                f"format=gbrap,premultiply=inplace=1[{label}{side}]"
            )
            sides.append(f"[{label}{side}]")
        name = XFADE_NAMES[segment.transition.kind]
        self.graph.append(
            f"{''.join(sides)}xfade=transition={name}:duration={seconds}:offset=0,"
            f"unpremultiply=inplace=1,scale={TO_BT709},format=yuva420p[{label}]"
        )

    def video(self, out_fps: Fraction) -> None:
        total = self.project.sequence.duration
        w, h = self.size
        self.graph.append(
            f"color=c=black:s={w}x{h}:r={self.fps}:d={sec(total / self.fps)},"
            "format=yuv420p,setparams=range=tv:colorspace=bt709[base0]"
        )
        current = "base0"
        for n, segment in enumerate(visual_segments(self.project)):
            if segment.transition is None:
                at = self._clip_stream(segment.clip, segment.start, segment.end - segment.start, f"s{n}")
            else:
                self._transition_stream(segment, f"s{n}")
                at = "x=0:y=0"
            self.graph.append(f"[s{n}]setpts=PTS+{segment.start}[p{n}]")
            begin = sec((segment.start - Fraction(1, 2)) / self.fps)
            end = sec((segment.end - Fraction(1, 2)) / self.fps)
            self.graph.append(
                f"[{current}][p{n}]overlay={at}:format=yuv420:eof_action=pass:"
                f"enable='gte(t,{begin})*lt(t,{end})'[base{n + 1}]"
            )
            current = f"base{n + 1}"
        convert = f"fps={out_fps}," if out_fps != self.fps else ""
        self.graph.append(f"[{current}]{convert}format=yuv420p[vout]")

    # --- audio -----------------------------------------------------------

    def audio(self) -> None:
        rate = self.project.settings.sample_rate
        channels = self.project.settings.audio_channels
        layout = "mono" if channels == 1 else "stereo"
        samples = int(self.project.sequence.duration * rate / self.fps)
        labels = []
        for n, piece in enumerate(audio_pieces(self.project)):
            asset = self.project.assets[piece.asset_id]
            length = piece.duration / self.fps
            index = self.add_input(
                ["-vn", "-sn", "-dn", "-ss", sec(piece.source_in / self.fps),
                 "-t", sec(length), "-i", asset.path]
            )  # fmt: skip
            filters = [
                f"aresample={rate}:async=1:first_pts=0",
                f"aformat=sample_fmts=fltp:channel_layouts={layout}",
                f"volume={piece.gain:.4f}",
            ]
            filters += [
                f"afade=t={kind}:st={sec(start / self.fps)}:d={sec(span / self.fps)}:curve=tri"
                for kind, start, span in piece.fades
            ]
            filters.append(f"adelay=delays={int(piece.start * rate / self.fps)}S:all=1")
            self.graph.append(f"[{index}:a:0]{','.join(filters)}[a{n}]")
            labels.append(f"[a{n}]")
        finish = f"apad,atrim=end_sample={samples}[aout]"
        if labels:
            self.graph.append(
                f"{''.join(labels)}amix=inputs={len(labels)}:normalize=0:dropout_transition=0,{finish}"
            )
        else:
            self.graph.append(f"anullsrc=r={rate}:cl={layout},{finish}")


def build_command(project: Project, settings: ExportSettings, output: str, work: Path) -> list[str]:
    """FFmpeg arguments for the whole timeline. Still images are written into `work`."""
    builder = _GraphBuilder(project, settings, work)
    builder.video(settings.fps)
    builder.audio()
    script = work / "graph.txt"
    script.write_text(";\n".join(builder.graph), encoding="utf-8")
    args = ["-v", "error", "-y", "-progress", "pipe:1", "-nostats", *builder.inputs,
            "-/filter_complex", str(script), "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "medium", "-crf", str(settings.crf)]  # fmt: skip
    if settings.max_bitrate_mbps:
        args += ["-maxrate", f"{settings.max_bitrate_mbps}M", "-bufsize", f"{2 * settings.max_bitrate_mbps}M"]
    args += ["-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709",
             "-color_trc", "bt709", "-color_range", "tv",
             "-c:a", "aac", "-b:a", f"{settings.audio_kbps}k", "-movflags", "+faststart",
             "-t", sec(project.sequence.duration / project.settings.fps), "-f", "mp4", output]  # fmt: skip
    if len(subprocess.list2cmdline(args)) > MAX_COMMAND:
        raise ExportError(
            "This timeline has too many clips to export in one pass. Export it in shorter parts."
        )
    return args


def _check_settings(project: Project, settings: ExportSettings) -> None:
    if settings.width % 2 or settings.height % 2 or min(settings.width, settings.height) < 16:
        raise ExportError("Width and height must be even numbers of at least 16.")
    target = os.path.normcase(os.path.abspath(settings.path))
    if any(os.path.normcase(a.path) == target for a in project.assets.values()):
        raise ExportError("The output file is also used as media in this project. Choose another name.")
    if not Path(settings.path).parent.is_dir():
        raise ExportError("The output folder does not exist.")


def export(
    project: Project,
    settings: ExportSettings,
    progress: Callable[[float], None] = lambda fraction: None,
    cancel: threading.Event | None = None,
    scratch: str | None = None,
) -> None:
    """Render to settings.path. The file only appears there once it is complete."""
    cancel = cancel or threading.Event()
    errors, _ = preflight(project)
    if errors:
        raise ExportError("\n\n".join(errors))
    _check_settings(project, settings)
    final = Path(settings.path)
    partial = final.with_name(final.name + ".partial")
    total_us = float(project.sequence.duration / project.settings.fps) * 1_000_000
    work = Path(tempfile.mkdtemp(prefix="videoeditor-", dir=scratch or None))
    proc = None
    try:
        args = build_command(project, settings, str(partial), work)
        log.info("Export started: %s", final)
        proc = ffmpeg_runner.spawn("ffmpeg", args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        errors_tail: deque[str] = deque(maxlen=20)
        readers = [
            threading.Thread(target=_read_errors, args=(proc.stderr, errors_tail), daemon=True),
            threading.Thread(target=_read_progress, args=(proc.stdout, total_us, progress), daemon=True),
        ]
        for reader in readers:
            reader.start()
        while proc.poll() is None:
            if cancel.wait(0.1):
                raise ExportCancelled
        for reader in readers:
            reader.join(timeout=5)
        if cancel.is_set():
            raise ExportCancelled
        if proc.returncode != 0:
            raise ExportError(_explain("\n".join(errors_tail), proc.returncode))
        os.replace(partial, final)
        progress(1.0)
        log.info("Export finished: %s", final)
    except OSError as e:
        raise ExportError(f"The video could not be written: {e.strerror or e}") from e
    except ffmpeg_runner.FFmpegError as e:
        raise ExportError(str(e)) from e
    finally:
        if proc is not None:
            ffmpeg_runner.stop(proc, grace=5)
        partial.unlink(missing_ok=True)
        shutil.rmtree(work, ignore_errors=True)


def _read_errors(pipe, tail: deque) -> None:
    for line in pipe:
        tail.append(line.decode("utf-8", "replace").rstrip())


def _read_progress(pipe, total_us: float, progress: Callable[[float], None]) -> None:
    for line in pipe:
        key, _, value = line.decode("ascii", "replace").strip().partition("=")
        if key == "out_time_us" and value.lstrip("-").isdigit():
            progress(min(1.0, max(0.0, int(value) / total_us)))


def _explain(stderr: str, code: int) -> str:
    log.error("Export failed (%s): %s", code, stderr)
    if "No space left on device" in stderr:
        return "The disk is full. Free some space or choose another folder, then export again."
    return f"FFmpeg could not finish the export (code {code}).\n\n{stderr}"
