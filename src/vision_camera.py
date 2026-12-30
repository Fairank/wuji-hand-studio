"""Windows camera process. No SDK, device connection or motion authority.

The parent reads UTF-8 NDJSON from stdout and owns process lifetime. There are
no commands over stdin. A standalone one-image fixture is marked explicitly.
"""
import argparse
import base64
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import time

MODEL_SHA256 = 'fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1'


class CameraError(RuntimeError):
    pass


def model_bytes():
    try:
        data = Path(__file__).with_name('hand_landmarker.task').read_bytes()
    except OSError as error:
        raise CameraError('缺少本地手部识别模型 / Local hand model unavailable') from error
    if hashlib.sha256(data).hexdigest() != MODEL_SHA256:
        raise CameraError('手部识别模型校验失败 / Hand model integrity check failed')
    return data


def select_camera(rows, requested):
    """Use the same backend for enumeration and capture. Never probe by opening."""
    if requested is not None:
        if requested >= 0 and any(c.index == requested for c in rows):
            return requested
        raise CameraError('所选摄像头不可用 / Selected camera unavailable')
    color = [c for c in rows if not re.search(r'\bIR\b|infrared|depth|红外|深度', c.name, re.I)]
    if not color:
        raise CameraError('未发现彩色摄像头 / No color camera found')
    return min(color, key=lambda c: (
        not bool(re.search(r'\b(FHD|RGB|Color|1080p)\b', c.name, re.I)), c.index)).index


def extract_hands(result):
    # MediaPipe Tasks 0.10.35 receives the unmirrored capture. Anatomical
    # labels and metric world coordinates stay in the original frame.
    labels, xy, xyz = result.handedness, result.hand_landmarks, result.hand_world_landmarks
    if not (len(labels) == len(xy) == len(xyz) <= 2):
        return []
    hands = []
    for candidates, screen, world in zip(labels, xy, xyz):
        if not candidates or len(screen) != 21 or len(world) != 21:
            return []
        cat = candidates[0]
        side = (cat.category_name or '').lower()
        if (side not in ('left', 'right') or not 0 <= cat.score <= 1
                or any(hand['side'] == side for hand in hands)):
            return []
        points = [[p.x, p.y, p.z] for p in world]
        landmarks = [[1. - p.x, p.y] for p in screen]
        if not all(math.isfinite(v) for row in points + landmarks for v in row):
            return []
        hands.append(dict(side=side, score=cat.score, points=points, landmarks=landmarks))
    return hands


def packet(seq, captured, jpeg, result):
    hands = extract_hands(result)
    return dict(type='frame', seq=seq, captured=captured,
                image=base64.b64encode(jpeg).decode('ascii'), hands=hands,
                ambiguous=bool(result.hand_landmarks and not hands))


def quality_report(light, highlight, axes):
    """Use only this frame. Bound exposure by its bright tail and skip darkness."""
    gain = 1.
    if light >= 4 and highlight >= 12:
        gain = max(1., min(4., 72 / light, 240 / highlight))
    # A broad edge has little second derivative relative to its gradient.
    # Check both directions independently so directional smear is detectable.
    blurred = any(first >= 1 and second < .6 * first for first, second in axes)
    sharpness = sum(second for _, second in axes) / 2
    return dict(light=round(light, 2), sharpness=round(sharpness, 2),
                gain=gain, blurred=blurred, enhanced=blurred or gain > 1.)


def prepare_image(cv, image):
    """Measure unmodified luma on a small copy. Preserve field of view and orientation."""
    h, w = image.shape[:2]
    if min(h, w) < 3:
        raise CameraError('摄像头画面过小 / Camera image too small')
    scale = min(1., 240 / max(w, h))
    sample = image if scale == 1 else cv.resize(
        image, (max(3, round(w * scale)), max(3, round(h * scale))), interpolation=cv.INTER_AREA)
    gray = cv.cvtColor(sample, cv.COLOR_BGR2GRAY)
    counts = cv.calcHist([gray], [0], None, [256], [0, 256]).cumsum()
    highlight = int(counts.searchsorted(gray.size * .995))
    axes = []
    for dx, dy, a, b in ((2, 0, gray[:, 1:], gray[:, :-1]), (0, 2, gray[1:], gray[:-1])):
        first = cv.mean(cv.absdiff(a, b))[0]
        second = cv.mean(cv.convertScaleAbs(cv.Sobel(gray, cv.CV_16S, dx, dy, ksize=1)))[0]
        axes.append((first, second))
    info = quality_report(cv.mean(gray)[0], highlight, axes)
    if info['gain'] > 1.:
        image = cv.convertScaleAbs(image, alpha=info['gain'])
    if info['blurred']:
        # Mild, resolution-relative unsharp mask. No synthesis of missing frames.
        size = 2 * max(1, round(max(w, h) / 100)) + 1
        image = cv.addWeighted(image, 1.25, cv.blur(image, (size, size)), -.25, 0.)
    return image, info


class Latest:
    """One slot per camera. A slow detector or viewer cannot build an input queue."""
    def __init__(self):
        self.condition = threading.Condition()
        self.sequence = 0
        self.frame = self.error = None
        self.stop = threading.Event()

    def put(self, wall, clock, image):
        with self.condition:
            self.sequence += 1
            self.frame = (self.sequence, wall, clock, image)
            self.condition.notify()

    def fail(self, reason):
        with self.condition:
            self.error = reason
            self.frame = None
            self.condition.notify()

    def get(self, after, timeout):
        with self.condition:
            if not self.condition.wait_for(lambda: self.error or self.sequence > after, timeout):
                raise CameraError('摄像头无新画面 / Camera frame timeout')
            if self.error:
                raise CameraError(self.error)
            return self.frame


def capture(cv, stream, index):
    dev = None
    try:
        dev = cv.VideoCapture(index, cv.CAP_DSHOW)
        if not dev.isOpened():
            raise CameraError('无法打开摄像头，请检查权限和占用情况 / Cannot open camera')
        while not stream.stop.is_set():
            ok, image = dev.read()
            wall, clock = time.time(), time.monotonic()
            if not ok or image is None:
                raise CameraError('摄像头已断开或读取失败 / Camera read failed')
            stream.put(wall, clock, image)
    except CameraError as error:
        stream.fail(str(error))
    except Exception:
        stream.fail('摄像头初始化或读取失败 / Camera capture failed')
    finally:
        if dev is not None:
            dev.release()


def emit(row):
    print(json.dumps(row, separators=(',', ':'), allow_nan=False), flush=True)


def detect(cv, mp, detector, sample, stamp):
    seq, wall, _, image = sample
    h, w = image.shape[:2]
    if max(h, w) > 960:
        scale = 960 / max(h, w)
        image = cv.resize(image, None, fx=scale, fy=scale, interpolation=cv.INTER_AREA)
    image, quality = prepare_image(cv, image)
    rgb = mp.Image(image_format=mp.ImageFormat.SRGB, data=cv.cvtColor(image, cv.COLOR_BGR2RGB))
    result = detector.detect_for_video(rgb, stamp)
    ok, jpeg = cv.imencode('.jpg', cv.flip(image, 1), [cv.IMWRITE_JPEG_QUALITY, 72])
    if not ok:
        raise CameraError('摄像头画面编码失败 / Camera image encoding failed')
    return dict(packet(seq, wall, jpeg, result), quality=quality)


def live(cv, mp, detector, index):
    stream = Latest()
    reader = threading.Thread(target=capture, args=(cv, stream, index), daemon=True)
    reader.start()
    seq, stamp = 0, -1
    start = time.monotonic()
    try:
        while True:
            sample = stream.get(seq, 2. if seq else 8.)
            seq, _, clock, _ = sample
            stamp = max(stamp + 1, int((clock - start) * 1000))
            row = detect(cv, mp, detector, sample, stamp)
            if stream.error:
                raise CameraError(stream.error)
            emit(row)
            stream.stop.wait(max(0., clock + 1/30 - time.monotonic()))
    finally:
        stream.stop.set()
        reader.join(timeout=.5)


def run(args):
    # MediaPipe imports plotting helpers even in a headless task.
    os.environ['MPLBACKEND'] = 'Agg'
    os.environ.setdefault('MPLCONFIGDIR', str(Path(tempfile.gettempdir())/'HandWorkbench-MPL'))
    data = model_bytes()
    import cv2 as cv
    import mediapipe as mp
    from cv2_enumerate_cameras import enumerate_cameras
    cv.setNumThreads(1)
    vision = mp.tasks.vision
    options = vision.HandLandmarkerOptions(
        base_options=mp.tasks.BaseOptions(model_asset_buffer=data, delegate=mp.tasks.BaseOptions.Delegate.CPU),
        running_mode=vision.RunningMode.VIDEO, num_hands=2,
        min_hand_detection_confidence=.6, min_hand_presence_confidence=.6, min_tracking_confidence=.6)
    with vision.HandLandmarker.create_from_options(options) as detector:
        if args.fixture is not None:
            import numpy as np
            image = cv.imdecode(np.frombuffer(args.fixture.read_bytes(), np.uint8), cv.IMREAD_COLOR)
            if image is None:
                raise CameraError('测试图片无法读取 / Invalid test image')
            emit(dict(detect(cv, mp, detector, (1, time.time(), 0., image), 0), fixture=True))
            return
        index = select_camera(enumerate_cameras(cv.CAP_DSHOW), args.camera)
        live(cv, mp, detector, index)


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--camera', type=int)
    group.add_argument('--fixture', type=Path, help='Offline single-image test, no camera')
    try:
        run(parser.parse_args())
    except BrokenPipeError:
        return 0
    except Exception as error:
        reason = str(error) if isinstance(error, CameraError) else (
            '视觉识别运行失败 / Vision worker failed (' + type(error).__name__ + ')')
        emit(dict(type='error', message=reason))
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
