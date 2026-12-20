from __future__ import annotations
import os, tempfile, subprocess, time
from pathlib import Path
from typing import Callable, Optional
from .models import TimelineItem
from .utils import ffmpeg_path, run_command

class ExportError(RuntimeError): pass
class ExportCancelled(RuntimeError): pass

ProgressCallback = Optional[Callable[[int], None]]


def _run_ffmpeg(args, duration_ms: int, progress: ProgressCallback = None, cancel_event=None):
    """Run FFmpeg while reporting 0..100 progress from FFmpeg's progress pipe."""
    cmd = [args[0], "-progress", "pipe:1", "-nostats", "-loglevel", "error"] + list(args[1:])
    if progress:
        progress(0)
    p = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        universal_newlines=True,
        bufsize=1,
    )
    last = 0
    try:
        assert p.stdout is not None
        for line in p.stdout:
            if cancel_event is not None and cancel_event.is_set():
                try:
                    p.terminate()
                    p.wait(timeout=2)
                except Exception:
                    try: p.kill()
                    except Exception: pass
                raise ExportCancelled("Export cancelled by user.")
            if "out_time_ms=" not in line and "out_time_us=" not in line:
                continue
            try:
                value = int(line.split("=", 1)[1].strip())
            except ValueError:
                continue
            # Both FFmpeg keys are expressed in microseconds.
            if duration_ms > 0 and progress:
                pct = max(0, min(100, int(value / (duration_ms * 1000) * 100)))
                if pct > last:
                    last = pct
                    progress(pct)
        p.wait()
        stderr = p.stderr.read() if p.stderr else ""
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
    if p.returncode:
        raise ExportError(stderr[-2200:])
    if progress:
        progress(100)


def _weighted_progress(callback: ProgressCallback, start: int, span: int):
    if not callback:
        return None
    def update(local_pct: int):
        callback(max(0, min(100, start + int(span * local_pct / 100))))
    return update


def _audio_mux_args(audio_path, audio_start_ms, audio_end_ms, output_path):
    """Build an FFmpeg filter that places audio at start and pads silence at the end."""
    start = max(0, int(audio_start_ms or 0))
    end = max(0, int(audio_end_ms or 0))
    total = start + end
    if start == 0 and end == 0:
        return [
            "-i", audio_path, "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", str(output_path)
        ]
    filter_complex = (
        f"[1:a]adelay={start}:all=1,apad=pad_dur={end/1000:g}[aout]"
    )
    return [
        "-i", audio_path, "-filter_complex", filter_complex,
        "-map", "0:v:0", "-map", "[aout]",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
        "-shortest", str(output_path)
    ]

def _probe_has_audio(path):
    """Return True when a media file contains at least one audio stream."""
    try:
        p = subprocess.run([str(Path(ffmpeg_path()).with_name("ffprobe.exe" if os.name == "nt" else "ffprobe")), "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=index", "-of", "csv=p=0", str(path)], capture_output=True, text=True, timeout=8)
        return bool(p.stdout.strip())
    except Exception:
        return True


def export_fast_legacy(items, audio_path, output_path, progress: ProgressCallback = None, cancel_event=None, audio_start_ms=0, audio_end_ms=0, original_volume=1.0, added_volume=1.0):
    """Fast export: concatenate video by stream-copy first, then mix audio.

    Keeping the video-only concat separate from the audio mix prevents source-audio
    timestamps from interfering with the video timeline (a common cause of black
    frames after the first clip). No video frames are re-encoded in this mode.
    """
    if not items:
        raise ExportError("Timeline is empty")
    total_ms = max(1, sum(i.duration_ms for i in items))
    with tempfile.TemporaryDirectory(prefix="clipmux_fast_") as td:
        listfile = Path(td) / "concat.txt"
        trim_items = [it for it in items if not (it.in_ms == 0 and (it.out_ms <= 0 or it.out_ms >= it.source_duration_ms - 5))]
        trim_weight_total = sum(max(1, it.duration_ms) for it in trim_items) or 1
        completed_trim_weight = 0
        lines = []

        for idx, it in enumerate(items):
            full = it.in_ms == 0 and (it.out_ms <= 0 or it.out_ms >= it.source_duration_ms - 5)
            if full:
                lines.append("file '" + str(Path(it.path).resolve()).replace("'", "'\\''") + "'")
                continue
            seg = Path(td) / f"seg_{idx:04d}.mp4"
            start = it.in_ms / 1000
            dur = it.duration_ms / 1000
            span = int(30 * max(1, it.duration_ms) / trim_weight_total)
            local_start = completed_trim_weight
            code_args = [ffmpeg_path(), "-y", "-ss", str(start), "-i", it.path, "-t", str(dur), "-an", "-c:v", "copy", "-avoid_negative_ts", "make_zero", str(seg)]
            _run_ffmpeg(code_args, it.duration_ms, _weighted_progress(progress, local_start, span), cancel_event)
            completed_trim_weight += span
            lines.append("file '" + str(seg).replace("'", "'\\''") + "'")

        listfile.write_text("\n".join(lines), encoding="utf-8")

        # First build a clean, video-only timeline. This is still stream copy and is
        # intentionally separate from audio processing. It prevents concatenated
        # source-audio timestamps from causing black video after clip 1.
        temp_video = Path(td) / "video_concat.mp4"
        concat_args = [
            ffmpeg_path(), "-y", "-f", "concat", "-safe", "0", "-i", str(listfile),
            "-map", "0:v:0", "-an", "-c:v", "copy",
            "-fps_mode", "passthrough", "-fflags", "+genpts",
            "-avoid_negative_ts", "disabled", "-max_interleave_delta", "0",
            "-movflags", "+faststart", str(temp_video),
        ]
        _run_ffmpeg(concat_args, total_ms, _weighted_progress(progress, 30 if trim_items else 0, 30 if trim_items else 45), cancel_event)

        start = max(0, int(audio_start_ms or 0))
        end = max(0, int(audio_end_ms or 0))
        ov = max(0.0, float(original_volume if original_volume is not None else 1.0))
        av = max(0.0, float(added_volume if added_volume is not None else 1.0))
        has_source_audio = any(_probe_has_audio(it.path) for it in items)

        # Audio is deliberately processed separately. Original clip audio is kept
        # when available, while the added voice/narration gets its own volume control.
        if has_source_audio:
            filter_complex = (
                f"[0:a]volume={ov:g}[orig];"
                f"[1:a]adelay={start}:all=1,volume={av:g},apad=pad_dur={end/1000:g}[added];"
                f"[orig][added]amix=inputs=2:duration=longest:dropout_transition=0[aout]"
            )
            mux_args = [
                ffmpeg_path(), "-y", "-i", str(temp_video), "-i", audio_path,
                # Rebuild original audio from the original clips so source sound is
                # preserved even though temp_video intentionally contains video only.
                "-filter_complex", filter_complex,
                "-map", "0:v:0", "-map", "[aout]",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                "-t", str(total_ms / 1000), str(output_path),
            ]
            # The video-only file has no original audio, so the filter above cannot
            # reference 0:a. Build the correct audio mix using a second concat input
            # that supplies the source audio timeline.
            mux_args = [
                ffmpeg_path(), "-y",
                "-i", str(temp_video),
                "-f", "concat", "-safe", "0", "-i", str(listfile),
                "-i", audio_path,
                "-filter_complex",
                f"[1:a]volume={ov:g}[orig];[2:a]adelay={start}:all=1,volume={av:g},apad=pad_dur={end/1000:g}[added];[orig][added]amix=inputs=2:duration=longest:dropout_transition=0[aout]",
                "-map", "0:v:0", "-map", "[aout]",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                "-t", str(total_ms / 1000), "-movflags", "+faststart", str(output_path),
            ]
        else:
            mux_args = [
                ffmpeg_path(), "-y", "-i", str(temp_video), "-i", audio_path,
                "-filter_complex", f"[1:a]adelay={start}:all=1,volume={av:g},apad=pad_dur={end/1000:g}[aout]",
                "-map", "0:v:0", "-map", "[aout]",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                "-t", str(total_ms / 1000), "-movflags", "+faststart", str(output_path),
            ]
        _run_ffmpeg(mux_args, total_ms, _weighted_progress(progress, 60 if trim_items else 45, 40 if trim_items else 55), cancel_event)


def export_fast(items, audio_path, output_path, progress: ProgressCallback = None, cancel_event=None,
                audio_start_ms=0, audio_end_ms=0, original_volume=1.0, added_volume=1.0):
    """Ultra-fast export for compatible clips.

    Video is NEVER re-encoded. Full clips are fed directly to FFmpeg's concat
    demuxer and the final operation is a single stream-copy video + audio mux.
    Trimmed clips are first cut with video stream-copy, then the same single
    final mux is used. No +faststart pass is used because it would scan/rewrite
    the finished MP4 and slows down old machines.

    The fallback keeps the previous safe fast path for unusual media where a
    one-pass concat/mux cannot be used.
    """
    if not items:
        raise ExportError("Timeline is empty")

    total_ms = max(1, sum(i.duration_ms for i in items))
    with tempfile.TemporaryDirectory(prefix="clipmux_ultrafast_") as td:
        listfile = Path(td) / "concat.txt"
        trim_items = [it for it in items if not (
            it.in_ms == 0 and (it.out_ms <= 0 or it.out_ms >= it.source_duration_ms - 5)
        )]
        lines = []
        completed = 0
        trim_total = sum(max(1, it.duration_ms) for it in trim_items) or 1

        # Decide whether trimmed temporary segments should retain source audio.
        # This probe is performed before creating segments so the concat input has
        # a consistent audio stream when the final mix needs original sound.
        source_audio_flags = [_probe_has_audio(it.path) for it in items]
        all_have_source_audio = bool(source_audio_flags) and all(source_audio_flags)

        for idx, it in enumerate(items):
            full = it.in_ms == 0 and (it.out_ms <= 0 or it.out_ms >= it.source_duration_ms - 5)
            if full:
                lines.append("file '" + str(Path(it.path).resolve()).replace("'", "'\\''") + "'")
                continue

            seg = Path(td) / f"seg_{idx:04d}.mp4"
            start = max(0.0, it.in_ms / 1000.0)
            dur = max(0.001, it.duration_ms / 1000.0)
            span = int(25 * max(1, it.duration_ms) / trim_total)
            _run_ffmpeg(
                [ffmpeg_path(), "-y", "-ss", str(start), "-i", it.path,
                 "-t", str(dur),
                 "-c:v", "copy",
                 *(["-c:a", "copy"] if all_have_source_audio else ["-an"]),
                 "-avoid_negative_ts", "make_zero", str(seg)],
                it.duration_ms,
                _weighted_progress(progress, completed, span),
                cancel_event,
            )
            completed += span
            lines.append("file '" + str(seg).replace("'", "'\\''") + "'")

        listfile.write_text("\n".join(lines), encoding="utf-8")

        start = max(0, int(audio_start_ms or 0))
        end = max(0, int(audio_end_ms or 0))
        ov = max(0.0, float(original_volume if original_volume is not None else 1.0))
        av = max(0.0, float(added_volume if added_volume is not None else 1.0))

        # The probe above only decides which audio graph is needed; video is never
        # re-encoded by the ultra-fast path.
        final_start = 25 if trim_items else 0
        final_span = 75 if trim_items else 100

        if all_have_source_audio:
            # One FFmpeg process: concat source video/audio + mix added narration.
            # Video remains bit-for-bit stream copied.
            filter_complex = (
                f"[0:a]volume={ov:g}[orig];"
                f"[1:a]adelay={start}:all=1,volume={av:g},apad=pad_dur={end/1000:g}[added];"
                f"[orig][added]amix=inputs=2:duration=longest:dropout_transition=0[aout]"
            )
            args = [
                ffmpeg_path(), "-y",
                "-f", "concat", "-safe", "0", "-i", str(listfile),
                "-i", audio_path,
                "-filter_complex", filter_complex,
                "-map", "0:v:0", "-map", "[aout]",
                "-c:v", "copy", "-fps_mode", "passthrough",
                "-c:a", "aac", "-b:a", "192k",
                "-t", str(total_ms / 1000.0),
                "-max_interleave_delta", "0",
                str(output_path),
            ]
        else:
            # Stock clips commonly have no audio. In that case there is nothing
            # to mix; mux the narration directly while still copying every video
            # packet without re-encoding.
            args = [
                ffmpeg_path(), "-y",
                "-f", "concat", "-safe", "0", "-i", str(listfile),
                "-i", audio_path,
                "-filter_complex",
                f"[1:a]adelay={start}:all=1,volume={av:g},apad=pad_dur={end/1000:g}[aout]",
                "-map", "0:v:0", "-map", "[aout]",
                "-c:v", "copy", "-fps_mode", "passthrough",
                "-c:a", "aac", "-b:a", "192k",
                "-t", str(total_ms / 1000.0),
                "-max_interleave_delta", "0",
                str(output_path),
            ]

        try:
            _run_ffmpeg(
                args, total_ms,
                _weighted_progress(progress, final_start, final_span),
                cancel_event,
            )
        except ExportCancelled:
            raise
        except Exception as first_error:
            # Stream-copy concat requires compatible video parameters. If a project
            # contains mixed codecs/resolutions/container quirks, retain the older
            # safe fast path rather than silently producing a broken file.
            try:
                if os.path.exists(output_path):
                    os.remove(output_path)
            except Exception:
                pass
            if progress:
                progress(0)
            export_fast_legacy(
                items, audio_path, output_path, progress, cancel_event,
                audio_start_ms=audio_start_ms, audio_end_ms=audio_end_ms,
                original_volume=original_volume, added_volume=added_volume,
            )

def export_exact(items, audio_path, output_path, progress: ProgressCallback = None, cancel_event=None, audio_start_ms=0, audio_end_ms=0, original_volume=1.0, added_volume=1.0):
    """Exact path: frame-accurate video segments followed by stream-copy concat/mux."""
    if not items:
        raise ExportError("Timeline is empty")
    total_ms = max(1, sum(i.duration_ms for i in items))
    with tempfile.TemporaryDirectory(prefix="clipmux_exact_") as td:
        segments = []
        completed = 0
        for i, it in enumerate(items):
            seg = Path(td) / f"seg_{i:04d}.mp4"
            span = int(70 * it.duration_ms / total_ms)
            args = [ffmpeg_path(), "-y", "-ss", str(it.in_ms / 1000), "-i", it.path, "-t", str(it.duration_ms / 1000), "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18", "-pix_fmt", "yuv420p", str(seg)]
            _run_ffmpeg(args, it.duration_ms, _weighted_progress(progress, completed, span), cancel_event)
            completed += span
            segments.append(seg)

        listfile = Path(td) / "concat.txt"
        listfile.write_text("\n".join("file '" + str(p).replace("'", "'\\''") + "'" for p in segments), encoding="utf-8")
        temp_video = Path(td) / "video.mp4"
        _run_ffmpeg(
            [ffmpeg_path(), "-y", "-f", "concat", "-safe", "0", "-i", str(listfile), "-c", "copy", str(temp_video)],
            total_ms,
            _weighted_progress(progress, 70, 15), cancel_event,
        )
        start = max(0, int(audio_start_ms or 0))
        end = max(0, int(audio_end_ms or 0))
        ov = max(0.0, float(original_volume if original_volume is not None else 1.0))
        av = max(0.0, float(added_volume if added_volume is not None else 1.0))
        filter_complex = (
            f"[0:a]volume={ov:g}[orig];"
            f"[1:a]adelay={start}:all=1,volume={av:g},apad=pad_dur={end/1000:g}[added];"
            f"[orig][added]amix=inputs=2:duration=longest:dropout_transition=0[aout]"
        )
        mux_args = [ffmpeg_path(), "-y", "-i", str(temp_video), "-i", audio_path, "-filter_complex", filter_complex,
                    "-map", "0:v:0", "-map", "[aout]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                    "-t", str(total_ms / 1000), str(output_path)]
        _run_ffmpeg(mux_args, total_ms, _weighted_progress(progress, 85, 15), cancel_event)
