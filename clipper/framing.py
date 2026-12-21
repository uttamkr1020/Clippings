#!/usr/bin/env python3
"""Content-aware face detection, tracking, and multi-mode composition planner.

Uses OpenCV (FaceDetectorYN / YuNet) and NumPy (already installed in the
environment) while keeping clipper.py strictly Python standard-library only.
"""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent
MODEL_PATH = ROOT / "models" / "face_detection_yunet_2023mar.onnx"
MODEL_URL = (
    "https://github.com/opencv/opencv_zoo/raw/main/models/"
    "face_detection_yunet/face_detection_yunet_2023mar.onnx"
)


def even(n: float | int) -> int:
    """Round to nearest even integer (minimum 2) for YUV420p compatibility."""
    return max(2, int(round(n / 2.0)) * 2)


def clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


@dataclass
class FaceObs:
    """Single sampled face observation in source pixel coordinates."""
    t: float
    x: float
    y: float
    w: float
    h: float
    score: float
    mouth_y: Optional[float] = None
    eye_y: Optional[float] = None
    eye_mid_x: Optional[float] = None
    nose_x: Optional[float] = None
    activity: float = 0.0

    @property
    def cx(self) -> float:
        return self.x + self.w * 0.5

    @property
    def cy(self) -> float:
        return self.y + self.h * 0.5

    @property
    def area(self) -> float:
        return max(0.0, self.w) * max(0.0, self.h)


@dataclass
class FaceTrack:
    """Persistent face track across sampled video timestamps."""
    track_id: int
    obs: list[FaceObs] = field(default_factory=list)

    @property
    def median_area(self) -> float:
        if not self.obs:
            return 0.0
        return float(np.median([o.area for o in self.obs]))

    @property
    def median_cx(self) -> float:
        return float(np.median([o.cx for o in self.obs]))

    @property
    def motion_std(self) -> float:
        if len(self.obs) < 2:
            return 0.0
        cxs = [o.cx for o in self.obs]
        cys = [o.cy for o in self.obs]
        return float(np.std(cxs) + np.std(cys))

    @property
    def activity_score(self) -> float:
        if not self.obs:
            return 0.0
        return float(np.mean([o.activity for o in self.obs])) + self.motion_std * 0.05


def ensure_model() -> Path:
    """Ensure the lightweight 228 KB YuNet ONNX model exists locally."""
    if MODEL_PATH.is_file() and MODEL_PATH.stat().st_size > 100_000:
        return MODEL_PATH
    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    urllib.request.urlretrieve(MODEL_URL, MODEL_PATH)
    return MODEL_PATH


class YuNetDetector:
    """Lightweight OpenCV FaceDetectorYN wrapper running on downscaled frames."""

    def __init__(self, conf_thresh: float = 0.55, analysis_width: int = 640):
        self.model_path = ensure_model()
        self.conf_thresh = conf_thresh
        self.analysis_width = analysis_width
        self._det = None
        self._det_size = None

    def detect(self, frame_bgr: np.ndarray, t: float) -> list[FaceObs]:
        h_src, w_src = frame_bgr.shape[:2]
        scale = min(1.0, self.analysis_width / float(w_src))
        aw, ah = max(32, int(round(w_src * scale))), max(32, int(round(h_src * scale)))
        img = cv2.resize(frame_bgr, (aw, ah)) if scale < 1.0 else frame_bgr
        if self._det is None or self._det_size != (aw, ah):
            self._det = cv2.FaceDetectorYN.create(
                str(self.model_path), "", (aw, ah), self.conf_thresh, 0.3, 15
            )
            self._det_size = (aw, ah)
        _, raw = self._det.detect(img)
        if raw is None or len(raw) == 0:
            return []
        inv = 1.0 / scale
        out: list[FaceObs] = []
        for row in raw:
            fx, fy, fw, fh = [float(v) * inv for v in row[:4]]
            if fw <= 2 or fh <= 2:
                continue
            re_x, re_y, le_x, le_y, nx, ny, rm_x, rm_y, lm_x, lm_y = [
                float(v) * inv for v in row[4:14]
            ]
            score = float(row[14])
            out.append(
                FaceObs(
                    t=t,
                    x=clamp(fx, 0.0, w_src - 2.0),
                    y=clamp(fy, 0.0, h_src - 2.0),
                    w=min(fw, w_src - max(0.0, fx)),
                    h=min(fh, h_src - max(0.0, fy)),
                    score=score,
                    eye_y=(re_y + le_y) * 0.5,
                    eye_mid_x=(re_x + le_x) * 0.5,
                    nose_x=nx,
                    mouth_y=(rm_y + lm_y) * 0.5,
                )
            )
        return out


def _iou(a: FaceObs, b: FaceObs) -> float:
    x0, y0 = max(a.x, b.x), max(a.y, b.y)
    x1, y1 = min(a.x + a.w, b.x + b.w), min(a.y + a.h, b.y + b.h)
    inter = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    if inter <= 0.0:
        return 0.0
    union = a.area + b.area - inter
    return inter / union if union > 0 else 0.0


def sample_video_faces(
    video_path: Path | str,
    offset_s: float,
    duration_s: float,
    sample_fps: float = 4.0,
    conf_thresh: float = 0.55,
    detector: Optional[object] = None,
    roi: Optional[tuple[int, int, int, int]] = None,
    analysis_width: int = 640,
) -> tuple[int, int, float, list[list[FaceObs]]]:
    """Sample frames across [offset_s, offset_s + duration_s] and detect faces.

    Returns (src_w, src_h, src_fps, samples) where each item in samples is a list
    of FaceObs for that sampled timestamp.
    """
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise RuntimeError(f"Cannot open video: {video_path}")
    try:
        src_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        src_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        src_fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        det = detector or YuNetDetector(conf_thresh=conf_thresh, analysis_width=analysis_width)
        step_s = 1.0 / max(0.5, sample_fps)
        t_rel = 0.0
        prev_gray = None
        samples: list[list[FaceObs]] = []
        while t_rel <= max(0.0, duration_s - 0.05):
            abs_ms = max(0.0, (offset_s + t_rel) * 1000.0)
            cap.set(cv2.CAP_PROP_POS_MSEC, abs_ms)
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            ox, oy = 0, 0
            work = frame
            if roi is not None:
                rx, ry, rw, rh = roi
                rx = int(clamp(rx, 0, src_w - 2))
                ry = int(clamp(ry, 0, src_h - 2))
                rw = int(clamp(rw, 2, src_w - rx))
                rh = int(clamp(rh, 2, src_h - ry))
                work = frame[ry:ry + rh, rx:rx + rw]
                ox, oy = rx, ry
            gray = cv2.cvtColor(work, cv2.COLOR_BGR2GRAY)
            obs_list = det.detect(work, t_rel)
            for ob in obs_list:
                # Compute lower-face / mouth activity against previous sampled frame
                if prev_gray is not None and prev_gray.shape == gray.shape:
                    mx0 = int(clamp(ob.x + ob.w * 0.2, 0, gray.shape[1] - 2))
                    mx1 = int(clamp(ob.x + ob.w * 0.8, mx0 + 1, gray.shape[1]))
                    my0 = int(clamp(ob.y + ob.h * 0.55, 0, gray.shape[0] - 2))
                    my1 = int(clamp(ob.y + ob.h * 0.95, my0 + 1, gray.shape[0]))
                    diff = cv2.absdiff(gray[my0:my1, mx0:mx1], prev_gray[my0:my1, mx0:mx1])
                    ob.activity = float(np.mean(diff))
                if ox or oy:
                    ob.x += ox
                    ob.y += oy
                    if ob.eye_mid_x is not None:
                        ob.eye_mid_x += ox
                    if ob.nose_x is not None:
                        ob.nose_x += ox
                    if ob.eye_y is not None:
                        ob.eye_y += oy
                    if ob.mouth_y is not None:
                        ob.mouth_y += oy
            prev_gray = gray
            samples.append(obs_list)
            t_rel += step_s
        return src_w, src_h, src_fps, samples
    finally:
        cap.release()


def track_faces(
    samples: list[list[FaceObs]],
    src_w: int,
    src_h: int,
    max_gap_s: float = 1.5,
    min_hits: int = 2,
) -> list[FaceTrack]:
    """Associate sampled detections into persistent FaceTracks."""
    tracks: list[FaceTrack] = []
    next_id = 1
    diag = math.hypot(src_w, src_h)
    for obs_list in samples:
        used_tracks: set[int] = set()
        # Greedily match largest faces first
        for ob in sorted(obs_list, key=lambda o: o.area, reverse=True):
            best_tr = None
            best_score = -1.0
            for tr in tracks:
                if tr.track_id in used_tracks:
                    continue
                last = tr.obs[-1]
                dt = ob.t - last.t
                if dt > max_gap_s:
                    continue
                iou = _iou(last, ob)
                dist = math.hypot(ob.cx - last.cx, ob.cy - last.cy) / max(1.0, diag)
                max_dist = 0.16 + 0.08 * min(1.5, max(0.0, dt))
                if iou >= 0.15 or dist <= max_dist:
                    score = iou * 2.0 + (1.0 - dist)
                    if score > best_score:
                        best_score = score
                        best_tr = tr
            if best_tr is not None:
                best_tr.obs.append(ob)
                used_tracks.add(best_tr.track_id)
            else:
                tr = FaceTrack(track_id=next_id, obs=[ob])
                next_id += 1
                tracks.append(tr)
                used_tracks.add(tr.track_id)
    valid = [tr for tr in tracks if len(tr.obs) >= min_hits]
    if not valid and tracks:
        valid = [max(tracks, key=lambda tr: len(tr.obs))]
    return valid


def _is_static_corner_avatar(tr: FaceTrack, all_tracks: list[FaceTrack], src_w: int, src_h: int) -> bool:
    """Reject small static cartoon/overlay faces in outer corners when a real speaker exists."""
    if len(all_tracks) <= 1:
        return False
    max_area = max(t.median_area for t in all_tracks)
    if tr.median_area >= 0.45 * max_area:
        return False
    cx = tr.median_cx
    cy = float(np.median([o.cy for o in tr.obs]))
    in_corner = (cx < src_w * 0.16 or cx > src_w * 0.84) and (cy < src_h * 0.22 or cy > src_h * 0.78)
    return in_corner and tr.motion_std < 3.5


def select_primary_track(tracks: list[FaceTrack], src_w: int, src_h: int) -> Optional[FaceTrack]:
    """Select the primary speaker track, deprioritizing static corner avatars."""
    if not tracks:
        return None
    filtered = [t for t in tracks if not _is_static_corner_avatar(t, tracks, src_w, src_h)]
    pool = filtered or tracks
    return max(
        pool,
        key=lambda t: len(t.obs) * (t.median_area ** 0.5) * (1.0 + min(2.0, t.activity_score * 0.1)),
    )


def compute_face_crop_box(
    ob: FaceObs,
    src_w: int,
    src_h: int,
    target_w: int,
    target_h: int,
    cfg: dict,
    max_width_cap: Optional[int] = None,
) -> tuple[float, float, int, int]:
    """Compute a headroom-safe, non-over-zoomed crop (x, y, cw, ch) around a face."""
    aspect = target_w / float(target_h)
    max_zoom = float(cfg.get("max_zoom", 1.4))
    headroom_frac = float(cfg.get("headroom_top_frac", 0.20))

    # Base crop fits full source height (or max_width_cap in split-screen podcasts)
    max_ch = src_h
    if max_width_cap is not None:
        max_ch = min(max_ch, int(max_width_cap / aspect))
    max_cw = even(min(src_w, max_ch * aspect))
    max_ch = even(max_cw / aspect)

    # Gentle zoom only when face is relatively small, bounded by max_zoom
    desired_ch = ob.h / 0.26
    min_ch = max_ch / max(1.0, max_zoom)
    ch = even(clamp(desired_ch, min_ch, max_ch))
    cw = even(min(src_w, ch * aspect))
    ch = even(cw / aspect)
    if cw > src_w:
        cw = even(src_w)
        ch = even(cw / aspect)
    if ch > src_h:
        ch = even(src_h)
        cw = even(ch * aspect)

    # Horizontal centering with gentle lead-room in gaze direction
    anchor_x = ob.cx
    if ob.nose_x is not None and ob.eye_mid_x is not None:
        gaze_shift = clamp(ob.nose_x - ob.eye_mid_x, -ob.w * 0.18, ob.w * 0.18)
        anchor_x += gaze_shift * 0.6
    crop_x = clamp(anchor_x - cw * 0.5, 0.0, max(0.0, float(src_w - cw)))

    # Vertical framing: preserve forehead headroom (~0.55*h above top) and chin
    top_target = ob.y - ob.h * 0.55
    desired_y = ob.y - headroom_frac * ch
    # Ensure forehead and chin stay inside crop when crop_h < src_h
    if top_target < desired_y:
        desired_y = top_target
    chin_bottom = ob.y + ob.h * 1.35
    if chin_bottom > desired_y + ch:
        desired_y = chin_bottom - ch
    crop_y = clamp(desired_y, 0.0, max(0.0, float(src_h - ch)))
    return crop_x, crop_y, cw, ch


def compute_crop_trajectory(
    track: Optional[FaceTrack],
    duration_s: float,
    src_w: int,
    src_h: int,
    target_w: int,
    target_h: int,
    cfg: dict,
    default_crop_x_frac: float = 0.5,
    max_width_cap: Optional[int] = None,
    sample_fps: float = 4.0,
) -> tuple[int, int, list[tuple[float, float, float]]]:
    """Generate a temporally smoothed, gap-interpolated (t, x, y) crop trajectory."""
    aspect = target_w / float(target_h)
    max_ch = src_h if max_width_cap is None else min(src_h, int(max_width_cap / aspect))
    fallback_cw = even(min(src_w, max_ch * aspect))
    fallback_ch = even(fallback_cw / aspect)
    fallback_x = clamp((src_w - fallback_cw) * default_crop_x_frac, 0.0, max(0.0, float(src_w - fallback_cw)))
    fallback_y = clamp((src_h - fallback_ch) * 0.5, 0.0, max(0.0, float(src_h - fallback_ch)))

    if track is None or not track.obs:
        return fallback_cw, fallback_ch, [(0.0, fallback_x, fallback_y)]

    # Fixed crop size using median face height so zoom never pumps frame-to-frame
    med_ob = FaceObs(
        t=0.0,
        x=float(np.median([o.x for o in track.obs])),
        y=float(np.median([o.y for o in track.obs])),
        w=float(np.median([o.w for o in track.obs])),
        h=float(np.median([o.h for o in track.obs])),
        score=1.0,
    )
    _, _, cw, ch = compute_face_crop_box(med_ob, src_w, src_h, target_w, target_h, cfg, max_width_cap)
    max_x = max(0.0, float(src_w - cw))
    max_y = max(0.0, float(src_h - ch))

    def target_xy(ob: FaceObs) -> tuple[float, float]:
        anchor_x = ob.cx
        if ob.nose_x is not None and ob.eye_mid_x is not None:
            anchor_x += clamp(ob.nose_x - ob.eye_mid_x, -ob.w * 0.18, ob.w * 0.18) * 0.6
        cx = clamp(anchor_x - cw * 0.5, 0.0, max_x)
        headroom = float(cfg.get("headroom_top_frac", 0.20))
        cy = ob.y - headroom * ch
        if ob.y - ob.h * 0.55 < cy:
            cy = ob.y - ob.h * 0.55
        if ob.y + ob.h * 1.35 > cy + ch:
            cy = (ob.y + ob.h * 1.35) - ch
        return cx, clamp(cy, 0.0, max_y)

    raw_pts = [(o.t, *target_xy(o)) for o in sorted(track.obs, key=lambda o: o.t)]
    ts = [p[0] for p in raw_pts]
    xs = [p[1] for p in raw_pts]
    ys = [p[2] for p in raw_pts]

    # Uniformly resample with linear interpolation across missing-detection gaps
    dt = 1.0 / max(1.0, sample_fps)
    grid_t = list(np.arange(0.0, max(dt, duration_s), dt))
    interp_x = np.interp(grid_t, ts, xs)
    interp_y = np.interp(grid_t, ts, ys)

    # Deadband + EMA + max velocity cap to prevent jitter and sudden snaps
    alpha = float(cfg.get("smooth_alpha", 0.22))
    dead_x = float(cfg.get("deadband_frac", 0.02)) * src_w
    dead_y = float(cfg.get("deadband_frac", 0.02)) * src_h
    max_step_x = float(cfg.get("max_pan_frac_per_s", 0.35)) * src_w * dt
    max_step_y = float(cfg.get("max_pan_frac_per_s", 0.35)) * src_h * dt

    cur_x, cur_y = float(interp_x[0]), float(interp_y[0])
    traj: list[tuple[float, float, float]] = [(0.0, cur_x, cur_y)]
    for t, tx, ty in zip(grid_t[1:], interp_x[1:], interp_y[1:]):
        dx = 0.0 if abs(tx - cur_x) < dead_x else (tx - cur_x) * alpha
        dy = 0.0 if abs(ty - cur_y) < dead_y else (ty - cur_y) * alpha
        dx = clamp(dx, -max_step_x, max_step_x)
        dy = clamp(dy, -max_step_y, max_step_y)
        cur_x = clamp(cur_x + dx, 0.0, max_x)
        cur_y = clamp(cur_y + dy, 0.0, max_y)
        traj.append((float(t), cur_x, cur_y))
    return cw, ch, traj


def write_sendcmd(path: Path, traj: list[tuple[float, float, float]], target_filter: str = "crop") -> None:
    """Write FFmpeg sendcmd commands whenever crop coordinates move >= 1 px."""
    lines: list[str] = []
    last_x = last_y = None
    for t, x, y in traj:
        ix, iy = int(round(x)), int(round(y))
        if last_x is None or abs(ix - last_x) >= 1 or abs(iy - last_y) >= 1:
            lines.append(f"{t:.3f} {target_filter} x {ix}, {target_filter} y {iy};")
            last_x, last_y = ix, iy
    if not lines:
        lines.append(f"0.000 {target_filter} x 0, {target_filter} y 0;")
    path.write_text("\n".join(lines) + "\n", encoding="ascii")


# ---------- Composition Strategies ----------

def plan_standard(
    video_path: Path,
    offset_s: float,
    duration_s: float,
    out_dir: Path,
    clip_id: int,
    cfg: dict,
    ass_name: str,
    samples: Optional[tuple[int, int, float, list[list[FaceObs]]]] = None,
) -> dict:
    """Standard mode: face-aware dynamic 9:16 crop with smoothing."""
    W, H = int(cfg["out_width"]), int(cfg["out_height"])
    fcfg = cfg.get("framing", {})
    sample_fps = float(fcfg.get("sample_fps", 4.0))
    if samples is None:
        src_w, src_h, _, obs_samples = sample_video_faces(
            video_path, offset_s, duration_s, sample_fps=sample_fps,
            conf_thresh=float(fcfg.get("min_confidence", 0.55)),
            analysis_width=int(fcfg.get("analysis_width", 640)),
        )
    else:
        src_w, src_h, _, obs_samples = samples

    tracks = track_faces(obs_samples, src_w, src_h, max_gap_s=float(fcfg.get("max_missing_s", 1.5)))
    primary = select_primary_track(tracks, src_w, src_h)
    cw, ch, traj = compute_crop_trajectory(
        primary, duration_s, src_w, src_h, W, H, fcfg,
        default_crop_x_frac=float(cfg.get("crop_x", 0.5)), sample_fps=sample_fps,
    )
    cmd_name = f"cmd_{clip_id}_std.txt"
    write_sendcmd(out_dir / cmd_name, traj)
    x0, y0 = int(round(traj[0][1])), int(round(traj[0][2]))
    filt = (
        f"[0:v]sendcmd=f={cmd_name},crop={cw}:{ch}:{x0}:{y0},"
        f"scale={W}:{H}:flags=lanczos,setsar=1,ass={ass_name}[v]"
    )
    return {
        "mode_requested": "standard",
        "mode_used": "standard",
        "faces_tracked": len(tracks),
        "fallback_used": primary is None,
        "crop_size": [cw, ch],
        "trajectory_points": len(traj),
        "extra_inputs": [],
        "filter_complex": filt,
        "notes": [] if primary else ["No face detected; fell back to configured crop_x."],
    }


def _merge_spatial_tracks(tracks: list[FaceTrack], src_w: int) -> list[FaceTrack]:
    """Merge fragmented tracks of the same stationary speaker across cuts/occlusions."""
    if len(tracks) <= 1:
        return tracks
    ordered = sorted(tracks, key=lambda t: len(t.obs), reverse=True)
    merged: list[FaceTrack] = []
    for tr in ordered:
        tr_times = {round(o.t, 2) for o in tr.obs}
        placed = False
        for m in merged:
            m_times = {round(o.t, 2) for o in m.obs}
            co_occur = len(tr_times & m_times)
            # Only merge if they do not appear simultaneously in the same frames
            if co_occur == 0 and abs(tr.median_cx - m.median_cx) < src_w * 0.18:
                m.obs.extend(tr.obs)
                m.obs.sort(key=lambda o: o.t)
                placed = True
                break
        if not placed:
            merged.append(FaceTrack(track_id=tr.track_id, obs=list(tr.obs)))
    return merged


def _split_screen_bounds(tracks: list[FaceTrack], src_w: int) -> bool:
    """Return True if two speakers appear on opposite halves of a split-screen frame."""
    if len(tracks) < 2:
        return False
    cxs = sorted(t.median_cx for t in tracks[:2])
    return cxs[0] < src_w * 0.48 and cxs[1] > src_w * 0.52


def plan_podcast(
    video_path: Path,
    offset_s: float,
    duration_s: float,
    out_dir: Path,
    clip_id: int,
    cfg: dict,
    ass_name: str,
    samples: Optional[tuple[int, int, float, list[list[FaceObs]]]] = None,
) -> dict:
    """Podcast mode: stacked two-speaker composition with single-speaker fallback."""
    W, H = int(cfg["out_width"]), int(cfg["out_height"])
    fcfg = cfg.get("framing", {})
    pcfg = cfg.get("podcast", {})
    sample_fps = float(fcfg.get("sample_fps", 4.0))
    if samples is None:
        src_w, src_h, _, obs_samples = sample_video_faces(
            video_path, offset_s, duration_s, sample_fps=sample_fps,
            conf_thresh=float(fcfg.get("min_confidence", 0.55)),
            analysis_width=int(fcfg.get("analysis_width", 640)),
        )
    else:
        src_w, src_h, _, obs_samples = samples

    raw_tracks = track_faces(obs_samples, src_w, src_h, max_gap_s=float(fcfg.get("max_missing_s", 1.5)))
    non_logo = [t for t in raw_tracks if not _is_static_corner_avatar(t, raw_tracks, src_w, src_h)]
    tracks = _merge_spatial_tracks(non_logo or raw_tracks, src_w)

    notes: list[str] = []
    if len(tracks) <= 1 and pcfg.get("single_speaker_fallback", True):
        plan = plan_standard(
            video_path, offset_s, duration_s, out_dir, clip_id, cfg, ass_name,
            samples=(src_w, src_h, 30.0, obs_samples),
        )
        plan["mode_requested"] = "podcast"
        plan["mode_used"] = "podcast_single_fallback"
        plan["notes"].append("Only <=1 speaker detected; switched to full-frame face-aware composition.")
        return plan

    # If > 2 people detected, score by visual speaking/mouth activity + presence
    if len(tracks) > 2:
        scored = sorted(
            tracks,
            key=lambda t: (t.activity_score * 0.6 + len(t.obs) * 0.4) * (t.median_area ** 0.35),
            reverse=True,
        )
        selected = sorted(scored[:2], key=lambda t: t.median_cx)
        notes.append(
            f"{len(tracks)} speakers detected; ranked top 2 via visual mouth/motion activity "
            "(no multi-mic audio diarization)."
        )
    else:
        selected = sorted(tracks[:2], key=lambda t: t.median_cx)

    split_ratio = clamp(float(pcfg.get("split_ratio", 0.5)), 0.3, 0.7)
    top_h = even(H * split_ratio)
    bot_h = H - top_h
    if bot_h % 2 != 0:
        top_h -= 1
        bot_h += 1

    # Prevent split-screen seam bleed when speakers sit on left/right halves
    split_screen = _split_screen_bounds(selected, src_w)
    max_w_cap = int(src_w * 0.49) if split_screen else None
    merged_fcfg = {**fcfg, "max_zoom": float(pcfg.get("max_zoom", 1.35))}

    cw1, ch1, traj1 = compute_crop_trajectory(
        selected[0], duration_s, src_w, src_h, W, top_h, merged_fcfg,
        default_crop_x_frac=float(pcfg.get("speaker1_crop_x") or 0.25),
        max_width_cap=max_w_cap, sample_fps=sample_fps,
    )
    cw2, ch2, traj2 = compute_crop_trajectory(
        selected[1], duration_s, src_w, src_h, W, bot_h, merged_fcfg,
        default_crop_x_frac=float(pcfg.get("speaker2_crop_x") or 0.75),
        max_width_cap=max_w_cap, sample_fps=sample_fps,
    )
    if split_screen:
        half_x = src_w // 2
        traj1 = [(t, clamp(x, 0.0, max(0.0, float(half_x - cw1))), y) for t, x, y in traj1]
        traj2 = [(t, clamp(x, float(half_x), max(float(half_x), float(src_w - cw2))), y) for t, x, y in traj2]

    cmd1, cmd2 = f"cmd_{clip_id}_pod1.txt", f"cmd_{clip_id}_pod2.txt"
    write_sendcmd(out_dir / cmd1, traj1)
    write_sendcmd(out_dir / cmd2, traj2)
    x1, y1 = int(round(traj1[0][1])), int(round(traj1[0][2]))
    x2, y2 = int(round(traj2[0][1])), int(round(traj2[0][2]))

    filt = (
        f"[0:v]split=2[p1][p2];"
        f"[p1]sendcmd=f={cmd1},crop={cw1}:{ch1}:{x1}:{y1},scale={W}:{top_h}:flags=lanczos[top];"
        f"[p2]sendcmd=f={cmd2},crop={cw2}:{ch2}:{x2}:{y2},scale={W}:{bot_h}:flags=lanczos[bot];"
        f"[top][bot]vstack=inputs=2,setsar=1,ass={ass_name}[v]"
    )
    return {
        "mode_requested": "podcast",
        "mode_used": "podcast_stacked",
        "faces_tracked": len(tracks),
        "split_heights": [top_h, bot_h],
        "extra_inputs": [],
        "filter_complex": filt,
        "notes": notes,
    }


def _detect_embedded_webcam_box(
    frame_bgr: np.ndarray, face: FaceObs
) -> tuple[int, int, int, int]:
    """Estimate the embedded webcam rectangle around a corner face."""
    h_src, w_src = frame_bgr.shape[:2]
    # Anchor to the nearest corner and use standard webcam geometry around the face
    on_right = face.cx > w_src * 0.5
    on_bottom = face.cy > h_src * 0.5

    # Default webcam bounds derived from face scale (~22-35% of frame width)
    est_w = even(clamp(max(face.w * 4.5, w_src * 0.24), w_src * 0.18, w_src * 0.40))
    est_h = even(clamp(est_w * 0.62, face.h * 2.4, h_src * 0.42))

    # Refine inner edge via horizontal/vertical gradient peak near estimated boundary
    gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    gx = np.abs(np.diff(gray.astype(np.float32), axis=1))
    gy = np.abs(np.diff(gray.astype(np.float32), axis=0))

    if on_right:
        search_x0 = max(int(w_src * 0.5), int(face.x - face.w * 3.5))
        search_x1 = max(search_x0 + 4, int(face.x - face.w * 0.3))
        band_y0 = 0 if not on_bottom else max(0, h_src - est_h)
        band_y1 = min(h_src, band_y0 + est_h)
        col_energy = gx[band_y0:band_y1, search_x0:search_x1].mean(axis=0)
        wx = search_x0 + int(np.argmax(col_energy)) if len(col_energy) else (w_src - est_w)
        ww = even(clamp(w_src - wx, face.w * 2.5, w_src * 0.42))
        wx = max(0, w_src - ww)
    else:
        wx = 0
        search_x0 = min(w_src - 4, int(face.x + face.w * 1.3))
        search_x1 = min(w_src - 2, int(face.x + face.w * 4.5))
        band_y0 = 0 if not on_bottom else max(0, h_src - est_h)
        band_y1 = min(h_src, band_y0 + est_h)
        col_energy = gx[band_y0:band_y1, search_x0:search_x1].mean(axis=0)
        ww = even(clamp((search_x0 + int(np.argmax(col_energy))) if len(col_energy) else est_w, face.w * 2.5, w_src * 0.42))

    if not on_bottom:
        wy = 0
        search_y0 = min(h_src - 4, int(face.y + face.h * 1.2))
        search_y1 = min(h_src - 2, int(face.y + face.h * 3.5))
        row_energy = gy[search_y0:search_y1, wx:wx + ww].mean(axis=1)
        wh = even(clamp((search_y0 + int(np.argmax(row_energy))) if len(row_energy) else est_h, face.h * 2.2, h_src * 0.45))
    else:
        search_y0 = max(int(h_src * 0.45), int(face.y - face.h * 2.5))
        search_y1 = max(search_y0 + 4, int(face.y - face.h * 0.2))
        row_energy = gy[search_y0:search_y1, wx:wx + ww].mean(axis=1)
        wy = search_y0 + int(np.argmax(row_energy)) if len(row_energy) else (h_src - est_h)
        wh = even(clamp(h_src - wy, face.h * 2.2, h_src * 0.45))
        wy = max(0, h_src - wh)

    return int(wx), int(wy), int(ww), int(wh)


def _create_pip_assets(
    out_dir: Path,
    clip_id: int,
    pip_w: int,
    pip_h: int,
    radius: int,
    border_px: int,
    border_hex: str,
) -> tuple[Path, Optional[Path]]:
    """Generate anti-aliased rounded-corner grayscale alpha mask & optional border PNG."""
    yy, xx = np.mgrid[0:pip_h, 0:pip_w].astype(np.float32)
    r = float(clamp(radius, 0, min(pip_w, pip_h) // 2 - 1))

    if r > 0:
        # Signed distance to rounded rectangle
        qx = np.maximum(np.abs(xx - (pip_w - 1) * 0.5) - (pip_w * 0.5 - r), 0.0)
        qy = np.maximum(np.abs(yy - (pip_h - 1) * 0.5) - (pip_h * 0.5 - r), 0.0)
        dist = np.hypot(qx, qy) - r
        alpha = np.clip(0.5 - dist, 0.0, 1.0) * 255.0
    else:
        alpha = np.full((pip_h, pip_w), 255.0, dtype=np.float32)

    mask_path = out_dir / f"pip_mask_{clip_id}.png"
    cv2.imwrite(str(mask_path), alpha.astype(np.uint8))

    border_path = None
    if border_px > 0:
        hx = border_hex.lstrip("#")
        rgb = tuple(int(hx[i:i + 2], 16) for i in (0, 2, 4)) if len(hx) == 6 else (255, 255, 255)
        b_bgra = np.zeros((pip_h, pip_w, 4), dtype=np.uint8)
        b_bgra[:, :, 0] = rgb[2]
        b_bgra[:, :, 1] = rgb[1]
        b_bgra[:, :, 2] = rgb[0]
        if r > 0:
            inner_dist = dist + float(border_px)
            ring_alpha = np.clip(0.5 - dist, 0.0, 1.0) * (1.0 - np.clip(0.5 - inner_dist, 0.0, 1.0))
        else:
            edge = (xx < border_px) | (xx >= pip_w - border_px) | (yy < border_px) | (yy >= pip_h - border_px)
            ring_alpha = edge.astype(np.float32)
        b_bgra[:, :, 3] = (ring_alpha * 255.0).astype(np.uint8)
        border_path = out_dir / f"pip_border_{clip_id}.png"
        cv2.imwrite(str(border_path), b_bgra)
    return mask_path, border_path


def estimate_audio_sync_offset(
    main_video: Path | str,
    main_offset_s: float,
    webcam_video: Path | str,
    duration_s: float = 15.0,
) -> float:
    """Estimate webcam-to-gameplay delay (seconds) via 100 Hz audio envelope correlation."""
    def extract_env(path: Path | str, start: float) -> Optional[np.ndarray]:
        cmd = [
            "ffmpeg", "-v", "error", "-ss", f"{max(0.0, start):.3f}",
            "-i", str(path), "-t", f"{duration_s:.3f}",
            "-vn", "-ac", "1", "-ar", "4000", "-f", "s16le", "-",
        ]
        res = subprocess.run(cmd, capture_output=True)
        if res.returncode != 0 or len(res.stdout) < 800:
            return None
        pcm = np.frombuffer(res.stdout, dtype=np.int16).astype(np.float32)
        # Downsample magnitude envelope to 100 Hz (40 samples per bin)
        n = (len(pcm) // 40) * 40
        if n < 400:
            return None
        env = np.abs(pcm[:n].reshape(-1, 40)).mean(axis=1)
        env -= env.mean()
        std = env.std()
        return env / std if std > 1e-6 else None

    e1 = extract_env(main_video, main_offset_s)
    e2 = extract_env(webcam_video, 0.0)
    if e1 is None or e2 is None:
        return 0.0
    corr = np.correlate(e1, e2, mode="full")
    lags = np.arange(-(len(e2) - 1), len(e1))
    # Search within +-5.0 seconds
    mask = np.abs(lags) <= 500
    best_lag = lags[mask][int(np.argmax(corr[mask]))]
    return round(float(best_lag) / 100.0, 3)


def _pip_coords(pos: str, W: int, H: int, pw: int, ph: int, margin: int) -> tuple[int, int]:
    positions = {
        "top-right": (W - pw - margin, margin),
        "top-left": (margin, margin),
        "bottom-right": (W - pw - margin, H - ph - margin),
        "bottom-left": (margin, H - ph - margin),
        "top-center": ((W - pw) // 2, margin),
        "bottom-center": ((W - pw) // 2, H - ph - margin),
    }
    return positions.get(pos, positions["top-right"])


def plan_gaming(
    video_path: Path,
    offset_s: float,
    duration_s: float,
    out_dir: Path,
    clip_id: int,
    cfg: dict,
    ass_name: str,
) -> dict:
    """Gaming mode: primary gameplay layer + face-aware webcam PiP (embedded or separate)."""
    W, H = int(cfg["out_width"]), int(cfg["out_height"])
    fcfg = cfg.get("framing", {})
    gcfg = cfg.get("gaming", {})
    sample_fps = float(fcfg.get("sample_fps", 4.0))

    pip_w = even(clamp(float(gcfg.get("pip_size", 0.30)), 0.15, 0.55) * W)
    pip_h = even(pip_w * 0.75)  # crisp 4:3 PiP framing
    margin = int(gcfg.get("pip_margin", 24))
    radius = int(gcfg.get("pip_radius", 20))
    border_px = int(gcfg.get("pip_border_px", 4))
    border_color = str(gcfg.get("pip_border_color", "#FFFFFF"))
    pip_pos = str(gcfg.get("pip_position", "top-right"))
    px, py = _pip_coords(pip_pos, W, H, pip_w, pip_h, margin)

    webcam_src = str(gcfg.get("webcam_source", "") or "").strip()
    gameplay_fit = str(gcfg.get("gameplay_fit", "contain"))
    notes: list[str] = []
    extra_inputs: list[list[str]] = []

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise RuntimeError(f"Cannot open gameplay video: {video_path}")
    src_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    src_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, offset_s + min(1.0, duration_s * 0.25)) * 1000.0)
    ok, sample_frame = cap.read()
    cap.release()

    sync_val = gcfg.get("sync_offset_s", 0.0)
    sync_offset_s = 0.0
    has_webcam = False
    delogo_box: Optional[tuple[int, int, int, int]] = None

    if webcam_src:
        wb_path = Path(webcam_src).resolve()
        if not wb_path.is_file():
            raise RuntimeError(f"Gaming webcam_source not found: {wb_path}")
        if str(sync_val).lower() == "auto":
            sync_offset_s = estimate_audio_sync_offset(video_path, offset_s, wb_path)
            notes.append(f"Auto-estimated webcam sync offset: {sync_offset_s:+.3f}s")
        else:
            sync_offset_s = float(sync_val)
        wb_w, wb_h, _, wb_samples = sample_video_faces(
            wb_path, max(0.0, offset_s - sync_offset_s), duration_s, sample_fps=sample_fps,
            conf_thresh=float(fcfg.get("min_confidence", 0.55)),
            analysis_width=int(fcfg.get("analysis_width", 640)),
        )
        wb_tracks = track_faces(wb_samples, wb_w, wb_h, max_gap_s=float(fcfg.get("max_missing_s", 1.5)))
        wb_primary = select_primary_track(wb_tracks, wb_w, wb_h)
        cw, ch, traj = compute_crop_trajectory(
            wb_primary, duration_s, wb_w, wb_h, pip_w, pip_h, fcfg, sample_fps=sample_fps
        )
        cmd_pip = f"cmd_{clip_id}_pip.txt"
        write_sendcmd(out_dir / cmd_pip, traj)
        x0, y0 = int(round(traj[0][1])), int(round(traj[0][2]))

        # Build FFmpeg extra input for separate webcam with sync offset
        # sync_offset_s > 0: webcam started later than gameplay -> delay or seek less
        wb_seek = max(0.0, offset_s - sync_offset_s)
        wb_delay = max(0.0, sync_offset_s - offset_s)
        wb_in_args = (["-ss", f"{wb_seek:.3f}"] if wb_seek > 0 else []) + ["-i", str(wb_path)]
        extra_inputs.append(wb_in_args)
        wb_stream = "1:v"
        wb_pts_filter = f",setpts=PTS+{wb_delay:.3f}/TB" if wb_delay > 0 else ",setpts=PTS-STARTPTS"
        has_webcam = True
    else:
        # Detect embedded webcam in corner regions
        _, _, _, full_samples = sample_video_faces(
            video_path, offset_s, duration_s, sample_fps=sample_fps,
            conf_thresh=float(fcfg.get("min_confidence", 0.55)),
            analysis_width=int(fcfg.get("analysis_width", 640)),
        )
        full_tracks = track_faces(full_samples, src_w, src_h, max_gap_s=float(fcfg.get("max_missing_s", 1.5)))
        # Prefer faces located in outer quadrants (typical OBS webcam placement)
        corner_tracks = [
            t for t in full_tracks
            if (t.median_cx < src_w * 0.35 or t.median_cx > src_w * 0.65)
            and (np.median([o.cy for o in t.obs]) < src_h * 0.40 or np.median([o.cy for o in t.obs]) > src_h * 0.60)
        ]
        cam_track = select_primary_track(corner_tracks or full_tracks, src_w, src_h)
        if cam_track is not None and ok and sample_frame is not None:
            med_ob = cam_track.obs[len(cam_track.obs) // 2]
            wx, wy, ww, wh = _detect_embedded_webcam_box(sample_frame, med_ob)
            # Track face within the embedded webcam box using clipped trajectories
            cw, ch, traj = compute_crop_trajectory(
                cam_track, duration_s, src_w, src_h, pip_w, pip_h,
                {**fcfg, "max_zoom": 3.5}, max_width_cap=ww, sample_fps=sample_fps,
            )
            # Clamp crop strictly inside the detected webcam rectangle (wx, wy, ww, wh)
            cw = even(min(cw, ww))
            ch = even(min(ch, cw * pip_h / pip_w))
            if ch > wh:
                ch = even(wh)
                cw = even(ch * pip_w / pip_h)
            clamped_traj = [
                (t, clamp(x, float(wx), float(wx + ww - cw)), clamp(y, float(wy), float(wy + wh - ch)))
                for t, x, y in traj
            ]
            cmd_pip = f"cmd_{clip_id}_pip.txt"
            write_sendcmd(out_dir / cmd_pip, clamped_traj)
            x0, y0 = int(round(clamped_traj[0][1])), int(round(clamped_traj[0][2]))
            wb_stream = "0:v"
            wb_pts_filter = ""
            has_webcam = True
            if gcfg.get("reposition_embedded_webcam", True):
                delogo_box = (max(1, wx), max(1, wy), min(src_w - max(1, wx) - 1, ww), min(src_h - max(1, wy) - 1, wh))
        else:
            notes.append("No embedded webcam detected; rendering gameplay only.")

    # Build primary gameplay layer
    if gameplay_fit == "fill":
        gp_chain = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}"
    else:
        # Full gameplay visible & recognizable over blurred gameplay canvas
        gp_delogo = (
            f"delogo=x={delogo_box[0]}:y={delogo_box[1]}:w={delogo_box[2]}:h={delogo_box[3]},"
            if delogo_box else ""
        )
        fg_h = even(W * src_h / src_w)
        gp_chain = (
            f"{gp_delogo}split=2[gbg][gfg];"
            f"[gbg]scale={W // 4}:{H // 4}:force_original_aspect_ratio=increase,"
            f"crop={W // 4}:{H // 4},boxblur=6,scale={W}:{H}[gbg2];"
            f"[gfg]scale={W}:{fg_h}:flags=lanczos[gfg2];"
            f"[gbg2][gfg2]overlay=(W-w)/2:(H-h)/2"
        )

    if not has_webcam:
        if gameplay_fit == "fill":
            filt = f"[0:v]{gp_chain},setsar=1,ass={ass_name}[v]"
        else:
            filt = f"[0:v]{gp_chain}[gp];[gp]setsar=1,ass={ass_name}[v]"
        return {
            "mode_requested": "gaming",
            "mode_used": "gaming_gameplay_only",
            "webcam_detected": False,
            "sync_offset_s": sync_offset_s,
            "extra_inputs": extra_inputs,
            "filter_complex": filt,
            "notes": notes,
        }

    mask_path, border_path = _create_pip_assets(
        out_dir, clip_id, pip_w, pip_h, radius, border_px, border_color
    )
    mask_idx = 1 + len(extra_inputs)
    extra_inputs.append(["-loop", "1", "-i", str(mask_path)])
    if border_path is not None:
        border_idx = 1 + len(extra_inputs)
        extra_inputs.append(["-loop", "1", "-i", str(border_path)])

    # Compose gameplay + rounded PiP + optional border + subtitles
    if gameplay_fit == "fill":
        gp_prefix = f"[0:v]{gp_chain}[gp];" if wb_stream != "0:v" else f"[0:v]split=2[gp0][wb0];[gp0]{gp_chain}[gp];"
    else:
        gp_prefix = (
            f"[0:v]{gp_chain}[gp];" if wb_stream != "0:v"
            else f"[0:v]split=2[gp0][wb0];[gp0]{gp_chain}[gp];"
        )
    wb_in = "[wb0]" if wb_stream == "0:v" else f"[{wb_stream}]"

    pip_chain = (
        f"{wb_in}sendcmd=f={cmd_pip},crop={cw}:{ch}:{x0}:{y0},"
        f"scale={pip_w}:{pip_h}:flags=lanczos{wb_pts_filter},format=yuva420p[pip_raw];"
        f"[{mask_idx}:v]format=gray[pip_m];"
        f"[pip_raw][pip_m]alphamerge=shortest=1[pip_masked];"
        f"[gp][pip_masked]overlay={px}:{py}:shortest=1"
    )
    if border_path is not None:
        pip_chain += f"[gp_pip];[gp_pip][{border_idx}:v]overlay={px}:{py}:shortest=1"
    pip_chain += f",setsar=1,ass={ass_name}[v]"

    return {
        "mode_requested": "gaming",
        "mode_used": "gaming_separate_webcam" if webcam_src else "gaming_embedded_webcam",
        "webcam_detected": True,
        "pip_rect": [px, py, pip_w, pip_h],
        "delogo_box": list(delogo_box) if delogo_box else None,
        "sync_offset_s": sync_offset_s,
        "extra_inputs": extra_inputs,
        "filter_complex": gp_prefix + pip_chain,
        "notes": notes,
    }


def plan_composition(
    video_path: Path,
    offset_s: float,
    duration_s: float,
    out_dir: Path,
    clip_id: int,
    cfg: dict,
    ass_name: str,
) -> dict:
    """Dispatch to the requested composition strategy."""
    mode = str(cfg.get("content_mode", "standard")).lower()
    if mode == "podcast":
        return plan_podcast(video_path, offset_s, duration_s, out_dir, clip_id, cfg, ass_name)
    if mode == "gaming":
        return plan_gaming(video_path, offset_s, duration_s, out_dir, clip_id, cfg, ass_name)
    return plan_standard(video_path, offset_s, duration_s, out_dir, clip_id, cfg, ass_name)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", required=True)
    ap.add_argument("--offset", type=float, required=True)
    ap.add_argument("--duration", type=float, required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--clip-id", type=int, required=True)
    ap.add_argument("--ass", required=True)
    ap.add_argument("--config", required=True, help="JSON config string")
    ap.add_argument("--plan-out", required=True)
    a = ap.parse_args()
    cfg = json.loads(a.config)
    plan = plan_composition(
        Path(a.input).resolve(), a.offset, a.duration, Path(a.out_dir).resolve(),
        a.clip_id, cfg, a.ass,
    )
    Path(a.plan_out).write_text(json.dumps(plan, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
