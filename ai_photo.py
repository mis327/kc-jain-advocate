"""
AI photo checks for the KC Jain website.

Runs entirely on this server with OpenCV and two small open-source models from the OpenCV
model zoo (no paid AI service, photos never leave the server):
  models/face_detection_yunet_2023mar.onnx    - finds faces (YuNet, MIT licence)
  models/face_recognition_sface_2021dec.onnx  - compares faces (SFace, Apache-2.0 licence)

analyze(kind, image_bytes, references) returns a report with pass / warn / fail checks and an
enhanced draft image. kind is 'profile', 'press' or 'content'.
"""
import base64
import io
import json
import os

import cv2
import numpy as np
from PIL import Image, ImageOps

MODEL_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'models')
DETECTOR_PATH = os.path.join(MODEL_DIR, 'face_detection_yunet_2023mar.onnx')
RECOGNIZER_PATH = os.path.join(MODEL_DIR, 'face_recognition_sface_2021dec.onnx')
MATCH_THRESHOLD = 0.363          # SFace cosine-similarity threshold recommended by OpenCV
PROFILE_ASPECT = 4 / 5.4         # width / height of the gold arch frame on the home page

_recognizer = None


def models_available():
    return os.path.exists(DETECTOR_PATH) and os.path.exists(RECOGNIZER_PATH)


def _detector(w, h):
    det = cv2.FaceDetectorYN.create(DETECTOR_PATH, '', (w, h), 0.8, 0.3, 5000)
    det.setInputSize((w, h))
    return det


def _get_recognizer():
    global _recognizer
    if _recognizer is None:
        _recognizer = cv2.FaceRecognizerSF.create(RECOGNIZER_PATH, '')
    return _recognizer


def _load(image_bytes):
    img = Image.open(io.BytesIO(image_bytes))
    img = ImageOps.exif_transpose(img)       # phone photos: respect the camera's rotation
    if img.mode != 'RGB':
        bg = Image.new('RGB', img.size, (255, 255, 255))
        bg.paste(img, mask=img.split()[-1] if img.mode in ('RGBA', 'LA') else None)
        img = bg
    return cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)


def _to_data_url(bgr, quality=90):
    ok, buf = cv2.imencode('.jpg', bgr, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return 'data:image/jpeg;base64,' + base64.b64encode(buf.tobytes()).decode()


def _resize_max(bgr, max_side):
    h, w = bgr.shape[:2]
    s = max_side / max(h, w)
    return cv2.resize(bgr, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA) if s < 1 else bgr


def _sharpness(bgr):
    g = cv2.cvtColor(_resize_max(bgr, 1000), cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(g, cv2.CV_64F).var())


def _brightness(bgr):
    return float(cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)[:, :, 0].mean()) * 100 / 255


def _enhance(bgr, strength=1.0, document=False):
    """Even out lighting (CLAHE on lightness), gently lift colour and sharpen."""
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=2.4 if document else 1.6 * strength, tileGridSize=(8, 8))
    l = clahe.apply(l)
    out = cv2.cvtColor(cv2.merge((l, a, b)), cv2.COLOR_LAB2BGR)
    if not document:
        hsv = cv2.cvtColor(out, cv2.COLOR_BGR2HSV).astype(np.float32)
        hsv[:, :, 1] = np.clip(hsv[:, :, 1] * (1 + 0.08 * strength), 0, 255)
        out = cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2BGR)
    blur = cv2.GaussianBlur(out, (0, 0), 1.2)
    return cv2.addWeighted(out, 1 + 0.45 * strength, blur, -0.45 * strength, 0)


def _faces(bgr):
    small = _resize_max(bgr, 1280)
    scale = bgr.shape[1] / small.shape[1]
    h, w = small.shape[:2]
    _, faces = _detector(w, h).detect(small)
    if faces is None:
        return [], small, scale
    faces = sorted(faces, key=lambda f: f[2] * f[3], reverse=True)
    return faces, small, scale


def embedding(bgr, face, small):
    rec = _get_recognizer()
    aligned = rec.alignCrop(small, face)
    return rec.feature(aligned)


def face_embedding_from_bytes(image_bytes):
    """For saving a reference photo. Returns (embedding list or None, message)."""
    bgr = _load(image_bytes)
    faces, small, _ = _faces(bgr)
    if not faces:
        return None, 'No face found in the reference photo'
    if len(faces) > 1 and faces[1][2] * faces[1][3] > 0.35 * faces[0][2] * faces[0][3]:
        return None, 'The reference photo must show only KC Jain'
    return embedding(bgr, faces[0], small).flatten().tolist(), 'ok'


def _crop_portrait(bgr, face, scale):
    """Head-and-shoulders crop centred on the face, in the frame's 4:5.4 shape."""
    H, W = bgr.shape[:2]
    x, y, fw, fh = [v * scale for v in face[:4]]
    ch = min(H, fh * 3.4)
    cw = ch * PROFILE_ASPECT
    if cw > W:
        cw = W
        ch = min(H, cw / PROFILE_ASPECT)
    cx = x + fw / 2
    top = y - fh * 0.95
    left = cx - cw / 2
    left = max(0, min(W - cw, left))
    top = max(0, min(H - ch, top))
    return bgr[int(top):int(top + ch), int(left):int(left + cw)]


def _find_document(bgr):
    """Find the newspaper cutting's four corners and straighten it. Returns (image, found)."""
    small = _resize_max(bgr, 1000)
    s = bgr.shape[1] / small.shape[1]
    g = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), (5, 5), 0)
    edges = cv2.dilate(cv2.Canny(g, 40, 120), np.ones((3, 3), np.uint8))
    cnts, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    area = small.shape[0] * small.shape[1]
    for c in sorted(cnts, key=cv2.contourArea, reverse=True)[:5]:
        if cv2.contourArea(c) < 0.25 * area or cv2.contourArea(c) > 0.98 * area:
            continue
        approx = cv2.approxPolyDP(c, 0.02 * cv2.arcLength(c, True), True)
        if len(approx) == 4:
            pts = approx.reshape(4, 2).astype(np.float32) * s
            sm, df = pts.sum(1), np.diff(pts, axis=1).ravel()
            tl, br, tr, bl = pts[np.argmin(sm)], pts[np.argmax(sm)], pts[np.argmin(df)], pts[np.argmax(df)]
            w = int(max(np.linalg.norm(br - bl), np.linalg.norm(tr - tl)))
            h = int(max(np.linalg.norm(tr - br), np.linalg.norm(tl - bl)))
            if w < 200 or h < 200:
                continue
            m = cv2.getPerspectiveTransform(np.array([tl, tr, br, bl]), np.array([[0, 0], [w, 0], [w, h], [0, h]], np.float32))
            return cv2.warpPerspective(bgr, m, (w, h)), True
    return bgr, False


def _check(name, status, detail):
    return {'name': name, 'status': status, 'detail': detail}


def analyze(kind, image_bytes, references=None):
    references = references or []
    try:
        bgr = _load(image_bytes)
    except Exception:
        return {'verdict': 'fail', 'checks': [_check('Image file', 'fail', 'This file is not a readable image.')], 'draft': None}

    checks = []
    H, W = bgr.shape[:2]
    short = min(H, W)
    need = {'profile': (300, 600), 'press': (500, 900), 'content': (400, 800)}[kind]
    if short < need[0]:
        checks.append(_check('Size', 'fail', f'Too small ({W}×{H}px). Use a photo at least {need[1]}px on the short side.'))
    elif short < need[1]:
        checks.append(_check('Size', 'warn', f'A little small ({W}×{H}px); it may look soft on large screens.'))
    else:
        checks.append(_check('Size', 'pass', f'{W}×{H}px — good resolution.'))

    sharp = _sharpness(bgr)
    lo, hi = (25, 70) if kind != 'press' else (40, 110)
    if sharp < lo:
        checks.append(_check('Sharpness', 'fail', 'The photo is blurry. Please retake it holding the camera steady.'))
    elif sharp < hi:
        checks.append(_check('Sharpness', 'warn', 'Slightly soft. The draft has been sharpened.'))
    else:
        checks.append(_check('Sharpness', 'pass', 'Sharp and clear.'))

    light = _brightness(bgr)
    if light < 18 or light > 94:
        checks.append(_check('Lighting', 'fail', 'Far too dark.' if light < 18 else 'Far too bright / washed out.'))
    elif light < 32 or light > 85:
        checks.append(_check('Lighting', 'warn', ('A bit dark.' if light < 32 else 'A bit bright.') + ' The draft has been corrected.'))
    else:
        checks.append(_check('Lighting', 'pass', 'Well lit.'))

    face_info = None
    draft = bgr
    if kind == 'profile':
        if not models_available():
            checks.append(_check('Face check', 'fail', 'The face-check models are missing from the server (models folder).'))
        else:
            faces, small, scale = _faces(bgr)
            if not faces:
                checks.append(_check('Face', 'fail', 'No face found. Use a clear photo of KC Jain facing the camera.'))
            else:
                main = faces[0]
                others = [f for f in faces[1:] if f[2] * f[3] > 0.35 * main[2] * main[3]]
                rel = (main[2] * main[3]) / (small.shape[0] * small.shape[1])
                if others:
                    checks.append(_check('Face', 'warn', f'{len(others) + 1} people found. The draft is cropped to the main face.'))
                elif rel < 0.012:
                    checks.append(_check('Face', 'warn', 'The face is very small in the photo; the crop may look soft.'))
                else:
                    checks.append(_check('Face', 'pass', 'One clear face found.'))
                emb = embedding(bgr, main, small)
                if references:
                    rec = _get_recognizer()
                    scores = [float(rec.match(emb, np.array(r, dtype=np.float32).reshape(1, -1), cv2.FaceRecognizerSF_FR_COSINE)) for r in references]
                    best = max(scores)
                    face_info = {'score': round(best, 3), 'threshold': MATCH_THRESHOLD, 'matched': best >= MATCH_THRESHOLD}
                    if best >= MATCH_THRESHOLD + 0.12:
                        checks.append(_check('Is it KC Jain?', 'pass', 'Matches the approved reference photo(s).'))
                    elif best >= MATCH_THRESHOLD:
                        checks.append(_check('Is it KC Jain?', 'warn', 'Probably KC Jain, but the match is weak (angle, glasses or lighting). Check the draft carefully.'))
                    else:
                        checks.append(_check('Is it KC Jain?', 'fail', 'This does not look like KC Jain compared with the approved reference photo(s).'))
                else:
                    face_info = {'score': None, 'matched': None}
                    checks.append(_check('Is it KC Jain?', 'warn', 'No reference photo saved yet. If you press Yes, this photo becomes the reference for future checks.'))
                draft = _crop_portrait(bgr, main, scale)
        draft = _enhance(_resize_max(draft, 1400), 1.0)
    elif kind == 'press':
        straight, found = _find_document(bgr)
        checks.append(_check('Cutting edges', 'pass' if found else 'warn',
                             'Edges found — the cutting has been straightened and cropped.' if found else 'Could not find the cutting’s edges; the whole photo is used. Photograph it flat on a plain background for best results.'))
        draft = _enhance(_resize_max(straight, 2000), document=True)
    else:
        draft = _enhance(_resize_max(bgr, 1920), 0.8)

    verdict = 'fail' if any(c['status'] == 'fail' for c in checks) else 'warn' if any(c['status'] == 'warn' for c in checks) else 'pass'
    return {'verdict': verdict, 'checks': checks, 'face': face_info, 'draft': _to_data_url(draft), 'draftSize': [int(draft.shape[1]), int(draft.shape[0])]}


def embedding_to_json(emb):
    return json.dumps([round(float(v), 6) for v in emb])
